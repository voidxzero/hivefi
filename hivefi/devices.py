"""iPods and Rockbox players: finding them, what they are (model, firmware, storage, battery), the music on them, and
syncing a chosen part of the library to them.

Two kinds of device:
- rockbox: any player running Rockbox (an iPod too). Its music is ordinary files and folders; Rockbox reads the tags
  itself (Settings → General Settings → Database → Update Now, or Auto Update).
- ipod: an iPod with Apple's firmware. Its music lives in iPod_Control/Music under random names and is listed in the
  iTunesDB, which only libgpod can write safely (see gpod.py).

Nothing Hivefi did not put on a device is removed by a sync; removing music by hand (the Music page) is the user's call.
"""
import json
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import convert, devicesync, gpod, organizer
from .config import cache_dir
from .progress import copy_file, report
from .duplicates import LOSSLESS

AUDIO_EXT = devicesync.AUDIO_EXT
IPOD_PLAYS = {"mp3", "m4a", "m4b", "aac", "wav", "aif", "aiff"}       # what Apple's firmware plays (m4a: AAC or ALAC)
IPOD_FILETYPE = {"mp3": "MPEG audio file", "m4a": "AAC audio file", "m4b": "AAC audio book file", "aac": "AAC audio file",
                 "wav": "WAV audio file", "aif": "AIFF audio file", "aiff": "AIFF audio file"}
FS_TYPES = {"vfat", "msdos", "exfat", "hfsplus", "hfs", "fuseblk", "ntfs", "ntfs3", "fat", "fat32"}
MTP_FS = {"fuse.jmtpfs", "fuse.simple-mtpfs", "fuse.aft-mtp-mount", "fuse.go-mtpfs", "fuse.android-file-transfer"}
REMOVABLE_ROOTS = ("/media/", "/run/media/")             # where the desktop mounts USB drives and players
KIND_LABELS = {"rockbox": "Rockbox", "ipod": "iPod (Apple firmware)", "android": "Android phone / tablet",
               "storage": "USB player / drive"}
IPOD_DEFAULT_FMT = "AAC 256 kbps (m4a)"
CONVERT = {"needed": "Only files the player can't play", "lossless": "Lossless files (FLAC, WAV, ALAC…)",
           "all": "Every file"}
ROCKBOX_TARGETS = {   # .rockbox/rockbox-info.txt "Target:" -> what it is
    "ipodvideo": "iPod Video (5th/5.5th gen)", "ipod6g": "iPod Classic", "ipodcolor": "iPod Color / Photo",
    "ipod4g": "iPod 4th gen", "ipod3g": "iPod 3rd gen", "ipod1g2g": "iPod 1st/2nd gen", "ipodmini1g": "iPod mini",
    "ipodmini2g": "iPod mini 2nd gen", "ipodnano1g": "iPod nano 1st gen", "ipodnano2g": "iPod nano 2nd gen",
    "sansae200": "Sansa e200", "sansae200v2": "Sansa e200 v2", "sansac200": "Sansa c200", "sansaclip": "Sansa Clip",
    "sansaclipv2": "Sansa Clip v2", "sansaclipplus": "Sansa Clip+", "sansaclipzip": "Sansa Clip Zip",
    "sansafuze": "Sansa Fuze", "sansafuzev2": "Sansa Fuze v2", "sansafuzeplus": "Sansa Fuze+",
    "iriverh100": "iriver H100", "iriverh120": "iriver H120/H140", "iriverh300": "iriver H300",
    "iaudiox5": "iAudio X5", "iaudiom5": "iAudio M5", "gigabeatfx": "Toshiba Gigabeat F/X", "gigabeats": "Gigabeat S",
    "fiiom3k": "FiiO M3K", "erosqnative": "AIGO Eros Q / K", "xduoox3": "xDuoo X3", "shanlingq1": "Shanling Q1",
    "zenxfi2": "Creative ZEN X-Fi2", "zenxfi3": "Creative ZEN X-Fi3",
}


# --- finding devices -------------------------------------------------------------------------------------------------

def _unescape(s):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def mounts():
    """[(block device, mount point, fs type)] of what is mounted now."""
    out = []
    try:
        with open("/proc/self/mounts") as f:
            for line in f:
                p = line.split()
                if len(p) >= 3:
                    out.append((_unescape(p[0]), _unescape(p[1]), p[2]))
    except OSError:
        pass
    return out


def _ci(base: Path, *names) -> Path | None:
    """base/names, matching each part without regard to case (a FAT iPod may say IPOD_CONTROL)."""
    p = base
    for n in names:
        q = p / n
        if not q.exists():
            try:
                q = next((c for c in p.iterdir() if c.name.lower() == n.lower()), None)
            except OSError:
                q = None
            if q is None:
                return None
        p = q
    return p


@dataclass
class Device:
    mount: str
    kind: str                       # rockbox | ipod | android (MTP) | storage (any other USB player / drive)
    name: str = ""
    uid: str = ""                   # stable across connections: sync settings are kept under it
    block: str = ""
    fstype: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    apple_fw: bool = False          # the iPod's own firmware is there too (a Rockbox iPod dual-boots)
    sysinfo: dict = field(default_factory=dict)
    rockbox: dict = field(default_factory=dict)

    @property
    def kind_label(self):
        return KIND_LABELS.get(self.kind, self.kind)

    @property
    def files(self) -> bool:
        """Plain files and folders (everything but an iPod with Apple's firmware, which keeps a database)."""
        return self.kind != "ipod"

    @property
    def player(self) -> bool:
        """Clearly a music player (not just any USB drive): worth opening the Devices window for."""
        return self.kind != "storage" or _ci(Path(self.mount), "Music") is not None

    @property
    def title(self):
        return self.name or self.model or os.path.basename(self.mount.rstrip("/")) or self.mount


