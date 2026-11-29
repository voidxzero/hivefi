"""Music libraries on a server reached over SSH (the same login SFTP uses): the files themselves, with their folders
and tags, without a music server in between.

It uses the system's OpenSSH client, so ~/.ssh/config, keys, the agent and known_hosts all work as they do in a
terminal; a password can be given too. One connection per server is shared by every request (ControlMaster), so a
request costs a round trip, not a login. The server needs a shell with the usual tools (find, stat, head, tail, cat);
any Linux, BSD or NAS with SSH has them.

* scan(): one `find` lists the music; the tags are read from the start and the end of each changed file only (where
  ID3, FLAC, Ogg and MP4 keep them), fetched in batches over one stream, plus whatever a format says is missing (a
  big ID3 tag or FLAC picture, an MP4 index in the middle). The bytes go into a sparse local file of the right size,
  which mutagen reads like the real one.
* Bridge: a small HTTP server on 127.0.0.1 that streams a file over SSH, with byte ranges (seeking), so the player
  plays server files like any other URL.
* fetch(): a whole file, for syncing to a device or converting."""
import hashlib
import json
import os
import shlex
import shutil
import struct
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from .config import cache_dir

AUDIO_EXT = {".mp3", ".flac", ".ogg", ".opus", ".oga", ".m4a", ".m4b", ".mp4", ".aac", ".wav", ".wma", ".aiff", ".aif",
             ".ape", ".wv", ".mpc", ".dsf", ".dff"}
IMAGE_NAMES = ("cover", "folder", "front", "album", "albumart", "albumartsmall")
HEAD, TAIL = 128 * 1024, 64 * 1024          # read first; the rest only when a format says its tags go further
MAX_RANGE = 24 * 1024 * 1024                # never fetch more than this for tags (a huge embedded picture)
BATCH = 120
PARALLEL = 3                                # batches on the way at once (over the one shared connection)
SOURCE = "sftp"


class SSHError(RuntimeError):
    pass


@dataclass
class Server:
    id: str
    name: str = ""
    host: str = ""
    port: int = 22
    user: str = ""
    password: str = ""
    key_file: str = ""
    root: str = ""                          # the music folder on the server

    @classmethod
    def from_dict(cls, d: dict) -> "Server":
        return cls(id=str(d.get("id") or ""), name=str(d.get("name") or ""), host=str(d.get("host") or "").strip(),
                   port=int(d.get("port") or 22), user=str(d.get("user") or "").strip(),
                   password=str(d.get("password") or ""), key_file=str(d.get("key_file") or "").strip(),
                   root=str(d.get("root") or "").rstrip("/") or "/")

    @property
    def title(self):
        return self.name or (f"{self.user}@{self.host}" if self.user else self.host)

    @property
    def lib_key(self):
        return f"{SOURCE}:{self.id}"


SERVERS: dict[str, Server] = {}             # id -> Server: set from the settings (see configure)


def configure(server_dicts):
    SERVERS.clear()
    for d in server_dicts or []:
        s = Server.from_dict(d)
        if s.id and s.host:
            SERVERS[s.id] = s


def new_id() -> str:
    return hashlib.sha1(f"{time.time()}{os.getpid()}".encode()).hexdigest()[:8]


# --- running commands on the server -------------------------------------------------------------------------------

def _control_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    d = Path(base) / "hivefi-ssh"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _askpass() -> Path:
    """A tiny SSH_ASKPASS program that answers with the password from the environment (never written to disk)."""
    p = cache_dir() / "hivefi-askpass.sh"
    body = '#!/bin/sh\nprintf "%s\\n" "$HIVEFI_SSH_PASSWORD"\n'
    if not p.exists() or p.read_text() != body:
        p.write_text(body)
        p.chmod(0o700)
    return p


