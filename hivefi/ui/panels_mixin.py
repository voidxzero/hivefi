"""Panel system of the main window: movable toolbars (controls / seek bar / volume / search / view mode),
visualizer + waveform seek bar, lock layout, named layouts, and the session that is restored on start."""
import json

from PyQt6.QtCore import QByteArray, QEvent, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QDockWidget, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
                             QPushButton, QSizePolicy, QSlider, QStyle, QTabBar, QToolBar, QToolButton, QVBoxLayout, QWidget)

from .. import session, waveform
from . import icons
from .seekbar import STYLES as SEEK_STYLES, SeekBar
from .visualizer import VisualizerPanel

BUILTIN_LAYOUTS = ("Default", "Minimal", "Now Playing focus", "Everything")
STATE_VERSION = 4          # bump when docks are added/removed: an older saved arrangement is then ignored


def _b64(ba: QByteArray) -> str:
    return bytes(ba.toBase64()).decode()


def _unb64(s: str) -> QByteArray:
    return QByteArray.fromBase64(s.encode())


def heart_style(on):
    """The heart in the player bar: a big glyph in a button with almost no padding (the button's own border and
    padding used to leave a tiny heart)."""
    return ("QToolButton#btn_heart { font-size: 22px; padding: 0px 3px; margin: 0px; border: 0; background: transparent;"
            + (" color: #e0202a;" if on else "") + " }"
            "QToolButton#btn_heart:hover { background: palette(midlight); border-radius: 4px; }")