def read_sysinfo(mount) -> dict:
    """iPod_Control/Device/SysInfo (key: value lines) merged with SysInfoExtended (a plist), when present."""
    out = {}
    d = _ci(Path(mount), "iPod_Control", "Device")
    if not d:
        return out
    si = _ci(d, "SysInfo")
    if si:
        try:
            for line in si.read_text(errors="replace").splitlines():
                k, sep, v = line.partition(":")
                if sep and k.strip():
                    out[k.strip()] = v.strip()
        except OSError:
            pass
    sx = _ci(d, "SysInfoExtended")
    if sx:
        try:
            pl = plistlib.loads(sx.read_bytes())
            out.update({k: v for k, v in pl.items() if isinstance(v, (str, int, float))})
        except Exception:  # noqa: BLE001 - a damaged file is simply ignored
            pass
    return out


def firmware_version(sysinfo: dict) -> str:
    """visibleBuildID 0x01128000 -> '1.1.2' (BCD: major byte, then minor and revision nibbles)."""
    raw = sysinfo.get("VisibleBuildID") or sysinfo.get("visibleBuildID") or ""
    if isinstance(raw, str):
        raw = raw.split()[0] if raw.split() else ""
        try:
            raw = int(raw, 16) if raw.lower().startswith("0x") else int(raw or 0)
        except ValueError:
            return str(raw)
    if not raw:
        return ""
    major, mid = (raw >> 24) & 0xFF, (raw >> 16) & 0xFF
    minor, rev = mid >> 4, mid & 0xF
    v = f"{major:x}.{minor:x}"
    return v + (f".{rev:x}" if rev else "")


def read_rockbox_info(mount) -> dict:
    p = _ci(Path(mount), ".rockbox", "rockbox-info.txt")
    out = {}
    if p:
        try:
            for line in p.read_text(errors="replace").splitlines():
                k, sep, v = line.partition(":")
                if sep:
                    out[k.strip()] = v.strip()
        except OSError:
            pass
    return out


def _label_and_uuid(block):
    """The volume label and UUID of a block device, from /dev/disk/by-*."""
    lab = uid = ""
    if not block.startswith("/dev/"):
        return lab, uid
    real = os.path.realpath(block)
    for kind in ("by-label", "by-uuid"):
        d = Path("/dev/disk") / kind
        try:
            for e in d.iterdir():
                if os.path.realpath(e) == real:
                    v = _unescape(e.name.replace("\\x", "\\0")) if "\\x" in e.name else e.name
                    if kind == "by-label":
                        lab = v
                    else:
                        uid = v
        except OSError:
            pass
    return lab, uid


def probe(mount, block="", fstype="", generic=None, name="", uid="") -> Device | None:
    """What is mounted at `mount`, if it is a Rockbox player or an iPod. generic ("android" / "storage"): any other
    device of that kind, shown as plain folders."""
    root = Path(mount)
    rb, ipc = _ci(root, ".rockbox"), _ci(root, "iPod_Control")
    if not (rb and rb.is_dir()) and not (ipc and ipc.is_dir()):
        if not generic:
            return None
        label, vol_uuid = _label_and_uuid(block)
        d = Device(mount=str(mount), kind=generic, block=block, fstype=fstype, name=name or label)
        d.uid = f"{generic}:" + (uid or vol_uuid or os.path.abspath(mount))
        return d
    label, vol_uuid = _label_and_uuid(block)
    si = read_sysinfo(mount) if ipc else {}
    d = Device(mount=str(mount), kind="rockbox" if rb and rb.is_dir() else "ipod", block=block, fstype=fstype,
               name=label, sysinfo=si, apple_fw=bool(ipc and ipc.is_dir()))
    d.serial = str(si.get("SerialNumber") or si.get("pszSerialNumber") or "")
    d.firmware = firmware_version(si)
    gi = gpod.device_info(mount) if ipc else {}
    if gi.get("model"):
        gen, cap = gi.get("generation") or "", f"{gi['capacity_gb']:g} GB" if gi.get("capacity_gb") else ""
        d.model = ", ".join(x for x in (f"iPod {gen}".strip(), cap, gi["model"] if gi["model"] not in gen else "") if x)
    elif si.get("ModelNumStr"):
        d.model = f"iPod (model {si['ModelNumStr']})"
    if d.kind == "rockbox":
        d.rockbox = read_rockbox_info(mount)
        target = d.rockbox.get("Target", "")
        d.model = d.model or ROCKBOX_TARGETS.get(target, target)
    guid = str(si.get("FirewireGuid") or si.get("FireWireGUID") or "").replace("0x", "").upper()
    d.uid = f"{d.kind}:" + (guid or d.serial or vol_uuid or os.path.abspath(mount))
    return d


def _mtp_name(host: str) -> str:
    """'SAMSUNG_Android_RF8N1234' / 'Google_Pixel_7_2A1B...' -> 'SAMSUNG Android' / 'Google Pixel 7'."""
    parts = host.replace("%20", " ").split("_")
    if len(parts) > 1 and re.fullmatch(r"[0-9A-Fa-f]{6,}|[A-Z0-9]{8,}", parts[-1]):
        parts = parts[:-1]
    return " ".join(parts) or host


def mtp_devices():
    """Phones and tablets connected over MTP: [(storage folder, name, uid)], one per storage (internal, SD card).
    GNOME / most desktops mount them through gvfs under /run/user/<uid>/gvfs; jmtpfs & co. are FUSE mounts."""
    out = []
    gvfs = Path(f"/run/user/{os.getuid()}/gvfs") if hasattr(os, "getuid") else None
    try:
        hosts = [h for h in gvfs.iterdir() if h.name.startswith("mtp:")] if gvfs and gvfs.is_dir() else []
    except OSError:
        hosts = []
    for h in hosts:
        host = h.name.partition("host=")[2] or h.name[4:]
        try:
            storages = sorted(s for s in h.iterdir() if s.is_dir())
        except OSError:
            continue
        for st in storages:
            name = _mtp_name(host) + (f" ({st.name})" if len(storages) > 1 else "")
            out.append((str(st), name, f"{host}/{st.name}"))
    for _b, m, t in mounts():
        if t in MTP_FS:
            out.append((m, os.path.basename(m.rstrip("/")) or "Android device", m))
    return out