def ssh_command(s: Server, remote: str) -> tuple[list, dict]:
    """(argv, env) to run `remote` (a shell command line) on the server."""
    if not shutil.which("ssh"):
        raise SSHError("The OpenSSH client (ssh) is not installed.")
    cmd = ["ssh", "-p", str(s.port or 22),
           "-o", "ControlMaster=auto", "-o", f"ControlPath={_control_dir()}/%C", "-o", "ControlPersist=600",
           "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=12", "-o", "ServerAliveInterval=20",
           "-o", "LogLevel=ERROR"]
    env = dict(os.environ)
    if s.password:
        cmd += ["-o", "NumberOfPasswordPrompts=1"]
        env.update(SSH_ASKPASS=str(_askpass()), SSH_ASKPASS_REQUIRE="force", HIVEFI_SSH_PASSWORD=s.password)
        env.setdefault("DISPLAY", ":0")                  # (older OpenSSH only asks SSH_ASKPASS with a display set)
    else:
        cmd += ["-o", "BatchMode=yes"]                   # keys / agent only: never hang on a prompt nobody sees
    if s.key_file:
        cmd += ["-i", os.path.expanduser(s.key_file)]
    cmd += shlex.split(os.environ.get("HIVEFI_SSH_OPTS", ""))      # (tests: a known_hosts file of their own)
    cmd += [f"{s.user}@{s.host}" if s.user else s.host, remote]
    return cmd, env


