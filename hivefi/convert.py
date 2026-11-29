"""Convert local tracks to another format with ffmpeg (tags and cover art are carried over where possible)."""
import shutil
import subprocess
from pathlib import Path

from . import organizer

FORMATS = {   # label: (extension, ffmpeg audio args, keeps cover?)
    "FLAC (lossless)": ("flac", ["-c:a", "flac", "-compression_level", "8"], True),
    "MP3 V0 (VBR ~245 kbps)": ("mp3", ["-c:a", "libmp3lame", "-q:a", "0"], True),
    "MP3 320 kbps": ("mp3", ["-c:a", "libmp3lame", "-b:a", "320k"], True),
    "MP3 192 kbps": ("mp3", ["-c:a", "libmp3lame", "-b:a", "192k"], True),
    "AAC 256 kbps (m4a)": ("m4a", ["-c:a", "aac", "-b:a", "256k", "-af", "aformat=sample_rates=44100|48000"], True),
    # 16-bit, at most 48 kHz: what an iPod with Apple's firmware plays
    "Apple Lossless (ALAC, m4a)": ("m4a", ["-c:a", "alac", "-af", "aformat=sample_fmts=s16p:sample_rates=44100|48000"], True),
    "Opus 128 kbps": ("opus", ["-c:a", "libopus", "-b:a", "128k"], False),
    "Ogg Vorbis (q6)": ("ogg", ["-c:a", "libvorbis", "-q:a", "6"], False),
    "WAV (16-bit)": ("wav", ["-c:a", "pcm_s16le"], False),
}


KBPS = {"MP3 V0 (VBR ~245 kbps)": 245, "MP3 320 kbps": 320, "MP3 192 kbps": 192, "AAC 256 kbps (m4a)": 256,
        "Opus 128 kbps": 128, "Ogg Vorbis (q6)": 192, "WAV (16-bit)": 1411, "Apple Lossless (ALAC, m4a)": 800}


def estimate_size(t: dict, label: str) -> int:
    """Roughly how many bytes a track takes once converted (for 'will it fit' checks)."""
    secs = float(t.get("duration") or 0)
    if label == "FLAC (lossless)":
        lossless = (t.get("suffix") or "").lower() in ("flac", "wav", "aiff", "aif", "alac", "ape", "wv")
        return int(t.get("size") or 0) if lossless and t.get("size") else int(secs * 900 * 125)
    est = int(secs * KBPS.get(label, 256) * 125)
    if label.startswith("Apple Lossless") and t.get("size") and (t.get("suffix") or "") in ("flac", "wav", "aiff"):
        est = min(est, int(t["size"] * 1.05))
    return est


def available() -> bool:
    return shutil.which("ffmpeg") is not None


def command(src, dst, label) -> list[str]:
    ext, audio, cover = FORMATS[label]
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", str(src), "-map", "0:a:0", "-map_metadata", "0"]
    if cover:
        cmd += ["-map", "0:v:0?", "-c:v", "copy", "-disposition:v", "attached_pic"]
    return cmd + audio + [str(dst)]


def run(src, dst, label, duration=0.0, on_progress=None, cancelled=lambda: False):
    """Convert one file, calling on_progress(fraction 0..1) as ffmpeg works through it (it reports its position
    about twice a second; needs the length in seconds). Raises RuntimeError with ffmpeg's message on failure."""
    cmd = command(src, dst, label)
    cmd[1:1] = ["-progress", "pipe:1", "-nostats"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    try:
        for line in p.stdout:
            if cancelled():
                p.kill(); break
            key, _, val = line.strip().partition("=")
            if on_progress and duration and key in ("out_time_us", "out_time_ms"):    # (both are microseconds)
                try:
                    on_progress(max(0.0, min(1.0, int(val) / 1e6 / duration)))
                except ValueError:
                    pass
        err = p.stderr.read()
    finally:
        rc = p.wait()
    if rc != 0:
        Path(dst).unlink(missing_ok=True)
        raise RuntimeError("cancelled" if cancelled() else (err.strip().splitlines() or ["ffmpeg failed"])[-1])
    if on_progress:
        on_progress(1.0)


def convert_tracks(tracks, dest_root, label, pattern=organizer.DEFAULT_PATTERN, progress=None):
    """Returns (done, errors). Existing destination files are skipped, sources are never modified."""
    ext = FORMATS[label][0]
    done, errors = 0, []
    local = [t for t in tracks if t.get("source") == "local" and t.get("path")]
    for i, t in enumerate(local):
        dst = Path(dest_root) / (organizer.render(t, pattern) + "." + ext)
        try:
            if dst.exists():
                errors.append(f"{dst.name}: already exists, skipped"); continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(command(t["path"], dst, label), capture_output=True, text=True)
            if r.returncode != 0:
                dst.unlink(missing_ok=True)
                errors.append(f"{Path(t['path']).name}: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'ffmpeg failed'}")
            else:
                done += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{Path(t['path']).name}: {e}")
        if progress:
            progress(f"Converting {i + 1}/{len(local)}")
    return done, errors