def find(extra=()) -> list:
    """Every connected Rockbox player, iPod, Android device (MTP) and other USB player or drive. extra: more folders
    to look at (HIVEFI_DEVICE_DIRS adds more)."""
    seen, out = set(), []
    cands = [(b, m, t) for b, m, t in mounts() if t in FS_TYPES and m != "/" and not m.startswith(("/boot", "/snap"))]
    env = [p for p in os.environ.get("HIVEFI_DEVICE_DIRS", "").split(os.pathsep) if p]
    cands += [("", p, "") for p in list(extra) + env]
    for block, m, t in cands:
        key = os.path.realpath(m)
        if key in seen or not os.path.isdir(m):
            continue
        seen.add(key)
        removable = t in FS_TYPES and m.startswith(REMOVABLE_ROOTS)
        d = probe(m, block, t, generic="storage" if removable or not t else None)
        if d:
            out.append(d)
    for m, name, uid in mtp_devices():
        key = os.path.realpath(m)
        if key in seen:
            continue
        seen.add(key)
        d = probe(m, "", "mtp", generic="android", name=name, uid=uid)
        if d:
            out.append(d)
    return out


def storage(mount) -> tuple[int, int, int]:
    """(total, used, free) bytes."""
    try:
        u = shutil.disk_usage(mount)
        return u.total, u.used, u.free
    except OSError:
        return 0, 0, 0


def _run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def battery(dev: Device) -> str:
    """The device's charge if the system can see it (upower or a power_supply in sysfs), else ''. A classic iPod in
    disk mode usually does not report it; Rockbox never does over USB."""
    if dev.kind == "storage":
        return ""
    words = ("ipod", "apple", "rockbox", (dev.model or "").lower().split(" ")[0] or "ipod")
    base = Path("/sys/class/power_supply")
    try:
        for ps in base.iterdir():
            read = lambda n: (ps / n).read_text().strip() if (ps / n).exists() else ""  # noqa: E731
            if read("scope").lower() != "device":
                continue
            ident = " ".join((read("model_name"), read("manufacturer"), ps.name)).lower()
            if any(w in ident for w in words) and read("capacity"):
                st = read("status")
                return f"{read('capacity')}%" + (f" ({st.lower()})" if st and st.lower() != "unknown" else "")
    except OSError:
        pass
    if shutil.which("upower"):
        code, out = _run(["upower", "-e"], 4)
        for path in out.split() if code == 0 else []:
            if "DisplayDevice" in path or "line_power" in path:
                continue
            code, info = _run(["upower", "-i", path], 4)
            low = info.lower()
            if code or "power supply:         yes" in low or not any(w in low for w in words):
                continue
            pct = re.search(r"percentage:\s*([\d.]+)%", info)
            state = re.search(r"state:\s*(\S+)", info)
            if pct:
                return f"{float(pct.group(1)):g}%" + (f" ({state.group(1)})" if state and state.group(1) != "unknown" else "")
    return ""


def eject(dev: Device) -> tuple[bool, str]:
    """Unmount the device and, where possible, power it down (an iPod then says it is OK to disconnect)."""
    if dev.block.startswith("/dev/") and shutil.which("udisksctl"):
        code, out = _run(["udisksctl", "unmount", "-b", dev.block], 30)
        if code:
            return False, out.strip()
        _run(["udisksctl", "power-off", "-b", dev.block], 30)
        return True, "You can disconnect the device now."
    gv = re.search(r"/gvfs/mtp:host=([^/]+)", dev.mount)
    if gv and shutil.which("gio"):                       # an MTP phone: unmount its gvfs location
        code, out = _run(["gio", "mount", "-u", f"mtp://{gv.group(1)}/"], 30)
        return (code == 0), ("You can disconnect the device now." if code == 0 else out.strip())
    if shutil.which("gio"):
        code, out = _run(["gio", "mount", "-e", dev.mount], 30)
        return (code == 0), ("You can disconnect the device now." if code == 0 else out.strip())
    code, out = _run(["umount", dev.mount], 30)
    return (code == 0), ("You can disconnect the device now." if code == 0 else out.strip())


# --- sync settings ---------------------------------------------------------------------------------------------------

def default_profile(kind) -> dict:
    return {"what": "all", "artists": [], "albums": [], "genres": [], "playlists": [],
            "fmt": IPOD_DEFAULT_FMT if kind == "ipod" else None, "convert": "needed", "remove": False,
            "music_dir": "Music", "pattern": organizer.DEFAULT_PATTERN, "server": False, "playlists_too": True,
            "import_plays": True, "synced_full": ""}


def full_pattern(profile) -> str:
    """Where a track goes on a plain-files device: the music folder plus the naming pattern."""
    md = (profile.get("music_dir") or "").strip("/")
    return (f"{md}/" if md else "") + (profile.get("pattern") or organizer.DEFAULT_PATTERN)


