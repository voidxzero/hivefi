from PyQt6.QtCore import QThread, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (QListWidgetItem, QTableWidget, QTableWidgetItem, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                             QLabel, QLineEdit, QListWidget, QPushButton, QSpinBox, QTabWidget,
                             QVBoxLayout, QWidget, QComboBox)

from ..subsonic import Subsonic, SubsonicError


class PanelsTab(QWidget):
    """Which panels there are, whether they are shown, and where they live (like MusicBee's panel layout editor)."""
    LOCATIONS = ["Left", "Right", "Top", "Bottom", "Floating"]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Panel", "Show", "Location", "Stacked as a tab with"])
        self.table.verticalHeader().hide(); self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True); self.table.setColumnWidth(0, 160)
        self.table.setColumnWidth(1, 50); self.table.setColumnWidth(2, 110)
        self.edit = QCheckBox("Allow moving and resizing panels on screen (Edit Mode)")
        self.edit.setChecked(win.edit_mode)
        self.layouts = QComboBox()
        self.btn_apply = QPushButton("Apply now"); self.btn_apply.setToolTip("Apply the changes without closing Preferences")
        self.btn_apply.clicked.connect(self.apply_to_window)
        load, save, delete = QPushButton("Load"), QPushButton("Save current as…"), QPushButton("Delete")
        reset = QPushButton("Reset to default")
        load.clicked.connect(self._load_layout); save.clicked.connect(self._save_layout)
        delete.clicked.connect(self._delete_layout); reset.clicked.connect(lambda: self._run_layout("Default"))
        lay = QVBoxLayout(self)
        intro = QLabel("Choose which panels are shown and where they sit. Toolbars (controls, seek bar, volume, "
                       "search, view mode) can go to any edge; panels can also float or be stacked as tabs.")
        intro.setWordWrap(True); lay.addWidget(intro)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout(); row.addWidget(self.btn_apply); row.addStretch(); row.addWidget(reset); lay.addLayout(row)
        lay.addWidget(self.edit)
        lay.addWidget(QLabel("Layouts:"))
        row2 = QHBoxLayout()
        for w in (self.layouts, load, save, delete):
            row2.addWidget(w)
        row2.setStretch(0, 1); lay.addLayout(row2)
        self.refresh()

    # ---- table <-> window
    def refresh(self):
        self.specs = self.win.panel_specs()
        self._initial = {s["key"]: (s["visible"], s["location"], s["tab_with"]) for s in self.specs}
        titles = {s["key"]: s["title"] for s in self.specs if s["kind"] == "dock"}
        self.table.setRowCount(len(self.specs))
        for r, s in enumerate(self.specs):
            name = QTableWidgetItem(s["title"] + ("   (toolbar)" if s["kind"] == "toolbar" else ""))
            name.setFlags(Qt.ItemFlag.ItemIsEnabled); self.table.setItem(r, 0, name)
            show = QCheckBox(); show.setChecked(s["visible"])
            cell = QWidget(); cl = QHBoxLayout(cell); cl.setContentsMargins(12, 0, 0, 0); cl.addWidget(show)
            self.table.setCellWidget(r, 1, cell)
            loc = QComboBox()
            locs = (self.LOCATIONS if s["kind"] == "dock" else ["Top", "Bottom"] if s["key"] == "tb_player"
                    else ["Top", "Bottom", "Left", "Right"])
            loc.addItems(locs); loc.setCurrentText(s["location"] if s["location"] in locs else locs[0])
            self.table.setCellWidget(r, 2, loc)
            tab = QComboBox(); tab.addItem("—", "")
            if s["kind"] == "dock":
                for key, title in titles.items():
                    if key != s["key"]:
                        tab.addItem(title, key)
                tab.setCurrentIndex(max(0, tab.findData(s["tab_with"])))
            else:
                tab.setEnabled(False)
            self.table.setCellWidget(r, 3, tab)
            loc.currentTextChanged.connect(lambda text, t=tab: t.setEnabled(text != "Floating"))
            tab.setEnabled(s["kind"] == "dock" and loc.currentText() != "Floating")
        self.layouts.clear()
        from .panels_mixin import BUILTIN_LAYOUTS
        for n in BUILTIN_LAYOUTS:
            self.layouts.addItem(n, ("builtin", n))
        for n in sorted(self.win.cfg.layouts):
            self.layouts.addItem(n, ("saved", n))

    def rows(self):
        out = []
        for r, s in enumerate(self.specs):
            out.append({"key": s["key"], "visible": self.table.cellWidget(r, 1).findChild(QCheckBox).isChecked(),
                        "location": self.table.cellWidget(r, 2).currentText(),
                        "tab_with": self.table.cellWidget(r, 3).currentData() or ""})
        return out

    def apply_to_window(self):
        changed = [r for r in self.rows()
                   if (r["visible"], r["location"], r["tab_with"]) != self._initial[r["key"]]]
        if changed:                                              # panels that were not touched keep their sizes
            self.win.apply_panel_specs(changed)
        if self.edit.isChecked() != self.win.edit_mode:
            self.win._set_edit_mode(self.edit.isChecked())
        self.refresh()

    # ---- layouts
    def _run_layout(self, name):
        self.win._apply_builtin_layout(name); self.refresh()

    def _load_layout(self):
        kind, name = self.layouts.currentData() or (None, None)
        if kind == "builtin":
            self._run_layout(name)
        elif kind == "saved":
            self.win._apply_layout_snapshot(self.win.cfg.layouts[name]); self.refresh()

    def _save_layout(self):
        self.win._save_layout(); self.refresh()

    def _delete_layout(self):
        kind, name = self.layouts.currentData() or (None, None)
        if kind == "saved":
            self.win.cfg.layouts.pop(name, None); self.win.cfg.save(); self.refresh()


