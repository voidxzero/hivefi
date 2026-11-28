"""Full-screen visualizations.

Two families, both driven by the same audio analysis (`Audio`):

* feedback effects in the spirit of MilkDrop: every frame the previous picture is warped (zoom, rotation, drift, a sine
  ripple per pixel), faded and colour-shifted with numpy, and fresh shapes driven by the music are drawn on top, so
  trails melt into each other. They need numpy;
* classic media-player style effects (bars, scope, ambience, battery, particles, spikes, starfield) that are drawn
  from scratch every frame.

The audio side only has the GStreamer analysers (spectrum + level), not raw samples, so the "scope" waveform is rebuilt
from the spectrum."""
import math
import random
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPolygonF, QRadialGradient

try:
    import numpy as np
except ImportError:                                     # the classic effects still work without it
    np = None

from .ui.visualizer import FLOOR_DB, to_bars


# ======================================================================================= audio analysis
class Audio:
    """Smoothed spectrum, band energies and beat detection for one frame at a time."""
    N = 64

    def __init__(self):
        self.bars = [0.0] * self.N
        self.raw = [0.0] * self.N
        self.bass = self.mid = self.treb = self.level = 0.0
        self.beat = False
        self.beat_count = 0
        self.t = 0.0
        self.dt = 0.033
        self._avg = 0.0
        self._last_beat = -1.0
        self._idle = 0.0                  # seconds since the last analyser message
        self._phase = [random.random() * 6.28 for _ in range(self.N)]

    def feed(self, mags, levels):
        self._idle = 0.0
        if mags:
            self.raw = to_bars([fin(m, FLOOR_DB) for m in mags], self.N)
        if levels and levels.get("rms"):
            rms = max(fin(r, FLOOR_DB) for r in levels["rms"])
            self.level = max(0.0, min(1.0, (rms - FLOOR_DB) / -FLOOR_DB))

    def update(self, dt: float):
        """Advance one frame: smooth the bars, work out bass/mid/treble and detect a beat."""
        dt = max(0.0, min(0.25, fin(dt, 0.033)))
        self.dt, self.t = dt, self.t + dt
        self._idle += dt
        if self._idle > 0.4:                                       # no data (paused / silent): everything relaxes to zero
            self.raw = [0.0] * self.N
            self.level *= 0.9
        for i in range(self.N):
            r, b = self.raw[i], self.bars[i]
            self.bars[i] = b + (r - b) * (0.65 if r > b else 0.2)
        n = self.N
        third = n // 3
        self.bass = sum(self.bars[: n // 8]) / (n // 8)
        self.mid = sum(self.bars[n // 8: n // 2]) / (n // 2 - n // 8)
        self.treb = sum(self.bars[n // 2:]) / (n - n // 2)
        self.beat = False
        e = sum(self.raw[: n // 8]) / (n // 8)
        if e > self._avg * 1.3 + 0.08 and self.t - self._last_beat > 0.22:
            self.beat, self._last_beat = True, self.t
            self.beat_count += 1
        self._avg += (e - self._avg) * 0.06

    def wave(self, count: int) -> list:
        """A made-up oscilloscope trace (-1..1) built from the spectrum: one sine per band, phases drifting."""
        ks = range(0, self.N, 2)
        for k in range(self.N):
            self._phase[k] += self.dt * (2.0 + k * 0.9)
        if np is not None:
            k = np.arange(0, self.N, 2)
            x = np.linspace(0.0, 1.0, count, dtype=np.float32)
            amp = np.array(self.bars, np.float32)[k] / (1 + k * 0.12)
            ph = np.array(self._phase, np.float32)[k]
            v = (amp[:, None] * np.sin(ph[:, None] + (k[:, None] + 1) * x[None, :] * 3.1416)).sum(axis=0) * 0.9
            return np.tanh(v).tolist()                         # soft clipping: loud music bends the trace, never flattens it
        step = 3                                               # without numpy: fewer bands and points keep it light
        return [math.tanh(sum(self.bars[k] * math.sin(self._phase[k] + (k + 1) * (i / max(1, count - 1)) * 3.14)
                                       / (1 + k * 0.12) for k in range(0, self.N, 2 * step)) * 1.6)
                for i in range(0, count)]


def fin(x, default=0.0) -> float:
    """x, unless it is NaN or infinite (a bad number must never reach int() or Qt)."""
    try:
        return x if math.isfinite(x) else default
    except TypeError:
        return default


def hsv(h, s=1.0, v=1.0, a=255):
    c = QColor.fromHsvF(fin(h) % 1.0, max(0.0, min(1.0, fin(s))), max(0.0, min(1.0, fin(v, 1.0))))
    c.setAlpha(int(max(0, min(255, fin(a, 255)))))
    return c


class Effect:
    name = "effect"
    family = "classic"                    # "classic" | "milkdrop"
    needs_numpy = False
    soft = False                          # soft-edged: drawn at reduced resolution and scaled up (antialiased wide
                                          # strokes and big gradients are very slow at full-screen size)

    def reset(self, w, h):
        """Called when the effect is shown or the window size changes."""

    def paint(self, p: QPainter, w: int, h: int, a: Audio):
        raise NotImplementedError


# ======================================================================================= classic effects
class Bars(Effect):
    name = "Bars"

    def __init__(self):
        self.caps = [0.0] * Audio.N

    def paint(self, p, w, h, a):
        n = Audio.N
        bw = w / n
        for i, v in enumerate(a.bars):
            self.caps[i] = max(v, self.caps[i] - 0.012)
            x, bh = i * bw, max(2.0, v * h * 0.85)
            g = QLinearGradient(0, h, 0, h - h * 0.85)
            g.setColorAt(0, QColor("#12c92a")); g.setColorAt(0.6, QColor("#e8d81c")); g.setColorAt(1, QColor("#ec2a1c"))
            p.fillRect(QRectF(x + 1, h - bh, bw - 2, bh), QBrush(g))
            p.fillRect(QRectF(x + 1, h - self.caps[i] * h * 0.85 - 5, bw - 2, 4), QColor("#ffffff"))


class Scope(Effect):
    name = "Scope"
    soft = True

    def paint(self, p, w, h, a):
        pts = a.wave(160)
        poly = QPolygonF([QPointF(i / (len(pts) - 1) * w, h / 2 + v * h * 0.38) for i, v in enumerate(pts)])
        for width, alpha in ((14, 28), (7, 60), (2.5, 255)):
            # antialiasing only on the thin bright core: on the faint wide glows it is invisible but made each of them
            # cost ~10 ms (Qt's antialiased stroker is slow on long wiggly lines)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, width < 4)
            pen = QPen(hsv(a.t * 0.05 + 0.5, 0.7, 1.0, alpha), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPolyline(poly)


class Ambience(Effect):
    name = "Ambience"
    soft = True

    def __init__(self):
        rnd = random.Random(7)
        self.blobs = [(rnd.random() * 6.28, rnd.random() * 6.28, 0.15 + rnd.random() * 0.2, rnd.random()) for _ in range(9)]

    def paint(self, p, w, h, a):
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for i, (px, py, sp, hue) in enumerate(self.blobs):
            x = w * (0.5 + 0.38 * math.sin(px + a.t * sp))
            y = h * (0.5 + 0.36 * math.cos(py + a.t * sp * 1.3))
            r = min(w, h) * (0.16 + 0.22 * a.bars[(i * 5) % Audio.N] + 0.1 * a.bass)
            g = QRadialGradient(x, y, r)
            c = hsv(hue + a.t * 0.02, 0.8, 0.9, 190)
            g.setColorAt(0, c); g.setColorAt(1, QColor(c.red(), c.green(), c.blue(), 0))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(x, y), r, r)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)


class Battery(Effect):
    name = "Battery"

    def __init__(self):
        self.rings: list[list[float]] = []            # [radius fraction, hue]

    def paint(self, p, w, h, a):
        if a.beat or (not self.rings and a.level > 0.05):
            self.rings.append([0.0, a.t * 0.1])
        self.rings = [[r + a.dt * (0.35 + a.level), hue] for r, hue in self.rings if r < 1.3]
        p.setBrush(Qt.BrushStyle.NoBrush)
        squash = h / w if w > 0 else 1.0
        for r, hue in self.rings:
            half = r * max(w, h) * 0.5
            p.setPen(QPen(hsv(hue, 0.9, 1.0, int(255 * max(0.0, 1 - r / 1.3))), 3 + 8 * (1 - min(1, r))))
            p.drawRoundedRect(QRectF(w / 2 - half, h / 2 - half * squash, half * 2, half * 2 * squash), 18, 18)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(a.t * 0.1, 0.8, 1.0, 230))
        core = min(w, h) * (0.04 + 0.12 * a.bass)
        p.drawEllipse(QPointF(w / 2, h / 2), core, core)


class Particles(Effect):
    name = "Particles"

    def __init__(self):
        self.ps: list[list[float]] = []                # x y vx vy life hue

    def paint(self, p, w, h, a):
        if a.beat or a.level > 0.25:
            for _ in range(int(6 + 60 * a.bass) if a.beat else 2):
                ang = random.uniform(math.pi * 1.1, math.pi * 1.9)
                sp = random.uniform(0.25, 0.7 + a.bass) * h
                self.ps.append([random.uniform(0.3, 0.7) * w, h, math.cos(ang) * sp * 0.6, math.sin(ang) * sp,
                                1.0, random.random()])
        alive = []
        for q in self.ps:
            q[0] += q[2] * a.dt; q[1] += q[3] * a.dt; q[3] += 0.9 * h * a.dt; q[4] -= a.dt * 0.55
            if q[4] > 0 and q[1] < h + 20:
                alive.append(q)
        self.ps = alive[-900:]
        p.setPen(Qt.PenStyle.NoPen)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for x, y, _vx, _vy, life, hue in self.ps:
            r = 2 + 6 * life
            p.setBrush(hsv(hue + a.t * 0.05, 0.8, 1.0, int(230 * life)))
            p.drawEllipse(QPointF(x, y), r, r)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)


class Spikes(Effect):
    name = "Spikes"
    soft = True

    def paint(self, p, w, h, a):
        cx, cy, n = w / 2, h / 2, Audio.N * 2
        base = min(w, h) * (0.12 + 0.05 * a.bass)
        rot = a.t * 0.25
        for i in range(n):
            v = a.bars[i % Audio.N] if i < Audio.N else a.bars[n - 1 - i]
            ang = rot + i / n * 6.2832
            r1, r2 = base, base + v * min(w, h) * 0.42 + 4
            p.setPen(QPen(hsv(i / n + a.t * 0.04, 0.85, 1.0), max(2.0, w / 260), Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.FlatCap))           # round caps more than doubled the cost of every spike
            p.drawLine(QPointF(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1),
                       QPointF(cx + math.cos(ang) * r2, cy + math.sin(ang) * r2))


class Starfield(Effect):
    name = "Starfield"

    def __init__(self):
        rnd = random.Random(3)
        self.stars = [[rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.random()] for _ in range(420)]

    def paint(self, p, w, h, a):
        speed = 0.15 + 1.6 * a.level + (0.8 if a.beat else 0)
        p.setPen(Qt.PenStyle.NoPen)
        for s in self.stars:
            s[2] -= a.dt * speed * 0.4
            if s[2] <= 0.02:
                s[0], s[1], s[2] = random.uniform(-1, 1), random.uniform(-1, 1), 1.0
            x, y = w / 2 + s[0] / s[2] * w * 0.25, h / 2 + s[1] / s[2] * h * 0.25
            if 0 <= x < w and 0 <= y < h:
                r = 0.6 + (1 - s[2]) * 3.2
                c = QColor(255, 255, 255, int(60 + 195 * (1 - s[2])))
                p.setBrush(c); p.drawEllipse(QPointF(x, y), r, r)


class WireVortex(Effect):
    """A 3D wireframe whirlpool: rings of a mesh that spiral into the screen, raised by the spectrum."""
    name = "Wireframe Vortex"
    soft = True

    def paint(self, p, w, h, a):
        cx, cy = w / 2, h * 0.52
        rings, seg = 16, 72
        spin = a.t * 0.35
        scale = min(w, h) * 0.95
        grid = []
        for r in range(1, rings + 1):
            f = r / rings
            rad = (f ** 1.6) * scale * 0.85
            row = []
            for k in range(seg):
                ang = k / seg * 6.2832 + spin + f * 2.4
                v = a.bars[(k * Audio.N // seg + r * 3) % Audio.N]
                z = (v * 0.7 + a.bass * 0.3) * scale * 0.12 * (0.3 + f)
                row.append(QPointF(cx + math.cos(ang) * rad, cy + math.sin(ang) * rad * 0.42 - z))
            grid.append(row)
        pen_w = max(1.0, w / 640)
        for r, row in enumerate(grid):
            f = (r + 1) / rings
            p.setPen(QPen(QColor(int(70 + 90 * f), int(170 + 70 * f), int(210 - 40 * f), int(90 + 150 * f)), pen_w))
            p.drawPolygon(QPolygonF(row))
            if r:
                prev = grid[r - 1]
                for k in range(0, seg, 2):
                    p.drawLine(prev[k], row[k])


class TidalWave(Effect):
    """A filled wave of the spectrum, mirrored round the middle line, with a bright crest."""
    name = "Tidal Wave"
    soft = True

    def paint(self, p, w, h, a):
        if w < 2 or h < 2:
            return
        n, mid = Audio.N, h / 2
        top = [QPointF(i / (n - 1) * w, mid - (0.03 + (a.bars[i] ** 1.5) * 0.9) * h * 0.45) for i in range(n)]
        bottom = [QPointF(pt.x(), 2 * mid - pt.y()) for pt in reversed(top)]
        hue = a.t * 0.03
        g = QLinearGradient(0, mid - h * 0.45, 0, mid + h * 0.45)
        g.setColorAt(0.0, hsv(hue, 0.9, 0.9, 200)); g.setColorAt(0.5, hsv(hue + 0.08, 0.35, 1.0, 245))
        g.setColorAt(1.0, hsv(hue, 0.9, 0.9, 200))                  # bright in the middle, deeper at the crests
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawPolygon(QPolygonF(top + bottom))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(hsv(hue + 0.5, 0.3, 1.0, 255), max(1.5, h / 260))); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF(top)); p.drawPolyline(QPolygonF(bottom))


class ColorGrid(Effect):
    """A wall of squares, one column per band: each lights up from the bottom with its band's level."""
    name = "Color Grid"

    def paint(self, p, w, h, a):
        cols, rows = 24, 14
        if w < cols or h < rows:
            return
        cw, ch = w / cols, h / rows
        p.setPen(Qt.PenStyle.NoPen)
        for c in range(cols):
            v = a.bars[c * Audio.N // cols]
            lit = v * rows
            for r in range(rows):
                f = min(1.0, max(0.0, lit - r))
                if f <= 0.02:
                    continue
                p.setBrush(hsv(c / cols * 0.8 + a.t * 0.04, 0.85, 0.35 + 0.65 * f, int(60 + 195 * f)))
                p.drawRect(QRectF(c * cw + 2, h - (r + 1) * ch + 2, cw - 4, ch - 4))


class PrismBloom(Effect):
    """Rotating translucent polygons around the centre, each turning at its own speed and swelling with its band."""
    name = "Prism Bloom"
    soft = True

    def paint(self, p, w, h, a):
        if w < 2 or h < 2:
            return
        cx, cy, R = w / 2, h / 2, min(w, h) * 0.45
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for k in range(7):
            sides = 3 + k % 4
            v = a.bars[(k * 9) % Audio.N]
            r = R * (0.25 + 0.1 * k) * (0.7 + 0.6 * v + 0.2 * a.bass)
            rot = a.t * (0.2 + 0.11 * k) * (1 if k % 2 else -1)
            pts = [QPointF(cx + math.cos(rot + i / sides * 6.2832) * r, cy + math.sin(rot + i / sides * 6.2832) * r)
                   for i in range(sides)]
            p.setPen(QPen(hsv(k / 7 + a.t * 0.05, 0.8, 1.0, 200), 2))
            p.setBrush(hsv(k / 7 + a.t * 0.05, 0.9, 0.8, int(25 + 60 * v)))
            p.drawPolygon(QPolygonF(pts))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)


class LcdAnalyzer(Effect):
    """A precise spectrum: thin lines on a dB grid with peaks that hang and fall, in a green LCD look."""
    name = "LCD Analyzer"

    def __init__(self):
        self.peaks = [0.0] * Audio.N
        self.hold = [0.0] * Audio.N

    def paint(self, p, w, h, a):
        if w < 10 or h < 10:
            return
        p.fillRect(QRectF(0, 0, w, h), QColor(8, 18, 10))
        grid = QColor(40, 90, 50, 120)
        p.setPen(QPen(grid, 1))
        for k in range(1, 6):                                   # dB lines
            y = h * k / 6; p.drawLine(QPointF(0, y), QPointF(w, y))
        n = Audio.N; bw = w / n
        fg = QColor(120, 255, 140)
        for i, v in enumerate(a.bars):
            if v >= self.peaks[i]:
                self.peaks[i], self.hold[i] = v, 0.5
            else:
                self.hold[i] -= a.dt
                if self.hold[i] <= 0:
                    self.peaks[i] = max(0.0, self.peaks[i] - a.dt * 0.6)
            x = i * bw + bw / 2
            p.setPen(QPen(fg, max(1.0, bw * 0.45)))
            p.drawLine(QPointF(x, h), QPointF(x, h - v * h * 0.92))
            p.setPen(QPen(QColor(230, 255, 230), 2))
            y = h - self.peaks[i] * h * 0.92
            p.drawLine(QPointF(x - bw * 0.4, y), QPointF(x + bw * 0.4, y))


class LedEqualizer(Effect):
    """A hardware-style LED equalizer: segmented columns, green to amber to red, with a lit peak segment."""
    name = "LED Equalizer"

    def __init__(self):
        self.peaks = [0.0] * 32

    def paint(self, p, w, h, a):
        cols, segs = 32, 20
        if w < cols * 2 or h < segs * 2:
            return
        cw, sh = w / cols, h / segs
        p.setPen(Qt.PenStyle.NoPen)
        for c in range(cols):
            v = max(a.bars[c * 2], a.bars[c * 2 + 1])
            lit = int(v * segs + 0.5)
            self.peaks[c] = max(lit, self.peaks[c] - a.dt * 10)
            pk = int(self.peaks[c])
            for s in range(segs):
                f = s / segs
                col = QColor(40, 230, 60) if f < 0.6 else QColor(240, 200, 30) if f < 0.85 else QColor(240, 50, 40)
                if s >= lit and s != pk - 1:
                    col = QColor(col.red() // 7, col.green() // 7, col.blue() // 7)
                p.setBrush(col)
                p.drawRect(QRectF(c * cw + 1.5, h - (s + 1) * sh + 1.5, cw - 3, sh - 3))


class SpectrumTerrain(Effect):
    """The last few seconds of spectra as a landscape rolling towards you, drawn back to front."""
    name = "Spectrum Terrain"
    soft = True

    def __init__(self):
        self.rows: list[list[float]] = []
        self._acc = 0.0

    def paint(self, p, w, h, a):
        self._acc += a.dt
        if self._acc >= 0.05 or not self.rows:
            self._acc = 0.0
            self.rows.insert(0, [a.bars[i] for i in range(0, Audio.N, 2)])
            del self.rows[36:]
        if w < 4 or h < 4:
            return
        n = len(self.rows[0]); depth = 36
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for d in range(len(self.rows) - 1, -1, -1):
            z = 1.0 + d * 0.09                                  # further rows are smaller and higher up
            y0 = h * 0.3 + h * 0.66 / z
            span = w * 1.5 / z
            pts = [QPointF(w / 2 - span / 2 + i / (n - 1) * span, y0 - (self.rows[d][i] ** 1.3) * h * 0.3 / z)
                   for i in range(n)]
            poly = QPolygonF(pts + [QPointF(pts[-1].x(), y0), QPointF(pts[0].x(), y0)])
            fade = 1 - d / depth
            p.setPen(QPen(hsv(0.55 + 0.3 * d / depth + a.t * 0.02, 0.8, 1.0, int(255 * fade)), 1.4))
            p.setBrush(QColor(0, 0, 0, 230))                    # hides the rows behind, like hills
            p.drawPolygon(poly)


class AnalogVU(Effect):
    """Two moving-coil VU meters with needles that swing and settle like the real thing."""
    name = "Analog VU"

    def __init__(self):
        self.pos = [0.0, 0.0]
        self.vel = [0.0, 0.0]

    def paint(self, p, w, h, a):
        if w < 40 or h < 40:
            return
        targets = (min(1.0, a.level * 1.1 + a.bass * 0.2), min(1.0, a.level * 1.1 + a.treb * 0.3))
        for i in range(2):                                      # a damped spring: overshoot, then settle
            acc = (targets[i] - self.pos[i]) * 90 - self.vel[i] * 12
            self.vel[i] += acc * a.dt; self.pos[i] = max(0.0, min(1.05, self.pos[i] + self.vel[i] * a.dt))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mw = w / 2
        for i in range(2):
            box = QRectF(i * mw + mw * 0.06, h * 0.15, mw * 0.88, h * 0.7)
            g = QLinearGradient(box.topLeft(), box.bottomLeft())
            g.setColorAt(0, QColor(250, 236, 196)); g.setColorAt(1, QColor(214, 190, 140))
            p.setPen(QPen(QColor(40, 30, 20), 3)); p.setBrush(QBrush(g)); p.drawRoundedRect(box, 10, 10)
            cx, cy = box.center().x(), box.bottom() - box.height() * 0.1
            R = min(box.width() * 0.45, box.height() * 0.8)
            for k in range(11):                                 # scale: black, the last third red
                ang = math.pi * (0.8 - 0.6 * k / 10)
                col = QColor(40, 30, 20) if k < 7 else QColor(200, 30, 20)
                p.setPen(QPen(col, 2 if k % 5 == 0 else 1))
                p.drawLine(QPointF(cx + math.cos(ang) * R * 0.85, cy - math.sin(ang) * R * 0.85),
                           QPointF(cx + math.cos(ang) * R, cy - math.sin(ang) * R))
            ang = math.pi * (0.8 - 0.6 * self.pos[i])
            p.setPen(QPen(QColor(20, 20, 20), 2.5))
            p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(ang) * R * 1.02, cy - math.sin(ang) * R * 1.02))
            p.setBrush(QColor(30, 30, 30)); p.setPen(Qt.PenStyle.NoPen); p.drawEllipse(QPointF(cx, cy), 6, 6)
            f = QFont(); f.setPixelSize(max(10, int(h * 0.05))); f.setBold(True); p.setFont(f)
            p.setPen(QColor(60, 45, 30))
            p.drawText(QRectF(box.x(), cy - R * 0.42, box.width(), R * 0.2),
                       Qt.AlignmentFlag.AlignCenter, "VU")
            p.drawText(QRectF(box.x() + 12, box.bottom() - h * 0.09, 40, h * 0.07),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "L" if i == 0 else "R")


class Lissajous(Effect):
    """An X/Y scope figure: two traces of the sound against each other, so steady tones draw knots and loops."""
    name = "Lissajous"
    soft = True

    def paint(self, p, w, h, a):
        if w < 4 or h < 4:
            return
        raw = a.wave(220)
        xs = [sum(raw[(k + j) % 220] for j in range(-3, 4)) / 7 for k in range(220)]   # smoothed: loops, not scribble
        ys = xs[55:] + xs[:55]                                 # the same trace a quarter later stands in for the other channel
        cx, cy, R = w / 2, h / 2, min(w, h) * 0.42
        pts = QPolygonF([QPointF(cx + (x * 0.7 + y * 0.3) * R, cy + (y * 0.7 - x * 0.3) * R) for x, y in zip(xs, ys)])
        for width, alpha in ((9, 40), (2, 255)):
            p.setRenderHint(QPainter.RenderHint.Antialiasing, width < 4)
            p.setPen(QPen(hsv(0.33 + a.t * 0.02, 0.7, 1.0, alpha), width)); p.drawPolyline(pts)


class OrbitalRings(Effect):
    """Rings of dots circling the centre, one ring per band group, pushed outward by its energy."""
    name = "Orbital Rings"

    def paint(self, p, w, h, a):
        if w < 4 or h < 4:
            return
        cx, cy, R = w / 2, h / 2, min(w, h) * 0.46
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for ring in range(8):
            band = sum(a.bars[ring * 8: ring * 8 + 8]) / 8
            r = R * (0.18 + 0.1 * ring) * (1 + 0.35 * band)
            dots = 10 + ring * 4
            spin = a.t * (0.6 - ring * 0.06) * (1 if ring % 2 else -1)
            col = hsv(ring / 8 + a.t * 0.03, 0.8, 1.0, int(120 + 135 * min(1, band * 2)))
            p.setBrush(col)
            size = 1.5 + 4 * band
            for k in range(dots):
                ang = spin + k / dots * 6.2832
                p.drawEllipse(QPointF(cx + math.cos(ang) * r, cy + math.sin(ang) * r), size, size)


class VectorRail(Effect):
    """A wireframe rail shooter in time with the music: the camera flies along a neon grid through gates that come
    on the beat, wireframe targets drift in, a reticle locks onto them and they burst into shards on the next beats.
    The ship is a plain wireframe arrow."""
    name = "Vector Rail"

    def __init__(self):
        self.z = 0.0                                       # distance flown: moves the grid and the gates
        self.gates: list[list[float]] = []                 # [z, hue, spin]
        self.targets: list[dict] = []                      # x y z (world), rot, spin, locked
        self.shards: list[list[float]] = []                # x y vx vy life hue (screen)
        self.flash = 0.0
        self._rng = random.Random(11)

    # world -> screen: camera at the origin looking down +z, the horizon a little above the middle
    def _proj(self, x, y, z, w, h):
        z = max(0.05, z)
        f = min(w, h) * 0.9
        return QPointF(w / 2 + x / z * f, h * 0.42 + y / z * f), f / z

    def paint(self, p, w, h, a):
        if w < 8 or h < 8:
            return
        rng = self._rng
        speed = 1.2 + 5.0 * a.level + (3.0 if a.beat else 0.0)
        self.z += speed * a.dt
        self.flash = max(0.0, self.flash - a.dt * 2.5) + (0.6 if a.beat else 0.0)
        hue = (0.52 + 0.1 * math.sin(a.t * 0.1)) % 1.0     # cyan, drifting toward blue and teal
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # a haze above the horizon and a bright horizon line
        hy = self._proj(0, 1.6, 40, w, h)[0].y()
        g = QLinearGradient(0, hy - h * 0.25, 0, hy)
        g.setColorAt(0, QColor(0, 0, 0, 0)); g.setColorAt(1, hsv(hue + 0.35, 0.8, 0.6, int(60 + 80 * a.bass)))
        p.fillRect(QRectF(0, hy - h * 0.25, w, h * 0.25), QBrush(g))
        p.setPen(QPen(hsv(hue + 0.35, 0.5, 1.0, 230), 2)); p.drawLine(QPointF(0, hy), QPointF(w, hy))
        # the floor: lines toward the horizon and cross lines rushing at the camera
        grid = hsv(hue, 0.8, 0.55 + 0.45 * min(1.0, self.flash + a.bass), 150)
        p.setPen(QPen(grid, 1))
        for gx in range(-8, 9):
            p.drawLine(self._proj(gx * 1.5, 1.6, 0.4, w, h)[0], self._proj(gx * 1.5, 1.6, 40, w, h)[0])
        off = self.z % 2.0
        for k in range(20):
            zz = 0.4 + k * 2.0 - off
            if zz > 0.3:
                fade = max(0.0, 1 - zz / 40)
                p.setPen(QPen(hsv(hue, 0.8, 1.0, int(40 + 180 * fade)), 1))
                p.drawLine(self._proj(-12, 1.6, zz, w, h)[0], self._proj(12, 1.6, zz, w, h)[0])
        # gates: square frames spawned on the beat, rushing past and spinning a little
        if a.beat or not self.gates:
            self.gates.append([30.0, hue + rng.uniform(-0.15, 0.25), rng.uniform(-0.6, 0.6)])
        keep = []
        for g in self.gates:
            g[0] -= speed * a.dt * 1.6
            if g[0] > 0.3:
                keep.append(g)
                zz, ang = g[0], g[2] * (30 - g[0]) * 0.05
                pts = []
                for cx, cy in ((-2.2, -1.6), (2.2, -1.6), (2.2, 1.6), (-2.2, 1.6)):
                    x = cx * math.cos(ang) - cy * math.sin(ang); y = cx * math.sin(ang) + cy * math.cos(ang)
                    pts.append(self._proj(x, y, zz, w, h)[0])
                fade = max(0.0, min(1.0, (30 - zz) / 6)) * max(0.0, min(1.0, zz / 2))
                p.setPen(QPen(hsv(g[1], 0.7, 1.0, int(230 * fade)), 1.5 + 2.5 * (1 - zz / 30)))
                p.setBrush(Qt.BrushStyle.NoBrush); p.drawPolygon(QPolygonF(pts))
        self.gates = keep[-10:]
        # targets: spinning wireframe octahedra drifting in
        if len(self.targets) < 7 and (a.beat or rng.random() < a.dt * (0.8 + 3 * a.mid)):
            self.targets.append({"x": rng.uniform(-3, 3), "y": rng.uniform(-1.8, 0.8), "z": rng.uniform(14, 22),
                                 "rot": rng.uniform(0, 6.28), "spin": rng.uniform(1, 3), "locked": False,
                                 "hue": (hue + rng.choice((0.0, 0.33, 0.45))) % 1.0})
        ship = QPointF(w / 2 + math.sin(a.t * 0.8) * w * 0.06, h * 0.78 + math.sin(a.t * 1.3) * h * 0.015)
        if a.beat:                                          # lock on to the nearest free target...
            free = sorted((t for t in self.targets if not t["locked"]), key=lambda t: t["z"])
            if free:
                free[0]["locked"] = True
            locked = [t for t in self.targets if t["locked"]]
            if len(locked) >= 3 or (locked and a.bass > 0.55):   # ...and fire on a heavy beat or a full lock
                for t in locked:
                    c, scale = self._proj(t["x"], t["y"], t["z"], w, h)
                    for _ in range(14):
                        ang = rng.uniform(0, 6.283); sp = rng.uniform(60, 260)
                        self.shards.append([c.x(), c.y(), math.cos(ang) * sp, math.sin(ang) * sp, 1.0, t["hue"]])
                    self.targets.remove(t)
                self.flash = 1.0
        alive = []
        for t in self.targets:
            t["z"] -= speed * a.dt * 0.7; t["rot"] += t["spin"] * a.dt
            if t["z"] < 1.5:
                continue
            alive.append(t)
            c, scale = self._proj(t["x"], t["y"], t["z"], w, h)
            r = scale * (0.45 + 0.25 * a.bars[int(t["hue"] * 60) % Audio.N])
            co, si = math.cos(t["rot"]), math.sin(t["rot"])
            pts3 = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
            pts = [QPointF(c.x() + (x * co - z * si) * r, c.y() + (y + (x * si + z * co) * 0.3) * r) for x, y, z in pts3]
            p.setPen(QPen(hsv(t["hue"], 0.6, 1.0, 230), 1.5))
            for i, j in ((0, 2), (0, 3), (0, 4), (0, 5), (1, 2), (1, 3), (1, 4), (1, 5), (2, 4), (4, 3), (3, 5), (5, 2)):
                p.drawLine(pts[i], pts[j])
            if t["locked"]:                                 # the reticle and the lock line from the ship
                p.setPen(QPen(QColor(255, 80, 120, 230), 1.5, Qt.PenStyle.DashLine)); p.drawLine(ship, c)
                q = r * 1.6; p.setPen(QPen(QColor(255, 90, 130), 2)); p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRect(QRectF(c.x() - q, c.y() - q, 2 * q, 2 * q))
        self.targets = alive
        # shards
        nxt = []
        for s_ in self.shards:
            s_[0] += s_[2] * a.dt; s_[1] += s_[3] * a.dt; s_[4] -= a.dt * 1.4
            if s_[4] > 0:
                nxt.append(s_)
                p.setPen(QPen(hsv(s_[5], 0.5, 1.0, int(255 * s_[4])), 2))
                p.drawLine(QPointF(s_[0], s_[1]), QPointF(s_[0] - s_[2] * 0.04, s_[1] - s_[3] * 0.04))
        self.shards = nxt[-400:]
        # the ship: a wireframe arrow with a pulsing core
        sz = min(w, h) * 0.05
        hull = [QPointF(ship.x(), ship.y() - sz), QPointF(ship.x() + sz * 0.9, ship.y() + sz * 0.6),
                QPointF(ship.x(), ship.y() + sz * 0.25), QPointF(ship.x() - sz * 0.9, ship.y() + sz * 0.6)]
        p.setPen(QPen(QColor(255, 255, 255, 240), 2)); p.setBrush(QColor(255, 255, 255, 25))
        p.drawPolygon(QPolygonF(hull))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(hue + 0.5, 0.7, 1.0, 220))
        p.drawEllipse(QPointF(ship.x(), ship.y() + sz * 0.05), sz * (0.12 + 0.2 * a.bass), sz * (0.12 + 0.2 * a.bass))
        if self.flash > 0.05:                               # a beat flashes the whole view
            p.fillRect(QRectF(0, 0, w, h), hsv(hue, 0.4, 1.0, int(40 * min(1.0, self.flash))))


class BeatHighway(Effect):
    """A three-lane road built from the music: the energy of the last seconds rolls toward you as hills, the road
    turns from cool blue to hot orange as the song gets louder, coloured blocks come down the lanes on the beat and
    a little hover craft slides across to collect them."""
    name = "Beat Highway"
    SLICES, DEPTH = 48, 24.0                               # road segments, how far the road reaches (world units)
    CRAFT_Z = 3.2                                          # how far ahead of the camera the craft rides

    def __init__(self):
        self.energy = [0.0] * self.SLICES                  # one sample per segment, nearest first
        self._acc = 0.0
        self.blocks: list[list[float]] = []                # [z, lane, hue]
        self.pops: list[list[float]] = []                  # x y vx vy life hue
        self.lane = 1.0                                    # the craft's lane (0..2, eased)
        self.glow = 0.0
        self._rng = random.Random(5)

    def _road(self, z, a):
        """Centre line of the road at distance z: (x, height)."""
        k = min(self.SLICES - 1, max(0, int(z / self.DEPTH * self.SLICES)))
        return math.sin(a.t * 0.35 + z * 0.12) * 1.6 * (z / self.DEPTH), self.energy[k] * 2.2

    def _proj(self, x, y, z, w, h, cam_y):
        z = max(0.3, z)
        f = min(w, h) * 0.8
        return QPointF(w / 2 + x / z * f, h * 0.38 + (cam_y - y) / z * f)

    def paint(self, p, w, h, a):
        rng = self._rng
        step = self.DEPTH / self.SLICES
        speed = 7.0 + 10.0 * a.level
        self._acc += speed * a.dt
        while self._acc >= step:                           # the road scrolls: a new sample enters far away
            self._acc -= step
            self.energy.pop(0); self.energy.append(min(1.0, a.level * 0.7 + a.bass * 0.5))
        if w < 8 or h < 8:
            return
        heat = sum(self.energy[:12]) / 12                  # how intense the road right ahead is
        hue = 0.62 + 0.38 * min(1.0, heat * 1.3)            # blue when calm, through purple to red when loud
        sky = QLinearGradient(0, 0, 0, h)
        sky.setColorAt(0, hsv(hue + 0.08, 0.7, 0.18)); sky.setColorAt(0.5, hsv(hue, 0.8, 0.08)); sky.setColorAt(1, QColor(0, 0, 0))
        p.fillRect(QRectF(0, 0, w, h), QBrush(sky))
        cam_y = self.energy[0] * 2.2 + 1.3                 # the camera rides just above the road under it
        # the skyline: the spectrum as a city of bars on the horizon
        p.setPen(Qt.PenStyle.NoPen)
        hz = h * 0.38
        for i in range(0, Audio.N, 2):
            bh = a.bars[i] * h * 0.16
            p.setBrush(hsv(hue - 0.1 + i / Audio.N * 0.25, 0.8, 0.7, 150))
            p.drawRect(QRectF(i / Audio.N * w, hz - bh, w / Audio.N * 2 - 2, bh))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        lanes_w = 3.0
        # the road, far to near
        for k in range(self.SLICES - 1, 0, -1):
            z0 = k * step - self._acc; z1 = (k - 1) * step - self._acc
            if z1 < 0.3:
                continue
            (x0, y0), (x1, y1) = self._road(z0, a), self._road(z1, a)
            hw = lanes_w / 2
            quad = [self._proj(x0 - hw, y0, z0, w, h, cam_y), self._proj(x0 + hw, y0, z0, w, h, cam_y),
                    self._proj(x1 + hw, y1, z1, w, h, cam_y), self._proj(x1 - hw, y1, z1, w, h, cam_y)]
            fade = 1 - k / self.SLICES
            seg_hue = hue + 0.08 * self.energy[k]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(hsv(seg_hue, 0.9, 0.07 + 0.16 * fade + (0.12 if k % 4 == 0 else 0), 255))
            p.drawPolygon(QPolygonF(quad))
            p.setPen(QPen(hsv(seg_hue, 0.5, 1.0, int(80 + 175 * fade)), 1 + 2 * fade))     # glowing edges
            p.drawLine(quad[0], quad[3]); p.drawLine(quad[1], quad[2])
            p.setPen(QPen(hsv(seg_hue, 0.4, 1.0, int(40 + 90 * fade)), 1))                 # lane lines
            for d in (-0.5, 0.5):
                p.drawLine(self._proj(x0 + d, y0, z0, w, h, cam_y), self._proj(x1 + d, y1, z1, w, h, cam_y))
        # blocks: one comes down a lane on each beat, coloured by what made the beat
        if a.beat and len(self.blocks) < 24:
            band = max(range(3), key=lambda b: (a.bass, a.mid, a.treb)[b])
            self.blocks.append([self.DEPTH, float(rng.randrange(3)), (0.0, 0.15, 0.5)[band]])
        target = next((b[1] for b in sorted(self.blocks, key=lambda b: b[0]) if b[0] > self.CRAFT_Z - 0.1), self.lane)
        self.lane += (target - self.lane) * min(1.0, a.dt * 6)
        keep = []
        for b in self.blocks:
            b[0] -= speed * a.dt
            if b[0] < 0.4:
                continue
            x, y = self._road(b[0], a); x += (b[1] - 1)
            if b[0] < self.CRAFT_Z and abs(b[1] - self.lane) < 0.45:     # collected
                c = self._proj(x, y + 0.2, b[0], w, h, cam_y)
                for _ in range(16):
                    ang = rng.uniform(0, 6.283); sp = rng.uniform(80, 300)
                    self.pops.append([c.x(), c.y(), math.cos(ang) * sp, math.sin(ang) * sp - 120, 1.0, b[2]])
                self.glow = 1.0
                continue
            keep.append(b)
            s0 = self._proj(x - 0.32, y, b[0], w, h, cam_y); s1 = self._proj(x + 0.32, y + 0.45, b[0], w, h, cam_y)
            r = QRectF(s0.x(), s1.y(), s1.x() - s0.x(), s0.y() - s1.y())
            p.setPen(QPen(hsv(b[2], 0.3, 1.0, 255), 1.5)); p.setBrush(hsv(b[2], 0.9, 1.0, 220))
            p.drawRoundedRect(r, 3, 3)
        self.blocks = keep
        # the craft: a low wedge with a glow under it
        self.glow = max(0.0, self.glow - a.dt * 3)
        cx_, cy_ = self._road(self.CRAFT_Z, a); cx_ += self.lane - 1
        base = self._proj(cx_, cy_ + 0.12, self.CRAFT_Z, w, h, cam_y)
        sz = min(w, h) * 0.05
        g = QRadialGradient(base.x(), base.y() + sz * 0.2, sz * 1.4)
        g.setColorAt(0, hsv(hue + 0.5, 0.6, 1.0, int(140 + 115 * self.glow))); g.setColorAt(1, QColor(0, 0, 0, 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(base.x(), base.y() + sz * 0.2), sz * 1.4, sz * 0.5)
        body = [QPointF(base.x() - sz, base.y()), QPointF(base.x() - sz * 0.35, base.y() - sz * 0.45),
                QPointF(base.x() + sz * 0.35, base.y() - sz * 0.45), QPointF(base.x() + sz, base.y())]
        p.setPen(QPen(QColor(255, 255, 255, 240), 2)); p.setBrush(hsv(hue + 0.5, 0.5, 0.35, 230))
        p.drawPolygon(QPolygonF(body))
        # pops from collected blocks
        nxt = []
        for q in self.pops:
            q[0] += q[2] * a.dt; q[1] += q[3] * a.dt; q[3] += 500 * a.dt; q[4] -= a.dt * 1.6
            if q[4] > 0:
                nxt.append(q)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(q[5], 0.6, 1.0, int(255 * q[4])))
                p.drawEllipse(QPointF(q[0], q[1]), 2 + 3 * q[4], 2 + 3 * q[4])
        self.pops = nxt[-300:]


CLASSIC = [Bars, Scope, Ambience, Battery, Particles, Spikes, Starfield, WireVortex, TidalWave, ColorGrid,
           PrismBloom, LcdAnalyzer, LedEqualizer, SpectrumTerrain, AnalogVU, Lissajous, OrbitalRings, VectorRail, BeatHighway]


# ======================================================================================= feedback ("MilkDrop-style")
class Feedback:
    """The picture that is warped into itself every frame (BGRA, `Format_RGB32`)."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        # The numpy arrays are views of the QImage's own memory: painting with QPainter and warping with numpy act on
        # the same pixels. (Handing numpy memory to QImage's constructor makes Qt work on a copy, which silently turned
        # the feedback loop into plain accumulation.) They are only ever written in place, never rebound.
        self.image = QImage(w, h, QImage.Format.Format_RGB32)
        self.image.fill(0xFF000000)
        ptr = self.image.bits()
        ptr.setsize(self.image.sizeInBytes())
        stride = self.image.bytesPerLine() // 4
        self.buf = np.frombuffer(ptr, np.uint8).reshape(h, stride, 4)[:, :w]
        self.px = np.frombuffer(ptr, np.uint32).reshape(h, stride)[:, :w]      # whole pixels, same memory
        self.stride = stride
        aspect = w / h
        self.U = (np.arange(w, dtype=np.float32) / max(1, w - 1) * 2 - 1) * aspect     # one row: -aspect..aspect
        self.V = (np.arange(h, dtype=np.float32) / max(1, h - 1) * 2 - 1)[:, None]     # one column: -1..1
        self.aspect = aspect
        self._ramp = np.arange(256, dtype=np.float32)

    def clear(self):
        self.px[...] = 0xFF000000

    def warp(self, zoom=1.0, rot=0.0, cx=0.0, cy=0.0, dx=0.0, dy=0.0, ripple=0.0, freq=6.0, t=0.0, decay=0.95,
             hue=(0.0, 0.0, 0.0), mirror=False):
        """Replace the buffer with a transformed, faded copy of itself. Pixel p takes its colour from
        centre + R(-rot)(p - centre)/zoom + (dx, dy) + ripple, so zoom > 1 grows the picture outward.

        Done on whole 32-bit pixels (one gather instead of four byte gathers), with the fade and colour drift as
        256-entry lookup tables instead of float maths on every channel of every pixel."""
        w, h = self.w, self.h
        U = self.U - cx                                          # (w,) row
        V = self.V - cy                                          # (h, 1) column
        if ripple:
            U = U + ripple * np.sin(V * freq + t * 1.3)          # depends on the row only: h sines, broadcast to (h, w)
            V = V + ripple * np.cos(U * freq + t * 0.9)
        c, s = math.cos(-rot), math.sin(-rot)
        inv = 1.0 / max(0.05, zoom)
        # source pixel coordinates, folded straight into pixel units
        kx, ky = 0.5 * (w - 1) / self.aspect, 0.5 * (h - 1)
        sx = (c * inv * kx) * U - (s * inv * kx) * V + ((cx + dx) / self.aspect + 1) * 0.5 * (w - 1) + 0.5
        sy = (s * inv * ky) * U + (c * inv * ky) * V + (cy + dy + 1) * 0.5 * (h - 1) + 0.5
        ix = np.clip(sx, 0, w - 1).astype(np.int32)
        iy = np.clip(sy, 0, h - 1).astype(np.int32)
        iy *= w
        iy += ix
        # RGB32 rows are never padded, so this is a view of the image (padding would make it a copy: still correct)
        src = self.px.reshape(-1) if self.stride == w else np.ascontiguousarray(self.px).reshape(-1)
        g = src.take(iy)                                         # (h, w) uint32, read before anything is written
        b = g.view(np.uint8).reshape(h, w, 4)
        mult = (1.0 + hue[2], 1.0 + hue[1], 1.0 + hue[0])         # B, G, R (little-endian RGB32)
        roll = int(round(abs(hue[0]) * 40)) % 3 if any(hue) else 0
        if roll and hue[0] < 0:
            roll = -roll
        out = np.empty((h, w, 4), np.uint8)
        for ch in range(3):                                      # out[c] = old[(c - roll) % 3], faded and tinted
            sc = (ch - roll) % 3
            lut = np.clip(self._ramp * (decay * mult[sc]), 0, 255).astype(np.uint8)
            out[..., ch] = lut[b[..., sc]]
        out[..., 3] = 255
        o = out.view(np.uint32).reshape(h, w)
        if mirror:                                               # kaleidoscope: average with the mirror images
            o = _avg(_avg(o, o[:, ::-1]), None)
        self.px[...] = o


def _avg(a, b):
    """Per-byte average (rounded down) of two uint32 pixel arrays, all four channels at once, without unpacking:
    (a & b) + ((a ^ b) >> 1) with each byte's low bit masked off. b=None averages a with its upside-down copy."""
    if b is None:
        b = a[::-1]
    return (a & b) + (((a ^ b) & np.uint32(0xFEFEFEFE)) >> np.uint32(1))


class MilkEffect(Effect):
    """Base of the feedback effects: `motion()` says how to warp this frame, `shapes()` draws the new content."""
    family = "milkdrop"
    needs_numpy = True
    mirror = False

    def motion(self, t, a: Audio) -> dict:
        return {}

    def shapes(self, p: QPainter, w, h, t, a: Audio):
        pass

    def paint_into(self, fb: Feedback, a: Audio):
        fb.warp(t=a.t, mirror=self.mirror, **self.motion(a.t, a))
        p = QPainter(fb.image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # normal blending: new shapes replace what is under them, the old picture only survives as warped, fading trails
        # (adding or taking the maximum of many hues piles up into white)
        self.shapes(p, fb.w, fb.h, a.t, a)
        p.end()


def _ring(p, w, h, radius, color, width):
    p.setPen(QPen(color, width)); p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(w / 2, h / 2), radius, radius)


class TunnelVision(MilkEffect):
    name = "Tunnel Vision"

    def motion(self, t, a):
        return dict(zoom=1.035 + 0.05 * a.bass, rot=0.004 * math.sin(t * 0.4), decay=0.93, ripple=0.004 + 0.01 * a.mid,
                    freq=5, hue=(0.012, 0, 0))

    def shapes(self, p, w, h, t, a):
        _ring(p, w, h, min(w, h) * (0.08 + 0.25 * a.bass), hsv(t * 0.07, 0.9, 1.0, 230), 2 + 5 * a.level)
        for i in range(0, Audio.N, 3):
            ang = i / Audio.N * 6.283 + t * 0.3
            r0, r1 = min(w, h) * 0.12, min(w, h) * (0.12 + 0.3 * a.bars[i])
            p.setPen(QPen(hsv(i / Audio.N + t * 0.05, 0.8, 1.0, 220), 2))
            p.drawLine(QPointF(w / 2 + math.cos(ang) * r0, h / 2 + math.sin(ang) * r0),
                       QPointF(w / 2 + math.cos(ang) * r1, h / 2 + math.sin(ang) * r1))


class SpiralGalaxy(MilkEffect):
    name = "Spiral Galaxy"

    def motion(self, t, a):
        return dict(zoom=1.012 + 0.02 * a.bass, rot=0.03 + 0.04 * a.mid, decay=0.94, ripple=0.003, freq=7,
                    hue=(0.01, 0, 0))

    def shapes(self, p, w, h, t, a):
        for k in range(Audio.N):
            ang = t * 0.9 + k * 0.4
            r = min(w, h) * (0.04 + 0.5 * k / Audio.N)
            x, y = w / 2 + math.cos(ang) * r, h / 2 + math.sin(ang) * r
            size = 1.5 + 6 * a.bars[k]
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(k / Audio.N * 0.6 + t * 0.05, 0.8, 1.0, 235))
            p.drawEllipse(QPointF(x, y), size, size)


class LiquidGold(MilkEffect):
    name = "Liquid Gold"

    def motion(self, t, a):
        return dict(zoom=1.0 + 0.012 * a.bass, rot=0.002, dy=-0.004, ripple=0.02 + 0.03 * a.mid, freq=4.5, decay=0.955,
                    hue=(0.0, 0.015, -0.01))

    def shapes(self, p, w, h, t, a):
        pts = a.wave(120)
        poly = QPolygonF([QPointF(i / 119 * w, h / 2 + v * h * 0.33) for i, v in enumerate(pts)])
        p.setPen(QPen(QColor(255, 196, 64, 240), 3)); p.drawPolyline(poly)


class NeonRain(MilkEffect):
    name = "Neon Rain"

    def motion(self, t, a):
        return dict(zoom=0.998, dy=-0.02 - 0.015 * a.level, decay=0.955, ripple=0.003, freq=9, hue=(0.0, 0, 0))

    def shapes(self, p, w, h, t, a):
        n = Audio.N
        for i in range(n):
            if a.bars[i] > 0.12:
                x = i / n * w + random.uniform(-3, 3)
                p.setPen(QPen(hsv(i / n * 0.8 + t * 0.05, 0.9, 1.0, 230), 2 + 3 * a.bars[i]))
                p.drawLine(QPointF(x, 0), QPointF(x, a.bars[i] * h * 0.25))


class KaleidoPulse(MilkEffect):
    name = "Kaleido Pulse"
    mirror = True

    def motion(self, t, a):
        return dict(zoom=1.02 + 0.04 * a.bass, rot=0.02 * math.sin(t * 0.5) + (0.12 if a.beat else 0),
                    decay=0.92, ripple=0.006, freq=6, hue=(0.015, 0, 0))

    def shapes(self, p, w, h, t, a):
        for i in range(0, Audio.N, 4):
            x = w * (0.55 + 0.3 * math.sin(t * 0.7 + i)); y = h * (0.5 + 0.35 * math.cos(t * 0.9 + i * 0.5))
            r = 4 + 40 * a.bars[i]
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(i / Audio.N + t * 0.08, 0.85, 1.0, 220))
            p.drawEllipse(QPointF(x, y), r, r)


class DeepSea(MilkEffect):
    name = "Deep Sea"

    def __init__(self):
        self.bubbles: list[list[float]] = []

    def motion(self, t, a):
        return dict(zoom=0.998, dy=0.006, ripple=0.03, freq=3.2, decay=0.965, hue=(-0.004, 0.0, 0.008))

    def shapes(self, p, w, h, t, a):
        if a.level > 0.05 and random.random() < 0.3 + a.treb:
            self.bubbles.append([random.uniform(0, w), h + 10, random.uniform(10, 40), random.random()])
        for b in self.bubbles:
            b[1] -= a.dt * (40 + 200 * a.level); b[0] += math.sin(t * 2 + b[3] * 9) * 0.6
        self.bubbles = [b for b in self.bubbles if b[1] > -20][-160:]
        for x, y, vol, hue in self.bubbles:
            r = 3 + vol * 0.3 * (0.5 + a.bass)
            p.setPen(QPen(QColor(120, 190 + int(60 * hue), 255, 220), 1.5)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(x, y), r, r)


class Fireworks(MilkEffect):
    name = "Fireworks"

    def __init__(self):
        self.sparks: list[list[float]] = []

    def motion(self, t, a):
        return dict(zoom=1.0, decay=0.9, dy=0.003, hue=(0.0, 0, 0))

    def shapes(self, p, w, h, t, a):
        if a.beat:
            cx, cy, hue = random.uniform(0.2, 0.8) * w, random.uniform(0.15, 0.6) * h, random.random()
            for k in range(int(24 + 40 * a.bass)):
                ang, sp = random.uniform(0, 6.283), random.uniform(0.15, 0.55) * h
                self.sparks.append([cx, cy, math.cos(ang) * sp, math.sin(ang) * sp, 1.0, hue + random.uniform(-0.05, 0.05)])
        alive = []
        for s in self.sparks:
            s[0] += s[2] * a.dt; s[1] += s[3] * a.dt; s[3] += 0.25 * h * a.dt; s[4] -= a.dt * 0.9
            if s[4] > 0:
                alive.append(s)
        self.sparks = alive[-1200:]
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, _vx, _vy, life, hue in self.sparks:
            p.setBrush(hsv(hue, 0.8, 1.0, int(255 * life))); p.drawEllipse(QPointF(x, y), 2.5, 2.5)


class EchoChamber(MilkEffect):
    name = "Echo Chamber"
    mirror = True

    def motion(self, t, a):
        return dict(zoom=0.97 + 0.02 * a.bass, rot=0.02 + (0.2 if a.beat else 0), decay=0.9, ripple=0.01 * a.treb,
                    freq=8, hue=(0.02, 0.0, 0.0))

    def shapes(self, p, w, h, t, a):
        n = Audio.N
        bw = w / n * 0.5
        for i in range(n):
            v = a.bars[i]
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(i / n * 0.8 + t * 0.03, 0.9, 1.0, 235))
            p.drawRect(QRectF(w / 2 + i * bw, h / 2 - v * h * 0.3, bw - 1, v * h * 0.6))