def run(s: Server, remote: str, input_bytes=None, timeout=60) -> bytes:
    cmd, env = ssh_command(s, remote)
    try:
        r = subprocess.run(cmd, input=input_bytes, capture_output=True, timeout=timeout, env=env,
                           stdin=None if input_bytes is not None else subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        raise SSHError(f"{s.title}: no answer within {timeout} s") from e
    if r.returncode != 0:
        raise SSHError(_why(s, r.returncode, r.stderr))
    return r.stdout


def _why(s: Server, code, stderr) -> str:
    msg = (stderr or b"").decode(errors="replace").strip().splitlines()
    msg = msg[-1] if msg else f"ssh exited with {code}"
    low = msg.lower()
    if "permission denied" in low:
        msg = "the server refused the login (check the user name, the password or that your SSH key is allowed)"
    elif "could not resolve" in low or "name or service not known" in low:
        msg = f"the address {s.host} could not be found"
    elif "connection refused" in low:
        msg = f"nothing answers on port {s.port} (is the SSH server running?)"
    elif "host key verification failed" in low or "remote host identification has changed" in low:
        msg = "the server's identity changed since the last connection (see ~/.ssh/known_hosts)"
    return f"{s.title}: {msg}"


def q(path: str) -> str:
    return shlex.quote(path)


def test(s: Server) -> str:
    """A short report, or SSHError. Checks the login, the tools a scan needs and the music folder."""
    out = run(s, f"cd -- {q(s.root)} && echo HIVEFI-OK && (find . -type f 2>/dev/null | head -n 2000 | wc -l) "
                 f"&& command -v stat head tail >/dev/null && echo TOOLS", timeout=30).decode(errors="replace")
    if "HIVEFI-OK" not in out:
        raise SSHError(f"{s.title}: the folder {s.root} could not be opened")
    if "TOOLS" not in out:
        raise SSHError(f"{s.title}: the server lacks stat / head / tail, which reading the music needs")
    n = next((int(x) for x in out.split() if x.isdigit()), 0)
    return f"Connected to {s.title}. {s.root} holds {'2000+' if n >= 2000 else n} files."


def list_files(s: Server) -> list:
    """[(path below the music folder, size, mtime)] of every file there."""
    out = run(s, f"cd -- {q(s.root)} && find . -type f ! -name '.*' -exec stat -c '%s %Y %n' {{}} +", timeout=600)
    files = []
    for line in out.decode("utf-8", errors="surrogateescape").splitlines():
        size, _, rest = line.partition(" ")
        mtime, _, name = rest.partition(" ")
        if not name or not size.isdigit():
            continue
        files.append((name[2:] if name.startswith("./") else name, int(size), float(mtime or 0)))
    return files


# a POSIX sh loop: for each line "path<TAB>off:len,off:len" from stdin, print "#HF <size>" and for each range
# "#R <length>" followed by exactly that many bytes of the file
_RANGES_SH = r'''
while IFS= read -r line; do
  f=${line%%	*}; spec=${line#*	}
  s=$(stat -c %s -- "$f" 2>/dev/null || echo -1)
  printf '#HF %s\n' "$s"
  [ "$s" -ge 0 ] || continue
  for r in $(printf '%s' "$spec" | tr ',' ' '); do
    off=${r%:*}; len=${r#*:}
    if [ "$off" -ge "$s" ]; then printf '#R 0\n'; continue; fi
    rem=$((s - off)); [ "$len" -gt "$rem" ] && len=$rem
    printf '#R %s\n' "$len"
    if [ "$off" -eq 0 ]; then head -c "$len" -- "$f"; else tail -c +$((off + 1)) -- "$f" | head -c "$len"; fi
  done
done
'''


def read_ranges(s: Server, wanted: list, timeout=600) -> dict:
    """wanted: [(path, [(offset, length)...])] -> {path: (size, [(offset, bytes)...])}; size -1 = gone."""
    lines = []
    for path, ranges in wanted:
        if "\n" in path or "\t" in path:
            continue
        lines.append(f"{path}\t" + ",".join(f"{o}:{n}" for o, n in ranges))
    if not lines:
        return {}
    data = run(s, f"cd -- {q(s.root)} && {_RANGES_SH}", input_bytes=("\n".join(lines) + "\n").encode(
        "utf-8", errors="surrogateescape"), timeout=timeout)
    out, pos = {}, 0
    for (path, ranges) in [w for w in wanted if "\n" not in w[0] and "\t" not in w[0]]:
        end = data.index(b"\n", pos)
        head = data[pos:end].split()
        if len(head) != 2 or head[0] != b"#HF":
            raise SSHError("unexpected reply while reading tags")
        size, pos = int(head[1]), end + 1
        got = []
        if size >= 0:
            for off, _n in ranges:
                end = data.index(b"\n", pos)
                h = data[pos:end].split()
                if len(h) != 2 or h[0] != b"#R":
                    raise SSHError("unexpected reply while reading tags")
                n, pos = int(h[1]), end + 1
                got.append((off, data[pos:pos + n])); pos += n
        out[path] = (size, got)
    return out


def has_python(s: Server) -> bool:
    """Can the server run the tag reader (python3)? Then only the tag bytes are sent, without the pictures."""
    try:
        return b"yes" in run(s, "command -v python3 >/dev/null 2>&1 && echo yes || echo no", timeout=30)
    except SSHError:
        return False


def read_tags_remote(s: Server, paths: list, timeout=600) -> dict:
    """The server picks the tag bytes of each file itself (see sftp_remote): {path: (size, [(offset, bytes)], picture
    (offset, length) or None)}. A fraction of what reading the start and the end sends: no embedded pictures."""
    from .sftp_remote import SCRIPT
    paths = [p for p in paths if "\n" not in p]
    if not paths:
        return {}
    data = run(s, f"cd -- {q(s.root)} && python3 -c {q(SCRIPT)}",
               input_bytes=("\n".join(paths) + "\n").encode("utf-8", errors="surrogateescape"), timeout=timeout)
    out, pos = {}, 0
    for path in paths:
        size, have, pic = -1, [], None
        while True:
            end = data.index(b"\n", pos)
            h = data[pos:end].split(); pos = end + 1
            if h[0] == b"#HF":
                size = int(h[1])
            elif h[0] == b"#P":
                pic = (int(h[1]), int(h[2]))
            elif h[0] == b"#R":
                off, n = int(h[1]), int(h[2])
                have.append((off, data[pos:pos + n])); pos += n
            elif h[0] == b"#E":
                break
            else:
                raise SSHError("unexpected reply while reading tags")
        out[path] = (size, have, pic)
    return out


def fetch(s: Server, path: str, out, progress=None, cancelled=lambda: False):
    """Copy one whole file from the server to `out` (progress(bytes) as it arrives)."""
    cmd, env = ssh_command(s, f"cd -- {q(s.root)} && cat -- {q(path)}")
    tmp = Path(str(out) + ".part")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=env)
    try:
        with open(tmp, "wb") as f:
            while True:
                b = p.stdout.read(1 << 18)
                if not b:
                    break
                f.write(b)
                if progress:
                    progress(len(b))
                if cancelled():
                    p.kill(); raise SSHError("cancelled")
        err = p.stderr.read()
        if p.wait() != 0:
            raise SSHError(_why(s, p.returncode, err))
        os.replace(tmp, out)
    finally:
        if p.poll() is None:
            p.kill()
        Path(tmp).unlink(missing_ok=True)