class HotkeysTab(QWidget):
    """Every menu command with its keyboard shortcut; click a shortcut and press the keys you want."""

    def __init__(self, win):
        super().__init__()
        from PyQt6.QtWidgets import QKeySequenceEdit
        self.win = win
        self.defaults = dict(win.shortcut_defaults)
        self.keys = list(win.shortcut_actions)
        cur = win.current_shortcuts()
        self.filter = QLineEdit(); self.filter.setPlaceholderText("Filter commands…")
        self.filter.textChanged.connect(self._filter)
        self.table = QTableWidget(len(self.keys), 3)
        self.table.setHorizontalHeaderLabels(["Command", "Shortcut", ""])
        self.table.verticalHeader().hide(); self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setColumnWidth(0, 270); self.table.setColumnWidth(1, 150)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.edits = {}
        for r, key in enumerate(self.keys):
            it = QTableWidgetItem(key); it.setFlags(Qt.ItemFlag.ItemIsEnabled); self.table.setItem(r, 0, it)
            e = QKeySequenceEdit(QKeySequence(cur[key])); e.setMaximumSequenceLength(1)
            e.keySequenceChanged.connect(lambda _s, k=key: self._changed(k))
            self.table.setCellWidget(r, 1, e); self.edits[key] = e
            b = QPushButton("Default"); b.clicked.connect(lambda _c=False, k=key: self.set_value(k, self.defaults[k]))
            self.table.setCellWidget(r, 2, b)
        self.warn = QLabel(""); self.warn.setStyleSheet("color: #e5483f;")
        reset = QPushButton("Reset all to defaults"); reset.clicked.connect(self.reset_all)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Click a shortcut, then press the keys you want (Backspace/Delete clears it)."))
        lay.addWidget(self.filter); lay.addWidget(self.table, 1); lay.addWidget(self.warn); lay.addWidget(reset)
        self._changed(None)

    def values(self) -> dict:
        from .shortcuts import portable
        return {k: portable(e.keySequence()) for k, e in self.edits.items()}

    def set_value(self, key, seq):
        self.edits[key].setKeySequence(QKeySequence(seq))

    def reset_all(self):
        for k, v in self.defaults.items():
            self.set_value(k, v)

    def _filter(self, text):
        t = text.lower()
        for r, k in enumerate(self.keys):
            self.table.setRowHidden(r, bool(t) and t not in k.lower())

    def _changed(self, _key):
        from .shortcuts import conflicts
        c = conflicts(self.values())
        self.warn.setText("  ".join(f"{s} is used by: {', '.join(ks)}" for s, ks in c.items()))
        self.conflicts = c

    def apply_to_window(self):
        if getattr(self, "conflicts", None):                      # the later duplicates would silently not work
            pass
        self.win.apply_shortcuts(self.values())
        self.win.cfg.save()


_RUNNING: set = set()


class _Call(QThread):
    """Run a blocking network call off the UI thread."""
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent); self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:  # noqa: BLE001 - shown in the dialog
            self.failed.emit(str(e))