class NeonFlow(MilkEffect):
    """Swirling liquid colour with long straight rays shooting out on every beat."""
    name = "Neon Flow"

    def motion(self, t, a):
        return dict(zoom=1.0 + 0.006 + 0.01 * a.bass, rot=0.012 * math.sin(t * 0.4) + 0.004, ripple=0.035 + 0.03 * a.mid,
                    freq=5.0, decay=0.968, hue=(0.012, -0.006, 0.01))

    def shapes(self, p, w, h, t, a):
        pts = a.wave(90)
        for off, col in ((0.0, QColor(210, 90, 255, 200)), (0.12, QColor(235, 215, 80, 200)), (-0.12, QColor(90, 235, 140, 160))):
            poly = QPolygonF([QPointF(i / 89 * w, h * (0.5 + off) + v * h * 0.18) for i, v in enumerate(pts)])
            p.setPen(QPen(col, 2)); p.drawPolyline(poly)
        if a.beat:
            for _ in range(6):
                ang = random.uniform(0, 6.2832); r = max(w, h)
                p.setPen(QPen(QColor(230, 210, 90, 220), random.uniform(1.5, 4)))
                p.drawLine(QPointF(w / 2, h / 2), QPointF(w / 2 + math.cos(ang) * r, h / 2 + math.sin(ang) * r))


