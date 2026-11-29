"""Sync music to a folder or portable device (a phone, a player, a USB stick): copy, optionally convert, optionally
delete what is no longer wanted, and write playlists."""
import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import convert, organizer
from .progress import copy_file, report
from .duplicates import LOSSLESS

AUDIO_EXT = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".wav", ".wma", ".aiff", ".aif", ".ape", ".wv"}
CONVERT_MODES = ("never", "lossless", "all")        # which files are converted to the chosen format


@dataclass
class Options:
    dest: str
    pattern: str = organizer.DEFAULT_PATTERN
    fmt: str | None = None                          # a label from convert.FORMATS, None = copy files unchanged
    convert: str = "lossless"                       # never | lossless | all (only used when fmt is set)
    delete_extra: bool = False                      # remove audio files below dest that are not part of the sync
    playlist_dir: str = "Playlists"
    recopy: bool = False                            # write every file again, even if it looks current (repairs)
    old_pattern: str = ""                           # the naming the last sync used: its files are renamed, not re-sent


@dataclass
class Item:
    track: dict
    rel: str                                        # path below dest
    action: str                                     # copy | convert | download | download_convert | move | skip
    size: int = 0
    src_rel: str = ""                               # move: where it is now (named by the previous pattern)


@dataclass
class Plan:
    items: list = field(default_factory=list)
    wanted: set = field(default_factory=set)         # every path below dest this sync is about
    extra: list = field(default_factory=list)       # files an earlier sync wrote that are no longer wanted
    dupes: list = field(default_factory=list)       # copies an earlier sync made of music that was already there
    missing_files: int = 0                          # tracks whose source file is gone

    def count(self, action):
        return sum(1 for i in self.items if i.action == action)

    @property
    def bytes_to_write(self):
        return sum(i.size for i in self.items if i.action != "skip")


def target(t: dict, o: Options) -> tuple[str, str]:
    """(path below dest, action wanted) for one track, ignoring what already exists."""
    suffix = (t.get("suffix") or Path(t.get("path") or "").suffix.lstrip(".") or "mp3").lower()
    rel = organizer.render(t, o.pattern)
    if o.fmt and o.convert != "never" and (o.convert == "all" or suffix in LOSSLESS):
        ext = convert.FORMATS[o.fmt][0]
        if ext != suffix:
            return f"{rel}.{ext}", "convert"
    return f"{rel}.{suffix}", "copy"


# what a file really holds, from its first bytes (a mismatch with its extension means a broken earlier sync: a
# server track's FLAC saved under the .mp3 name the conversion should have made, which Rockbox can't play)
_FAMILY = {"mp3": "mp3", "flac": "flac", "ogg": "ogg", "opus": "ogg", "oga": "ogg", "m4a": "mp4", "m4b": "mp4",
           "mp4": "mp4", "aac": "aac", "wav": "wav", "aif": "aiff", "aiff": "aiff", "wv": "wv", "ape": "ape"}