def fetch_track(t: dict, out, progress=None, cancelled=lambda: False):
    s = SERVERS.get(str(t.get("folder_id") or ""))
    if s is None:
        raise SSHError("the server of this track is not set up any more")
    fetch(s, t["rpath"], out, progress, cancelled)


# --- reading tags from a few ranges of a file ------------------------------------------------------------------------

def _at(have, off, n):
    """n bytes at off if one of the ranges read holds them, else None."""
    for o, b in have:
        if o <= off and off + n <= o + len(b):
            return b[off - o:off - o + n]
    return None


def _more_needed(size: int, have) -> list:
    """Ranges a format says hold more of its tags than the first read covered: [(offset, length)]."""
    need, start = [], 0
    hdr = _at(have, 0, 10)
    if hdr and hdr[:3] == b"ID3":                       # ID3v2 (before MP3, sometimes before FLAC): the whole tag
        start = 10 + ((hdr[6] & 0x7F) << 21 | (hdr[7] & 0x7F) << 14 | (hdr[8] & 0x7F) << 7 | (hdr[9] & 0x7F))
        if hdr[5] & 0x10:
            start += 10                                 # a footer
        after = min(size, start + 32 * 1024)            # (the first audio frames: the length is worked out there)
        if _at(have, 0, after) is None:
            need.append((0, min(after, MAX_RANGE)))
            return need                                 # read on from there next time if it is a FLAC
    if _at(have, start, 4) == b"fLaC":                  # FLAC: every metadata block, up to the audio
        pos = start + 4
        while pos < min(size, MAX_RANGE):
            h = _at(have, pos, 4)
            if h is None:
                need.append((0, min(max(pos + 512 * 1024, HEAD * 2), MAX_RANGE)))
                break
            pos += 4 + int.from_bytes(h[1:4], "big")
            if h[0] & 0x80:                             # the last block
                break
    elif (_at(have, 4, 4) or b"") == b"ftyp":            # MP4: the moov atom (the index, with the tags)
        pos = 0
        while pos + 8 <= size:
            h = _at(have, pos, 16) or _at(have, pos, 8)
            if h is None:
                need.append((pos, 64 * 1024)); break   # an atom header not read yet
            n, typ = struct.unpack(">I4s", h[:8])
            if n == 1 and len(h) >= 16:
                n = struct.unpack(">Q", h[8:16])[0]
            elif n == 0:
                n = size - pos
            if typ == b"moov":
                if _at(have, pos, min(n, size - pos)) is None:
                    need.append((pos, min(n, MAX_RANGE)))
                break
            if n < 8:
                break
            pos += n
    return need


def _sparse(dirpath: Path, name: str, size: int, have) -> Path:
    p = dirpath / name
    with open(p, "wb") as f:
        f.truncate(max(0, size))
        for off, b in have:
            f.seek(off); f.write(b)
    return p