class PlasmaTunnel(MilkEffect):
    """Flying down a glowing, colour-shifting tunnel lined with blobs, with a white burst in the middle."""
    name = "Plasma Tunnel"

    def motion(self, t, a):
        return dict(zoom=1.03 + 0.02 * a.bass, rot=0.015, ripple=0.012, freq=6.0, decay=0.95, hue=(0.03, -0.02, 0.025))

    def shapes(self, p, w, h, t, a):
        cx, cy = w / 2, h / 2
        for i in range(10):
            ang = t * 0.6 + i / 10 * 6.2832
            r = min(w, h) * (0.12 + 0.18 * a.bars[(i * 5) % Audio.N])
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(hsv(i / 10 + t * 0.07, 0.75, 1.0, 190))
            p.drawEllipse(QPointF(cx + math.cos(ang) * r * 2, cy + math.sin(ang) * r * 1.3), r * 0.35, r * 0.2)
        g = QRadialGradient(QPointF(cx, cy), min(w, h) * (0.06 + 0.1 * a.bass))
        g.setColorAt(0, QColor(255, 255, 255, 255)); g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(cx, cy), min(w, h) * 0.2, min(w, h) * 0.2)


class VioletRibbons(MilkEffect):
    """Pink ribbons curling over deep purple, smeared into folds."""
    name = "Violet Ribbons"

    def motion(self, t, a):
        return dict(zoom=0.995 + 0.01 * a.bass, rot=0.008 * math.sin(t * 0.3), dx=0.004 * math.sin(t), ripple=0.03 + 0.03 * a.mid,
                    freq=3.5, decay=0.94, hue=(-0.004, -0.01, 0.006))

    def shapes(self, p, w, h, t, a):
        pts = a.wave(80)
        for k in range(5):
            poly = QPolygonF([QPointF(i / 79 * w, h * (0.35 + 0.08 * k) + (v + math.sin(i * 0.2 + t + k)) * h * 0.1)
                              for i, v in enumerate(pts)])
            p.setPen(QPen(QColor(255, 80 + 20 * k, 220, 210), 2)); p.drawPolyline(poly)