def sniff(path) -> str | None:
    """'mp3', 'flac', 'ogg', 'mp4', 'wav', 'aiff', 'wv', 'ape' or None when unknown."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if head[:3] == b"ID3":                        # skip an ID3v2 tag (also put before FLAC by some programs)
                size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
                f.seek(10 + size)
                head = f.read(12)
                if not head:
                    return None
                if head[:2] in (b"\xff\xfb", b"\xff\xfa", b"\xff\xf3", b"\xff\xf2", b"\xff\xe3", b"\xff\xe2"):
                    return "mp3"
    except OSError:
        return None
    if head[:4] == b"fLaC":
        return "flac"
    if head[:4] == b"OggS":
        return "ogg"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
        return "aiff"
    if head[:4] == b"wvpk":
        return "wv"
    if head[:4] == b"MAC ":
        return "ape"
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return "aac" if head[1] & 0x06 == 0 else "mp3"     # ADTS AAC has layer bits 00
    return None


def content_matches(path) -> bool:
    """False when the file plainly holds another format than its extension says."""
    want = _FAMILY.get(Path(path).suffix.lower().lstrip("."))
    got = sniff(path)
    return want is None or got is None or got == want


MANIFEST = ".hivefi-sync.json"


def read_manifest(dest) -> set:
    """The files (relative paths) that Hivefi put on this device in earlier syncs."""
    import json
    try:
        return set(json.loads((Path(dest) / MANIFEST).read_text()).get("files", []))
    except (OSError, ValueError):
        return set()


def write_manifest(dest, files):
    import json
    p = Path(dest) / MANIFEST
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"files": sorted(files)}, indent=0))


def manifest_moved(dest, old_rel, new_rel):
    """Files moved or renamed on the device (a file or a whole folder): the record of what a sync put there follows
    them, so a later sync still knows they are its own."""
    old_rel, new_rel = old_rel.strip("/"), new_rel.strip("/")
    man = read_manifest(dest)
    moved = {new_rel + r[len(old_rel):] if r == old_rel or r.startswith(old_rel + "/") else r for r in man}
    if moved != man:
        write_manifest(dest, moved)


def manifest_removed(dest, rel):
    rel = rel.strip("/")
    man = read_manifest(dest)
    left = {r for r in man if not (r == rel or r.startswith(rel + "/"))}
    if left != man:
        write_manifest(dest, left)


def _norm(s) -> str:
    return " ".join(str(s or "").casefold().split())


def match_key(t) -> tuple:
    """Title, album and track number, loosely: the same song whatever folder or file name it has."""
    return _norm(t.get("title")), _norm(t.get("album")), int(t.get("track_no") or 0)


def _artists(t) -> set:
    return {_norm(t.get("artist")), _norm(t.get("album_artist"))} - {""}


def plan(tracks, o: Options, existing=None) -> Plan:
    """What to do for each track. existing: the music already on the device ([{ref: path below dest, title, artist,
    album, track_no...}]): a track found there under another name (put there by hand or by another program, in
    whatever folders) is left where it is and not sent again."""
    dest = Path(o.dest)
    pl, wanted, taken = Plan(), set(), set()
    man = read_manifest(dest)
    renaming = bool(o.old_pattern and o.old_pattern != o.pattern and not o.recopy)
    moved_from: set = set()
    found: dict = {}
    for d in existing or []:
        if d.get("title") and d.get("ref"):
            found.setdefault(match_key(d), []).append(d)
    used: set = set()                                    # device files already matched to a track
    dupes: set = set()                                   # our copies of music that was already there

    def elsewhere(t, rel):
        for d in found.get(match_key(t), []):
            r = d["ref"]
            discs = int(t.get("disc_no") or 0), int(d.get("disc_no") or 0)
            if r != rel and r not in used and (not _artists(t) or not _artists(d) or _artists(t) & _artists(d)) \
                    and not (all(discs) and discs[0] != discs[1]) \
                    and (dest / r).is_file() and content_matches(dest / r):
                return r
        return None

    for t in tracks:
        local = t.get("source") == "local" and t.get("path")
        over_ssh = t.get("source") == "sftp" and t.get("rpath")
        if not local and not over_ssh and not (t.get("source") == "remote" and t.get("remote_id")):
            continue
        if local and not os.path.exists(t["path"]):
            pl.missing_files += 1
            continue
        rel, action = target(t, o)
        base, n = rel, 2
        while rel.lower() in taken:                                  # two tracks with the same name: (2), (3)...
            stem, ext = os.path.splitext(base); rel = f"{stem} ({n}){ext}"; n += 1
        taken.add(rel.lower())
        out = dest / rel
        size = int(t.get("size") or 0) or (os.path.getsize(t["path"]) if local else 0)
        if not local:                                # a server track: downloaded as it is, then converted if asked
            action = "download_convert" if action == "convert" else "download"
        up_to_date = False
        if out.exists() and content_matches(out):    # (FLAC under a .mp3 name from an older sync is made again)
            if action == "copy":
                up_to_date = out.stat().st_size == (os.path.getsize(t["path"]) if local else out.stat().st_size)
            elif action == "convert":
                up_to_date = out.stat().st_mtime >= os.path.getmtime(t["path"])
            elif over_ssh and action == "download":      # the very file: the same size means the same file
                up_to_date = out.stat().st_size == int(t.get("size") or 0)
            else:
                up_to_date = out.stat().st_size > 0
        # 1. the naming changed since the last sync: rename the file it made
        if renaming and not out.exists():
            old = target(t, dataclasses.replace(o, pattern=o.old_pattern))[0]
            if old != rel and old in man and old not in moved_from and (dest / old).is_file() and content_matches(dest / old):
                moved_from.add(old); used.add(old); wanted.add(rel)
                pl.items.append(Item(t, rel, "move", size, old))
                continue
        # 2. already on the device somewhere else (your own folders): leave it there, and drop a copy we made of it
        if not o.recopy:
            other = elsewhere(t, rel)
            if other:
                used.add(other)
                if other in man:
                    wanted.add(other)                # ours, moved on the Files tab: still ours
                if out.exists() and rel in man:
                    dupes.add(rel)                   # an earlier sync's duplicate of it
                pl.items.append(Item(t, other, "skip", size))
                continue
        wanted.add(rel)
        used.add(rel)
        pl.items.append(Item(t, rel, "skip" if up_to_date and not o.recopy else action, size))
    pl.wanted = wanted
    pl.dupes = sorted(dupes - wanted)
    extra = set(pl.dupes)
    if o.delete_extra and dest.is_dir():
        # only what an earlier sync put there is ever removed: a phone's own recordings, voice notes and ringtones are
        # not ours, even though they are audio files
        extra |= {r for r in man - wanted - moved_from if (dest / r).is_file() and Path(r).suffix.lower() in AUDIO_EXT}
    pl.extra = sorted(extra)
    return pl


def _download(api, t, out: Path, timeout=60):
    """A track that is not a file here: from the Navidrome server (as it is) or over SSH (the file itself)."""
    if t.get("source") == "sftp":
        from . import sftp
        sftp.fetch_track(t, out)
        return
    import requests
    r = requests.get(api.stream_url(t["remote_id"], 0), stream=True, timeout=timeout)
    r.raise_for_status()
    ct = r.headers.get("content-type", "").lower()
    if any(x in ct for x in ("json", "xml", "text/")):          # Subsonic reports errors with a normal 200 reply
        raise RuntimeError("the server did not send audio (check the login and that the track still exists)")
    tmp = out.with_suffix(out.suffix + ".part")
    with open(tmp, "wb") as f:
        for chunk in r.iter_content(1 << 16):
            f.write(chunk)
    os.replace(tmp, out)


def write_playlist(path: Path, rels, root: Path):
    """An M3U8 whose entries are relative to the playlist's folder (works on any device)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["#EXTM3U"] + [os.path.relpath(root / r, path.parent).replace(os.sep, "/") for r in rels]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _prune(d: Path, dest: Path):
    """Remove the folders a deletion or move left empty, up to (not including) dest."""
    while d != dest and dest in d.parents:
        try:
            d.rmdir()
        except OSError:
            break
        d = d.parent