class SftpTab(QWidget):
    """Music on servers reached over SSH (the login SFTP uses): the files themselves, with their folders and tags."""

    def __init__(self, cfg):
        super().__init__()
        from .. import sftp
        self.cfg, self._sftp = cfg, sftp
        self.servers = [dict(d) for d in cfg.sftp_servers]
        self._call = None
        lay = QVBoxLayout(self)
        intro = QLabel("Play and sync the music on a server you can log in to with SSH (the same login SFTP uses). "
                       "Hivefi reads the files directly: folders, tags and covers, no music server needed. Your "
                       "SSH keys, agent and ~/.ssh/config are used; a password works too.")
        intro.setWordWrap(True); intro.setObjectName("hint")
        lay.addWidget(intro)
        row = QHBoxLayout()
        self.list = QListWidget(); self.list.setMaximumWidth(220)
        self.list.currentRowChanged.connect(self._show)
        self.list.itemChanged.connect(lambda it: self._sync_enabled(it))
        left = QVBoxLayout(); left.addWidget(self.list, 1)
        b = QHBoxLayout()
        add = QPushButton("Add"); add.clicked.connect(self._add)
        self.b_rem = QPushButton("Remove"); self.b_rem.clicked.connect(self._remove)
        b.addWidget(add); b.addWidget(self.b_rem); left.addLayout(b)
        row.addLayout(left)
        self.form_w = QWidget(); f = QFormLayout(self.form_w)
        self.f_name = QLineEdit(); self.f_name.setPlaceholderText("My server (shown in the library)")
        self.f_host = QLineEdit(); self.f_host.setPlaceholderText("nas.local, 192.168.1.20 or a Host from ~/.ssh/config")
        self.f_port = QSpinBox(); self.f_port.setRange(1, 65535); self.f_port.setValue(22)
        self.f_user = QLineEdit(); self.f_user.setPlaceholderText("empty = your user name / ~/.ssh/config")
        self.f_pw = QLineEdit(); self.f_pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.f_pw.setPlaceholderText("empty = SSH key or agent")
        self.f_key = QLineEdit(); self.f_key.setPlaceholderText("empty = your usual keys")
        kb = QPushButton("Browse…"); kb.clicked.connect(self._pick_key)
        krow = QHBoxLayout(); krow.addWidget(self.f_key, 1); krow.addWidget(kb)
        self.f_root = QLineEdit(); self.f_root.setPlaceholderText("/srv/music  (the music folder on the server)")
        for lbl, w in (("Name", self.f_name), ("Host", self.f_host), ("Port", self.f_port), ("User", self.f_user),
                       ("Password", self.f_pw), ("Key file", krow), ("Music folder", self.f_root)):
            f.addRow(lbl, w)
        self.test = QPushButton("Test connection"); self.test.clicked.connect(self._test)
        self.status = QLabel(""); self.status.setWordWrap(True)
        f.addRow(self.test, self.status)
        for w in (self.f_name, self.f_host, self.f_user, self.f_pw, self.f_key, self.f_root):
            w.textEdited.connect(self._store)
        self.f_port.valueChanged.connect(self._store)
        row.addWidget(self.form_w, 1)
        lay.addLayout(row, 1)
        note = QLabel("The server needs a normal SSH login with a shell (find, stat, head, tail: any Linux, BSD or "
                      "NAS has them); an SFTP-only account can't be read. The first scan reads the start and end of "
                      "every music file, later ones only what changed.")
        note.setWordWrap(True); note.setObjectName("hint")
        lay.addWidget(note)
        for d in self.servers:
            self._item(d)
        self.list.setCurrentRow(0 if self.servers else -1)
        self._show(self.list.currentRow())

    def _item(self, d):
        it = QListWidgetItem(self._sftp.Server.from_dict(d).title or "New server")
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if self.cfg.lib_enabled(f"sftp:{d['id']}") and d.get("enabled", True)
                         else Qt.CheckState.Unchecked)
        it.setToolTip("Untick to switch this library off without removing it")
        self.list.addItem(it)

    def _cur(self):
        i = self.list.currentRow()
        return self.servers[i] if 0 <= i < len(self.servers) else None

    def _show(self, i):
        d = self._cur()
        self.form_w.setEnabled(d is not None); self.b_rem.setEnabled(d is not None)
        d = d or {}
        for w, k in ((self.f_name, "name"), (self.f_host, "host"), (self.f_user, "user"), (self.f_pw, "password"),
                     (self.f_key, "key_file"), (self.f_root, "root")):
            w.blockSignals(True); w.setText(str(d.get(k) or "")); w.blockSignals(False)
        self.f_port.blockSignals(True); self.f_port.setValue(int(d.get("port") or 22)); self.f_port.blockSignals(False)
        self.status.setText("")

    def _store(self, *_a):
        d = self._cur()
        if d is None:
            return
        d.update(name=self.f_name.text().strip(), host=self.f_host.text().strip(), port=self.f_port.value(),
                 user=self.f_user.text().strip(), password=self.f_pw.text(), key_file=self.f_key.text().strip(),
                 root=self.f_root.text().strip())
        it = self.list.currentItem()
        if it is not None:
            self.list.blockSignals(True); it.setText(self._sftp.Server.from_dict(d).title or "New server")
            self.list.blockSignals(False)

    def _sync_enabled(self, it):
        i = self.list.row(it)
        if 0 <= i < len(self.servers):
            self.servers[i]["enabled"] = it.checkState() == Qt.CheckState.Checked

    def _add(self):
        d = {"id": self._sftp.new_id(), "name": "", "host": "", "port": 22, "user": "", "password": "",
             "key_file": "", "root": "", "enabled": True}
        self.servers.append(d); self._item(d)
        self.list.setCurrentRow(len(self.servers) - 1); self.f_host.setFocus()

    def _remove(self):
        i = self.list.currentRow()
        if 0 <= i < len(self.servers):
            self.servers.pop(i); self.list.takeItem(i)

    def _pick_key(self):
        import os
        path, _f = QFileDialog.getOpenFileName(self, "SSH private key", os.path.expanduser("~/.ssh"))
        if path:
            self.f_key.setText(path); self._store()

    def _test(self):
        d = self._cur()
        if not d or not d.get("host"):
            self.status.setText("Enter the host first."); return
        if not d.get("root"):
            self.status.setText("Enter the music folder on the server."); return
        srv = self._sftp.Server.from_dict(d)
        self.status.setText("Connecting…"); self.test.setEnabled(False)
        c = self._call = _Call(lambda: self._sftp.test(srv), self)
        c.done.connect(lambda msg: (self.status.setText("✓ " + msg), self.test.setEnabled(True)))
        c.failed.connect(lambda msg: (self.status.setText("✗ " + msg), self.test.setEnabled(True)))
        c.start()

    def apply(self):
        """Into the settings: the servers, and which of them are switched off."""
        keep = [d for d in self.servers if d.get("host")]
        self.cfg.sftp_servers = [{k: v for k, v in d.items() if k != "enabled"} for d in keep]
        return [f"sftp:{d['id']}" for d in keep if not d.get("enabled", True)]