class CrimsonRift(MilkEffect):
    """A mirrored, segmented tunnel in hot pink and teal with a white core and branching veins."""
    name = "Crimson Rift"
    mirror = True

    def motion(self, t, a):
        return dict(zoom=1.025 + 0.025 * a.bass, rot=0.01 + (0.06 if a.beat else 0.0), ripple=0.02 + 0.02 * a.treb,
                    freq=7.0, decay=0.955, hue=(0.0, 0.004, -0.003))

    def shapes(self, p, w, h, t, a):
        cx, cy = w / 2, h / 2
        n = 14
        for i in range(n):                                       # pink wedges of a ring that the zoom pulls outward
            v = a.bars[(i * 4) % Audio.N]
            r0 = min(w, h) * (0.08 + 0.05 * v)
            r1 = r0 + min(w, h) * (0.05 + 0.1 * v)
            a0 = t * 0.5 + i / n * 6.2832
            a1 = a0 + 6.2832 / n * 0.62
            path = QPolygonF([QPointF(cx + math.cos(a) * r, cy + math.sin(a) * r)
                              for a, r in ((a0, r0), (a1, r0), (a1, r1), (a0, r1))])
            p.setPen(QPen(QColor(255, 120, 200, 220), 1.5)); p.setBrush(QColor(235, 20, 120, 210)); p.drawPolygon(path)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for _ in range(3 + (4 if a.beat else 0)):                # teal veins branching from the centre
            ang = random.uniform(0, 6.2832); r = random.uniform(0.1, 0.35) * min(w, h)
            x, y = cx + math.cos(ang) * r, cy + math.sin(ang) * r
            p.setPen(QPen(QColor(60, 200, 190, 200), random.uniform(1, 3)))
            p.drawLine(QPointF(cx, cy), QPointF(x, y))
        g = QRadialGradient(QPointF(cx, cy), min(w, h) * (0.07 + 0.08 * a.bass))
        g.setColorAt(0, QColor(255, 255, 255, 255)); g.setColorAt(1, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(g)); p.drawEllipse(QPointF(cx, cy), min(w, h) * 0.16, min(w, h) * 0.16)


