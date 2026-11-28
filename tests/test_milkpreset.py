"""MilkDrop preset player: the expression language, parsing, rendering and importing."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import math
import random

import pytest
from PyQt6.QtWidgets import QApplication

np = pytest.importorskip("numpy")
from hivefi import milkpreset, vizfx  # noqa: E402
from tests.test_gui import win, wait  # noqa: F401,E402  (fixture)

app = QApplication.instance() or QApplication([])

PRESET = """[preset00]
fDecay=0.95
zoom=1.03
nWaveMode=2
fWaveAlpha=0.8
wave_r=1
per_frame_init_1=n = 10;
per_frame_1=n = n + 1;
per_frame_2=q1 = n;
per_frame_3=rot = 0.02*sin(time);
per_pixel_1=zoom = zoom + 0.02*sin(rad*6 + time);
wavecode_0_enabled=1
wavecode_0_samples=64
wave_0_per_point1=x = sample; y = 0.5 + value1;
shapecode_0_enabled=1
shapecode_0_sides=5
shapecode_0_rad=0.1
shape_0_per_frame1=x = 0.5 + 0.2*sin(time);
comp_1=`shader_body { ret = 0; }
"""


def music(a, k):
    a.feed([-20 - 50 * (i / 512) ** 0.6 + random.uniform(-6, 6) + 8 * math.sin(k / 4 + i / 30) for i in range(512)],
           {"rms": [-12, -12], "peak": [-4, -4]})
    a.update(0.033)


def test_expression_language():
    f = milkpreset.compile_code(["a = above(2, 1) + below(2, 1)*10; b = if(equal(a, 1), 5, 6);",
                                 "c = 7 % 3; d = 1/0; e = sqr(3) + pow(2, 3); g += 2; h = -sin(0) + abs(-4);",
                                 "k = (1; 2) + bor(0, 1) + band(1, 0) + bnot(0); m = 3 > 2; nn = 2 == 2"])
    V = milkpreset.Vars(); f(V)
    assert (V["a"], V["b"], V["c"], V["d"], V["e"], V["g"], V["h"]) == (1.0, 5.0, 1.0, 0.0, 17.0, 2.0, 4.0)
    assert V["k"] == 4.0 and V["m"] == 1.0 and V["nn"] == 1.0 and V["unset"] == 0.0
    g = milkpreset.compile_code(["zoom = zoom + rad"])           # per-pixel code runs on whole arrays
    P = milkpreset.Vars(zoom=1.0, rad=np.linspace(0, 1, 5)); g(P)
    assert np.allclose(P["zoom"], np.linspace(1, 2, 5))
    with pytest.raises(milkpreset.ExprError):
        milkpreset.compile_code(["a = nosuchfunction(1)"])


def test_parse_render_and_persistent_variables():
    pr = milkpreset.Preset(PRESET, "test")
    assert not pr.errors and pr.has_shaders
    assert pr.values["decay"] == 0.95 and pr.values["wave_mode"] == 2 and set(pr.code) == {"per_frame_init", "per_frame", "per_pixel"}
    assert 0 in pr.waves and 0 in pr.shapes
    pl = milkpreset.Player(pr); fb = vizfx.Feedback(160, 90); a = vizfx.Audio()
    for k in range(20):
        music(a, k); pl.render(fb, a, a.t)
    assert pl.carry["n"] == 30 and pl.q[0] == 30                 # per_frame_init once, then +1 a frame
    assert fb.buf[..., :3].max() > 0                             # it drew something


def test_broken_preset_does_not_raise():
    pr = milkpreset.Preset("zoom=abc\nper_frame_1=a = = 3;\nper_pixel_1=zoom = log(0) + sqrt(-1)/0;\n", "bad")
    assert pr.errors                                             # the bad line is reported, the rest still runs
    pl = milkpreset.Player(pr); fb = vizfx.Feedback(64, 36); a = vizfx.Audio()
    for k in range(5):
        music(a, k); pl.render(fb, a, a.t)


def test_import_presets_makes_effects(win, tmp_path):
    good = tmp_path / "My Bloom.milk"; good.write_text(PRESET)
    bad = tmp_path / "broken.milk"; bad.write_bytes(b"per_frame_1=a = (;\n")
    ok, shaders, failed = win.import_presets([str(good), str(bad)], quiet=True)
    assert ok == 1 and shaders == 1 and [n for n, _ in failed] == ["broken.milk"]
    names = [c.name for c in vizfx.effect_classes()]
    assert "My Bloom" in names and len(names) == len(set(names))
    cls = next(c for c in vizfx.effect_classes() if c.name == "My Bloom")
    e = cls(); fb = vizfx.Feedback(96, 54); a = vizfx.Audio()
    for k in range(5):
        music(a, k); e.paint_into(fb, a)
    assert fb.buf[..., :3].max() > 0
