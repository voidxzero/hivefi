"""Extra copies of panels: View → Add Panel opens another Visualizer, Now Playing, Up Next, Lyrics or Track Info
panel next to the built-in one. Each copy keeps its own settings (a second visualizer can run another effect), is
saved with the layout (`cfg.extra_panels`, rebuilt before the window state is restored so it comes back in its
place) and is removed with View → Remove Panel or Close in its title bar menu."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDockWidget, QWidget

KINDS = {"vis": "Visualizer", "np": "Now Playing", "next": "Up Next", "lyrics": "Lyrics", "info": "Track Info"}


class ExtraPanelsMixin:
    _extras: list = []                                   # {"conf", "dock", "widget"}

    # ---- the panels of one kind, built-in first
    def _primary(self, kind):
        return {"vis": (self.vis, self.dock_vis), "np": (self.np_panel, self.dock_np), "next": (self.next_panel, self.dock_next),
                "lyrics": (self.lyrics_panel, self.dock_lyrics), "info": (self.info_panel, self.dock_info)}[kind]

    def _views(self, kind):
        return [self._primary(kind)[0]] + [e["widget"] for e in self._extras if e["conf"]["kind"] == kind]

    def _kind_visible(self, kind):
        return any(d.isVisible() for d in [self._primary(kind)[1]] +
                   [e["dock"] for e in self._extras if e["conf"]["kind"] == kind])

    def _base_docks(self):
        return (self.dock_sources, self.dock_browser, self.dock_tracks, self.dock_np, self.dock_next, self.dock_lyrics,
                self.dock_info, self.dock_eq, self.dock_vis)

    def _all_docks(self):
        return self._base_docks() + tuple(e["dock"] for e in self._extras)

    # ---- create / remove
    def _build_extras(self):
        self._extras = []
        confs = [c for c in (getattr(self.cfg, "extra_panels", None) or []) if isinstance(c, dict) and c.get("kind") in KINDS]
        self.cfg.extra_panels = confs
        for conf in confs:
            self._make_extra(conf)

    def add_panel(self, kind):
        ids = {e["conf"]["id"] for e in self._extras}
        n = 2
        while f"dock_extra_{kind}_{n}" in ids:
            n += 1
        conf = {"id": f"dock_extra_{kind}_{n}", "kind": kind}
        if kind == "vis":                                # start from the built-in one's look, then change it freely
            c = self.cfg
            conf.update(style=c.vis_style, bars=c.vis_bars, peaks=c.vis_peaks, colors=c.vis_colors, custom=list(c.vis_custom))
        self.cfg.extra_panels.append(conf)
        e = self._make_extra(conf)
        prim = self._primary(kind)[1]
        if prim.isVisible() and not prim.isFloating():   # next to the built-in one, as a tab
            self.tabifyDockWidget(prim, e["dock"])
        e["dock"].show(); e["dock"].raise_()
        self._fill_extra(e)
        self.cfg.save()
        self.statusBar().showMessage(f"Added {e['dock'].windowTitle()}. Turn on View → Panels → Edit Mode to move it.", 6000)
        return e

    def remove_panel(self, pid):
        e = next((x for x in self._extras if x["conf"]["id"] == pid), None)
        if e is None:
            return
        self._extras.remove(e)
        self.cfg.extra_panels = [c for c in self.cfg.extra_panels if c.get("id") != pid]
        w = e["widget"]
        if e["conf"]["kind"] == "vis":
            try:
                self.player.mp.visData.disconnect(w.feed)
            except TypeError:
                pass
        if e["conf"]["kind"] == "lyrics":
            try:
                self.player.positionChanged.disconnect(w.set_position)
            except TypeError:
                pass
        self.removeDockWidget(e["dock"]); e["dock"].deleteLater()
        if e["conf"]["kind"] == "vis":
            self._vis_visible(None)
        self.cfg.save()

    def _make_extra(self, conf):
        from .panels import LyricsPanel, NowPlayingPanel, TrackInfoPanel, UpNextPanel
        from .visualizer import VisualizerPanel
        kind, c, P = conf["kind"], self.cfg, self.player
        if kind == "vis":
            w = VisualizerPanel(conf.get("style", c.vis_style), conf.get("bars", c.vis_bars), conf.get("peaks", c.vis_peaks),
                                conf.get("colors", c.vis_colors), conf.get("custom", c.vis_custom))
            w.styleChanged.connect(lambda name: (conf.update(style=name), w.set_style(name)))
            w.optionsChanged.connect(lambda: conf.update(bars=w.n_bars, peaks=w.peaks_on))
            w.colorsChanged.connect(lambda scheme, custom: (conf.update(colors=scheme, custom=list(custom)),
                                                           w.set_colors(scheme, custom)))
            w.fullscreenRequested.connect(self.open_fullscreen_vis)
            P.mp.visData.connect(w.feed)
        elif kind == "np":
            w = NowPlayingPanel(c)
            w.navigate.connect(self._np_navigate); w.configureRequested.connect(self._configure_now_playing)
        elif kind == "next":
            w = UpNextPanel()
            w.jumpRequested.connect(P.jump); w.removeRequested.connect(P.remove); w.moveRequested.connect(P.move)
        elif kind == "lyrics":
            w = LyricsPanel()
            P.positionChanged.connect(w.set_position); w.seekRequested.connect(P.seek)
            w.searchOnline.connect(lambda: self._refresh_lyrics(force_online=True))
        else:
            w = TrackInfoPanel()
        same = sum(1 for x in self._extras if x["conf"]["kind"] == kind)
        dock = self._dock(f"{KINDS[kind]} {same + 2}", w, conf["id"], Qt.DockWidgetArea.RightDockWidgetArea)
        dock.setProperty("hf_extra", conf["id"])
        if not self.edit_mode:                           # locked layout: no title bar, like the other panels
            dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures); dock.setTitleBarWidget(QWidget())
        e = {"conf": conf, "dock": dock, "widget": w}
        self._extras.append(e)
        dock.visibilityChanged.connect(lambda v, e=e: v and self._fill_extra(e))
        if kind == "vis":
            dock.visibilityChanged.connect(self._vis_visible)
            self._update_vis_availability()
        dock.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        dock.setProperty("hf_menu", True)
        dock.customContextMenuRequested.connect(lambda pos, d=dock: self._dock_menu(d, pos))
        return e

    def _fill_extra(self, e):
        """Bring a copy up to date (just added or shown again)."""
        kind, w = e["conf"]["kind"], e["widget"]
        t = self.player.current
        if kind == "np":
            w.set_track(t, self._np_context())
            cover = getattr(self, "_last_cover", None)
            w.art.set_art(cover if t is not None and cover is not None and not cover.isNull() else None)
        elif kind == "next":
            w.refresh(self.player.queue, self.player.index, self.player.upcoming())
        elif kind == "info":
            sel = self._selected()
            w.set_tracks(sel or ([t] if t else []))
        elif kind == "lyrics":
            self._refresh_lyrics()

    # ---- menus
    def _fill_add_panel_menu(self, m):
        m.clear()
        for kind, label in KINDS.items():
            m.addAction(label, lambda k=kind: self.add_panel(k))

    def _fill_remove_panel_menu(self, m):
        m.clear()
        if not self._extras:
            a = m.addAction("No added panels"); a.setEnabled(False); return
        for e in self._extras:
            m.addAction(e["dock"].windowTitle(), lambda pid=e["conf"]["id"]: self.remove_panel(pid))