class FlameSpectrum(MilkEffect):
    """Spectrum bars at the bottom whose light rises and flickers away like flames."""
    name = "Flame Spectrum"

    def motion(self, t, a):
        return dict(zoom=1.0, dy=0.035 + 0.02 * a.level, ripple=0.006 + 0.01 * a.treb, freq=14, decay=0.9,
                    hue=(0.0, -0.03, -0.08))

    def shapes(self, p, w, h, t, a):
        n = Audio.N; bw = w / n
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(n):
            v = a.bars[i]
            if v < 0.03:
                continue
            bh = v * h * 0.35
            p.setBrush(QColor(255, int(150 + 100 * v), int(40 * v), 255))
            p.drawRect(QRectF(i * bw, h - bh, bw - 1, bh))


class MorphShapes(MilkEffect):
    """Outlines that bend between circle, star and flower with the music, leaving melting trails."""
    name = "Morph Shapes"

    def motion(self, t, a):
        return dict(zoom=1.02 + 0.03 * a.bass, rot=0.01 * math.sin(t * 0.3), decay=0.92, ripple=0.01, freq=5,
                    hue=(0.015, 0.0, 0.0))

    def shapes(self, p, w, h, t, a):
        cx, cy, R = w / 2, h / 2, min(w, h) * 0.3
        petals = 3 + int(t / 6) % 5
        morph = 0.5 + 0.5 * math.sin(t * 0.7)
        pts = []
        for k in range(120):
            ang = k / 120 * 6.2832
            r = R * (1 + morph * 0.45 * math.sin(petals * ang + t) + 0.4 * a.bars[k % Audio.N])
            pts.append(QPointF(cx + math.cos(ang + t * 0.2) * r, cy + math.sin(ang + t * 0.2) * r))
        p.setPen(QPen(hsv(t * 0.05, 0.85, 1.0, 230), 2 + 3 * a.level)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF(pts))