class SettingsDialog(QDialog):
    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._closed = False
        self.setWindowTitle("Preferences")
        self.resize(680, 560)
        tabs = QTabWidget()

        # Library
        lib = QWidget(); lv = QVBoxLayout(lib)
        lv.addWidget(QLabel("Music folders (untick to switch a library off without removing it):"))
        self.dirs = QListWidget(); self.dirs.setMinimumHeight(120)
        for d in cfg.library_dirs: self._add_item(d, cfg.lib_enabled(d))
        lv.addWidget(self.dirs)
        row = QHBoxLayout()
        add = QPushButton("Add…"); rem = QPushButton("Remove")
        add.clicked.connect(self._add_dir)
        rem.clicked.connect(lambda: [self.dirs.takeItem(self.dirs.row(i)) for i in self.dirs.selectedItems()])
        row.addWidget(add); row.addWidget(rem); row.addStretch(); lv.addLayout(row)
        self.watch = QCheckBox("Rescan automatically when files are added to these folders")
        self.watch.setChecked(cfg.watch_folders)
        self.inbox = QLineEdit(cfg.inbox_dir)
        self.inbox.setPlaceholderText("Inbox folder (new music dropped here is moved into the library)")
        ib = QPushButton("Browse…"); ib.clicked.connect(lambda: self._pick_into(self.inbox))
        self.inbox_target = QComboBox(); self.inbox_target.setEditable(True)
        self.inbox_target.addItems(cfg.library_dirs); self.inbox_target.setEditText(cfg.inbox_target)
        self.inbox_target.setToolTip("Library folder the inbox files are moved into (empty = the first one)")
        self.inbox_target.lineEdit().setPlaceholderText("The first music folder")
        self.inbox_pattern = QLineEdit(cfg.inbox_pattern)
        self.inbox_pattern.setToolTip("%artist% %albumartist% %album% %title% %track% %disc% %year% %genre%")
        self.inbox.setPlaceholderText("New music dropped here is moved into the library")
        irow = QHBoxLayout(); irow.addWidget(self.inbox, 1); irow.addWidget(ib)
        lv.addWidget(self.watch)
        ibox = QGroupBox("Inbox"); il = QFormLayout(ibox)
        il.addRow("Folder:", irow); il.addRow("Move into:", self.inbox_target); il.addRow("File names:", self.inbox_pattern)
        lv.addWidget(ibox)
        tabs.addTab(lib, "Library")

        # Server
        srv = QWidget(); sv = QVBoxLayout(srv); f = QFormLayout(); sv.addLayout(f); sv.addStretch()
        self.enabled = QCheckBox("Enable this library (untick to hide it and pause syncing)")
        self.enabled.setChecked(cfg.lib_enabled(cfg.NAVIDROME))
        self.url = QLineEdit(cfg.server_url); self.url.setPlaceholderText("https://navidrome.example.com")
        self.user = QLineEdit(cfg.username)
        self.pw = QLineEdit(cfg.password); self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.interval = QSpinBox(); self.interval.setRange(0, 1440); self.interval.setSuffix(" min (0 = manual)")
        self.interval.setValue(cfg.sync_interval_min)
        self.on_start = QComboBox()
        for text, mode in (("Sync automatically", "auto"), ("Ask first", "ask"), ("Don't sync", "off")):
            self.on_start.addItem(text, mode)
        self.on_start.setCurrentIndex(2 if not cfg.sync_on_start else 1 if cfg.sync_start_ask else 0)
        self.on_start.setToolTip("What to do about the Navidrome sync each time Hivefi starts")
        self.scrobble = QCheckBox("Scrobble plays to the server"); self.scrobble.setChecked(cfg.scrobble)
        self.bitrate = QComboBox()
        for label, v in (("Original (no transcoding)", 0), ("320 kbps", 320), ("192 kbps", 192), ("128 kbps", 128)):
            self.bitrate.addItem(label, v)
        self.bitrate.setCurrentIndex(max(0, self.bitrate.findData(cfg.max_bitrate)))
        self.status = QLabel("")
        test = QPushButton("Test connection"); test.clicked.connect(self._test)
        self.server_libs = QListWidget(); self.server_libs.setMaximumHeight(90)
        self.server_libs.setToolTip("Which of the server's libraries (music folders) to sync. All ticked = everything.")
        self._fill_server_libs(cfg.server_folder_names)
        load = QPushButton("Load libraries from server"); load.clicked.connect(self._load_libs)
        self.libs_status = QLabel("")
        for lbl, w in (("Server URL", self.url), ("Username", self.user), ("Password", self.pw),
                       ("Sync every", self.interval), ("Streaming quality", self.bitrate)):
            f.addRow(lbl, w)
        f.addRow(self.enabled)
        f.addRow("Libraries to sync", self.server_libs)
        f.addRow(load, self.libs_status)
        f.addRow("When the app starts:", self.on_start); f.addRow(self.scrobble); f.addRow(test, self.status)
        tabs.addTab(srv, "Navidrome / Subsonic")
        self.sftp_tab = SftpTab(cfg)
        tabs.addTab(self.sftp_tab, "SSH / SFTP")

        self.tray = QCheckBox("Show system tray icon"); self.tray.setChecked(cfg.show_tray)
        self.menu_sep = QCheckBox("Show the menu bar (File, Edit, View…) in its own window instead of in the main window")
        self.menu_sep.setChecked(cfg.menu_separate)
        self.own_bar = QCheckBox("Use the program's own window buttons instead of the system title bar")
        self.own_bar.setToolTip("Minimise, maximise and close sit in the menu bar's corner, or at the right of the top "
                                "toolbar row when the menu is in the desktop's panel or in its own window.\n"
                                "Drag the empty part of the menu bar or of a top toolbar to move the window.")
        self.own_bar.setChecked(cfg.own_titlebar)
        self.ui_scale = QComboBox()
        for pct in sorted({75, 90, 100, 110, 125, 150, 175, 200, int(cfg.ui_scale)}):
            self.ui_scale.addItem(f"{pct} %", pct)
        self.ui_scale.setCurrentIndex(self.ui_scale.findData(int(cfg.ui_scale)))
        self.ui_scale.setToolTip("Size of everything in the program (text, buttons, covers). Takes effect after a restart.")
        self.close_tray = QCheckBox("Keep playing in the tray when the window is closed")
        self.close_tray.setChecked(cfg.close_to_tray)
        self.write_rt = QCheckBox("Write star ratings into local files' tags"); self.write_rt.setChecked(cfg.write_ratings)
        self.anims = QCheckBox("Animations (short fades when switching tabs, jumping and opening albums)")
        self.anims.setChecked(cfg.animations)
        self.dev_popup = QCheckBox("Open the Devices window when an iPod or Rockbox player is plugged in")
        self.dev_popup.setChecked(cfg.device_popup)
        self.updates = QCheckBox("Check for updates on startup"); self.updates.setChecked(cfg.check_updates)
        self.gh_token = QLineEdit(cfg.github_token); self.gh_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.gh_token.setPlaceholderText("GitHub token (optional; defaults to the gh CLI login)")
        self.resume = QComboBox()
        for label, v in (("Reopen the last queue, paused at the saved position", "paused"),
                         ("Reopen the last queue and keep playing if it was playing", "play"),
                         ("Don't restore the queue", "off")):
            self.resume.addItem(label, v)
        self.resume.setCurrentIndex(max(0, self.resume.findData(cfg.resume_mode)))
        self.vis_on = QCheckBox("Visualizer analysers in the audio chain (about 1% CPU)")
        self.vis_on.setChecked(cfg.vis_enabled)
        self.lb_token = QLineEdit(cfg.listenbrainz_token); self.lb_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.lb_token.setPlaceholderText("Empty = don't scrobble")
        self.lb_url = QLineEdit(cfg.listenbrainz_url)
        self.lb_status = QLabel(""); lb_test = QPushButton("Test"); lb_test.clicked.connect(self._test_lb)
        lbrow = QHBoxLayout(); lbrow.addWidget(self.lb_token, 1); lbrow.addWidget(lb_test)
        self.lf_key = QLineEdit(cfg.lastfm_key)
        self.lf_secret = QLineEdit(cfg.lastfm_secret); self.lf_secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.lf_session, self.lf_user, self._lf_token = cfg.lastfm_session, cfg.lastfm_user, ""
        self.lf_status = QLabel(self._lf_text())
        self.lf_connect = QPushButton("Connect"); self.lf_connect.clicked.connect(self._lf_step)
        lf_off = QPushButton("Disconnect"); lf_off.clicked.connect(self._lf_disconnect)
        self.lf_love = QCheckBox("Starring a song also loves it on Last.fm"); self.lf_love.setChecked(cfg.lastfm_love_stars)
        lfrow = QHBoxLayout(); lfrow.addWidget(self.lf_connect); lfrow.addWidget(lf_off); lfrow.addStretch()
        self.notify_on = QCheckBox("Show a notification when the song changes")
        self.notify_on.setChecked(cfg.notify_track)
        self.notify_idle = QCheckBox("Only while Hivefi is not the window in front")
        self.notify_idle.setChecked(cfg.notify_only_inactive)
        self.notify_idle.setEnabled(cfg.notify_track); self.notify_on.toggled.connect(self.notify_idle.setEnabled)
        idle_row = QHBoxLayout(); idle_row.addSpacing(24); idle_row.addWidget(self.notify_idle)
        self.articles = QLineEdit(", ".join(cfg.ignore_articles))
        self.articles.setToolTip("Artists and albums sort without these leading words: 'The Beatles' is filed under B")
        self.ly_online = QCheckBox("Look up lyrics online (LRCLIB) when a track has none")
        self.ly_online.setToolTip("Sends the artist, title, album and length to lrclib.net")
        self.ly_online.setChecked(cfg.lyrics_online)
        self.ly_save = QCheckBox("Save found lyrics as a .lrc / .txt file next to the song")
        self.ly_save.setChecked(cfg.lyrics_save_sidecar)

        def group(title, *rows):
            box = QGroupBox(title); bl = QVBoxLayout(box)
            for r in rows:
                if isinstance(r, tuple):                        # (label, widget) on one line
                    h = QHBoxLayout(); h.addWidget(QLabel(r[0])); h.addWidget(r[1]); h.addStretch(); bl.addLayout(h)
                elif isinstance(r, QWidget): bl.addWidget(r)
                else: bl.addLayout(r)
            return box

        def hint(text):
            lbl = QLabel(text); lbl.setWordWrap(True); lbl.setObjectName("hint"); return lbl
        gen = QWidget(); gl = QVBoxLayout(gen)
        gl.addWidget(group("Window", self.own_bar, self.menu_sep, ("Interface scale:", self.ui_scale), self.tray,
                           self.close_tray, self.notify_on, idle_row, self.anims, self.dev_popup))
        gl.addWidget(group("Start-up", self.resume, self.vis_on, self.updates, self.gh_token))
        art = QHBoxLayout(); art.addWidget(QLabel("Ignore leading words:")); art.addWidget(self.articles, 1)
        gl.addWidget(group("Library", art, hint("Comma separated: with \"the\", The Beatles sort under B."),
                           self.write_rt, self.ly_online, self.ly_save))
        gl.addStretch()
        tabs.addTab(gen, "General")

        scr = QWidget(); sl = QVBoxLayout(scr)
        lbform = QFormLayout(); lbform.addRow("User token:", lbrow); lbform.addRow("Server:", self.lb_url)
        lbbox = QGroupBox("ListenBrainz"); lbl_ = QVBoxLayout(lbbox)
        lbl_.addWidget(hint("Your token is on listenbrainz.org → Settings → User token."))
        lbl_.addLayout(lbform); lbl_.addWidget(self.lb_status)
        lfform = QFormLayout(); lfform.addRow("API key:", self.lf_key); lfform.addRow("Shared secret:", self.lf_secret)
        lfbox = QGroupBox("Last.fm"); lfl = QVBoxLayout(lfbox)
        lfl.addWidget(hint("Create a free API account at last.fm/api/account/create, then Connect."))
        lfl.addLayout(lfform); lfrow.insertWidget(lfrow.count() - 1, self.lf_status); lfl.addLayout(lfrow)
        lfl.addWidget(self.lf_love)
        sl.addWidget(lbbox); sl.addWidget(lfbox); sl.addStretch()
        tabs.addTab(scr, "Scrobbling")

        self.panels_tab = PanelsTab(parent) if hasattr(parent, "panel_specs") else None
        if self.panels_tab:
            tabs.addTab(self.panels_tab, "Panels")
        self.hotkeys_tab = HotkeysTab(parent) if hasattr(parent, "shortcut_actions") else None
        if self.hotkeys_tab:
            tabs.addTab(self.hotkeys_tab, "Hotkeys")

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self); lay.addWidget(tabs); lay.addWidget(bb)

    def _pick_into(self, edit):
        d = QFileDialog.getExistingDirectory(self, "Choose folder", edit.text())
        if d:
            edit.setText(d)

    def _add_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Add music folder")
        if d and d not in self.folders():
            self._add_item(d, True)

    def _add_item(self, path, enabled):
        from PyQt6.QtWidgets import QListWidgetItem
        it = QListWidgetItem(path)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
        self.dirs.addItem(it)

    def disabled_folders(self):
        return [self.dirs.item(i).text() for i in range(self.dirs.count())
                if self.dirs.item(i).checkState() != Qt.CheckState.Checked]

    def folders(self):
        return [self.dirs.item(i).text() for i in range(self.dirs.count())]

    def _api(self):
        return Subsonic(self.url.text().strip(), self.user.text().strip(), self.pw.text(), timeout=10)

    def _async(self, fn, ok, fail):
        t = _Call(fn)                                    # no parent: it may outlive the dialog
        _RUNNING.add(t); t.finished.connect(lambda: _RUNNING.discard(t))
        t.done.connect(lambda r: self._closed or ok(r))  # ignore results that arrive after the dialog closed
        t.failed.connect(lambda e: self._closed or fail(e))
        t.start()

    def done(self, r):
        self._closed = True
        super().done(r)

    def _lf_text(self):
        return f"✔ Connected as {self.lf_user or 'a user'}" if self.lf_session else "Not connected"

    def _lf_base(self):
        return getattr(self.cfg, "lastfm_url", "https://ws.audioscrobbler.com/2.0/")

    def _lf_step(self):
        """Step 1: open the authorisation page. Step 2 (same button): collect the session once the user allowed it."""
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        from .. import lastfm
        key, secret = self.lf_key.text().strip(), self.lf_secret.text().strip()
        if not key or not secret:
            self.lf_status.setText("Enter the API key and the shared secret first"); return
        if not self._lf_token:
            self.lf_status.setText("Contacting Last.fm…")
            def ok(token):
                self._lf_token = token
                QDesktopServices.openUrl(QUrl(lastfm.auth_url(key, token)))
                self.lf_connect.setText("I have allowed Hivefi — finish")
                self.lf_status.setText("Allow Hivefi in the browser window that opened, then press the button again")
            self._async(lambda: lastfm.get_token(key, secret, self._lf_base()), ok,
                        lambda e: self.lf_status.setText(f"✘ {e}"))
            return
        token = self._lf_token
        def done(res):
            self.lf_session, self.lf_user = res
            self._lf_token = ""; self.lf_connect.setText("Connect"); self.lf_status.setText(self._lf_text())
        def failed(e):
            self._lf_token = ""; self.lf_connect.setText("Connect"); self.lf_status.setText(f"✘ {e}")
        self._async(lambda: lastfm.get_session(token, key, secret, self._lf_base()), done, failed)

    def _lf_disconnect(self):
        self.lf_session = self.lf_user = self._lf_token = ""
        self.lf_connect.setText("Connect"); self.lf_status.setText(self._lf_text())

    def _test_lb(self):
        from .. import listenbrainz
        tok, url = self.lb_token.text().strip(), self.lb_url.text().strip() or listenbrainz.DEFAULT_URL
        self.lb_status.setText("Testing…")
        self._async(lambda: listenbrainz.validate(tok, url),
                    lambda user: self.lb_status.setText(f"✔ Token belongs to {user or 'a user'}"),
                    lambda e: self.lb_status.setText(f"✘ {e}"))

    def _test(self):
        self.status.setText("Testing…")
        self._async(lambda: self._api().ping(), lambda _r: self.status.setText("✔ Connected"),
                    lambda e: self.status.setText(f"✘ {e}"))

    def _fill_server_libs(self, names: dict):
        """names: id -> name. Ticked = synced; the stored selection [] means all."""
        chosen = set(self.cfg.server_folders)
        self.server_libs.clear()
        for fid, name in names.items():
            it = QListWidgetItem(name); it.setData(Qt.ItemDataRole.UserRole, fid)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if not chosen or fid in chosen else Qt.CheckState.Unchecked)
            self.server_libs.addItem(it)
        self.server_libs.setEnabled(bool(names))

    def _load_libs(self):
        self.libs_status.setText("Loading…")
        def ok(folders):
            self.libs_status.setText(f"{len(folders)} librar{'y' if len(folders) == 1 else 'ies'}" if folders
                                     else "The server reports no separate libraries")
            self._fill_server_libs({f["id"]: f["name"] for f in folders})
        self._async(lambda: self._api().music_folders(), ok, lambda e: self.libs_status.setText(f"✘ {e}"))

    def chosen_server_folders(self):
        """(ids to sync — [] means all —, id -> name of every known library)."""
        items = [self.server_libs.item(i) for i in range(self.server_libs.count())]
        names = {it.data(Qt.ItemDataRole.UserRole): it.text() for it in items}
        ticked = [it.data(Qt.ItemDataRole.UserRole) for it in items if it.checkState() == Qt.CheckState.Checked]
        return ([] if len(ticked) in (0, len(items)) else ticked), names

    def apply(self):
        if self.panels_tab:
            self.panels_tab.apply_to_window()
        if self.hotkeys_tab:
            self.hotkeys_tab.apply_to_window()
        c = self.cfg
        c.library_dirs = self.folders()
        server_parts = [k for k in c.libraries_off if k.startswith(c.NAVIDROME + ":")]    # set from View → Libraries
        sftp_off = self.sftp_tab.apply()
        c.libraries_off = self.disabled_folders() + ([] if self.enabled.isChecked() else [c.NAVIDROME]) \
            + server_parts + sftp_off
        c.server_url, c.username, c.password = self.url.text().strip(), self.user.text().strip(), self.pw.text()
        c.sync_interval_min, c.sync_on_start = self.interval.value(), self.on_start.currentData() != "off"
        c.sync_start_ask = self.on_start.currentData() == "ask"
        c.scrobble, c.max_bitrate = self.scrobble.isChecked(), self.bitrate.currentData()
        c.show_tray, c.close_to_tray = self.tray.isChecked(), self.close_tray.isChecked()
        c.menu_separate = self.menu_sep.isChecked(); c.own_titlebar = self.own_bar.isChecked()
        c.ui_scale = int(self.ui_scale.currentData())
        c.server_folders, names = self.chosen_server_folders()
        if names:
            c.server_folder_names = names
        c.lastfm_key, c.lastfm_secret = self.lf_key.text().strip(), self.lf_secret.text().strip()
        c.lastfm_session, c.lastfm_user, c.lastfm_love_stars = self.lf_session, self.lf_user, self.lf_love.isChecked()
        c.notify_track, c.notify_only_inactive = self.notify_on.isChecked(), self.notify_idle.isChecked()
        c.ignore_articles = [w.strip() for w in self.articles.text().split(",") if w.strip()]
        c.watch_folders, c.inbox_dir = self.watch.isChecked(), self.inbox.text().strip()
        c.inbox_target, c.inbox_pattern = self.inbox_target.currentText().strip(), self.inbox_pattern.text().strip() or c.inbox_pattern
        c.lyrics_online, c.lyrics_save_sidecar = self.ly_online.isChecked(), self.ly_save.isChecked()
        c.listenbrainz_token = self.lb_token.text().strip()
        c.listenbrainz_url = self.lb_url.text().strip() or "https://api.listenbrainz.org"
        c.resume_mode, c.vis_enabled = self.resume.currentData(), self.vis_on.isChecked()
        c.write_ratings = self.write_rt.isChecked()
        c.animations = self.anims.isChecked()
        c.device_popup = self.dev_popup.isChecked()
        from . import anim; anim.ENABLED[0] = c.animations
        c.check_updates, c.github_token = self.updates.isChecked(), self.gh_token.text().strip()
        c.save()