def _fetch_batch(s: Server, batch, remote: bool) -> dict:
    """{path: (size, ranges, picture or None)} for a batch of (path, size, mtime)."""
    if remote:
        return read_tags_remote(s, [p for p, _n, _m in batch])
    first = read_ranges(s, [(p, [(0, HEAD)] + ([(n - TAIL, TAIL)] if n > HEAD + TAIL else [])) for p, n, _m in batch])
    for _round in range(3):                              # e.g. ID3 first, then the FLAC blocks after it
        again = []
        for p, _n, _m in batch:
            size, have = first.get(p, (-1, []))
            if size > 0 and have:
                more = _more_needed(size, have)
                if more:
                    again.append((p, more))
        if not again:
            break
        group, budget = [], 0                            # (big pictures: at most ~64 MB in memory at once)
        for item in again + [None]:
            want = sum(n for _o, n in item[1]) if item else 0
            if item is None or (group and budget + want > 64 * 1024 * 1024):
                for p, (size, have) in read_ranges(s, group).items():
                    first[p] = (size, first[p][1] + have)
                group, budget = [], 0
            if item is not None:
                group.append(item); budget += want
    return {p: (size, have, None) for p, (size, have) in first.items()}


def _parser():
    """Worker processes for the tag parsing (mutagen is pure Python: threads would only fight the window for it)."""
    try:
        from concurrent.futures import ProcessPoolExecutor
        return ProcessPoolExecutor(max_workers=max(1, min(6, (os.cpu_count() or 2) - 1)))
    except Exception:  # noqa: BLE001
        return None


def _parse(parser, paths):
    from . import scanner
    if parser is not None and len(paths) >= 16:
        try:
            return list(parser.map(scanner.read_tags, paths, chunksize=16))
        except Exception:  # noqa: BLE001 - a broken pool: parse here
            pass
    return [scanner.read_tags(p) for p in paths]


def scan(db, s: Server, progress=None, cancelled=lambda: False) -> tuple[int, int]:
    """Bring the library's copy of one server up to date. Returns (added or updated, removed).

    Batches are fetched a few at a time over the shared connection while the ones that arrived are read, so the
    network, the server and the tag parsing overlap."""
    from concurrent.futures import ThreadPoolExecutor
    from . import art, scanner
    report = progress or (lambda _m: None)
    report(f"{s.title}: listing the music…")
    files = list_files(s)
    audio = [(p, n, m) for p, n, m in files if os.path.splitext(p)[1].lower() in AUDIO_EXT]
    _save_covers(s, files)
    prefix = f"{SOURCE}:{s.id}:"
    existing = {r["key"]: (r["mtime"], r["size"]) for r in db.conn.execute(
        "SELECT key, mtime, size FROM tracks WHERE source=? AND key LIKE ?", (SOURCE, prefix + "%"))}
    others = [r["key"] for r in db.conn.execute(
        "SELECT key FROM tracks WHERE source=? AND key NOT LIKE ?", (SOURCE, prefix + "%"))]
    todo = [(p, n, m) for p, n, m in audio if existing.get(prefix + p) != (m, n)]
    remote = bool(todo) and has_python(s)
    size_of_batch = 400 if remote else BATCH
    batches = [todo[i:i + size_of_batch] for i in range(0, len(todo), size_of_batch)]
    pics = _load_pics(s)
    db.begin_pass()
    db.touch(others + [prefix + p for p, n, m in audio if existing.get(prefix + p) == (m, n)])
    done, parser = 0, None
    try:
        parser = _parser() if len(todo) >= 64 else None
        with tempfile.TemporaryDirectory(prefix="hivefi-sftp-") as tmpd, \
                ThreadPoolExecutor(max_workers=PARALLEL) as pool:
            tmp = Path(tmpd)
            pending = [pool.submit(_fetch_batch, s, b, remote) for b in batches[:PARALLEL]]
            nxt = len(pending)
            for bi, batch in enumerate(batches):
                if cancelled():
                    for f in pending:
                        f.cancel()
                    db.abort_pass(); return done, 0
                report(f"{s.title}: reading tags {done + 1}–{done + len(batch)} of {len(todo)}")
                got = pending[bi].result()
                if nxt < len(batches):                   # keep a few batches on the way
                    pending.append(pool.submit(_fetch_batch, s, batches[nxt], remote)); nxt += 1
                ready = []                               # each in a folder of its own, under its own name (a track
                for k, (p, n, m) in enumerate(batch):    # without tags is titled by it)
                    size, have, pic = got.get(p, (-1, [], None))
                    if size < 0:
                        continue
                    d = tmp / str(k); d.mkdir(exist_ok=True)
                    ready.append((p, m, size, pic, _sparse(d, os.path.basename(p) or "track", size, have)))
                parsed = _parse(parser, [str(r[4]) for r in ready])
                for (p, m, size, pic, f), tags in zip(ready, parsed):
                    tags = tags or dict(title=Path(p).stem, artist="Unknown Artist",
                                        album_artist="Unknown Artist", album="Unknown Album")
                    fields = {k: v for k, v in tags.items() if k in _COLS}
                    fields.update(size=size, mtime=m, suffix=os.path.splitext(p)[1].lstrip(".").lower(), rpath=p,
                                  folder_id=s.id)
                    db.upsert_track(prefix + p, SOURCE, path=None, **fields)
                    if pic:
                        pics[p] = list(pic)                  # the cover is fetched when it is first shown
                        art_path(prefix + p).unlink(missing_ok=True)
                    elif not remote:
                        pics.pop(p, None)
                        try:
                            data = art._embedded(str(f))
                            if data:
                                art_path(prefix + p).write_bytes(data)
                        except Exception:  # noqa: BLE001 - a cover is a nicety
                            pass
                    else:
                        pics.pop(p, None)
                    f.unlink(missing_ok=True)
                    done += 1
                db.commit()
                report(f"{s.title}: read {done} of {len(todo)}")
        removed = db.end_pass(SOURCE)
    except Exception:
        db.abort_pass()
        raise
    finally:
        if parser is not None:
            parser.shutdown(wait=False, cancel_futures=True)
    still = {p for p, _n, _m in audio}
    _save_pics(s, {p: v for p, v in pics.items() if p in still})
    return done, removed


