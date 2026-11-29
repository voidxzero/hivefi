"""Progress of long jobs (device syncs, copies): how far along, how fast, how long still.

Library code reports with `report(progress, text, done=, total=, nbytes=)`. A plain callback (a Qt signal's emit, a
print) gets only the text; a `Tracker` also gets the counts and the bytes written, works out the transfer speed over
the last few seconds and passes at most ~8 updates a second on (a copy loop can report hundreds a second, and every
update repaints the window)."""
import time


def report(progress, text, done=None, total=None, nbytes=0, sub=None):
    """sub: (label, fraction or None) for the step inside the current item, e.g. ("Converting Song.flac", 0.4)."""
    if progress is None:
        return
    if getattr(progress, "rich", False):
        progress(text, done=done, total=total, nbytes=nbytes, sub=sub)
    elif not nbytes and sub is None and (done is None or done in (1, total) or done % 10 == 0):
        progress(text)                            # a plain callback: the text, not every file / every megabyte


def fmt_speed(bps: float) -> str:
    if bps >= 1e6:
        return f"{bps / 1e6:.1f} MB/s"
    if bps >= 1e3:
        return f"{bps / 1e3:.0f} kB/s"
    return f"{bps:.0f} B/s"


def fmt_eta(secs: float) -> str:
    secs = int(max(0, secs))
    if secs >= 3600:
        return f"{secs // 3600}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
    return f"{secs // 60}:{secs % 60:02d}"


def describe(st: dict) -> str:
    """One line for a status bar: "Syncing 12/340  ·  4.2 MB/s  ·  1:23 left"."""
    parts = [st.get("text") or ""]
    if st.get("sub"):
        label, frac = st["sub"]
        parts.append(label + (f" {frac:.0%}" if frac is not None else ""))
    if st.get("speed"):
        parts.append(fmt_speed(st["speed"]))
    if st.get("eta") is not None:
        parts.append(f"{fmt_eta(st['eta'])} left")
    return "  ·  ".join(p for p in parts if p)


class Tracker:
    """Callable progress sink. emit(dict) receives text, done, total, bytes (so far), speed (bytes/s, 0 when nothing
    is being written) and eta (seconds, or None)."""
    rich = True
    WINDOW = 4.0                                   # seconds the speed is averaged over

    def __init__(self, emit, interval=0.12, clock=time.monotonic):
        self.emit, self.interval, self.clock = emit, interval, clock
        self.start = clock()
        self.bytes = 0
        self.done, self.total, self.text = None, None, ""
        self._samples = [(self.start, 0)]
        self._last_emit = 0.0
        self._first_done = None                   # (time, done) when counting began: for the time left
        self._emitted_done = None

    def speed(self):
        now = self.clock()
        while len(self._samples) > 2 and now - self._samples[1][0] > self.WINDOW:
            self._samples.pop(0)
        t0, b0 = self._samples[0]
        if now - t0 < 0.3 or self.bytes == b0:
            return 0.0 if self.bytes == b0 else (self.bytes - b0) / max(0.3, now - t0)
        return (self.bytes - b0) / (now - t0)

    def eta(self):
        if not self.total or self.done is None or self._first_done is None:
            return None
        t0, d0 = self._first_done
        did, now = self.done - d0, self.clock()
        if did <= 0 or now - t0 < 1.0:
            return None
        return (self.total - self.done) * (now - t0) / did

    def __call__(self, text, done=None, total=None, nbytes=0, sub=None):
        now = self.clock()
        new_sub = (sub is None) != (getattr(self, "sub", None) is None)        # a step inside an item starts / ends
        self.sub = sub
        if nbytes:
            self.bytes += int(nbytes)
            self._samples.append((now, self.bytes))
        if done is not None:
            if self._first_done is None:
                self._first_done = (now, done - 1 if done else 0)
            self.done = done
        if total is not None:
            self.total = total
        changed = text.split(" ")[0] != self.text.split(" ")[0]      # a new stage ("Writing the database…")
        self.text = text
        last = self.total is not None and self.done == self.total and self._emitted_done != self.done
        if changed or last or new_sub or now - self._last_emit >= self.interval:
            self._last_emit, self._emitted_done = now, self.done
            self.emit(self.state())

    def state(self):
        return dict(text=self.text, done=self.done, total=self.total, bytes=self.bytes, speed=self.speed(),
                    eta=self.eta(), sub=getattr(self, "sub", None))


def copy_file(src, dst, progress=None, text="", done=None, total=None, chunk=1 << 20):
    """shutil.copy2 in 1 MB pieces, reporting the bytes as they are written (so the speed shows during big files)."""
    import os
    import shutil
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            b = fi.read(chunk)
            if not b:
                break
            fo.write(b)
            report(progress, text, done, total, len(b))
    try:
        shutil.copystat(src, dst)
    except OSError:                               # MTP (a phone) and some FUSE file systems can't set times
        pass
    return os.path.getsize(dst)
