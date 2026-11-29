"""View → Add Panel copies, effects in the visualizer panel, links that jump through the library."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import math
import random

from PyQt6.QtWidgets import QApplication

from hivefi.ui import anim
from hivefi.ui.visualizer import VisualizerPanel
from tests.test_gui import win, wait  # noqa: F401  (fixture)

app = QApplication.instance() or QApplication([])


def test_visualizer_panel_shows_fullscreen_effects():
    for style in ("fx:LED Equalizer", "fx:Tunnel Vision"):
        v = VisualizerPanel(style); v.resize(320, 160); v.show()
        blank = v.grab().toImage()
        for k in range(20):
            v.feed([-20 - 50 * (i / 512) + random.uniform(-6, 6) + 8 * math.sin(k / 3 + i / 30) for i in range(512)],
                   {"rms": [-12, -12], "peak": [-4, -4]})
            wait(35)
        assert v.style_name == style and v.grab().toImage() != blank
        v.close()
    assert VisualizerPanel("fx:No Such Effect").style_name == "bars"       # an unknown saved effect falls back


def test_extra_panels_add_restore_remove(win):
    w = win
    a = w.add_panel("vis"); b = w.add_panel("vis"); n = w.add_panel("np")
    assert [e["dock"].windowTitle() for e in w._extras] == ["Visualizer 2", "Visualizer 3", "Now Playing 2"]
    a["widget"].styleChanged.emit("radial"); b["widget"].styleChanged.emit("fx:Spectrum Terrain")
    assert a["widget"].style_name == "radial" and b["widget"].style_name == "fx:Spectrum Terrain"
    assert {d.objectName() for d in w._all_docks()} >= {"dock_extra_vis_2", "dock_extra_vis_3", "dock_extra_np_2"}
    assert len(w._views("vis")) == 3 and len(w._views("np")) == 2
    saved = [dict(c) for c in w.cfg.extra_panels]
    assert [c["style"] for c in saved if c["kind"] == "vis"] == ["radial", "fx:Spectrum Terrain"]
    # a new window built from the same settings brings the copies back with their own effects
    w._extras = []
    w._build_extras()
    assert [e["widget"].style_name for e in w._extras if e["conf"]["kind"] == "vis"] == ["radial", "fx:Spectrum Terrain"]
    w.remove_panel("dock_extra_vis_2")
    assert "dock_extra_vis_2" not in {c["id"] for c in w.cfg.extra_panels}
    assert len(w._views("vis")) == 2


def test_go_to_links_and_back(win):
    w = win
    t = next(x for x in w._tracks() if x.get("album"))
    w._np_navigate("album_artist", t)
    wait(100)
    aa = t.get("_aa") or t.get("album_artist") or t.get("artist")
    assert w.model.artist == aa
    w._nav_go(-1); wait(100)
    assert w.model.artist != aa or w.model.artist is None


def test_animations_can_be_switched_off(win):
    anim.ENABLED[0] = False
    assert anim.fade_in(win.top_stack) is None
    anim.ENABLED[0] = True
    assert anim.fade_in(win.top_stack) is not None


def test_reorganised_menus_keep_saved_shortcuts(win):
    w = win
    w.cfg.shortcuts = {"File ▸ Preferences…": "Ctrl+Alt+K", "View ▸ Visualizer Style ▸ Fullscreen Visualizer": "F9"}
    w.apply_shortcuts()
    reg = w.shortcut_actions
    assert reg["Edit ▸ Preferences…"].shortcut().toString() == "Ctrl+Alt+K"
    assert reg["View ▸ Visualizer ▸ Full Screen"].shortcut().toString() == "F9"
    assert set(w.cfg.shortcuts) == {"Edit ▸ Preferences…", "View ▸ Visualizer ▸ Full Screen"}
    w.apply_shortcuts({})
    texts = [a.text() for a in w.menuBar().actions()]
    assert texts == ["&File", "&Edit", "&Playback", "&View", "&Tools", "&Help"]