def _cols():
    from .db import TRACK_COLS
    return set(TRACK_COLS) - {"rating", "starred", "play_count", "last_played", "mtime", "size", "rpath", "folder_id"}


_COLS = _cols()


# --- covers -------------------------------------------------------------------------------------------------------

def art_path(key: str) -> Path:
    d = cache_dir() / "sftp-art"
    d.mkdir(parents=True, exist_ok=True)
    return d / hashlib.sha1(key.encode()).hexdigest()


def _covers_file(s: Server) -> Path:
    return cache_dir() / f"sftp-covers-{s.id}.json"


def _save_covers(s: Server, files):
    """The best picture file of each folder (cover.jpg, folder.png...), for tracks without an embedded one."""
    best: dict = {}
    for p, _n, _m in files:
        stem, ext = os.path.splitext(os.path.basename(p))
        if ext.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            continue
        d = os.path.dirname(p)
        rank = IMAGE_NAMES.index(stem.lower()) if stem.lower() in IMAGE_NAMES else len(IMAGE_NAMES)
        if d not in best or rank < best[d][0]:
            best[d] = (rank, p)
    try:
        _covers_file(s).write_text(json.dumps({d: p for d, (_r, p) in best.items()}))
    except OSError:
        pass


def _pics_file(s: Server) -> Path:
    return cache_dir() / f"sftp-pictures-{s.id}.json"


def _load_pics(s: Server) -> dict:
    try:
        return dict(json.loads(_pics_file(s).read_text()))
    except (OSError, ValueError):
        return {}


def _save_pics(s: Server, pics: dict):
    try:
        _pics_file(s).write_text(json.dumps(pics))
    except OSError:
        pass


_pics_cache: dict = {}