def clean_profile(raw, kind) -> dict:
    p = default_profile(kind)
    raw = raw if isinstance(raw, dict) else {}
    for k, v in raw.items():
        if k not in p:
            continue
        if k in ("artists", "albums", "genres", "playlists"):
            p[k] = [str(x) for x in v] if isinstance(v, list) else []
        elif k == "fmt":
            p[k] = v if v in convert.FORMATS else (IPOD_DEFAULT_FMT if kind == "ipod" else None)
        elif k == "convert":
            p[k] = v if v in CONVERT else "needed"
        elif k == "what":
            p[k] = v if v in ("all", "selected") else "all"
        elif k in ("remove", "server", "playlists_too", "import_plays"):
            p[k] = bool(v)
        elif k == "synced_full":
            p[k] = str(v or "")
        elif k in ("music_dir", "pattern"):
            p[k] = str(v).strip().strip("/") if k == "music_dir" else (str(v) or organizer.DEFAULT_PATTERN)
    if kind == "ipod" and p["fmt"] is None:
        p["fmt"] = IPOD_DEFAULT_FMT
    return p


def artist_of(t):
    return t.get("album_artist") or t.get("artist") or "Unknown Artist"


def album_key(t):
    return f"{artist_of(t)}\x1f{t.get('album') or ''}"


def lib_key(t):
    return t.get("key") or (t.get("path") if t.get("source") == "local" else f"sub:{t.get('remote_id')}")


def usable(t, profile) -> bool:
    if t.get("source") == "local":
        return bool(t.get("path"))
    if t.get("source") == "sftp":                        # the files themselves, over SSH
        return bool(t.get("rpath"))
    return bool(profile.get("server") and t.get("source") == "remote" and t.get("remote_id"))


def select(profile, tracks, playlists: dict) -> tuple[list, dict]:
    """The tracks a profile asks for and the playlists to write ({name: [tracks]}); each track once."""
    tracks = [t for t in tracks if usable(t, profile)]
    if profile["what"] == "all":
        chosen = tracks
    else:
        artists, albums, genres = set(profile["artists"]), set(profile["albums"]), set(profile["genres"])
        chosen = [t for t in tracks if artist_of(t) in artists or album_key(t) in albums or (t.get("genre") or "") in genres]
    pls = {}
    for name in profile["playlists"]:
        pt = [t for t in playlists.get(name, []) if usable(t, profile)]
        if pt:
            pls[name] = pt
    seen, out = set(), []
    for t in chosen + [t for pt in pls.values() for t in pt]:
        k = lib_key(t)
        if k not in seen:
            seen.add(k); out.append(t)
    return out, (pls if profile.get("playlists_too", True) else {})


def needs_convert(t, kind, mode) -> bool:
    suffix = (t.get("suffix") or Path(t.get("path") or "").suffix.lstrip(".")).lower()
    if mode == "all":
        return True
    if mode == "lossless" and (suffix in LOSSLESS or suffix == "m4a" and t.get("bit_depth")):
        return True
    if kind == "ipod":
        return suffix not in IPOD_PLAYS or int(t.get("sample_rate") or 0) > 48000
    return False


def estimate(t, profile, kind) -> int:
    """Bytes the track will take on the device."""
    if profile.get("fmt") and needs_convert(t, kind, profile["convert"]):
        return convert.estimate_size(t, profile["fmt"])
    return int(t.get("size") or 0) or int(float(t.get("duration") or 0) * 40_000)


# --- the music on a device ------------------------------------------------------------------------------------------

@dataclass
class SyncPlan:
    add: list = field(default_factory=list)          # library tracks to put on the device
    replace: list = field(default_factory=list)      # changed since the last sync: sent again
    keep: int = 0                                    # already there and current
    remove: list = field(default_factory=list)       # device tracks (dicts) an earlier sync put there, now unwanted
    playlists: dict = field(default_factory=dict)
    bytes_add: int = 0
    bytes_free: int = 0                              # what removing frees
    missing: int = 0                                 # source files gone from this computer
    moved: int = 0                                   # already there under the old naming: renamed
    dupes: int = 0                                   # of `remove`: copies of music that was already on the device
    extra: object = None                             # backend's own plan

    @property
    def fits_in(self):
        return self.bytes_add - self.bytes_free


def _cache_path(dev):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", dev.uid)[:120]
    d = cache_dir() / "devices"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{safe}.json"


class DeviceLibrary:
    """Common face of a device's music. Track dicts look like the library's, plus `ref` (the backend's handle) and
    `path` (the file on the device)."""
    writable = True
    why_not = ""

    def __init__(self, dev: Device):
        self.dev = dev
        self.tracks: list = []

    @property
    def music_bytes(self):
        return sum(int(t.get("size") or 0) for t in self.tracks)

    def copy_out(self, tracks, dest, pattern=organizer.DEFAULT_PATTERN, progress=None, cancelled=lambda: False):
        """Copy device tracks to a folder on this computer, named from their tags. Returns (done, errors)."""
        done, errors = 0, []
        for n, t in enumerate(tracks):
            if cancelled():
                break
            src = t.get("path") or ""
            ext = Path(src).suffix
            out = Path(dest) / (organizer.render(t, pattern) + ext)
            try:
                if out.exists():
                    errors.append(f"{out.name}: already exists, skipped")
                else:
                    out.parent.mkdir(parents=True, exist_ok=True)
                    copy_file(src, out, progress, f"Copying from the device {n + 1}/{len(tracks)}", n + 1, len(tracks))
                    done += 1
            except OSError as e:
                errors.append(f"{os.path.basename(src)}: {e}")
            report(progress, f"Copying from the device {n + 1}/{len(tracks)}", n + 1, len(tracks))
        return done, errors


def _safe_name(name):
    """A playlist's file name, as devicesync writes it."""
    return "".join(ch if ch.isalnum() or ch in " -_()" else "_" for ch in name).strip() or "playlist"


