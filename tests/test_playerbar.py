"""The customizable player bar: order of the controls, album art, position, the status line beside it, resizing."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from hivefi.ui import playerbar
from tests.test_gui import wait, win  # noqa: F401 - the shared window fixture


def test_settings_are_cleaned():
    s = playerbar.settings({"position": "sideways", "items": ["play", "bogus", "play", "spacer", "spacer"],
                            "height": 5, "status": 0})
    assert s["position"] == "bottom" and s["items"] == ["play", "spacer", "spacer"]
    assert s["height"] == playerbar.H_MIN and s["status"] is False
    assert playerbar.settings(None)["items"] == playerbar.DEFAULT_ITEMS
    assert playerbar.settings({"height": 999})["height"] == playerbar.H_MAX
    assert playerbar.settings({"height": 0})["height"] == 0


def _x(w, part):
    return w.player_bar.parts[part].mapTo(w.player_bar, QPoint(0, 0)).x()


def test_order_status_line_and_position(win):
    w = win
    w.show(); wait(200)
    bar, sb = w.player_bar, w.statusBar()
    assert sb.parent() is not None and sb.isAncestorOf(sb) and bar.isAncestorOf(sb)   # the status line is in the bar
    assert not hasattr(w, "btn_edit")                                                  # no Edit layout button
    assert sb.mapTo(bar, QPoint(0, 0)).y() < bar.row.mapTo(bar, QPoint(0, 0)).y()       # above the controls
    w.set_player_bar({"items": ["art", "nowplaying", "spacer", "next", "play", "prev", "volume", "heart"]}); wait(100)
    assert bar.shown == ["art", "nowplaying", "spacer", "next", "play", "prev", "volume", "heart"]
    assert _x(w, "next") < _x(w, "play") < _x(w, "prev") < _x(w, "volume")              # in the order given
    assert not w.seek.isVisible() and w.pb_art.isVisible() and w.pb_now.isVisible()
    t = w.db.all_tracks("local")[0]
    w.player.play_list([t], 0); wait(600)
    assert w.pb_now.title == t["title"]
    # at the top: above the tabs, status line under the controls; and back
    w.set_player_bar({**w.player_bar_settings(), "position": "top"}); wait(200)
    assert w.toolBarArea(w.tb_player) == Qt.ToolBarArea.TopToolBarArea
    assert w.tb_player.geometry().bottom() <= w.tab_bar.mapTo(w, QPoint(0, 0)).y()
    assert sb.mapTo(bar, QPoint(0, 0)).y() > bar.row.mapTo(bar, QPoint(0, 0)).y()
    w.set_player_bar({**w.player_bar_settings(), "position": "bottom", "status": False}); wait(200)
    assert w.toolBarArea(w.tb_player) == Qt.ToolBarArea.BottomToolBarArea and not sb.isVisible()
    assert w.cfg.player_bar["status"] is False
    # Edit Mode never makes the player bar draggable, and a built-in layout keeps it where it was set
    w._set_edit_mode(True); assert not w.tb_player.isMovable(); w._set_edit_mode(False)
    w.set_player_bar({**w.player_bar_settings(), "position": "top"}); wait(100)
    w._apply_builtin_layout("Default"); wait(100)
    assert w.toolBarArea(w.tb_player) == Qt.ToolBarArea.TopToolBarArea


def _mouse(widget, kind, y, button=Qt.MouseButton.LeftButton):
    from PyQt6.QtWidgets import QApplication
    gp = QPointF(widget.mapToGlobal(QPoint(2, 2))) + QPointF(0, y)
    ev = QMouseEvent(kind, QPointF(2, 2 + y), gp, button, button if kind != QMouseEvent.Type.MouseButtonRelease
                     else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, ev)


def test_drag_the_edge_to_resize(win):
    w = win
    w.show(); wait(200)
    bar = w.player_bar
    w.set_player_bar({"items": ["art", "prev", "play", "next", "seek"]}); wait(100)
    h0 = bar.row.height()
    T = QMouseEvent.Type
    _mouse(bar.grip, T.MouseButtonPress, 0); _mouse(bar.grip, T.MouseMove, -40)      # at the bottom: drag up = taller
    wait(50)
    assert bar.row.height() == h0 + 40
    _mouse(bar.grip, T.MouseButtonRelease, -40); wait(50)
    assert w.cfg.player_bar["height"] == h0 + 40                                     # remembered
    assert w.pb_art.width() == playerbar.art_size(h0 + 40)                           # the cover grows with the bar
    _mouse(bar.grip, T.MouseButtonPress, 0); _mouse(bar.grip, T.MouseMove, 900); _mouse(bar.grip, T.MouseButtonRelease, 900)
    assert w.cfg.player_bar["height"] == playerbar.H_MIN                             # never smaller than that
    _mouse(bar.grip, T.MouseButtonDblClick, 0); wait(50)
    assert w.cfg.player_bar["height"] == 0 and w.pb_art.width() == playerbar.AUTO_ART


def test_customize_dialog_previews_and_cancel_restores(win):
    w = win
    before = w.player_bar_settings()
    dlg = playerbar.PlayerBarDialog(before, w.set_player_bar, w)
    assert dlg.items() == before["items"]
    dlg.avail.setCurrentRow(next(i for i in range(dlg.avail.count())
                                 if dlg.avail.item(i).data(Qt.ItemDataRole.UserRole) == "art"))
    dlg.used.setCurrentRow(-1); dlg._add()
    assert "art" in w.player_bar.shown                                   # shows in the window straight away
    dlg.used.setCurrentRow(dlg.items().index("art")); dlg._move(-1)
    assert w.player_bar.shown[-2:] == ["art", before["items"][-1]]
    dlg.pos.setCurrentIndex(1); dlg.h_spin.setValue(80)
    assert w.cfg.player_bar["position"] == "top" and w.cfg.player_bar["height"] == 80
    assert "art" not in [dlg.avail.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dlg.avail.count())]
    dlg.reject()
    assert w.player_bar_settings() == before and w.toolBarArea(w.tb_player) == Qt.ToolBarArea.BottomToolBarArea
    # defaults
    dlg = playerbar.PlayerBarDialog({"items": ["play"], "height": 90}, w.set_player_bar, w)
    from PyQt6.QtWidgets import QDialogButtonBox
    dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.RestoreDefaults).click()
    dlg.accept()
    assert w.player_bar_settings() == playerbar.settings({})


def test_right_click_menu_toggles_items(win):
    w = win
    w.set_player_bar({"items": list(playerbar.DEFAULT_ITEMS)})
    w._toggle_player_item("stop", True)
    items = w.player_bar_settings()["items"]
    assert items.index("play") < items.index("stop") < items.index("next")           # in its usual place
    w._toggle_player_item("seek", False)
    assert "seek" not in w.player_bar_settings()["items"]


def test_border_and_colour_settings_are_cleaned():
    s = playerbar.settings({"borders": True, "button_color": "#FFD166", "active_color": "nonsense", "bg_color": 3})
    assert s["borders"] == "on" and s["button_color"] == "#ffd166" and s["active_color"] == "" and s["bg_color"] == ""
    assert playerbar.settings({"borders": False})["borders"] == "off"
    assert playerbar.settings({})["borders"] == "skin"


def test_icons_take_the_player_bar_colours():
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication, QStyle
    from hivefi.ui import icons
    QApplication.instance() or QApplication([])
    colors = {}
    ic = icons.media_icon(QStyle.StandardPixmap.SP_MediaPlay, colors)
    tog = icons.toggle_icon("shuffle", colors)

    def tint(icon, state=QIcon.State.Off):
        img = icon.pixmap(QSize(24, 24), QIcon.Mode.Normal, state).toImage()
        px = [img.pixelColor(x, y) for x in range(24) for y in range(24)]
        return max(px, key=lambda c: c.alpha()).name()
    colors.update(icon="#ff0000", accent="#00ff00")                  # the shared dict recolours existing icons
    assert tint(ic) == "#ff0000" and tint(tog, QIcon.State.On) == "#00ff00" and tint(tog) == "#ff0000"
    colors.clear()
    from PyQt6.QtGui import QPalette
    assert tint(ic) == QApplication.palette().color(QPalette.ColorRole.ButtonText).name()   # back to the skin's


def test_borders_and_colours_in_the_window(win):
    w = win
    w.show(); wait(100)
    w.set_player_bar({"borders": "on", "button_color": "#ffd166", "bg_color": "#2b1d3a"}); wait(50)
    css = w.player_bar.row.styleSheet()
    assert "border: 1px solid #ffd166" in css and "background: #2b1d3a" in css and "color: #ffd166" in css
    assert w._pb_colors["icon"] == "#ffd166"
    assert w._pb_colors["accent"]                                     # no active colour: a readable accent is chosen
    from PyQt6.QtGui import QColor
    assert abs(QColor(w._pb_colors["accent"]).lightness() - QColor("#2b1d3a").lightness()) >= 90
    w.set_player_bar({**w.player_bar_settings(), "borders": "off"})
    assert "border: 0" in w.player_bar.row.styleSheet()
    w.set_player_bar({"borders": "skin"})
    assert w.player_bar.row.styleSheet() == "" and w._pb_colors == {}
    w.set_skin("Light"); assert w.player_bar.row.styleSheet() == ""          # a skin change keeps the bar's own look
    # the dialog: borders and colours preview live, Cancel restores
    dlg = playerbar.PlayerBarDialog(w.player_bar_settings(), w.set_player_bar, w)
    dlg.borders.setCurrentIndex(dlg.borders.findData("on")); dlg.set_color("active_color", "#06d6a0")
    assert w.cfg.player_bar["borders"] == "on" and w._pb_colors["accent"] == "#06d6a0"
    assert dlg.color_btns["active_color"].text() == "#06d6a0"
    dlg.set_color("active_color", ""); assert "accent" not in w._pb_colors
    dlg.reject()
    assert w.player_bar_settings()["borders"] == "skin"
