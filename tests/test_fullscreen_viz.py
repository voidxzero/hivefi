"""The visualizer: effects, beat detection, feedback warp, keys, full screen (the same widget) and integration."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import random
import time

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from hivefi import audio, vizfx
from hivefi.config import Config
from tests.test_gui import win, wait  # noqa: F401  (fixture)

app = QApplication.instance() or QApplication([])
np = vizfx.np


def loud(a, level=-20.0, t=0.033):
    a.feed([random.uniform(-60, -10) for _ in range(512)], {"rms": [level, level], "peak": [-5, -5]})
    a.update(t)


def test_audio_bands_and_beat_detection():
    a = vizfx.Audio()
    for _ in range(40):                                   # silence: nothing moves, no beats
        a.feed([-80.0] * 512, {"rms": [-80, -80], "peak": [-80, -80]}); a.update(0.033)
    assert a.bass < 0.02 and not a.beat and a.beat_count == 0
    beats = 0
    for i in range(120):                                  # a kick drum every 15 frames (~0.5 s)
        mags = [-80.0] * 512
        if i % 15 == 0:
            for k in range(0, 30):
                mags[k] = -8.0
        a.feed(mags, {"rms": [-15, -15], "peak": [-5, -5]}); a.update(0.033)
        beats += a.beat
    assert 5 <= beats <= 9                                # one per kick, not one per frame
    assert a.level > 0.5
    for _ in range(60):                                   # no data for a while: relaxes to silence
        a.update(0.033)
    assert a.bass < 0.05 and a.level < 0.1
    assert len(a.wave(50)) == 50 and all(-1 <= v <= 1 for v in a.wave(50))


@pytest.mark.skipif(np is None, reason="numpy needed")
def test_feedback_warp_geometry():
    fb = vizfx.Feedback(64, 48)
    cx, cy = 31, 23
    fb.buf[cy, cx + 10, :3] = 200                         # one bright dot right of the centre
    fb.warp(zoom=2.0, decay=1.0)                          # zoom > 1 grows the picture outward
    ys, xs = np.nonzero(fb.buf[..., 0])
    assert len(xs) and abs(xs.mean() - (cx + 20)) <= 2 and abs(ys.mean() - cy) <= 2
    fb.clear(); fb.buf[cy, cx + 10, :3] = 200
    fb.warp(zoom=1.0, decay=0.5)                          # decay halves the brightness, nothing moves
    assert fb.buf[cy, cx + 10, 0] == 100
    fb.clear(); fb.buf[cy, cx + 10, :3] = 200
    fb.warp(rot=3.14159, decay=1.0)                       # a half turn puts it on the other side of the centre
    ys, xs = np.nonzero(fb.buf[..., 0])
    assert abs(xs.mean() - (cx - 10)) <= 2
    fb.clear(); fb.buf[cy, cx + 10, :3] = 200
    fb.warp(mirror=True, decay=1.0)
    ys, xs = np.nonzero(fb.buf[..., 0])
    assert len(set(xs.tolist())) >= 2                     # mirrored: the dot appears on both sides
    fb.clear(); fb.buf[10:20, 10:20, :3] = 255
    fb.warp(decay=0.0); assert fb.buf[..., :3].max() == 0


@pytest.mark.parametrize("cls", vizfx.effect_classes())
def test_every_effect_draws_and_stays_fast(cls):
    a = vizfx.Audio()
    e = cls()
    img = QImage(640, 360, QImage.Format.Format_RGB32); img.fill(0)
    fb = vizfx.Feedback(320, 180) if e.family == "milkdrop" else None
    blank = img.copy(); times = []
    for _ in range(45):
        loud(a)
        t0 = time.perf_counter()
        if fb:
            e.paint_into(fb, a)
            p = QPainter(img); p.drawImage(img.rect(), fb.image); p.end()
        else:
            img.fill(0); p = QPainter(img); p.setRenderHint(QPainter.RenderHint.Antialiasing); e.paint(p, 640, 360, a); p.end()
        times.append(time.perf_counter() - t0)
    assert img != blank, e.name                           # it drew something
    assert sorted(times)[len(times) // 2] < 0.08, (e.name, times)         # median frame well under 80 ms
    for _ in range(80):                                   # and silence does not crash or leave the screen full
        a.feed([-80.0] * 512, {"rms": [-80, -80], "peak": [-80, -80]}); a.update(0.033)
        if fb:
            e.paint_into(fb, a)
        else:
            img.fill(0); p = QPainter(img); e.paint(p, 640, 360, a); p.end()


def test_effect_names_and_families():
    classes = vizfx.effect_classes()
    names = [c.name for c in classes]
    assert len(names) == len(set(names)) and {"Bars", "Scope", "Ambience", "Battery", "Particles", "Spikes",
                                              "Starfield"} <= set(names)
    if np is not None:
        assert len([c for c in classes if c.family == "milkdrop"]) >= 8 and "Tunnel Vision" in names
    assert [c.name for c in vizfx.effect_classes(with_numpy=False)] == [c.name for c in vizfx.CLASSIC]


def test_hostile_numbers_never_reach_the_painters():
    """NaN / infinite / absurd values from the analysers or a zero-sized window used to raise inside the effects."""
    nan, inf = float("nan"), float("inf")
    a = vizfx.Audio()
    a.feed([nan, inf, -inf] * 170 + [0.0, 1e30], {"rms": [nan, inf], "peak": [nan, nan]}); a.update(nan)
    assert all(0.0 <= v <= 1.0 for v in a.raw) and 0.0 <= a.level <= 1.0 and a.dt == 0.033
    for dt in (nan, inf, -5.0, 1e9, 0.0):
        a.update(dt); assert 0.0 <= a.dt <= 0.25 and a.t == a.t and abs(a.t) < 1e6
    assert vizfx.hsv(nan, nan, nan, nan).isValid() and vizfx.hsv(inf, -inf, inf, inf).alpha() == 255
    assert vizfx.hsv(0.5, 0.5, 0.5, -20).alpha() == 0 and vizfx.hsv(0.5, 0.5, 0.5, 9999).alpha() == 255
    img = QImage(64, 64, QImage.Format.Format_RGB32)
    for cls in vizfx.CLASSIC:
        for w, h in ((0, 0), (1, 1), (200, 0), (0, 100), (320, 180)):
            e = cls()
            for beat in (False, True):
                a.beat = beat
                p = QPainter(img)
                try:
                    e.paint(p, w, h, a); e.paint(p, w, h, a)
                finally:
                    p.end()


@pytest.mark.skipif(np is None, reason="numpy needed")
def test_feedback_buffer_is_the_images_own_memory():
    """Painting with QPainter and warping with numpy must act on the same pixels (a copy broke the feedback loop)."""
    from PyQt6.QtGui import QColor
    fb = vizfx.Feedback(64, 48)
    p = QPainter(fb.image); p.fillRect(40, 23, 2, 2, QColor(200, 100, 50)); p.end()
    assert tuple(fb.buf[23, 40][:3]) == (50, 100, 200)                                 # numpy sees what QPainter drew (BGR)
    fb.warp(zoom=2.0, decay=1.0)
    assert fb.image.pixelColor(40, 23).name() == "#000000"                             # the drawn dot moved away ...
    assert fb.image.pixelColor(50, 23).name() == "#c86432"                             # ... and the image shows where it went
    fb.clear(); assert fb.image.pixelColor(50, 23).name() == "#000000"
    p = QPainter(fb.image); p.fillRect(0, 0, 5, 5, QColor(255, 255, 255)); p.end()
    for _ in range(3):
        fb.warp(decay=0.5)
    assert fb.image.pixelColor(2, 2).red() in (31, 32)                                  # three halvings of 255
    assert fb.image.pixelColor(2, 2).alpha() == 255


@pytest.mark.skipif(np is None, reason="numpy needed")
def test_feedback_effects_really_feed_back(tmp_path):
    """A shape drawn once leaves a trail that keeps moving (zoom) and fading after the music stops."""
    a = vizfx.Audio()
    e = vizfx.TunnelVision(); fb = vizfx.Feedback(160, 90)
    for _ in range(20):
        a.feed([-10.0] * 512, {"rms": [-10, -10], "peak": [-3, -3]}); a.update(0.033); e.paint_into(fb, a)
    lit = int((fb.buf[..., :3].max(axis=2) > 20).sum())
    assert lit > 500
    for _ in range(3):                                   # silence: nothing new is drawn, the old picture keeps warping
        a.update(0.033)                                  # (no data arrives, so the bars relax)
    before = fb.buf[..., :3].copy()
    fb.warp(**e.motion(a.t, a))
    assert not np.array_equal(before, fb.buf[..., :3])   # it moved
    for _ in range(80):
        a.update(0.033); fb.warp(**e.motion(a.t, a))
    assert fb.buf[..., :3].max() < 25                    # and faded away


@pytest.mark.skipif(np is None, reason="numpy needed")
def test_warp_works_on_the_image_itself_and_keeps_it_opaque():
    fb = vizfx.Feedback(64, 36)
    p = QPainter(fb.image); p.fillRect(20, 10, 8, 8, QColor(255, 128, 0)); p.end()
    before = fb.image.pixelColor(24, 14)
    fb.warp(zoom=1.0, decay=0.5)                               # identity warp, half brightness
    after = fb.image.pixelColor(24, 14)                        # read through Qt: numpy must have written the image
    assert (after.red(), after.green()) == (before.red() // 2, before.green() // 2)
    fb.warp(zoom=1.05, rot=0.1, ripple=0.03, hue=(0.03, -0.01, 0.02), mirror=True)
    assert (fb.buf[..., 3] == 255).all()
    m = fb.buf[..., :3].astype(int)
    assert abs(m - m[:, ::-1]).max() <= 1 and abs(m - m[::-1]).max() <= 1   # mirror: symmetric both ways


def test_panel_pauses_and_spectrogram_ring():
    from hivefi.ui.visualizer import VisualizerPanel
    v = VisualizerPanel(style="spectrogram", bars=32); v.resize(200, 100); v.show()
    assert v._timer.isActive()
    v.set_paused(True); assert not v._timer.isActive()
    v.set_paused(False); assert v._timer.isActive()
    for _ in range(150):                                       # more columns than the width: the ring wraps
        v.feed([-20.0] * 512, {"rms": [-20, -20], "peak": [-6, -6]}); v._tick()
    assert 0 <= v._spectro_x < 200 and v._spectro_x % 2 == 0
    img = v.grab().toImage()
    assert img.pixelColor(100, 50).value() > 0                 # filled across, no black seam in the middle
    v.close()


def _panel(style="bars", size=(400, 300)):
    from hivefi.ui.visualizer import VisualizerPanel
    v = VisualizerPanel(style)
    v.styleChanged.connect(v.set_style)                        # (the window does this: it also saves the choice)
    v.resize(*size); v.show(); wait(50)
    return v


def test_keys_step_styles_and_auto_cycles():
    v = _panel()
    styles = v.styles()
    assert styles[:6] == ["bars", "mirror", "line", "radial", "spectrogram", "vu"] and "auto" in styles
    QTest.keyClick(v, Qt.Key.Key_Right); assert v.style_name == "mirror"
    QTest.keyClick(v, Qt.Key.Key_Left); QTest.keyClick(v, Qt.Key.Key_Left); assert v.style_name == styles[-1]
    QTest.keyClick(v, Qt.Key.Key_Space); assert v.style_name == "auto"
    v.cycle = 5; seen = set()
    for _ in range(len(vizfx.effect_classes())):
        loud(v._fx_audio or vizfx.Audio()); v._since_switch = 6; v.grab(); seen.add(v.effect_name)
    assert len(seen) >= len(vizfx.effect_classes()) - 1                # a shuffled round: each effect gets a turn
    shown = v.effect_name
    QTest.keyClick(v, Qt.Key.Key_Space); assert v.style_name == "fx:" + shown   # Space again: stay on this one
    QTest.keyClick(v, Qt.Key.Key_O); assert v.overlay
    v.set_track({"artist": "A", "title": "T"}); assert v.track_text == "A – T"
    v.close()


def test_fullscreen_is_the_same_widget_and_comes_back():
    from PyQt6.QtWidgets import QDockWidget, QMainWindow
    mw = QMainWindow(); dock = QDockWidget("Vis", mw); mw.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    v = _panel("fx:Scope", (300, 200)); dock.setWidget(v); mw.resize(800, 600); mw.show(); wait(100)
    changed = []; v.fullscreenChanged.connect(changed.append)
    QTest.keyClick(v, Qt.Key.Key_F); wait(100)
    assert v.is_fullscreen and v.isWindow() and v.isVisible() and v.style_name == "fx:Scope" and changed == [True]
    assert dock.widget() is not v and "full screen" in dock.widget().text()      # a note holds its place
    v._cursor_at -= 5; v._tick(); assert v.cursor().shape() == Qt.CursorShape.BlankCursor
    v.close(); wait(50)                                          # Alt+F4 / close: back in the dock, not gone
    assert not v.is_fullscreen and dock.widget() is v and not v.isWindow() and changed == [True, False]
    QTest.mouseDClick(v, Qt.MouseButton.LeftButton); wait(50); assert v.is_fullscreen
    QTest.keyClick(v, Qt.Key.Key_Escape); wait(50); assert not v.is_fullscreen and dock.widget() is v
    mw.close()


def test_big_soft_effects_render_through_a_smaller_buffer():
    v = _panel("fx:Scope", (1600, 900))
    for _ in range(5):
        loud(v._fx_audio or vizfx.Audio()); img = v.grab().toImage()
    assert v._soft is not None and v._soft.width() == 960 and not v.broken
    assert any(img.pixelColor(x, y).value() > 60 for x in range(0, 1600, 40) for y in range(0, 900, 20))
    v.close()


@pytest.mark.skipif(np is None, reason="numpy needed")
def test_switching_effect_starts_clean():
    v = _panel("fx:Tunnel Vision", (640, 360))
    def run(frames=40):
        for _ in range(frames):
            if v._fx_audio is not None:
                v._fx_audio.feed([-12.0] * 512, {"rms": [-12, -12], "peak": [-3, -3]})
            v.grab()
    run(); assert v._fx_fb is not None and v._fx_fb.buf[..., :3].max() > 40
    v.set_style("fx:Spiral Galaxy"); assert v._fx is None and v._fx_fb is None           # a fresh effect and buffer
    v.set_style("fx:Particles"); run(); assert v._fx.ps
    v.set_style("fx:Particles"); assert v._fx is None                                  # chosen again: starts over
    v.close()


def test_a_broken_effect_cannot_take_the_program_down(capsys, monkeypatch):
    v = _panel("fx:Battery"); failed = []
    v.effectFailed.connect(lambda n, m: failed.append((n, m)))
    def boom(*a, **k):
        raise ZeroDivisionError("division by zero")
    monkeypatch.setattr(vizfx.effect_classes()[[c.name for c in vizfx.effect_classes()].index("Battery")], "paint", boom)
    v.grab()                                                   # used to abort the whole application
    assert failed and failed[0][0] == "Battery" and "ZeroDivisionError" in failed[0][1]
    assert "Battery" in v.broken and v.style_name != "fx:Battery"
    assert "ZeroDivisionError" in capsys.readouterr().err
    n = len(failed)
    for _ in range(5):
        v.grab()
    assert len(failed) == n
    v.set_style("auto"); v.cycle = 5; seen = set()
    for _ in range(3 * len(vizfx.effect_classes())):
        v._since_switch = 6; v.grab(); seen.add(v.effect_name)
    assert "Battery" not in seen and len(seen) >= 3
    v.close()


@pytest.mark.parametrize("name", [c.name for c in vizfx.effect_classes()])
def test_every_effect_paints_in_the_panel(name):
    v = _panel("fx:" + name, (400, 300)); failed = []
    v.effectFailed.connect(lambda n, m: failed.append((n, m)))
    for _ in range(6):
        if v._fx_audio is not None:
            loud(v._fx_audio)
        v.grab()
    assert v.style_name == "fx:" + name and not failed
    v.close()


def test_integration_with_the_window(win):
    w = win
    w.dock_vis.show(); wait(100)
    w._set_vis_style("fx:Scope")
    fs = w.open_fullscreen_vis(); wait(200)
    assert fs is w.vis and fs.is_fullscreen and w.cfg.vis_active and fs.style_name == "fx:Scope"   # the same thing
    w.player.mp.visData.emit([-20.0] * 512, {"rms": [-12, -12], "peak": [-3, -3]}); wait(100)
    assert fs._fx_audio is not None and max(fs._fx_audio.raw) > 0.5
    assert w.open_fullscreen_vis() is None and not fs.is_fullscreen and w.dock_vis.widget() is fs   # F8 again: back
    # the Visualizer tab is the same widget too, with the same settings, and it is what F8 takes full screen
    w._open_page("visualizer"); wait(200)
    page = w._vis_page_panel()
    assert page is not None and page.style_name == "fx:Scope"
    w._set_vis_style("radial"); assert page.style_name == "radial" and w.vis.style_name == "radial"
    page.styleChanged.emit("mirror"); assert w.cfg.vis_style == "mirror" and w.vis.style_name == "mirror"
    fs = w.open_fullscreen_vis(); wait(100)
    assert fs is page and page.is_fullscreen and not w.vis._timer.isActive()            # the others pause
    fs.exit_fullscreen(); wait(100); assert not page.is_fullscreen and page.isVisible()
    w._set_vis_motion(cycle=60, quality="high"); assert page.cycle == 60 and w.vis.quality == "high"
    # View → Visualizer → Style lists the styles, Auto, the effects
    from PyQt6.QtWidgets import QMenu
    m = QMenu(); w._fill_vis_style_menu(m)
    texts = [a.text() for a in m.actions()]
    assert "Spectrum bars" in texts and any(t.startswith("Auto") for t in texts)
    classic = next(a.menu() for a in m.actions() if a.text().startswith("Classic Effects"))
    assert "Scope" in [a.text() for a in classic.actions()]
    assert next(a for a in m.actions() if a.text().startswith("Feedback Effects"))
    # it refuses politely when the analysers are not available
    w.cfg.bit_perfect = True
    assert w.open_fullscreen_vis() is None and "GStreamer" in w.statusBar().currentMessage()
    w.cfg.bit_perfect = False