class PanelsMixin:
    # ------------------------------------------------------------------ toolbars
    def _make_toolbar(self, title, name, area=Qt.ToolBarArea.TopToolBarArea):
        tb = QToolBar(title, self)
        tb.setObjectName(name); tb.setIconSize(QSize(24, 24))
        tb.setMovable(self.edit_mode)
        tb.setAllowedAreas(Qt.ToolBarArea.AllToolBarAreas)
        self.addToolBar(area, tb)
        self.toolbars.append(tb)
        return tb

    def _build_toolbars(self):
        S = QStyle.StandardPixmap
        self.toolbars: list[QToolBar] = []
        # --- the player bar's parts (arranged by PlayerBar, see _build_player_bar)
        self._pb_colors: dict = {}                        # the player bar's own icon colours (see set_player_bar)

        def action(sp, text, fn):
            a = QAction(self._pb_icon(sp), text, self); a.triggered.connect(lambda _c=False: fn()); return a
        self.act_prev = action(S.SP_MediaSkipBackward, "Previous", self.player.previous)
        self.act_play = action(S.SP_MediaPlay, "Play/Pause", self.player.toggle)
        self.act_stop = action(S.SP_MediaStop, "Stop", self.player.stop)
        self.act_next = action(S.SP_MediaSkipForward, "Next", self.player.next)
        self.btn_shuffle = QPushButton(); self.btn_shuffle.setObjectName("btn_shuffle"); self.btn_shuffle.setCheckable(True)
        self.btn_shuffle.setIcon(icons.toggle_icon("shuffle", self._pb_colors)); self.btn_shuffle.setIconSize(QSize(20, 20))
        self.btn_shuffle.setChecked(self.cfg.shuffle); self.btn_shuffle.toggled.connect(self._set_shuffle)
        self.btn_shuffle.toggled.connect(lambda on: self.btn_shuffle.setToolTip(f"Shuffle: {'on' if on else 'off'}"))
        self.btn_shuffle.setToolTip(f"Shuffle: {'on' if self.cfg.shuffle else 'off'}")
        self.btn_repeat = QPushButton(); self.btn_repeat.setObjectName("btn_repeat"); self.btn_repeat.setCheckable(True)
        self.btn_repeat.setIconSize(QSize(20, 20)); self.btn_repeat.clicked.connect(self._cycle_repeat)
        self._update_repeat_label()
        vol_icon = self.vol_icon = QLabel(); vol_icon.setToolTip("Mute / unmute")
        vol_icon.setCursor(Qt.CursorShape.PointingHandCursor)
        vol_icon.mousePressEvent = lambda e: e.button() == Qt.MouseButton.LeftButton and self._toggle_mute()
        self._unmute_to = 0
        self.vol = QSlider(Qt.Orientation.Horizontal); self.vol.setRange(0, 100); self.vol.setFixedWidth(110)
        self.vol.setValue(self.cfg.volume); self.vol.valueChanged.connect(self._set_volume)
        self.vol.valueChanged.connect(lambda _v: self._update_vol_icon())
        self._update_vol_icon()
        # --- search
        ts = self._make_toolbar("Search", "tb_search")
        self.search = QLineEdit(); self.search.setPlaceholderText("search"); self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(160); self.search.setMaximumWidth(320)
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        self._search_timer = QTimer(self, singleShot=True, interval=180,
                                    timeout=lambda: self._on_search(self.search.text()))
        ts.addWidget(self.search)
        # --- view mode
        tm = self._make_toolbar("View Mode", "tb_mode")
        self.mode_group = QActionGroup(self)
        self.act_browser = tm.addAction("Columns"); self.act_albums = tm.addAction("Albums")
        for act, mode in ((self.act_browser, "browser"), (self.act_albums, "albums")):
            act.setCheckable(True); self.mode_group.addAction(act)
            act.triggered.connect(lambda _c, m=mode: self._set_view_mode(m))
        tm.addSeparator()
        self.act_list_toggle = tm.addAction("Album and Tracks"); self.act_list_toggle.setCheckable(True)
        self.act_list_toggle.setToolTip("Show the track list grouped by album, with the cover")
        self.act_list_toggle.triggered.connect(lambda on: self._set_list_mode("albums" if on else "details"))
        self.lbl_pos = QLabel("0:00"); self.lbl_pos.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.seek = SeekBar(self.cfg.seek_style)
        self.seek.sliderMoved.connect(self.player.seek)
        self.lbl_dur = QLabel("0:00")
        self.lbl_sep = QLabel("/")
        self.btn_heart = QToolButton(); self.btn_heart.setObjectName("btn_heart"); self.btn_heart.setText("♡")
        self.btn_heart.setToolTip("Love / star the playing track"); self.btn_heart.setAutoRaise(True)
        self.btn_heart.setStyleSheet(heart_style(False))
        self.btn_heart.clicked.connect(self._heart_clicked)
        self._build_player_bar()
        self._wave_token = 0

    # ------------------------------------------------------------------ player bar
    def _build_player_bar(self):
        """MusicBee's player panel: the controls, in the order set in View → Customize Player Bar, in one full-width
        toolbar row with the status line on the side facing the library and a grip on that edge to resize it. Only its position (top / bottom) comes from
        the settings: it is not dragged around in Edit Mode like the other toolbars."""
        from .playerbar import ArtButton, NowText, PlayerBar

        def tool(act):
            b = QToolButton(); b.setDefaultAction(act); b.setAutoRaise(True); b.setIconSize(QSize(24, 24)); return b

        def pair(*ws):
            box = QWidget(); lay = QHBoxLayout(box); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
            for x in ws:
                lay.addWidget(x)
            return box
        self.pb_art = ArtButton(); self.pb_art.clicked.connect(lambda: self._np_navigate("album", self.player.current))
        self.pb_now = NowText(); self.pb_now.clicked.connect(lambda: self._np_navigate("album", self.player.current))
        self.pb_now.linkClicked.connect(lambda kind: self._np_navigate(kind, self.player.current))
        self.btn_eq = QToolButton(); self.btn_eq.setText("EQ"); self.btn_eq.setAutoRaise(True)
        self.btn_eq.setToolTip("Show the equalizer"); self.btn_eq.clicked.connect(lambda: self.show_equalizer())
        parts = {"art": self.pb_art, "nowplaying": self.pb_now, "prev": tool(self.act_prev), "play": tool(self.act_play),
                 "stop": tool(self.act_stop), "next": tool(self.act_next), "shuffle": self.btn_shuffle,
                 "repeat": self.btn_repeat, "volume": pair(self.vol_icon, self.vol), "seek": self.seek,
                 "time": pair(self.lbl_pos, self.lbl_sep, self.lbl_dur), "heart": self.btn_heart, "eq": self.btn_eq}
        sb = self.statusBar(); sb.setSizeGripEnabled(False)
        self.player_bar = PlayerBar(sb, parts)
        self.player_bar.contextRequested.connect(self._player_bar_menu)
        self.player_bar.heightChosen.connect(
            lambda h: self.set_player_bar({**self.player_bar_settings(), "height": h}))
        tb = self.tb_player = self._make_toolbar("Player Bar", "tb_player", Qt.ToolBarArea.BottomToolBarArea)
        tb.setMovable(False); tb.setFloatable(False)
        tb.setAllowedAreas(Qt.ToolBarArea.TopToolBarArea | Qt.ToolBarArea.BottomToolBarArea)
        tb.layout().setContentsMargins(0, 0, 0, 0)
        tb.addWidget(self.player_bar)
        self.player_bar.arrange(self.player_bar_settings())
        self._style_player_bar()

    def _pb_icon(self, sp):
        return icons.icon(self, sp, getattr(self, "_pb_colors", None))

    def player_bar_settings(self) -> dict:
        from .playerbar import settings
        return settings(self.cfg.player_bar)

    def set_player_bar(self, value: dict):
        """Store and show a new arrangement (the Customize dialog calls this on every change)."""
        from .playerbar import settings
        self.cfg.player_bar = settings(value)
        self.player_bar.arrange(self.cfg.player_bar)
        self._style_player_bar()
        self._place_player_bar()
        self._place_page()

    def _place_player_bar(self):
        """Put the player bar in the top or bottom toolbar area, as set. Only moves it when it is in the wrong one:
        moving toolbars about in a restored layout has upset Qt's toolbar layout before (see _place_window_toolbar)."""
        tb = getattr(self, "tb_player", None)
        if tb is None:
            return
        top = self.player_bar_settings()["position"] == "top"
        want = Qt.ToolBarArea.TopToolBarArea if top else Qt.ToolBarArea.BottomToolBarArea
        if self.toolBarArea(tb) == want:
            return
        shown = not tb.isHidden()
        self.removeToolBar(tb)
        tabs = self.findChild(QToolBar, "tb_tabs")
        if top and tabs is not None and self.toolBarArea(tabs) == want:
            self.insertToolBar(tabs, tb); self.insertToolBarBreak(tabs)      # above the tabs, under the menu
        else:
            if any(t is not tb and not t.isHidden() and self.toolBarArea(t) == want for t in self.toolbars):
                self.addToolBarBreak(want)
            self.addToolBar(want, tb)
        tb.setVisible(shown)

    def _style_player_bar(self):
        """Button borders and the bar's own colours (empty = the skin's). Icons are painted from _pb_colors, the rest
        is a style sheet on the bar, which wins over the skin's application-wide one."""
        s = self.player_bar_settings()
        if s["bg_color"] and not s["active_color"]:           # the skin's accent may vanish on the chosen background
            s = {**s, "active_color": self._readable_on(self.skin_tokens.get("accent", "#4fc3f7"), s["bg_color"])}
        self._pb_colors.clear()
        self._pb_colors.update({k: v for k, v in (("icon", s["button_color"]), ("accent", s["active_color"])) if v})
        self.player_bar.set_style(s, self.skin_tokens)
        self._update_vol_icon()                                  # a pixmap, not an icon: paint it again
        self._update_heart()

    @staticmethod
    def _readable_on(color, bg, gap=90):
        """`color`, made lighter (dark background) or darker (light one) until it stands out from `bg`."""
        from PyQt6.QtGui import QColor
        c, b = QColor(color), QColor(bg)
        for _ in range(8):
            if abs(c.lightness() - b.lightness()) >= gap:
                break
            c = c.lighter(135) if b.lightness() < 128 else c.darker(135)
            if c.lightness() in (0, 255):
                c = QColor("#ffffff" if b.lightness() < 128 else "#000000"); break
        return c.name()

    def _player_bar_menu(self, gpos):
        from .playerbar import ITEMS
        s = self.player_bar_settings()
        m = QMenu(self)
        m.addAction("Customize Player Bar…", self.customize_player_bar)
        m.addSeparator()
        for key, label in ITEMS.items():
            if key == "spacer":
                continue
            a = m.addAction(label); a.setCheckable(True); a.setChecked(key in s["items"])
            a.toggled.connect(lambda on, k=key: self._toggle_player_item(k, on))
        m.addSeparator()
        a = m.addAction("Status Line"); a.setCheckable(True); a.setChecked(s["status"])
        a.toggled.connect(lambda on: self.set_player_bar({**self.player_bar_settings(), "status": on}))
        bm = m.addMenu("Button Borders")
        from .playerbar import BORDERS
        for key, label in BORDERS.items():
            a = bm.addAction(label); a.setCheckable(True); a.setChecked(s["borders"] == key)
            a.triggered.connect(lambda _c, k=key: self.set_player_bar({**self.player_bar_settings(), "borders": k}))
        if s["height"]:
            m.addAction("Automatic Height", lambda: self.set_player_bar({**self.player_bar_settings(), "height": 0}))
        pos = m.addMenu("Position")
        for label, key in (("Bottom", "bottom"), ("Top", "top")):
            a = pos.addAction(label); a.setCheckable(True); a.setChecked(s["position"] == key)
            a.triggered.connect(lambda _c, k=key: self.set_player_bar({**self.player_bar_settings(), "position": k}))
        m.exec(gpos)

    def _toggle_player_item(self, key, on):
        """Right-click menu: show an item (where it sits in the default order) or hide it."""
        from .playerbar import ITEMS
        s = self.player_bar_settings(); items = [k for k in s["items"] if k != key]
        if on:
            rank = {k: i for i, k in enumerate(ITEMS)}            # ITEMS is in the natural left-to-right order
            pos = next((i for i, k in enumerate(items) if k != "spacer" and rank.get(k, 99) > rank[key]), len(items))
            items.insert(pos, key)
        self.set_player_bar({**s, "items": items})

    def customize_player_bar(self):
        from .playerbar import PlayerBarDialog
        PlayerBarDialog(self.player_bar_settings(), self.set_player_bar, self).exec()

    def _toggle_mute(self):
        """Click the speaker: mute, click again: back to the volume it had."""
        if self.vol.value() > 0:
            self._unmute_to = self.vol.value(); self.vol.setValue(0)
        else:
            self.vol.setValue(self._unmute_to or 50)

    def _update_vol_icon(self):
        S = QStyle.StandardPixmap
        self.vol_icon.setPixmap(self._pb_icon(S.SP_MediaVolumeMuted if self.vol.value() == 0 else S.SP_MediaVolume)
                                .pixmap(18, 18))

    def _make_worker(self, fn):
        from .main_window import Worker
        return Worker(fn, self)

    # ------------------------------------------------------------------ waveform seek bar
    def _load_waveform(self, t):
        """Compute (or fetch from cache) the waveform of the playing track in the background."""
        self._wave_token += 1
        if not self.seek.wants_waveform() or not t:
            self.seek.set_peaks(None); return
        if t["source"] == "remote" and not self.cfg.waveform_remote:
            self.seek.set_peaks(None); return
        token, tc, api, cfg = self._wave_token, dict(t), self.api, self.cfg
        self.seek.set_peaks(None, busy=True)
        w = self._make_worker(lambda _p: waveform.get_peaks(tc, api, cfg))
        w.done.connect(lambda peaks, tk=token: tk == self._wave_token and self.seek.set_peaks(peaks))
        self._run(w)

    def _set_seek_style(self, name):
        self.cfg.seek_style = name
        self.seek.set_style(name)
        self._load_waveform(self.player.current)

    def _set_waveform_remote(self, on):
        self.cfg.waveform_remote = on
        self._load_waveform(self.player.current)

    # ------------------------------------------------------------------ visualizer
    def _build_visualizer(self):
        self.vis = self._make_vis_panel()
        self.dock_vis = self._dock("Visualizer", self.vis, "dock_vis", Qt.DockWidgetArea.RightDockWidgetArea)
        self.dock_vis.visibilityChanged.connect(self._vis_visible)
        self._update_vis_availability()

    def _make_vis_panel(self, conf=None):
        """A visualizer panel fed by the engine. Without `conf` it follows the main visualizer settings (the built-in
        panel and the Visualizer page); an added panel keeps its own in `conf`."""
        c = self.cfg
        src = conf if conf is not None else {}
        w = VisualizerPanel(src.get("style", c.vis_style), src.get("bars", c.vis_bars), src.get("peaks", c.vis_peaks),
                            src.get("colors", c.vis_colors), src.get("custom", c.vis_custom))
        w.cycle, w.quality = int(c.vis_full_cycle), c.vis_full_quality
        if conf is None:
            w.styleChanged.connect(self._set_vis_style)
            w.colorsChanged.connect(self._set_vis_colors)
        else:
            w.styleChanged.connect(lambda name: (conf.update(style=name), w.set_style(name)))
            w.colorsChanged.connect(lambda scheme, custom: (conf.update(colors=scheme, custom=list(custom)),
                                                           w.set_colors(scheme, custom)))
        w.optionsChanged.connect(lambda: self._vis_options(w, conf))
        w.fullscreenChanged.connect(lambda on: self._vis_fullscreen(w, on))
        w.effectFailed.connect(lambda name, msg: self.statusBar().showMessage(
            f"Visualizer effect '{name}' hit a problem and was skipped ({msg})", 10000))
        self.player.mp.visData.connect(w.feed)
        self.player.trackChanged.connect(w.set_track)
        w.set_track(self.player.current)
        if hasattr(self, "dock_vis"):
            self._update_vis_availability()
        return w

    def _vis_page_panel(self):
        pg = self.__dict__.get("_pages", {}).get("visualizer")
        return pg.viz if pg is not None else None

    def _vis_shared(self):
        """The visualizers that follow the main settings: the built-in panel and the Visualizer page."""
        return [v for v in (self.vis, self._vis_page_panel()) if v is not None]

    def _all_vis(self):
        out = list(self._views("vis")) if hasattr(self, "_extras") else [self.vis]
        page = self._vis_page_panel()
        return out + ([page] if page is not None else [])

    def _set_vis_style(self, name):
        self.cfg.vis_style = name
        for v in self._vis_shared():
            v.set_style(name)

    def _set_vis_colors(self, scheme, custom):
        self.cfg.vis_colors, self.cfg.vis_custom = scheme, list(custom)
        for v in self._vis_shared():
            v.set_colors(scheme, custom)

    def _vis_options(self, src=None, conf=None):
        """A panel changed its bars / peak caps (its own, or the main ones) or Auto timing / Quality (shared by all)."""
        src = src or self.vis
        if conf is not None:
            conf.update(bars=src.n_bars, peaks=src.peaks_on)
        else:
            self.cfg.vis_bars, self.cfg.vis_peaks = src.n_bars, src.peaks_on
            for v in self._vis_shared():
                if v is not src:
                    v.peaks_on = src.peaks_on
                    if v.n_bars != src.n_bars:
                        v.set_bars(src.n_bars)
        self._set_vis_motion(src.cycle, src.quality)

    def _set_vis_motion(self, cycle=None, quality=None):
        c = self.cfg
        if cycle is not None:
            c.vis_full_cycle = int(cycle)
        if quality is not None:
            c.vis_full_quality = quality
        for v in self._all_vis():
            v.cycle, v.quality = int(c.vis_full_cycle), c.vis_full_quality

    def open_fullscreen_vis(self, _checked=False):
        """Full screen (F8): the visualizer you are looking at - the Visualizer page when it is open, else the panel
        that has the focus or the first one on screen - taken out of its place and shown over the whole screen, as
        it is. Asked again while one is full screen, it brings it back."""
        views = self._all_vis()
        on = next((v for v in views if v.is_fullscreen), None)
        if on is not None:
            on.exit_fullscreen(); return None
        c, mp = self.cfg, self.player.mp
        if mp.engine != "gst" or not c.vis_enabled or c.bit_perfect:
            self.statusBar().showMessage("The visualizer needs the GStreamer engine with the analysers on and "
                                         "bit-perfect mode off.", 8000)
            return None
        page = self._vis_page_panel()
        focus = self.focusWidget() if hasattr(self, "focusWidget") else None
        src = (page if page is not None and getattr(self, "_page_shown", None) == "visualizer" else
               next((v for v in views if v is focus), None) or next((v for v in views if v.isVisible()), None) or self.vis)
        src.enter_fullscreen()
        return src

    def _vis_fullscreen(self, w, on):
        """A visualizer went full screen or came back: the others pause (being covered does not hide a widget, they
        would keep drawing every frame behind it) and the analysers stay on while it is shown."""
        c = self.cfg
        for v in self._all_vis():
            if v is not w:
                v.set_paused(on)
        if on:
            c.vis_active = True
        else:
            page = self.__dict__.get("_pages", {}).get("visualizer")
            c.vis_active = bool(self._kind_visible("vis") or (page is not None and page.isVisible()))
            self.activateWindow()
        self.player.configure(relook=False)

    def _vis_visible(self, _visible=None):
        visible = self._kind_visible("vis") if hasattr(self, "_extras") else bool(_visible)   # any visualizer panel
        if self.cfg.vis_active != bool(visible):
            self.cfg.vis_active = bool(visible)
            self.player.configure(relook=False)         # switches the analysers' message posting on/off, no rebuild

    def _update_vis_availability(self):
        c, mp = self.cfg, self.player.mp
        for v in (self._all_vis() if hasattr(self, "np_panel") else [self.vis]):
            v.rate = int(c.output_rate or 44100)
            v.available = bool(mp.engine == "gst" and c.vis_enabled and not c.bit_perfect)
            v.note = ("Bit-perfect mode bypasses all processing, including the analysers." if c.bit_perfect else
                      "The visualizer is switched off in Preferences → General." if not c.vis_enabled else
                      "The visualizer needs the GStreamer audio engine (spectrum/level plugins).")
            v.update()

    # ------------------------------------------------------------------ edit mode
    edit_mode = False                  # never persisted: the app always starts with the layout locked

    def _set_edit_mode(self, on):
        """On: panels can be dragged, floated, tabbed and closed. Off: they stay where they are (title bars hidden,
        toolbars fixed). Resizing panels and splitters works either way."""
        was, self.edit_mode = self.edit_mode, bool(on)
        on = self.edit_mode
        if on and not was and not getattr(self, "_in_revert", False):
            self._edit_snapshot = self._layout_snapshot()           # what "Revert" goes back to
        F = QDockWidget.DockWidgetFeature
        for d in self.findChildren(QDockWidget):
            d.setFeatures(F.DockWidgetMovable | F.DockWidgetFloatable | F.DockWidgetClosable if on
                          else F.NoDockWidgetFeatures)
            d.setTitleBarWidget(None if on else QWidget())      # an empty widget hides the title bar
        for tb in self.toolbars:
            tb.setMovable(on and tb.objectName() != "tb_player")      # its place is set in Customize Player Bar
        for bar in self.findChildren(QTabBar):                  # tabs of stacked docks
            bar.setMovable(on)
        if hasattr(self, "edit_toolbar"):
            self.edit_toolbar.setVisible(on)
        self._style_edit_mode(on)
        for d in self.findChildren(QDockWidget):                   # right-click a panel's title bar for its menu
            if not d.property("hf_menu"):
                d.setProperty("hf_menu", True)
                d.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                d.customContextMenuRequested.connect(lambda pos, d=d: self._dock_menu(d, pos))
        if hasattr(self, "act_edit") and self.act_edit.isChecked() != on:
            self.act_edit.blockSignals(True); self.act_edit.setChecked(on); self.act_edit.blockSignals(False)
        if self.isVisible() and on != was:
            self.statusBar().showMessage("Edit mode: drag panels and toolbars by their grips and title bars, resize "
                                         "them, close or float them. Esc or Done locks the layout." if on
                                         else "Layout locked", 6000)

    def _style_edit_mode(self, on):
        """Editable panels get a dashed accent frame so it is obvious what can be moved."""
        accent = getattr(self, "skin_tokens", {}).get("accent", "#4fc3f7")
        self.setStyleSheet(f"QDockWidget {{ border: 1px dashed {accent}; }}"
                           f"QToolBar {{ border: 1px dashed {accent}; }}" if on else "")

    def _build_edit_bar(self):
        """A strip across the top of the central area while Edit Mode is on."""
        bar = self.edit_bar = QFrame()
        lay = QHBoxLayout(bar); lay.setContentsMargins(8, 2, 8, 2)
        hint = QLabel("<b>✎ Editing layout</b> — drag panels by their title bars and toolbars by their grips; "
                      "right-click a panel title for more")
        hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)   # never widen the window
        hint.setMinimumWidth(0)                                 # no word wrap: height-for-width made the bar huge
        lay.addWidget(hint, 1)
        pb = QPushButton("Panels ▾"); pm = QMenu(pb); pb.setMenu(pm)
        pm.aboutToShow.connect(lambda: self._fill_panels_menu(pm))
        buttons = [pb]
        for text, tip, fn in (("Save layout…", "Save this arrangement under a name", self._save_layout),
                              ("Reset", "Back to the default arrangement", self._reset_layout),
                              ("Revert", "Undo everything done since Edit Mode was turned on", self._revert_layout),
                              ("Done", "Lock the layout (Esc)", lambda: self._set_edit_mode(False))):
            b = QPushButton(text); b.setToolTip(tip); b.clicked.connect(lambda _c=False, f=fn: f()); buttons.append(b)
        for b in buttons:
            lay.addWidget(b)
        tb = self.edit_toolbar = QToolBar("Edit Layout", self)      # a full-width row under the other toolbars
        tb.setObjectName("tb_editbar"); tb.setMovable(False); tb.setFloatable(False)
        tb.setAllowedAreas(Qt.ToolBarArea.TopToolBarArea)
        bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(bar)
        self.addToolBarBreak(Qt.ToolBarArea.TopToolBarArea)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        tb.hide()
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, lambda: self.edit_mode and self._set_edit_mode(False))
        return bar

    def _fill_panels_menu(self, menu):
        menu.clear()
        for d in self._all_docks():
            menu.addAction(d.toggleViewAction())
        menu.addSeparator()
        for tb in self.toolbars:
            menu.addAction(tb.toggleViewAction())

    def _revert_layout(self):
        snap = getattr(self, "_edit_snapshot", None)
        if not snap:
            return
        self._in_revert = True
        try:
            self._apply_layout_snapshot(snap)
        finally:
            self._in_revert = False
        self.statusBar().showMessage("Layout reverted to how it was when editing started", 5000)

    def _dock_menu(self, dock, pos):
        """Right-click on a panel's title bar (Edit Mode)."""
        if not self.edit_mode or (not dock.isFloating() and pos.y() > 28):
            return
        A = Qt.DockWidgetArea
        m = QMenu(self)
        if dock.isFloating():
            m.addAction("Dock it", lambda: dock.setFloating(False))
        else:
            m.addAction("Float", lambda: dock.setFloating(True))
            mv = m.addMenu("Move to")
            for label, area in (("Left", A.LeftDockWidgetArea), ("Right", A.RightDockWidgetArea),
                                ("Top", A.TopDockWidgetArea), ("Bottom", A.BottomDockWidgetArea)):
                a = mv.addAction(label); a.setEnabled(self.dockWidgetArea(dock) != area)
                a.triggered.connect(lambda _c, ar=area: self.addDockWidget(ar, dock))
            others = [d for d in self.findChildren(QDockWidget) if d is not dock and d.isVisible()]
            if others:
                tm = m.addMenu("Stack as a tab with")
                for o in others:
                    tm.addAction(o.windowTitle(), lambda o=o: self.tabifyDockWidget(o, dock))
        m.addSeparator()
        pid = dock.property("hf_extra")
        if pid:                                                  # an added copy: closing removes it for good
            m.addAction("Remove This Panel", lambda: self.remove_panel(pid))
        else:
            m.addAction("Close", dock.close)
        m.exec(dock.mapToGlobal(pos))

    def _apply_edit_state(self):
        self._set_edit_mode(self.edit_mode)


    # ------------------------------------------------------------------ panel editor (Preferences → Panels)
    AREAS = {"Left": Qt.DockWidgetArea.LeftDockWidgetArea, "Right": Qt.DockWidgetArea.RightDockWidgetArea,
             "Top": Qt.DockWidgetArea.TopDockWidgetArea, "Bottom": Qt.DockWidgetArea.BottomDockWidgetArea}
    TB_AREAS = {"Top": Qt.ToolBarArea.TopToolBarArea, "Bottom": Qt.ToolBarArea.BottomToolBarArea,
                "Left": Qt.ToolBarArea.LeftToolBarArea, "Right": Qt.ToolBarArea.RightToolBarArea}

    def panel_specs(self) -> list[dict]:
        """Every panel and toolbar with where it is now: {key, title, kind, visible, location, tab_with}."""
        out = []
        names = {v: k for k, v in self.AREAS.items()}
        for d in self._all_docks():
            tabbed = [o for o in self.tabifiedDockWidgets(d)]
            out.append({"key": d.objectName(), "title": d.windowTitle(), "kind": "dock", "obj": d,
                        "visible": d.toggleViewAction().isChecked(),
                        "location": "Floating" if d.isFloating() else names.get(self.dockWidgetArea(d), "Right"),
                        "tab_with": tabbed[0].objectName() if tabbed and not d.isFloating() else ""})
        tnames = {v: k for k, v in self.TB_AREAS.items()}
        for tb in self.toolbars:
            out.append({"key": tb.objectName(), "title": tb.windowTitle(), "kind": "toolbar", "obj": tb,
                        "visible": tb.toggleViewAction().isChecked(),
                        "location": tnames.get(self.toolBarArea(tb), "Top"), "tab_with": ""})
        return out

    def apply_panel_specs(self, rows: list[dict]):
        """Apply {key, visible, location, tab_with} rows (only the ones given)."""
        by_key = {s["key"]: s["obj"] for s in self.panel_specs()}
        docks = []
        for r in rows:
            obj = by_key.get(r["key"])
            if obj is None:
                continue
            if isinstance(obj, QToolBar) and r["key"] == "tb_player":
                if r["location"] in ("Top", "Bottom"):
                    self.set_player_bar({**self.player_bar_settings(), "position": r["location"].lower()})
                obj.setVisible(bool(r["visible"]))
                continue
            if isinstance(obj, QToolBar):
                if r["location"] in self.TB_AREAS:
                    self.addToolBar(self.TB_AREAS[r["location"]], obj)
                obj.setVisible(bool(r["visible"]))
                continue
            if r["location"] == "Floating":
                obj.setFloating(True)
            else:
                obj.setFloating(False)
                self.addDockWidget(self.AREAS.get(r["location"], Qt.DockWidgetArea.RightDockWidgetArea), obj)
            obj.setVisible(bool(r["visible"]))
            docks.append((obj, r.get("tab_with") or ""))
        for obj, other in docks:                                   # stacking needs both docks to be in place first
            o = by_key.get(other)
            if o is not None and o is not obj and not obj.isFloating() and not o.isFloating() \
                    and self.dockWidgetArea(o) == self.dockWidgetArea(obj):
                self.tabifyDockWidget(o, obj)
        self._apply_edit_state()

    # ------------------------------------------------------------------ layouts
    def _layout_snapshot(self):
        return {"state": _b64(self.saveState(STATE_VERSION)), "browser": self._splits_json(self.browser_split)}

    def _apply_layout_snapshot(self, snap):
        self.restoreState(_unb64(snap["state"]), STATE_VERSION)
        self._place_window_toolbar(); self._place_player_bar()
        self._apply_edit_state()                                      # restoreState resets dock features
        self._apply_splits(self.browser_split, snap.get("browser", ""))

    def _build_layout_menu(self):
        m = self.layout_menu; m.clear()
        for name in BUILTIN_LAYOUTS:
            m.addAction(name, lambda n=name: self._apply_builtin_layout(n))
        saved = self.cfg.layouts
        if saved:
            m.addSeparator()
            for name in sorted(saved):
                m.addAction(name, lambda n=name: self._apply_layout_snapshot(self.cfg.layouts[n]))
        m.addSeparator()
        m.addAction("Save Current Layout…", self._save_layout)
        if saved:
            dm = m.addMenu("Delete Layout")
            for name in sorted(saved):
                dm.addAction(name, lambda n=name: (self.cfg.layouts.pop(n, None), self.cfg.save()))

    def _save_layout(self):
        name, ok = QInputDialog.getText(self, "Save layout", "Name:")
        name = name.strip()
        if not ok or not name or name in BUILTIN_LAYOUTS:
            return
        self.cfg.layouts[name] = self._layout_snapshot(); self.cfg.save()
        self.statusBar().showMessage(f"Layout '{name}' saved", 4000)

    def _apply_builtin_layout(self, name):
        self.restoreState(self._default_state, STATE_VERSION)
        self._place_window_toolbar(); self._place_player_bar()
        docks = (self.dock_artists, self.dock_sources, self.dock_browser, self.dock_tracks, self.dock_np, self.dock_next,
                 self.dock_lyrics, self.dock_info, self.dock_eq, self.dock_vis)
        show = {"Default": (self.dock_artists, self.dock_sources, self.dock_browser, self.dock_tracks),
                "Minimal": (self.dock_tracks,),
                "Now Playing focus": (self.dock_np, self.dock_lyrics, self.dock_vis),
                "Everything": docks}[name]
        for d in docks:
            d.setVisible(d in show)
        self._size_default_docks()
        for tb in self.toolbars:
            tb.setVisible(True)
        self._apply_edit_state()

    # ------------------------------------------------------------------ splitters
    @staticmethod
    def _splits_json(sp):
        return json.dumps({"sizes": sp.sizes()})

    @staticmethod
    def _apply_splits(sp, raw):
        """Restore splitter sizes proportionally (the window may have a different size than when they were saved)."""
        try:
            sizes = json.loads(raw)["sizes"]
        except (ValueError, KeyError, TypeError):
            return
        total_now = (sp.height() if sp.orientation() == Qt.Orientation.Vertical else sp.width()) or sum(sp.sizes())
        saved = sum(sizes) or 1
        if len(sizes) == sp.count() and total_now > 0:
            sp.setSizes([max(1, round(s * total_now / saved)) for s in sizes])

    def _restore_splits(self):
        self._apply_splits(self.browser_split, self.cfg.browser_state)

    # ------------------------------------------------------------------ session
    def _top_row(self):
        """First row on screen in whichever track list view is showing."""
        if getattr(self.cfg, "list_mode", "details") == "albums":
            return self.album_view.top_row()
        top = self.table.indexAt(self.table.viewport().rect().topLeft())
        return top.row() if top.isValid() else None

    def _view_state(self):
        """What one library view looks like: a tab, or the window when the session is saved."""
        m, hh = self.model, self.table.horizontalHeader()
        top = self._top_row()
        return {
            "source": list(self.source), "genre": m.genre, "artist": m.artist, "album": m.album,
            "search": self.search.text(), "selected": [t["id"] for t in self._selected()[:50]],
            "top": m.tracks[top]["id"] if top is not None and top < len(m.tracks) else None,
            "sort": [hh.sortIndicatorSection(), int(hh.sortIndicatorOrder().value)],
            "view_mode": self.cfg.view_mode, "list_mode": self.cfg.list_mode,
        }

    def _session_state(self):
        P = self.player
        s = self._view_state()
        s.update({"queue": [t["id"] for t in P.queue if t.get("id")], "index": P.index,
                  "pos": P.mp.position() if P.current else 0,
                  "playing": P.mp.playbackState().name == "PlayingState" if P.current else False})
        s.update(self._tabs_state())
        return s

    def _save_session(self):
        try:
            self.cfg.geometry = _b64(self.saveGeometry())
            self.cfg.state = _b64(self.saveState(STATE_VERSION))
            self.cfg.header_state = _b64(self.table.horizontalHeader().saveState())
            from .models import COLUMNS
            self.cfg.header_columns = [c[1] for c in COLUMNS]
            self.cfg.browser_state = self._splits_json(self.browser_split)
            self.cfg.save()
            session.save(self._session_state())
        except Exception:  # noqa: BLE001 - never let a failed autosave bother the user
            pass

    def _select_tree_source(self, src):
        """Highlight a source in the sources panel without reloading anything."""
        it = self._items.get(src)
        if it is None and src[0] == "folder":
            it = self._reveal_folder(src[1])
        if it is not None:
            self.tree.blockSignals(True); self.tree.setCurrentItem(it); self.tree.blockSignals(False)

    def _reveal_row(self, row, select=False, center=True):
        """Bring a row into view in both track list views (and select it)."""
        idx = self.model.index(row, 2)
        if select:
            self.table.selectRow(row)
        hsb = self.table.horizontalScrollBar(); x = hsb.value()   # only up and down: scrolling sideways to the
        self.table.scrollTo(idx, self.table.ScrollHint.PositionAtCenter if center else self.table.ScrollHint.PositionAtTop)
        hsb.setValue(x)                                           # Title column hid the # column on its left
        self.album_view.scroll_to_row(row, center=center)

    def _apply_view_state(self, s):
        """Show a saved view (a tab or the last session): source, search, browser, sort, view modes, selection and
        scroll position. Always ends in a loaded track list; a source that no longer exists falls back to All Music."""
        from .models import COLUMNS
        self._show_page(s.get("page"))                           # a Visualizer / Now Playing tab covers the library
        if s.get("page"):
            return
        self._search_timer.stop()
        if getattr(self, "_grid_timer", None):
            self._grid_timer.stop()
        try:
            src = tuple(s.get("source") or ("all", None))
            if len(src) == 2 and src[0] == "folder" and isinstance(src[1], (list, tuple)):
                src = ("folder", tuple(src[1]))                    # JSON turned the folder tuple into a list
            if not (len(src) == 2 and ((src[0], src[1]) in self._items or src[0] == "folder")):
                src = ("all", None)
            lm = s.get("list_mode")
            if lm in ("details", "albums") and lm != self.cfg.list_mode:
                self._set_list_mode(lm, sort=False)
            vm = s.get("view_mode")
            if vm in ("browser", "albums") and vm != self.cfg.view_mode:
                self._set_view_mode(vm)
            sort = s.get("sort")
            if isinstance(sort, list) and len(sort) == 2 and 0 < int(sort[0]) < len(COLUMNS):
                self.table.horizontalHeader().setSortIndicator(int(sort[0]), Qt.SortOrder(int(sort[1])))
                self._sorted_once = True
            self.source = src
            self._select_tree_source(src)
            self.search.blockSignals(True); self.search.setText(s.get("search") or ""); self.search.blockSignals(False)
            self.model.text = (s.get("search") or "").lower(); self.model._base = None
        except Exception:  # noqa: BLE001
            s = {}
        self.load_source()
        if src[0] == "folder" and self.source != src:
            return
        try:
            saved = (s.get("genre"), s.get("artist"), s.get("album"))
            if any(saved):
                self._restore_browser(saved); self._refresh_grid(); self._update_status()
            ids = s.get("selected") or []
            rows = [r for i in ids if (r := self.model.row_of(i)) is not None]
            if rows:
                self.table.clearSelection()
                for r in rows:
                    self.table.selectionModel().select(self.model.index(r, 0), self.table.selectionModel().SelectionFlag.Select
                                                       | self.table.selectionModel().SelectionFlag.Rows)
                self.table.selectionModel().setCurrentIndex(self.model.index(rows[0], 2),
                                                            self.table.selectionModel().SelectionFlag.NoUpdate)
            row = self.model.row_of(s["top"]) if s.get("top") is not None else None
            if row is not None:
                self._reveal_row(row, center=False)
            elif rows:
                self._reveal_row(rows[0])
        except Exception:  # noqa: BLE001
            pass
        self._update_tab_label()

    def _restore_session(self):
        """Put everything back the way it was when the app was closed. Always ends in a loaded track list."""
        s = session.load()
        self._apply_view_state(s)
        if not s:
            return
        try:
            self._restore_tabs(s)
            mode = self.cfg.resume_mode
            if mode != "off" and s.get("queue"):
                by_id = {t["id"]: t for t in self._tracks()}
                queue = [by_id[i] for i in s["queue"] if i in by_id]
                cur = s.get("index", -1)
                cur_id = s["queue"][cur] if 0 <= cur < len(s["queue"]) else None
                idx = next((k for k, t in enumerate(queue) if t["id"] == cur_id), 0 if queue else -1)
                if queue and idx >= 0 and (queue[idx]["source"] == "local" or self.api):
                    self.player.restore(queue, idx, int(s.get("pos") or 0),
                                        play=(mode == "play" and bool(s.get("playing"))))
        except Exception as e:  # noqa: BLE001 - a stale session must never prevent the app from starting
            self.statusBar().showMessage(f"Could not restore the last session: {e}", 6000)

    def _start_autosave(self):
        self._autosave = QTimer(self, interval=30_000,           # never from a window that is closing or closed
                                timeout=lambda: self._closing or self._save_session())
        self._autosave.start()