class RockboxLibrary(DeviceLibrary):
    """Plain files: every audio file on the device outside .rockbox counts."""

    SKIP_DIRS = {".rockbox", "ipod_control", "system volume information", ".trashes", ".spotlight-v100", ".fseventsd"}

    def load(self, progress=None, cancelled=lambda: False):
        from . import scanner
        root = Path(self.dev.mount)
        try:
            cache = json.loads(_cache_path(self.dev).read_text())
        except (OSError, ValueError):
            cache = {}
        files = []
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d.lower() not in self.SKIP_DIRS and not d.startswith(".")]
            files += [Path(dp) / f for f in fns if Path(f).suffix.lower() in AUDIO_EXT and not f.startswith("._")]
        out, new_cache = [], {}
        for n, p in enumerate(sorted(files)):
            if cancelled():
                break
            rel = p.relative_to(root).as_posix()
            try:
                st = p.stat()
            except OSError:
                continue
            c = cache.get(rel)
            if c and c.get("_size") == st.st_size and c.get("_mtime") == st.st_mtime:
                tags = c
            else:
                tags = scanner.read_tags(str(p)) or dict(title=p.stem, artist="Unknown Artist", album="Unknown Album",
                                                         album_artist="Unknown Artist", size=st.st_size,
                                                         suffix=p.suffix.lstrip(".").lower())
                tags = {k: v for k, v in tags.items() if isinstance(v, (str, int, float)) or v is None}
                tags.update(_size=st.st_size, _mtime=st.st_mtime)
            new_cache[rel] = tags
            t = {k: v for k, v in tags.items() if not k.startswith("_")}
            t.update(ref=rel, path=str(p), source="device", size=st.st_size)
            out.append(t)
            report(progress, f"Reading the device {n + 1}/{len(files)}", n + 1, len(files))
        if not cancelled():
            try:
                _cache_path(self.dev).write_text(json.dumps(new_cache))
            except OSError:
                pass
        self.tracks = out
        return out

    def _prune(self, d: Path):
        root = Path(self.dev.mount)
        while d != root and root in d.parents:
            try:
                d.rmdir()
            except OSError:
                break
            d = d.parent

    def remove(self, tracks) -> list:
        errors, gone = [], set()
        for t in tracks:
            p = Path(t["path"])
            try:
                p.unlink()
                for ext in organizer.SIDECARS:
                    p.with_suffix(ext).unlink(missing_ok=True)
                gone.add(t["ref"]); self._prune(p.parent)
            except OSError as e:
                errors.append(f"{p.name}: {e}")
        man = devicesync.read_manifest(self.dev.mount)
        if man & gone:
            devicesync.write_manifest(self.dev.mount, man - gone)
        self.tracks = [t for t in self.tracks if t["ref"] not in gone]
        return errors

    # playlists: .m3u / .m3u8 files (Rockbox looks for them anywhere; Hivefi writes them to /Playlists)
    def _playlist_files(self):
        root = Path(self.dev.mount)
        found = []
        for d in (root, _ci(root, "Playlists")):
            if d and d.is_dir():
                found += sorted(p for p in d.iterdir() if p.suffix.lower() in (".m3u", ".m3u8") and p.is_file())
        return found

    def playlists(self) -> list:
        """[(name, ref, [track dicts])]"""
        by_path = {os.path.normcase(os.path.abspath(t["path"])): t for t in self.tracks}
        root = Path(self.dev.mount)
        out = []
        for f in self._playlist_files():
            members = []
            try:
                lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                line = line.strip().lstrip("﻿")
                if not line or line.startswith("#"):
                    continue
                line = line.replace("\\", "/")
                p = root / line.lstrip("/") if line.startswith("/") else f.parent / line
                t = by_path.get(os.path.normcase(os.path.abspath(p)))
                if t:
                    members.append(t)
            out.append((f.stem, str(f), members))
        return out

    def new_playlist(self, name, tracks):
        root = Path(self.dev.mount)
        devicesync.write_playlist(root / "Playlists" / f"{_safe_name(name)}.m3u8", [t["ref"] for t in tracks], root)

    def remove_playlist(self, ref):
        Path(ref).unlink(missing_ok=True)

    def _options(self, profile, remove=False) -> devicesync.Options:
        # the naming the last sync used (files from before that was recorded: the default naming)
        old = profile.get("synced_full") or f"Music/{organizer.DEFAULT_PATTERN}"
        return devicesync.Options(dest=self.dev.mount, pattern=full_pattern(profile), old_pattern=old,
                                  fmt=profile["fmt"] if profile["convert"] != "needed" else None,
                                  convert=profile["convert"], delete_extra=remove, recopy=bool(profile.get("recopy")))

    def plan_sync(self, tracks, playlists, profile) -> SyncPlan:
        o = self._options(profile, profile["remove"])
        dp = devicesync.plan(tracks, o, existing=self.tracks)
        by_rel = {t["ref"]: t for t in self.tracks}
        sp = SyncPlan(playlists=playlists, missing=dp.missing_files, extra=(dp, o))
        for it in dp.items:
            if it.action == "skip":
                sp.keep += 1
            elif it.action == "move":
                sp.moved += 1
            elif (Path(self.dev.mount) / it.rel).exists():
                sp.replace.append(it.track)
            else:
                sp.add.append(it.track)
        sp.bytes_add = sum(estimate(t, profile, "rockbox") for t in sp.add + sp.replace)
        sp.remove = [by_rel.get(r) or {"ref": r, "title": Path(r).stem, "path": str(Path(self.dev.mount) / r), "size": 0}
                     for r in dp.extra]
        sp.bytes_free = sum(int(t.get("size") or 0) for t in sp.remove)
        sp.dupes = len(dp.dupes)
        return sp

    def run_sync(self, sp: SyncPlan, api=None, progress=None, cancelled=lambda: False) -> dict:
        dp, o = sp.extra
        st = devicesync.execute(dp, o, api, progress, cancelled, sp.playlists)
        mine_file = Path(self.dev.mount) / ".hivefi-playlists.json"
        try:
            mine = set(json.loads(mine_file.read_text()))
        except (OSError, ValueError):
            mine = set()
        written = {_safe_name(n) for n in sp.playlists}
        if o.delete_extra and not st["cancelled"]:
            for n in mine - written:
                (Path(self.dev.mount) / o.playlist_dir / f"{n}.m3u8").unlink(missing_ok=True)
            mine &= written
        if written or mine:
            try:
                mine_file.write_text(json.dumps(sorted(mine | written)))
            except OSError:
                pass
        return dict(added=st["copied"] + st["converted"] + st["downloaded"], kept=st["skipped"], removed=st["deleted"],
                    moved=st.get("moved", 0),
                    playlists=st["playlists"], errors=st["errors"], cancelled=st["cancelled"])

    def send(self, tracks, profile, api=None, progress=None, cancelled=lambda: False) -> dict:
        """Put some library tracks on the device (nothing is removed)."""
        p = dict(profile, remove=False)
        return self.run_sync(self.plan_sync([t for t in tracks if usable(t, p)], {}, p), api, progress, cancelled)