MILK = [TunnelVision, SpiralGalaxy, LiquidGold, NeonRain, KaleidoPulse, DeepSea, Fireworks, EchoChamber,
        NeonFlow, PlasmaTunnel, VioletRibbons, CrimsonRift, FlameSpectrum, MorphShapes]
QUALITY = {"low": 320, "medium": 480, "high": 720}


# ======================================================================================= imported MilkDrop presets
class MilkPreset(MilkEffect):
    """A .milk preset: imported (View → Visualizer → Import MilkDrop Presets) or from a downloaded preset pack."""
    path = ""
    folder = ""

    def __init__(self):
        self._player = None

    def paint_into(self, fb, a):
        if self._player is None:
            from . import milkpreset
            self._player = milkpreset.Player(milkpreset.load(self.path))
        self._player.render(fb, a, a.t)

    def display_image(self, fb):
        return self._player.display(fb) if self._player is not None else fb.image


_PRESET_CLASSES: dict = {}


def preset_dir():
    from .config import data_dir
    return data_dir() / "presets"


def preset_classes():
    """One effect class per preset file in the presets folder and its sub-folders (downloaded packs), named after
    the file and kept between calls. `folder` is the sub-folder it came from ("" = imported one by one)."""
    d = preset_dir()
    if np is None or not d.is_dir():
        return []
    taken = {c.name.lower() for c in MILK + CLASSIC}
    out = []
    paths = sorted((q for q in d.rglob("*.milk") if not any(part.startswith(".") for part in q.relative_to(d).parts)),
                   key=lambda q: (len(q.relative_to(d).parts) > 1, str(q.relative_to(d)).lower()))
    for path in paths:
        try:
            key = (str(path), path.stat().st_mtime)
        except OSError:
            continue
        cls = _PRESET_CLASSES.get(key)
        folder = str(path.parent.relative_to(d)) if path.parent != d else ""
        if cls is None:
            cls = type("Preset_" + str(len(_PRESET_CLASSES)), (MilkPreset,), {"path": str(path), "folder": folder})
            _PRESET_CLASSES[key] = cls
        name = path.stem
        if name.lower() in taken:                       # the same name twice (another pack, a built-in effect)
            name = f"{path.stem} ({folder.split('/')[0] if folder else 'preset'})"
            n = 2
            while name.lower() in taken:
                name = f"{path.stem} ({n})"; n += 1
        cls.name = name
        taken.add(name.lower())
        out.append(cls)
    return out


def effect_classes(with_numpy=None):
    with_numpy = np is not None if with_numpy is None else with_numpy
    return MILK + CLASSIC + preset_classes() if with_numpy else list(CLASSIC)
