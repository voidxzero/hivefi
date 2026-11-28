"""Download MilkDrop preset packs (the original .milk files) from the projectM project's GitHub repositories into the
presets folder, one sub-folder per pack.

The presets are not part of Hivefi: they are downloaded on request, as published. They were not released under a
specific licence; each author keeps the copyright, and projectM treats them as freely redistributable (see the
LICENSE / README that is saved with every pack)."""
import io
import re
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path

import requests

API = "https://api.github.com"
OWNER = "projectM-visualizer"
MAX_BYTES = 300 * 1024 * 1024                         # refuse anything absurdly large


@dataclass(frozen=True)
class Pack:
    id: str
    repo: str
    title: str
    about: str
    size: str


PACKS = [
    Pack("milkdrop-original", "presets-milkdrop-original", "MilkDrop original",
         "The presets that came with the last official MilkDrop release.", "about 1 MB"),
    Pack("projectm-classic", "presets-projectm-classic", "projectM classic",
         "About 4,200 presets, mostly MilkDrop 1.x: the closest fit for Hivefi's player.", "about 4 MB"),
    Pack("en-d", "presets-en-d", "En D",
         "About 50 presets made or remixed by En D (MilkDrop 2, many use shaders).", "about 2 MB"),
    Pack("cream-of-the-crop", "presets-cream-of-the-crop", "Cream of the Crop",
         "Jason Fletcher's pick of about 10,000 presets, projectM's default pack. Mostly MilkDrop 2: "
         "many rely on pixel shaders and look different here.", "about 23 MB"),
]
NOTES = ("LICENSE.md", "LICENSE", "README.md")         # saved with the pack for attribution


def pack_dir(root: Path, pack: Pack) -> Path:
    return Path(root) / pack.id


def installed(root: Path, pack: Pack) -> int:
    """Number of presets of this pack on disk (0 = not installed)."""
    d = pack_dir(root, pack)
    return sum(1 for _ in d.rglob("*.milk")) if d.is_dir() else 0


def _safe_parts(name: str):
    """A tar member's path without its top folder, refusing anything that could escape the pack folder."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if len(parts) < 2 or any(p == ".." or re.match(r"^[A-Za-z]:", p) for p in parts):
        return None
    return parts[1:]                                    # GitHub tarballs put everything under owner-repo-sha/


def download(root: Path, pack: Pack, progress=None, cancelled=lambda: False, session=None, api=API) -> int:
    """Fetch the pack's tarball and unpack its .milk files (and licence notes) into root/<pack id>. The previous copy
    is replaced only once the new one is complete. Returns the number of presets. Raises OSError on failure."""
    s = session or requests
    url = f"{api}/repos/{OWNER}/{pack.repo}/tarball"
    try:
        r = s.get(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "hivefi"}, timeout=30, stream=True)
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        buf = io.BytesIO(); got = 0
        for chunk in r.iter_content(1 << 16):
            if cancelled():
                raise OSError("cancelled")
            buf.write(chunk); got += len(chunk)
            if got > MAX_BYTES:
                raise OSError("the download is unexpectedly large")
            if progress:
                progress(got, total)
    except requests.RequestException as e:
        raise OSError(f"download failed: {e}") from e
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    tmp = root / f".{pack.id}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    count = 0
    try:
        buf.seek(0)
        with tarfile.open(fileobj=buf, mode="r:gz") as tar:
            for m in tar:
                if not m.isfile():
                    continue
                parts = _safe_parts(m.name)
                if not parts:
                    continue
                is_preset = parts[-1].lower().endswith(".milk")
                if not is_preset and not (len(parts) == 1 and parts[0] in NOTES):
                    continue
                dest = tmp.joinpath(*parts)
                if tmp.resolve() not in dest.resolve().parents:
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                src = tar.extractfile(m)
                if src is None:
                    continue
                with open(dest, "wb") as fh:
                    shutil.copyfileobj(src, fh)
                count += is_preset
    except (tarfile.TarError, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise OSError(f"could not unpack the pack: {e}") from e
    final = pack_dir(root, pack)
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    return count


def remove(root: Path, pack: Pack):
    shutil.rmtree(pack_dir(root, pack), ignore_errors=True)