IPOD_MANIFEST = ("iPod_Control", "iTunes", "hivefi-sync.json")


class IpodLibrary(DeviceLibrary):
    """Apple firmware: the iTunesDB through libgpod. Changes are written to the device at the end of each operation."""

    def __init__(self, dev):
        super().__init__(dev)
        self.db = None
        self._refs = {}
        if not gpod.available():
            self.writable = False
            self.why_not = ("libgpod is not installed, so the music on this iPod can't be read or changed. Install it "
                            "(Arch/Fedora: libgpod, Debian/Ubuntu: libgpod4t64 or libgpod4) and reconnect the iPod.")

    # manifest: library key -> {ipod_path, size, mtime} of what Hivefi put there; plus the playlists it made
    def _man_path(self):
        d = _ci(Path(self.dev.mount), *IPOD_MANIFEST[:2]) or Path(self.dev.mount).joinpath(*IPOD_MANIFEST[:2])
        return d / IPOD_MANIFEST[2]

    def manifest(self) -> dict:
        try:
            m = json.loads(self._man_path().read_text())
            return {"tracks": dict(m.get("tracks", {})), "playlists": list(m.get("playlists", [])),
                    "plays_seen": dict(m.get("plays_seen", {})), "plays_reset": bool(m.get("plays_reset", True))}
        except (OSError, ValueError):
            return {"tracks": {}, "playlists": [], "plays_seen": {}, "plays_reset": True}

    def _write_manifest(self, m):
        p = self._man_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(m, indent=0))

    def load(self, progress=None, cancelled=lambda: False):
        if not self.writable:
            self.tracks = []
            return []
        if self.db:
            self.db.close()
        report(progress, "Reading the iPod's music database…")
        self.db = gpod.ITunesDB(self.dev.mount)
        self.dev.name = self.db.name() or self.dev.name
        self._refs, out = {}, []
        pts = list(self.db.tracks())
        for n, pt in enumerate(pts):
            if n % 50 == 0 or n + 1 == len(pts):
                report(progress, f"Reading the iPod {n + 1}/{len(pts)}", n + 1, len(pts))
            t = gpod.ITunesDB.as_dict(pt)
            ref = C_addr(pt)
            self._refs[ref] = pt
            t.update(ref=ref, path=self.db.filename(pt), source="device",
                     suffix=Path(t["ipod_path"].replace(":", "/")).suffix.lstrip(".").lower())
            out.append(t)
        self.tracks = out
        return out

    def close(self):
        if self.db:
            self.db.close()
            self.db = None

    def _save(self, man=None):
        """Write the iPod database. That also empties the iPod's play counter, so plays not imported before are gone
        (the Devices window imports them as soon as the iPod is read)."""
        self.db.save()
        man = man if man is not None else self.manifest()
        man["plays_reset"] = True
        self._write_manifest(man)

    def remove(self, tracks) -> list:
        man = self.manifest()
        paths = {t["ipod_path"] for t in tracks}
        for t in tracks:
            pt = self._refs.pop(t["ref"], None)
            if pt:
                self.db.remove_track(pt)
        man["tracks"] = {k: v for k, v in man["tracks"].items() if v.get("ipod_path") not in paths}
        self._save(man)
        self.tracks = [t for t in self.tracks if t["ref"] in self._refs]
        return []

    def playlists(self) -> list:
        by_ref = {t["ref"]: t for t in self.tracks}
        return [(name, C_addr(p), [by_ref[C_addr(m)] for m in members if C_addr(m) in by_ref])
                for name, p, members in self.db.playlists()] if self.db else []

    def new_playlist(self, name, tracks):
        self.db.new_playlist(name, [self._refs[t["ref"]] for t in tracks if t["ref"] in self._refs])
        self._save()

    def remove_playlist(self, ref):
        found = next(((n, p) for n, p, _m in self.db.playlists() if C_addr(p) == ref), None)
        if found:
            self.db.remove_playlist(found[1])
            man = self.manifest()
            man["playlists"] = [x for x in man["playlists"] if x != found[0]]
            self._save(man)

    # --- sending music ---
    def _match_key(self, t):
        return ((t.get("title") or "").casefold(), (t.get("artist") or "").casefold(), (t.get("album") or "").casefold(),
                int(t.get("track_no") or 0))

    def plan_sync(self, tracks, playlists, profile) -> SyncPlan:
        man = self.manifest()
        on_dev = {t["ipod_path"]: t for t in self.tracks}
        by_tags = {self._match_key(t) for t in self.tracks}
        sp = SyncPlan(playlists=playlists)
        wanted = set()
        for t in tracks:
            k = lib_key(t)
            wanted.add(k)
            if t.get("source") == "local" and not os.path.exists(t["path"]):
                sp.missing += 1
                continue
            m = man["tracks"].get(k)
            if m and m.get("ipod_path") in on_dev:
                cur = os.stat(t["path"]) if t.get("source") == "local" else None
                if profile.get("recopy") or (cur and (cur.st_size != m.get("size")
                                                      or abs(cur.st_mtime - (m.get("mtime") or 0)) > 1)):
                    sp.replace.append(t)
                else:
                    sp.keep += 1
            elif self._match_key(t) in by_tags:
                sp.keep += 1                                 # put there by iTunes or another program: left as it is
            else:
                sp.add.append(t)
        sp.bytes_add = sum(estimate(t, profile, "ipod") for t in sp.add + sp.replace)
        if profile["remove"]:
            sp.remove = [on_dev[v["ipod_path"]] for k, v in man["tracks"].items()
                         if k not in wanted and v.get("ipod_path") in on_dev]
        sp.bytes_free = sum(int(t.get("size") or 0) for t in sp.remove) + \
            sum(int(on_dev[man["tracks"][lib_key(t)]["ipod_path"]].get("size") or 0) for t in sp.replace)
        return sp

    def _source_file(self, t, tmp: Path, api):
        if t.get("source") == "local":
            return t["path"]
        out = tmp / f"dl-{t.get('remote_id')}.{(t.get('suffix') or 'mp3')}"
        devicesync._download(api, t, out)
        return str(out)

    def _put(self, t, profile, tmp: Path, api, man):
        """Copy (converting when needed) one library track to the iPod and record it."""
        from . import art
        import mutagen
        src = self._source_file(t, tmp, api)
        tt = dict(t, suffix=Path(src).suffix.lstrip(".").lower() if t.get("source") != "local" else t.get("suffix"))
        f = src
        if needs_convert(tt, "ipod", profile["convert"]):
            label = profile["fmt"] or IPOD_DEFAULT_FMT
            f = str(tmp / f"conv.{convert.FORMATS[label][0]}")
            prog, step = getattr(self, "_progress", (None, ""))
            what = f"Converting {os.path.basename(src)}"
            convert.run(src, f, label, float(t.get("duration") or 0),
                        lambda x: report(prog, step, sub=(what, x)))
        ext = Path(f).suffix.lstrip(".").lower()
        try:
            info = mutagen.File(f).info
        except Exception:  # noqa: BLE001
            info = None
        ftype = IPOD_FILETYPE.get(ext, "MPEG audio file")
        if ext == "m4a" and info is not None and "alac" in str(getattr(info, "codec", "")).lower():
            ftype = "Apple Lossless audio file"
        gain = t.get("rg_gain")
        meta = dict(title=t.get("title"), artist=t.get("artist"), album=t.get("album"),
                    albumartist=t.get("album_artist") if t.get("album_artist") != t.get("artist") else "",
                    genre=t.get("genre"), composer=t.get("composer"), comment="", filetype=ftype,
                    track_nr=t.get("track_no"), cd_nr=t.get("disc_no"), year=t.get("year"),
                    tracklen=int(1000 * float(getattr(info, "length", 0) or t.get("duration") or 0)),
                    bitrate=int((getattr(info, "bitrate", 0) or 0) / 1000) or t.get("bitrate"),
                    samplerate=int(getattr(info, "sample_rate", 0) or t.get("sample_rate") or 44100),
                    rating=int(t.get("rating") or 0) * 20,
                    soundcheck=round(1000 * 10 ** (-float(gain) / 10)) if gain not in (None, "") else 0)
        cover = None
        try:
            cover = art.get_art(t, api) if t.get("source") == "local" or api else None
        except Exception:  # noqa: BLE001 - a song without a cover is fine
            cover = None
        pt = self.db.add_track(f, meta, cover)
        self._last_bytes = os.path.getsize(f)
        ipod_path = gpod._s(pt.contents.ipod_path)
        st = os.stat(t["path"]) if t.get("source") == "local" else None
        man["tracks"][lib_key(t)] = {"ipod_path": ipod_path, "size": st.st_size if st else 0,
                                     "mtime": st.st_mtime if st else 0}
        if f != src:
            os.unlink(f)
        if src != t.get("path"):
            os.unlink(src)
        return pt

    def run_sync(self, sp: SyncPlan, api=None, progress=None, cancelled=lambda: False, profile=None) -> dict:
        profile = profile or default_profile("ipod")
        man = self.manifest()
        st = dict(added=0, kept=sp.keep, removed=0, playlists=0, errors=[], cancelled=False)
        on_dev = {t["ipod_path"]: t for t in self.tracks}
        try:
            for t in sp.remove + [on_dev.get(man["tracks"].get(lib_key(x), {}).get("ipod_path")) for x in sp.replace]:
                if t and t["ref"] in self._refs:
                    self.db.remove_track(self._refs.pop(t["ref"]))
                    man["tracks"] = {k: v for k, v in man["tracks"].items() if v.get("ipod_path") != t["ipod_path"]}
                    if t in sp.remove:
                        st["removed"] += 1
            todo = sp.add + sp.replace
            with tempfile.TemporaryDirectory(prefix="hivefi-ipod-") as tmp:
                for n, t in enumerate(todo):
                    if cancelled():
                        st["cancelled"] = True
                        break
                    label = f"Sending to the iPod {n + 1}/{len(todo)}"
                    report(progress, label, n + 1, len(todo))
                    self._progress = (progress, label)            # _put reports a conversion's own progress
                    self._last_bytes = 0
                    try:
                        self._put(t, profile, Path(tmp), api, man); st["added"] += 1
                    except Exception as e:  # noqa: BLE001 - reported at the end
                        st["errors"].append(f"{t.get('title') or t.get('path')}: {e}")
                        if isinstance(e, OSError) and e.errno == 28:          # device full: no point going on
                            break
                    report(progress, label, n + 1, len(todo), self._last_bytes)
            if (sp.playlists or profile.get("remove")) and not st["cancelled"]:
                st["playlists"] = self._write_playlists(sp.playlists, man, profile)
        finally:
            report(progress, "Writing the iPod's music database…")
            self._save(man)
            self.load()
        return st

    def _write_playlists(self, playlists, man, profile):
        by_path = {}
        for pt in self.db.tracks():
            by_path[gpod._s(pt.contents.ipod_path)] = pt
        tag_index = {}
        for pt in self.db.tracks():
            tag_index.setdefault(self._match_key(gpod.ITunesDB.as_dict(pt)), pt)
        existing = {name: p for name, p, _m in self.db.playlists()}
        n = 0
        for name, tracks in playlists.items():
            members = []
            for t in tracks:
                m = man["tracks"].get(lib_key(t))
                pt = by_path.get(m["ipod_path"]) if m else tag_index.get(self._match_key(t))
                if pt:
                    members.append(pt)
            if name in existing and name in man["playlists"]:
                self.db.set_playlist_tracks(existing[name], members)
            elif name in existing:
                continue                                    # someone else's playlist of that name: left alone
            else:
                self.db.new_playlist(name, members)
                man["playlists"].append(name)
            n += 1
        if profile.get("remove"):
            for name in [x for x in man["playlists"] if x not in playlists]:
                if name in existing:
                    self.db.remove_playlist(existing[name])
                man["playlists"].remove(name)
        return n

    def send(self, tracks, profile, api=None, progress=None, cancelled=lambda: False) -> dict:
        p = dict(profile, remove=False)
        return self.run_sync(self.plan_sync([t for t in tracks if usable(t, p)], {}, p), api, progress, cancelled, p)

    # --- play counts ---
    # The iPod counts plays in a 'Play Counts' file that libgpod reads (recent_plays) and empties when it next writes
    # the database. So: find the new plays, add them to the library, then write the iPod database (ack_plays).
    # Each import is also noted in the manifest, so plays are never counted twice even if that last write fails.
    def new_plays(self, library_tracks) -> list:
        """[(library track, number of new plays, time of the last one)] for tracks played on the iPod since the
        last time its database was written. Tracks that are not in the library are skipped."""
        man = self.manifest()
        done = man.get("plays_seen", {}) if not man.get("plays_reset", True) else {}
        by_key = {lib_key(t): t for t in library_tracks}
        by_tags = {}
        for t in library_tracks:
            by_tags.setdefault(self._match_key(t), t)
        ipod_to_key = {v.get("ipod_path"): k for k, v in man["tracks"].items()}
        now = time.time()
        out = []
        for t in self.tracks:
            n = int(t.get("recent_plays") or 0)
            prev = done.get(t["ipod_path"])
            if prev:                     # the last write did not empty the counter: those plays are counted already
                n -= int(prev[0])
            if n <= 0:
                continue
            lt = by_key.get(ipod_to_key.get(t["ipod_path"])) or by_tags.get(self._match_key(t))
            if lt is not None and lt.get("id"):
                out.append((lt, n, min(float(t.get("last_played") or now), now) or now, t["ipod_path"]))
        return out

    def ack_plays(self, imported):
        """After the plays are in the library: remember them and write the iPod database, which empties its counter."""
        man = self.manifest()
        old = man.get("plays_seen", {}) if not man.get("plays_reset", True) else {}
        by_path = {t["ipod_path"]: t for t in self.tracks}
        seen = {path: [int(by_path.get(path, {}).get("recent_plays") or 0)] for path in old}
        for _lt, _n, _when, path in imported:
            seen[path] = [int(by_path.get(path, {}).get("recent_plays") or 0)]
        man.update(plays_seen=seen, plays_reset=False)
        self._write_manifest(man)              # noted before the write, in case the write fails half way
        self._save(man)
        for t in self.tracks:
            t["recent_plays"] = 0