def place(src, out: Path, progress=None, label="", done=None, total=None):
    """Put a finished file on the device in one straight pass: written as '<name>.part' and renamed when complete,
    so a copy cut short (cable pulled, cancelled, crash) never looks like a finished file to a later sync. Phones over
    MTP can't always rename; then it is written under its own name."""
    part = out.with_name(out.name + ".part")
    try:
        copy_file(src, part, progress, label, done, total)
        os.replace(part, out)
    except OSError:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        copy_file(src, out, progress, label, done, total)


def execute(pl: Plan, o: Options, api=None, progress=None, cancelled=lambda: False, playlists=None) -> dict:
    """Carry out a plan. playlists: {name: [tracks]} written as M3U8 files. Returns counts and errors.

    Converted and downloaded files are made in a temporary folder on this computer first and then copied over:
    an encoder goes back to the start of the file at the end to write its length (MP3's Xing header, MP4's moov),
    which a phone over MTP and some other mounts can't do. Written straight onto those, the files lost their length:
    slow to start and shown as 0:00."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="hivefi-sync-") as tmp:
        return _execute(pl, o, api, progress, cancelled, playlists, Path(tmp))


def _execute(pl, o, api, progress, cancelled, playlists, tmp: Path) -> dict:
    dest = Path(o.dest)
    stats = dict(copied=0, converted=0, downloaded=0, skipped=0, deleted=0, moved=0, playlists=0, errors=[],
                 cancelled=False)
    failed, removed = set(), set()
    todo = [i for i in pl.items if i.action != "skip"]
    stats["skipped"] = len(pl.items) - len(todo)
    for n, it in enumerate(todo):
        if cancelled():
            stats["cancelled"] = True
            return stats
        out, src = dest / it.rel, it.track.get("path")
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            label = f"Syncing {n + 1}/{len(todo)}"
            if it.action == "move":
                old = dest / it.src_rel
                try:
                    os.rename(old, out)
                except OSError:                          # a phone over MTP may refuse: copy, then delete
                    place(old, out, progress, label, n + 1, len(todo)); old.unlink()
                for ext in organizer.SIDECARS:
                    if old.with_suffix(ext).is_file():
                        try:
                            os.rename(old.with_suffix(ext), out.with_suffix(ext))
                        except OSError:
                            pass
                _prune(old.parent, dest)
                removed.add(it.src_rel); stats["moved"] += 1
            elif it.action == "copy":
                place(src, out, progress, label, n + 1, len(todo)); stats["copied"] += 1
                for ext in organizer.SIDECARS:                       # lyrics etc. travel with the song
                    side = Path(src).with_suffix(ext)
                    if side.is_file():
                        copy_file(side, out.with_suffix(ext))
            elif it.action == "convert":
                what = f"Converting {os.path.basename(src)}"
                report(progress, label, n + 1, len(todo), sub=(what, 0.0))
                made = tmp / f"conv{out.suffix}"
                convert.run(src, made, o.fmt, float(it.track.get("duration") or 0),
                            lambda f: report(progress, label, n + 1, len(todo), sub=(what, f)), cancelled)
                place(made, out, progress, label, n + 1, len(todo)); made.unlink(missing_ok=True)
                stats["converted"] += 1
            elif it.action == "download":
                got = tmp / f"dl{out.suffix}"
                _download(api, it.track, got)
                place(got, out, progress, label, n + 1, len(todo)); got.unlink(missing_ok=True)
                stats["downloaded"] += 1
            elif it.action == "download_convert":     # the server sends the original (FLAC...): convert it here
                got = tmp / f"dl.{(it.track.get('suffix') or 'bin').lower()}"
                report(progress, label, n + 1, len(todo), sub=(f"Downloading {it.track.get('title') or ''}", None))
                _download(api, it.track, got)
                what = f"Converting {it.track.get('title') or os.path.basename(it.rel)}"
                made = tmp / f"conv{out.suffix}"
                convert.run(got, made, o.fmt, float(it.track.get("duration") or 0),
                            lambda f: report(progress, label, n + 1, len(todo), sub=(what, f)), cancelled)
                place(made, out, progress, label, n + 1, len(todo))
                got.unlink(missing_ok=True); made.unlink(missing_ok=True)
                stats["downloaded"] += 1
        except Exception as e:  # noqa: BLE001 - reported at the end
            failed.add(it.rel)
            stats["errors"].append(f"{os.path.basename(it.rel)}: {e}")
        report(progress, f"Syncing {n + 1}/{len(todo)}", n + 1, len(todo))
    for rel in pl.extra:
        try:
            (dest / rel).unlink(); stats["deleted"] += 1; removed.add(rel)
            for ext in organizer.SIDECARS:
                (dest / rel).with_suffix(ext).unlink(missing_ok=True)
            _prune((dest / rel).parent, dest)
        except OSError as e:
            stats["errors"].append(f"{rel}: {e}")
    if todo or pl.items or removed:                               # remember what Hivefi put here, for safe clean-ups
        write_manifest(dest, (read_manifest(dest) - removed) | (pl.wanted - failed))
    by_track = {id(i.track): i.rel for i in pl.items}
    for name, tracks in (playlists or {}).items():
        rels = [by_track[id(t)] for t in tracks if id(t) in by_track]
        if rels:
            safe = "".join(ch if ch.isalnum() or ch in " -_()" else "_" for ch in name).strip() or "playlist"
            write_playlist(dest / o.playlist_dir / f"{safe}.m3u8", rels, dest)
            stats["playlists"] += 1
    return stats