def get_art(t: dict) -> bytes | None:
    """The cover of a server track: its embedded picture (fetched from where the scan found it, the first time it is
    shown) or its folder's picture file."""
    key = t.get("key") or ""
    p = art_path(key)
    if p.exists():
        return p.read_bytes() or None
    s = SERVERS.get(str(t.get("folder_id") or ""))
    if s is None:
        return None
    f = _pics_file(s)
    try:
        stamp = f.stat().st_mtime
    except OSError:
        stamp = None
    if _pics_cache.get(s.id, (None,))[0] != stamp:
        _pics_cache[s.id] = (stamp, _load_pics(s))
    where = _pics_cache[s.id][1].get(t.get("rpath") or "")
    if where:
        off, n = where
        try:
            data = run(s, f"cd -- {q(s.root)} && tail -c +{int(off) + 1} -- {q(t['rpath'])} | head -c {int(n)}",
                       timeout=60)
        except SSHError:
            data = b""
        if data:
            p.write_bytes(data)
            return data
    try:
        covers = json.loads(_covers_file(s).read_text())
    except (OSError, ValueError):
        covers = {}
    img = covers.get(os.path.dirname(t.get("rpath") or ""))
    folder_art = art_path(f"{SOURCE}:{s.id}:dir:{img}") if img else None
    if folder_art is not None and folder_art.exists():
        return folder_art.read_bytes() or None
    if not img:
        return None
    try:
        data = run(s, f"cd -- {q(s.root)} && head -c {8 * 1024 * 1024} -- {q(img)}", timeout=60)
    except SSHError:
        return None
    folder_art.write_bytes(data)
    return data or None


# --- streaming to the player ------------------------------------------------------------------------------------------

_MIME = {".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
         ".m4a": "audio/mp4", ".m4b": "audio/mp4", ".mp4": "audio/mp4", ".aac": "audio/aac", ".wav": "audio/wav",
         ".aif": "audio/aiff", ".aiff": "audio/aiff", ".wma": "audio/x-ms-wma", ".wv": "audio/x-wavpack"}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a):
        pass

    def _target(self):
        u = urlparse(self.path)
        parts = u.path.lstrip("/").split("/", 1)
        if len(parts) != 2:
            return None, None, 0
        s = SERVERS.get(parts[0])
        size = int((parse_qs(u.query).get("s") or ["0"])[0] or 0)
        return s, unquote(parts[1]), size

    def do_HEAD(self):
        self._serve(body=False)

    def do_GET(self):
        self._serve(body=True)

    def _serve(self, body):
        s, path, size = self._target()
        if s is None:
            self.send_error(404); return
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes=") and size:
            a, _, b = rng[6:].split(",")[0].partition("-")
            start = int(a) if a else max(0, size - int(b or 0))
            end = int(b) if a and b else size - 1
            if start >= size:
                self.send_response(416); self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0"); self.end_headers(); return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        length = end - start + 1 if size else None
        self.send_header("Content-Type", _MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()
        if not body:
            return
        if start == 0 and length == size:
            remote = f"cd -- {q(s.root)} && cat -- {q(path)}"
        else:
            remote = f"cd -- {q(s.root)} && tail -c +{start + 1} -- {q(path)} | head -c {length}"
        cmd, env = ssh_command(s, remote)
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=env)
        try:
            while True:
                b = p.stdout.read(1 << 16)
                if not b:
                    break
                self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            pass                                         # the player seeked or stopped
        finally:
            if p.poll() is None:
                p.kill()
            p.wait()


class Bridge:
    """Local HTTP access to server files for the player: url(track) -> http://127.0.0.1:<port>/<server>/<path>."""
    _inst = None

    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="hivefi-sftp-bridge", daemon=True)
        self.thread.start()

    @classmethod
    def get(cls) -> "Bridge":
        if cls._inst is None:
            cls._inst = cls()
        return cls._inst

    def url(self, t: dict) -> str:
        port = self.httpd.server_address[1]
        return f"http://127.0.0.1:{port}/{t.get('folder_id')}/{quote(t.get('rpath') or '')}?s={int(t.get('size') or 0)}"

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()
        Bridge._inst = None