def C_addr(ptr) -> int:
    import ctypes
    return ctypes.addressof(ptr.contents)


def open_library(dev: Device) -> DeviceLibrary:
    return IpodLibrary(dev) if dev.kind == "ipod" else RockboxLibrary(dev)


def summary(dev: Device, lib: DeviceLibrary | None = None, battery=None) -> list:
    """[(label, value)] for the device's summary page, in order."""
    total, used, free = storage(dev.mount)
    from .stats import fmt_size
    rows = [("Type", dev.kind_label + (" (Apple firmware also installed)" if dev.kind == "rockbox" and dev.apple_fw else ""))]
    if dev.model or dev.kind in ("rockbox", "ipod"):
        rows.append(("Model", dev.model or "Unknown"))
    if dev.kind == "rockbox":
        rows.append(("Rockbox version", dev.rockbox.get("Version", "Unknown")))
        if dev.firmware:
            rows.append(("Apple firmware", dev.firmware))
    elif dev.kind == "ipod":
        rows.append(("Firmware", dev.firmware or "Unknown"))
    if dev.serial:
        rows.append(("Serial number", dev.serial))
    if dev.sysinfo.get("ModelNumStr"):
        rows.append(("Model number", str(dev.sysinfo["ModelNumStr"])))
    rows.append(("Capacity", f"{fmt_size(total)} ({fmt_size(free)} free)"))
    batt = battery if battery is not None else globals()["battery"](dev)    # (asked in the background by the window)
    if dev.kind != "storage":
        rows.append(("Battery", batt or "Not reported by the device while connected"))
    if lib is not None and lib.tracks:
        rows.append(("Music", f"{len(lib.tracks)} tracks, {fmt_size(lib.music_bytes)}"))
    rows.append(("Mounted at", dev.mount + (f"  ({dev.block}, {dev.fstype})" if dev.block else "")))
    return rows
