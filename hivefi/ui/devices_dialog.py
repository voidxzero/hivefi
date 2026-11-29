"""The Devices window: a connected iPod or Rockbox player, what it is, the music and playlists on it, and what part of
the library is synced to it."""
import os
from collections import Counter

from PyQt6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSortFilterProxyModel, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPalette
from PyQt6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                             QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QRadioButton, QSplitter,
                             QStackedWidget,
                             QTabWidget, QTableView, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .. import convert, devices, gpod, organizer
from ..progress import Tracker, fmt_eta, fmt_speed
from ..stats import fmt_size
from .device_files import DeviceFiles
from .icons import glyph_icon
from .models import fmt_time

MUSIC_COLOR, OTHER_COLOR = QColor("#4a90d9"), QColor("#e0a030")
NAMINGS = [   # the File names choices of the Sync tab (any pattern can be typed too)
    ("Artist / Album / 01 - Title", organizer.DEFAULT_PATTERN),
    ("Artist / Year - Album / 01 - Title", "%albumartist%/%year% - %album%/%disc%%track% - %title%"),
    ("Artist / Album (Year) / 01 Title", "%albumartist%/%album% (%year%)/%disc%%track% %title%"),
    ("Artist - Album / 01 - Title", "%albumartist% - %album%/%disc%%track% - %title%"),
    ("Artist / Album / 01 - Artist - Title", "%albumartist%/%album%/%disc%%track% - %artist% - %title%"),
    ("Genre / Artist / Album / 01 - Title", "%genre%/%albumartist%/%album%/%disc%%track% - %title%"),
    ("Album / 01 - Title", "%album%/%disc%%track% - %title%"),
    ("Artist - Title (one folder)", "%artist% - %title%"),
]


class StorageBar(QWidget):
    """Music | other files | free, like iTunes' capacity bar."""

    def __init__(self):
        super().__init__()
        self.parts, self.total = [], 0
        self.setMinimumHeight(22)

    def set_parts(self, parts, total):
        self.parts, self.total = parts, total
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        free_col = self.palette().color(QPalette.ColorRole.Base)
        p.setPen(self.palette().color(QPalette.ColorRole.Mid))
        p.setBrush(free_col)
        p.drawRoundedRect(r, 5, 5)
        if self.total <= 0:
            return
        x = r.left()
        p.setClipRect(r)
        p.setPen(Qt.PenStyle.NoPen)
        for _label, n, col in self.parts:
            w = r.width() * n / self.total
            if w > 0:
                p.setBrush(col)
                p.drawRect(QRectF(x, r.top(), w, r.height()))
                x += w


COLUMNS = [("Title", "title"), ("Artist", "artist"), ("Album", "album"), ("#", "track_no"), ("Time", "duration"),
           ("Format", "suffix"), ("Size", "size"), ("Plays", "play_count"), ("Rating", "rating")]


class TrackModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.tracks = []

    def set_tracks(self, tracks):
        self.beginResetModel(); self.tracks = list(tracks); self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.tracks)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, s, o, role=Qt.ItemDataRole.DisplayRole):
        if o == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[s][0]

    def data(self, idx, role=Qt.ItemDataRole.DisplayRole):
        t = self.tracks[idx.row()]
        key = COLUMNS[idx.column()][1]
        v = t.get(key)
        if role == Qt.ItemDataRole.UserRole:                     # sort key
            return v if isinstance(v, (int, float)) else str(v or "").casefold()
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if key == "duration":
            return fmt_time(v)
        if key == "size":
            return fmt_size(v or 0)
        if key == "rating":
            return "★" * int(v or 0)
        if key in ("track_no", "play_count"):
            return str(v) if v else ""
        if key == "suffix":
            return (v or "").upper()
        return str(v or "")


def _checklist(items, checked, placeholder):
    """A filter box over a list of checkable items [(key, label)]; returns (widget, list)."""
    w = QWidget(); lay = QVBoxLayout(w); lay.setContentsMargins(0, 4, 0, 0)
    flt = QLineEdit(); flt.setPlaceholderText(placeholder); flt.setClearButtonEnabled(True)
    lst = QListWidget()
    for key, label in items:
        it = QListWidgetItem(label)
        it.setData(Qt.ItemDataRole.UserRole, key)
        it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        it.setCheckState(Qt.CheckState.Checked if key in checked else Qt.CheckState.Unchecked)
        lst.addItem(it)
    flt.textChanged.connect(lambda s: [lst.item(i).setHidden(s.casefold() not in lst.item(i).text().casefold())
                                       for i in range(lst.count())])
    row = QHBoxLayout()
    for text, state in (("Check shown", Qt.CheckState.Checked), ("Uncheck shown", Qt.CheckState.Unchecked)):
        b = QPushButton(text)
        b.clicked.connect(lambda _c, st=state: [lst.item(i).setCheckState(st) for i in range(lst.count())
                                                if not lst.item(i).isHidden()])
        row.addWidget(b)
    row.addStretch(1)
    lay.addWidget(flt); lay.addWidget(lst, 1); lay.addLayout(row)
    return w, lst


class _Job(QThread):
    """A device job off the window's thread: fn(progress) with a Tracker, so the window gets counts and speed."""
    progress = pyqtSignal(object)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(Tracker(self.progress.emit)))
        except Exception as e:  # noqa: BLE001 - shown in the window
            self.failed.emit(str(e) or type(e).__name__)


class DevicesWindow(QDialog):
    def __init__(self, main):
        super().__init__(main)
        self.main, self.cfg = main, main.cfg
        self.setWindowTitle("Devices")
        self.resize(900, 640)
        self.devs, self.dev, self.lib = [], None, None
        self._busy, self._cancel = False, False
        self._profile = None
        self._lists = {}
        self._battery = {}                                   # uid -> battery text (asking can take seconds)
        self._pls = []
        self._job = None
        self._want_uid = None                                # select this device once the list is in

        self.combo = QComboBox(); self.combo.setMinimumWidth(260)
        self.combo.currentIndexChanged.connect(self._select)
        self.b_refresh = QPushButton("Refresh"); self.b_refresh.clicked.connect(self.refresh_devices)
        self.b_folder = QPushButton("Add Folder…"); self.b_folder.clicked.connect(self._add_folder)
        self.b_folder.setToolTip("Use a player or phone mounted somewhere Hivefi does not look (any folder: a Rockbox or "
                                 "iPod folder is recognised, anything else is shown as plain folders)")
        self.b_eject = QPushButton(); self.b_eject.clicked.connect(self._eject)
        self.b_eject.setIcon(glyph_icon("eject")); self.b_eject.setIconSize(QSize(18, 18))
        self.b_eject.setToolTip("Eject the device"); self.b_eject.setAccessibleName("Eject")
        self.top_w = QWidget(); top = QHBoxLayout(self.top_w); top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(QLabel("Device:")); top.addWidget(self.combo, 1)
        for b in (self.b_refresh, self.b_folder, self.b_eject):
            top.addWidget(b)

        self.stack = QStackedWidget()
        self.empty = QLabel("No iPod or Rockbox player is connected.\n\nConnect one with USB (an iPod with Apple's "
                            "firmware must have disk use enabled), wait until it is mounted, then press Refresh.")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter); self.empty.setWordWrap(True)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_summary(), "Summary")
        self.tabs.addTab(self._build_music(), "Music")
        self.files = DeviceFiles(self._start, main)
        self.files.changed.connect(self._files_changed)
        self.tabs.addTab(self.files, "Files")
        self.tabs.currentChanged.connect(self._tab_changed)
        self._files_dirty = False
        self.tabs.addTab(self._build_playlists(), "Playlists")
        self.tabs.addTab(self._build_sync(), "Sync")
        self.stack.addWidget(self.empty); self.stack.addWidget(self.tabs)

        self.status = QLabel(""); self.status.setWordWrap(True)
        self.pbar = QProgressBar(); self.pbar.setTextVisible(True); self.pbar.hide()
        self.speed = QLabel(""); self.speed.setMinimumWidth(150)
        self.speed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter); self.speed.hide()
        self.b_cancel = QPushButton("Cancel"); self.b_cancel.clicked.connect(self._do_cancel); self.b_cancel.hide()
        prow = QHBoxLayout(); prow.addWidget(self.pbar, 1); prow.addWidget(self.speed); prow.addWidget(self.b_cancel)
        self.sub_w = QWidget(); srow = QHBoxLayout(self.sub_w); srow.setContentsMargins(0, 0, 0, 0)
        self.sub_label = QLabel(""); self.sub_label.setObjectName("hint")
        self.sub_bar = QProgressBar(); self.sub_bar.setRange(0, 100); self.sub_bar.setMaximumHeight(12)
        self.sub_bar.setTextVisible(False); self.sub_bar.setMaximumWidth(260)
        srow.addWidget(self.sub_label, 1); srow.addWidget(self.sub_bar)
        self.sub_w.hide()                                    # a file being converted: its own progress
        lay = QVBoxLayout(self)
        lay.addWidget(self.top_w); lay.addWidget(self.stack, 1); lay.addWidget(self.status); lay.addLayout(prow)
        lay.addWidget(self.sub_w)
        self._sum_timer = QTimer(self, singleShot=True, interval=150, timeout=self._update_selection_summary)
        self._first = True
        self.refresh_devices()

    # --- pages -------------------------------------------------------------------------------------------------------
    def _build_summary(self):
        w = QWidget(); lay = QVBoxLayout(w)
        self.title = QLabel(); f = self.title.font(); f.setPointSizeF(f.pointSizeF() * 1.6); f.setBold(True)
        self.title.setFont(f)
        self.info = QFormLayout()
        self.bar = StorageBar()
        self.legend = QLabel(); self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.note = QLabel(); self.note.setWordWrap(True)
        lay.addWidget(self.title); lay.addLayout(self.info); lay.addSpacing(12)
        lay.addWidget(self.bar); lay.addWidget(self.legend); lay.addSpacing(8); lay.addWidget(self.note); lay.addStretch(1)
        return w

    def _build_music(self):
        w = QWidget(); lay = QVBoxLayout(w)
        self.filter = QLineEdit(); self.filter.setPlaceholderText("Search the music on the device")
        self.filter.setClearButtonEnabled(True)
        self.model = TrackModel()
        self.proxy = QSortFilterProxyModel(); self.proxy.setSourceModel(self.model)
        self.proxy.setFilterKeyColumn(-1); self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setSortRole(Qt.ItemDataRole.UserRole)
        self.filter.textChanged.connect(self.proxy.setFilterFixedString)
        self.table = QTableView(); self.table.setModel(self.proxy); self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide(); self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, wd in enumerate((220, 160, 180, 36, 54, 56, 70, 46)):
            self.table.setColumnWidth(i, wd)
        self.table.sortByColumn(1, Qt.SortOrder.AscendingOrder)
        self.b_add = QPushButton("Add Library Selection"); self.b_add.clicked.connect(self._add_selection)
        self.b_add.setToolTip("Send the tracks selected in the main window to the device")
        self.b_remove = QPushButton("Remove from Device…"); self.b_remove.clicked.connect(self._remove)
        self.b_copy = QPushButton("Copy to Computer…"); self.b_copy.clicked.connect(self._copy_out)
        self.b_newpl = QPushButton("New Playlist from Selection…"); self.b_newpl.clicked.connect(self._new_playlist)
        row = QHBoxLayout()
        for b in (self.b_add, self.b_remove, self.b_copy, self.b_newpl):
            row.addWidget(b)
        row.addStretch(1)
        self.music_info = QLabel()
        lay.addWidget(self.filter); lay.addWidget(self.table, 1); lay.addLayout(row); lay.addWidget(self.music_info)
        return w

    def _build_playlists(self):
        w = QWidget(); lay = QVBoxLayout(w)
        sp = QSplitter()
        self.pl_list = QListWidget(); self.pl_list.currentRowChanged.connect(self._show_playlist)
        self.pl_tracks = QTreeWidget(); self.pl_tracks.setHeaderLabels(["#", "Title", "Artist", "Album", "Time"])
        self.pl_tracks.setRootIsDecorated(False)
        sp.addWidget(self.pl_list); sp.addWidget(self.pl_tracks); sp.setSizes([220, 600])
        self.b_delpl = QPushButton("Delete Playlist"); self.b_delpl.clicked.connect(self._delete_playlist)
        row = QHBoxLayout(); row.addWidget(self.b_delpl); row.addStretch(1)
        lay.addWidget(sp, 1); lay.addLayout(row)
        self._pls = []
        return w

    def _build_sync(self):
        w = QWidget(); lay = QVBoxLayout(w)
        self.r_all = QRadioButton("All music"); self.r_sel = QRadioButton("Only the artists, albums, genres and "
                                                                           "playlists checked below")
        self.what = QButtonGroup(w); self.what.addButton(self.r_all); self.what.addButton(self.r_sel)
        self.r_all.toggled.connect(self._profile_changed)
        self.choice = QTabWidget()
        opts = QGridLayout()
        self.o_fmt = QComboBox(); self.o_conv = QComboBox()
        for k, label in devices.CONVERT.items():
            self.o_conv.addItem(label, k)
        self.o_dir = QLineEdit(); self.o_dir.setPlaceholderText("the top of the device")
        self.o_server = QCheckBox("Include server (Navidrome) tracks (they are downloaded)")
        self.o_pls = QCheckBox("Put the checked playlists on the device too")
        self.o_plays = QCheckBox("Copy play counts from the iPod into the library (and scrobble them)")
        self.o_plays.setToolTip("Songs played on the iPod count as plays here, at the time they were played, as soon "
                                "as the iPod is read")
        self.o_remove = QCheckBox("Remove music an earlier sync put there that is no longer chosen")
        self.o_remove.setToolTip("Only what Hivefi itself put on the device is ever removed by a sync")
        self.o_recopy = QCheckBox("Copy everything again, even what is already there (repairs damaged copies)")
        self.o_recopy.setToolTip("For this sync only: files that look current are written again")
        self.l_dir = QLabel("Music folder")
        self.l_names = QLabel("File names")
        self.o_names = QComboBox(); self.o_names.setEditable(True)
        self.o_names.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for label, pat in NAMINGS:
            self.o_names.addItem(f"{label}:  {pat}", pat)
        self.o_names.setToolTip("How files are named below the music folder. Pick one or type your own with "
                                + ", ".join(f"%{x}%" for x in organizer.TOKENS) + "; / makes folders.\n"
                                "Changing it renames the files an earlier sync put there; nothing is sent again.")
        self.names_preview = QLabel(""); self.names_preview.setObjectName("hint")
        opts.addWidget(QLabel("Convert"), 0, 0); opts.addWidget(self.o_conv, 0, 1)
        opts.addWidget(QLabel("to"), 0, 2); opts.addWidget(self.o_fmt, 0, 3)
        opts.addWidget(self.l_dir, 1, 0); opts.addWidget(self.o_dir, 1, 1, 1, 3)
        opts.addWidget(self.l_names, 7, 0); opts.addWidget(self.o_names, 7, 1, 1, 3)
        opts.addWidget(self.names_preview, 8, 1, 1, 3)
        opts.addWidget(self.o_server, 2, 0, 1, 4); opts.addWidget(self.o_pls, 3, 0, 1, 4)
        opts.addWidget(self.o_remove, 4, 0, 1, 4); opts.addWidget(self.o_plays, 5, 0, 1, 4)
        opts.addWidget(self.o_recopy, 6, 0, 1, 4)
        opts.setColumnStretch(3, 1)
        for sig in (self.o_fmt.currentIndexChanged, self.o_conv.currentIndexChanged):
            sig.connect(self._profile_changed)
        self.o_dir.editingFinished.connect(self._profile_changed)
        self.o_names.activated.connect(self._naming_picked)
        self.o_names.lineEdit().editingFinished.connect(self._profile_changed)
        self.o_names.lineEdit().textEdited.connect(lambda _t: self._preview_names())
        for c in (self.o_server, self.o_pls, self.o_remove, self.o_plays):
            c.toggled.connect(self._profile_changed)
        self.sel_info = QLabel(); self.sel_info.setWordWrap(True)
        self.b_preview = QPushButton("Preview"); self.b_preview.clicked.connect(lambda: self._sync(dry=True))
        self.b_sync = QPushButton("Sync Now"); self.b_sync.clicked.connect(lambda: self._sync(dry=False))
        self.b_sync.setDefault(True)
        row = QHBoxLayout(); row.addWidget(self.sel_info, 1); row.addWidget(self.b_preview); row.addWidget(self.b_sync)
        lay.addWidget(self.r_all); lay.addWidget(self.r_sel); lay.addWidget(self.choice, 1)
        lay.addLayout(opts); lay.addLayout(row)
        return w

    # --- devices -----------------------------------------------------------------------------------------------------
    def refresh_devices(self, select_uid=None):
        """Look for players in the background (reading an iPod's system files and asking for its battery can take
        seconds; the window stays responsive and greyed out meanwhile)."""
        if select_uid:
            self._want_uid = select_uid
        if self._busy:
            return
        folders = list(self.cfg.device_folders)

        def find(_prog):
            found = devices.find(folders)
            return found, {d.uid: devices.battery(d) for d in found}
        self._start(find, self._found, "Looking for devices…")

    def _found(self, result):
        found, batt = result
        self._battery.update(batt)
        cur = self._want_uid or (self.dev.uid if self.dev else None)
        self._want_uid = None
        if self.dev and cur != self.dev.uid:
            self.dev = None                                   # another device was asked for: open it afresh
        self.devs = found
        self.combo.blockSignals(True)
        self.combo.clear()
        for d in self.devs:
            self.combo.addItem(f"{d.title}  —  {d.kind_label}", d.uid)
        self.combo.blockSignals(False)
        i = next((n for n, d in enumerate(self.devs) if d.uid == cur), 0)
        if self.devs:
            if self.dev and self.devs[i].uid == self.dev.uid:
                self.combo.setCurrentIndex(i); self.dev = self.devs[i]; self._fill_summary()
            else:
                self.combo.setCurrentIndex(i); self._select(i)
        else:
            self._close_lib(); self.dev = None
            self.stack.setCurrentWidget(self.empty)
        self._enable_top()

    def device_by_uid(self, uid):
        return next((d for d in self.devs if d.uid == uid), None)

    def _close_lib(self):
        if self.lib is not None and hasattr(self.lib, "close"):
            self.lib.close()
        self.lib = None

    def _select(self, i):
        if i < 0 or i >= len(self.devs) or self._busy:
            return
        self._close_lib()
        self.dev = self.devs[i]
        self.lib = devices.open_library(self.dev)
        self._profile = devices.clean_profile(self.cfg.devices.get(self.dev.uid), self.dev.kind)
        self.stack.setCurrentWidget(self.tabs)
        self.tabs.setTabVisible(self.tabs.indexOf(self.files), self.dev.files)
        self.files.set_root(self.dev.mount if self.dev.files else "")
        self._files_dirty = False
        self.model.set_tracks([])
        self._fill_summary(); self._fill_sync()
        writable = self.lib.writable
        for b in (self.b_add, self.b_remove, self.b_newpl, self.b_delpl, self.b_sync, self.b_preview):
            b.setEnabled(writable)
        if writable:
            self._load()
        else:
            self.status.setText(self.lib.why_not)

    def _load(self):
        lib = self.lib

        def load(prog):
            tracks = lib.load(prog, lambda: self._cancel)
            return tracks, lib.playlists()
        self._start(load, lambda r: self._loaded(r[0], r[1]), "Reading the device…")

    def _loaded(self, _tracks=None, pls=None):
        i = self.combo.currentIndex()
        if self.dev and i >= 0:                              # an iPod's own name is known once its database is read
            self.combo.setItemText(i, f"{self.dev.title}  —  {self.dev.kind_label}")
        self.model.set_tracks(self.lib.tracks)
        if self.status.text().startswith("Reading"):
            self.status.setText("")
        self.music_info.setText(f"{len(self.lib.tracks)} tracks, {fmt_size(self.lib.music_bytes)}")
        self._fill_playlists(pls); self._fill_summary()
        if _tracks is not None:                              # just read from the device
            QTimer.singleShot(0, self._import_plays)

    def _import_plays(self):
        """Plays counted on the iPod since it was last written go into the library first: any later write (a sync,
        a removal) empties the iPod's counter."""
        if not (self.lib and hasattr(self.lib, "new_plays") and self._profile.get("import_plays")) or self._busy:
            return
        new = self.lib.new_plays(self.main._tracks())
        if not new:
            return
        n = self.main.record_outside_plays([(t, c, when) for t, c, when, _p in new])
        msg = f"Copied {n} play(s) of {len(new)} track(s) from the iPod into the library."
        self._start(lambda _p: self.lib.ack_plays(new), lambda _r: (self._loaded(), self.status.setText(msg)),
                    "Updating the iPod's play counter…")

    def _fill_summary(self):
        d = self.dev
        if not d:
            return
        self.title.setText(d.title)
        while self.info.rowCount():
            self.info.removeRow(0)
        for label, value in devices.summary(d, self.lib, battery=self._battery.get(d.uid, "")):
            v = QLabel(value); v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.info.addRow(label + ":", v)
        total, used, free = devices.storage(d.mount)
        music = min(self.lib.music_bytes if self.lib else 0, used)
        self.bar.set_parts([("Music", music, MUSIC_COLOR), ("Other", used - music, OTHER_COLOR)], total)
        sw = lambda c: f"<span style='color:{c.name()}'>■</span>"  # noqa: E731
        self.legend.setText(f"{sw(MUSIC_COLOR)} Music {fmt_size(music)} &nbsp;&nbsp; {sw(OTHER_COLOR)} Other "
                            f"{fmt_size(used - music)} &nbsp;&nbsp; □ Free {fmt_size(free)}")
        if d.kind == "rockbox":
            self.note.setText("Rockbox reads the tags of new music itself: on the player, run Settings → General "
                              "Settings → Database → Update Now after a sync (or turn on Auto Update there).")
        elif d.kind == "android":
            self.note.setText("The phone finds new music by itself (its media scanner can take a minute). Copying "
                              "over MTP is slower than to a USB drive. Arrange the folders on the Files tab.")
        elif d.files:
            self.note.setText("Plain folders and files: the Files tab arranges them, Sync fills them from the library.")
        elif not gpod.available():
            self.note.setText(self.lib.why_not if self.lib else "")
        else:
            self.note.setText("Formats an iPod can't play (FLAC, Ogg, Opus…) and anything above 48 kHz are converted "
                              "while they are copied.")

    # --- files -------------------------------------------------------------------------------------------------------
    def _files_changed(self):
        """Something was added, moved or removed on the Files tab: the music list is read again when it is next shown
        (the tags of files already seen come from the cache, so that is quick)."""
        self._files_dirty = True
        if self.tabs.currentWidget() is not self.files:
            self._tab_changed()

    def _tab_changed(self, *_a):
        if (self._files_dirty and self.dev and self.dev.files and not self._busy
                and self.tabs.currentWidget() is not self.files):
            self._files_dirty = False
            self._load()

    # --- music ---------------------------------------------------------------------------------------------------------
    def _chosen(self):
        rows = sorted({self.proxy.mapToSource(i).row() for i in self.table.selectionModel().selectedRows()})
        return [self.model.tracks[r] for r in rows]

    def send(self, tracks):
        """Put library tracks on the current device (also used by the main window's Send to Device menu)."""
        if not self.lib or not self.lib.writable or self._busy:
            return
        tracks = [t for t in tracks if devices.usable(t, dict(self._profile, server=True))]
        if not tracks:
            self.status.setText("Nothing to send: only library tracks with a file (or server tracks) can go to a device.")
            return
        api, lib, prof = self.main.api, self.lib, dict(self._profile, server=True)
        self._start(lambda prog: (lib.send(tracks, prof, api, prog, lambda: self._cancel), lib.playlists()),
                    self._synced, f"Sending {len(tracks)} track(s)…")

    def _add_selection(self):
        sel = self.main._selected()
        if not sel:
            QMessageBox.information(self, "Devices", "Select tracks in the main window first.")
            return
        self.send(sel)

    def _remove(self):
        sel = self._chosen()
        if not sel or QMessageBox.question(
                self, "Remove from Device", f"Delete {len(sel)} track(s) from {self.dev.title}? They are only removed "
                "from the device, not from this computer.") != QMessageBox.StandardButton.Yes:
            return
        lib = self.lib
        self._start(lambda _p: (lib.remove(sel), lib.playlists()), self._after_change, "Removing…")

    def _after_change(self, r):
        errors, pls = r
        self._loaded(pls=pls)
        if errors:
            QMessageBox.warning(self, "Devices", "\n".join(errors[:12]))

    def _copy_out(self):
        sel = self._chosen() or self.model.tracks
        start = (self.cfg.library_dirs or [os.path.expanduser("~/Music")])[0]
        dest = QFileDialog.getExistingDirectory(self, "Copy to which folder?", start)
        if not dest:
            return

        def done(r):
            n, errors = r
            msg = f"Copied {n} track(s) to {dest}."
            if any(dest.rstrip("/") == d.rstrip("/") or dest.startswith(d.rstrip("/") + "/") for d in self.cfg.library_dirs):
                msg += " They will be added to the library at the next scan."
                if hasattr(self.main, "scan_library"):
                    self.main.scan_library()
            self.status.setText(msg)
            if errors:
                QMessageBox.warning(self, "Copy to Computer", "\n".join(errors[:12]))
        self._start(lambda prog: self.lib.copy_out(sel, dest, progress=prog, cancelled=lambda: self._cancel), done,
                    "Copying…")

    def _new_playlist(self):
        sel = self._chosen()
        if not sel:
            QMessageBox.information(self, "Devices", "Select the tracks for the playlist first.")
            return
        name, ok = QInputDialog.getText(self, "New Playlist", "Name of the playlist on the device:")
        if ok and name.strip():
            lib = self.lib
            self._start(lambda _p: (lib.new_playlist(name.strip(), sel), lib.playlists())[1], self._fill_playlists,
                        "Writing the playlist…")

    # --- playlists ------------------------------------------------------------------------------------------------------
    def _fill_playlists(self, pls=None):
        """pls: [(name, ref, tracks)] as read in the background job (None: keep the ones read last time)."""
        if pls is not None:
            self._pls = pls
        if not (self.lib and self.lib.writable):
            self._pls = []
        self.pl_list.clear()
        for name, _ref, members in self._pls:
            self.pl_list.addItem(f"{name}  ({len(members)})")
        self.pl_tracks.clear()
        if self._pls:
            self.pl_list.setCurrentRow(0)

    def _show_playlist(self, row):
        self.pl_tracks.clear()
        if 0 <= row < len(self._pls):
            for n, t in enumerate(self._pls[row][2], 1):
                self.pl_tracks.addTopLevelItem(QTreeWidgetItem([str(n), t.get("title", ""), t.get("artist", ""),
                                                                t.get("album", ""), fmt_time(t.get("duration"))]))

    def _delete_playlist(self):
        row = self.pl_list.currentRow()
        if not (0 <= row < len(self._pls)):
            return
        name, ref, _m = self._pls[row]
        if QMessageBox.question(self, "Delete Playlist", f"Delete the playlist “{name}” from the device? The songs "
                                "stay.") != QMessageBox.StandardButton.Yes:
            return
        lib = self.lib
        self._start(lambda _p: (lib.remove_playlist(ref), lib.playlists())[1], self._fill_playlists, "Deleting…")

    # --- sync -------------------------------------------------------------------------------------------------------
    def _library(self):
        tracks = self.main._tracks()
        pls = {p["name"]: self.main._playlist_tracks(p["id"]) for p in self.main.db.playlists()}
        return tracks, pls

    def _fill_sync(self):
        p, kind = self._profile, self.dev.kind
        tracks, pls = self._library()
        for b in (self.r_all, self.o_fmt, self.o_conv, self.o_dir, self.o_server, self.o_pls, self.o_remove, self.o_plays):
            b.blockSignals(True)
        (self.r_all if p["what"] == "all" else self.r_sel).setChecked(True)
        self.o_fmt.clear()
        if self.dev.files:
            self.o_fmt.addItem("(choose a format)", None)
            for label in convert.FORMATS:
                self.o_fmt.addItem(label, label)
        else:
            for label in ("AAC 256 kbps (m4a)", "Apple Lossless (ALAC, m4a)", "MP3 V0 (VBR ~245 kbps)", "MP3 320 kbps",
                          "MP3 192 kbps"):
                self.o_fmt.addItem(label, label)
        self.o_fmt.setCurrentIndex(max(0, self.o_fmt.findData(p["fmt"])))
        self.o_conv.setItemText(0, "Nothing" if self.dev.files else devices.CONVERT["needed"])
        self.o_conv.setCurrentIndex(max(0, self.o_conv.findData(p["convert"])))
        self.o_dir.setText(p["music_dir"])
        self.o_dir.setVisible(self.dev.files); self.l_dir.setVisible(self.dev.files)
        for w in (self.o_names, self.l_names, self.names_preview):
            w.setVisible(self.dev.files)
        self.o_names.blockSignals(True)
        i = self.o_names.findData(p["pattern"])
        if i >= 0:
            self.o_names.setCurrentIndex(i)
        self.o_names.setEditText(p["pattern"])
        self.o_names.blockSignals(False)
        self._preview_names(tracks)
        self.o_server.setChecked(p["server"]); self.o_server.setVisible(any(t.get("source") == "remote" for t in tracks))
        self.o_pls.setChecked(p["playlists_too"]); self.o_remove.setChecked(p["remove"])
        self.o_plays.setChecked(p["import_plays"]); self.o_plays.setVisible(kind == "ipod")
        for b in (self.r_all, self.o_fmt, self.o_conv, self.o_dir, self.o_server, self.o_pls, self.o_remove, self.o_plays):
            b.blockSignals(False)

        tracks = [t for t in tracks if devices.usable(t, dict(p, server=True))]
        art, alb, gen = Counter(), Counter(), Counter()
        alb_label = {}
        for t in tracks:
            art[devices.artist_of(t)] += 1
            k = devices.album_key(t); alb[k] += 1
            alb_label[k] = f"{t.get('album') or 'Unknown Album'} — {devices.artist_of(t)}"
            gen[t.get("genre") or ""] += 1
        sets = {
            "Artists": ([(a, f"{a}  ({n})") for a, n in sorted(art.items(), key=lambda x: x[0].casefold())], p["artists"]),
            "Albums": ([(k, f"{alb_label[k]}  ({n})") for k, n in sorted(alb.items(), key=lambda x: alb_label[x[0]].casefold())],
                       p["albums"]),
            "Genres": ([(g, f"{g or '(no genre)'}  ({n})") for g, n in sorted(gen.items(), key=lambda x: x[0].casefold())],
                       p["genres"]),
            "Playlists": ([(name, f"{name}  ({len(pt)})") for name, pt in pls.items()], p["playlists"]),
        }
        self.choice.clear(); self._lists = {}
        for title, (items, checked) in sets.items():
            wdg, lst = _checklist(items, set(checked), f"Filter {title.lower()}")
            lst.itemChanged.connect(self._profile_changed)
            self._lists[title] = lst
            self.choice.addTab(wdg, title)
        self._enable_choice()
        self._update_selection_summary()

    def _enable_choice(self):
        on = self.r_sel.isChecked()
        for title, lst in self._lists.items():
            lst.parentWidget().setEnabled(on or title == "Playlists")
        self.o_fmt.setEnabled(self.dev.kind == "ipod" or self.o_conv.currentData() != "needed")

    def _checked(self, title):
        lst = self._lists.get(title)
        return [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                if lst.item(i).checkState() == Qt.CheckState.Checked] if lst else []

    def _pattern_text(self):
        """The pattern in the box (a preset shows as 'Name:  pattern')."""
        txt = self.o_names.currentText().strip()
        i = self.o_names.findText(txt)
        return self.o_names.itemData(i) if i >= 0 else txt.split(":  ", 1)[-1].strip() if ":  " in txt else txt

    def _naming_picked(self, i):
        self.o_names.setEditText(self.o_names.itemData(i))
        self._profile_changed()

    def _preview_names(self, tracks=None):
        """'e.g. Music/Artist/Album/01 - Title.flac' from a real track of the library."""
        if not self.dev or not self.dev.files:
            return
        tracks = tracks if tracks is not None else self._library()[0]
        t = next((x for x in tracks if x.get("title") and x.get("album") and x.get("track_no")), None) or \
            dict(title="Title", artist="Artist", album_artist="Artist", album="Album", track_no=1, year=2024,
                 suffix="flac")
        pat = self._pattern_text() or organizer.DEFAULT_PATTERN
        md = self.o_dir.text().strip().strip("/")
        rel = organizer.render(t, (f"{md}/" if md else "") + pat)
        self.names_preview.setText(f"e.g. {rel}.{(t.get('suffix') or 'flac').lower()}")

    def _profile_changed(self, *_a):
        if not self.dev:
            return
        p = self._profile
        pattern = self._pattern_text() or organizer.DEFAULT_PATTERN
        p.update(pattern=pattern, what="all" if self.r_all.isChecked() else "selected", fmt=self.o_fmt.currentData(),
                 convert=self.o_conv.currentData() or "needed", music_dir=self.o_dir.text().strip().strip("/"),
                 server=self.o_server.isChecked(), playlists_too=self.o_pls.isChecked(), remove=self.o_remove.isChecked(),
                 import_plays=self.o_plays.isChecked(),
                 artists=self._checked("Artists"), albums=self._checked("Albums"), genres=self._checked("Genres"),
                 playlists=self._checked("Playlists"))
        if self.dev.files and p["convert"] != "needed" and not p["fmt"]:
            p["fmt"] = "MP3 V0 (VBR ~245 kbps)"
            self.o_fmt.blockSignals(True); self.o_fmt.setCurrentIndex(self.o_fmt.findData(p["fmt"]))
            self.o_fmt.blockSignals(False)
        self._profile = devices.clean_profile(p, self.dev.kind)
        self.cfg.devices = {**self.cfg.devices, self.dev.uid: self._profile}
        self.cfg.save()
        self._enable_choice()
        self._preview_names()
        self._sum_timer.start()

    def _update_selection_summary(self):
        if not self.dev:
            return
        tracks, pls = self._library()
        sel, _p = devices.select(self._profile, tracks, pls)
        size = sum(devices.estimate(t, self._profile, self.dev.kind) for t in sel)
        total, _used, free = devices.storage(self.dev.mount)
        on_dev = self.lib.music_bytes if self.lib else 0
        room = free + on_dev                    # at most: the music already there is part of the selection
        txt = f"Chosen: {len(sel)} tracks, about {fmt_size(size)}. Free on the device: {fmt_size(free)}."
        if size > room:
            txt += f"  <b style='color:#d33'>That is {fmt_size(size - room)} more than fits.</b>"
        self.sel_info.setText(txt)

    def _sync(self, dry):
        if not self.lib or self._busy:
            return
        p = dict(self._profile, recopy=self.o_recopy.isChecked())
        tracks, pls = self._library()
        sel, chosen_pls = devices.select(p, tracks, pls)
        api = self.main.api
        lib = self.lib

        def plan(_prog):
            return lib.plan_sync(sel, chosen_pls, p)

        def planned(sp):
            _t, _u, free = devices.storage(self.dev.mount)
            parts = [f"{len(sp.add)} to add", f"{len(sp.replace)} changed", f"{sp.keep} already there",
                     f"{len(sp.remove)} to remove"]
            if getattr(sp, "moved", 0):
                parts.insert(3, f"{sp.moved} to rename")
            if chosen_pls:
                parts.append(f"{len(chosen_pls)} playlist(s)")
            if sp.missing:
                parts.append(f"{sp.missing} missing on this computer")
            need = sp.fits_in
            msg = "  ·  ".join(parts) + f"\nAbout {fmt_size(max(0, sp.bytes_add))} to write, {fmt_size(free)} free."
            if need > free:
                msg += f"\nThis is about {fmt_size(need - free)} more than fits on the device."
            self.status.setText(msg)
            if dry:
                return
            if need > free and QMessageBox.question(
                    self, "Sync", msg + "\n\nSync anyway? Copying stops when the device is full.") \
                    != QMessageBox.StandardButton.Yes:
                return
            dupes = getattr(sp, "dupes", 0)
            if sp.remove:
                why = []
                if len(sp.remove) - dupes:
                    why.append(f"{len(sp.remove) - dupes} track(s) that an earlier sync put on the device are no "
                               "longer chosen")
                if dupes:
                    why.append(f"{dupes} copie(s) an earlier sync made of music that was already on the device in "
                               "your own folders (the originals stay)")
                if QMessageBox.question(self, "Sync", "\n".join(why) + "\n\nThey will be removed from the device. "
                                        "Continue?") != QMessageBox.StandardButton.Yes:
                    return
            ipod = self.dev.kind == "ipod"

            def run(prog):
                st = (lib.run_sync(sp, api, prog, lambda: self._cancel, p) if ipod else
                      lib.run_sync(sp, api, prog, lambda: self._cancel))
                return st, lib.playlists()
            self._start(run, self._synced, "Syncing…")
        self._start(plan, planned, "Working out what to change…")

    def _synced(self, r):
        st, pls = r
        self.o_recopy.setChecked(False)                      # a one-off
        if self.dev and self.dev.files and not st.get("cancelled") and self._profile:
            # the naming this sync used: if it is changed later, these files are renamed instead of sent again
            self._profile["synced_full"] = devices.full_pattern(self._profile)
            self.cfg.devices = {**self.cfg.devices, self.dev.uid: self._profile}; self.cfg.save()
        msg = (f"Done: {st['added']} added, {st['kept']} already there, {st['removed']} removed"
               + (f", {st['playlists']} playlist(s)" if st.get("playlists") else "")
               + (" (cancelled)" if st.get("cancelled") else "") + ".")
        if self.dev and self.dev.kind == "rockbox" and st["added"]:
            msg += " Update the Rockbox database on the player to see the new music."
        self.status.setText(msg)
        self.main.statusBar().showMessage(msg, 10000)
        if st["errors"]:
            QMessageBox.warning(self, "Sync", "\n".join(st["errors"][:12]) + ("\n…" if len(st["errors"]) > 12 else ""))
        if self.dev and self.dev.files:
            self._load()                                     # new files: their tags are read from the device
        else:
            self._loaded(pls=pls)
        self._update_selection_summary()

    # --- background work -----------------------------------------------------------------------------------------
    def _start(self, fn, done, text):
        """Run fn(progress) in the background. Everything but Cancel is greyed out meanwhile, a progress bar shows how
        far along it is and, while music is copied, how fast and how long still."""
        self._busy, self._cancel = True, False
        self.status.setText(text); self.b_cancel.show()
        self.pbar.setRange(0, 0); self.pbar.setFormat(""); self.pbar.show()
        self.speed.setText(""); self.speed.show()
        self.top_w.setEnabled(False); self.stack.setEnabled(False)
        job = self._job = _Job(fn)
        job.progress.connect(self._progress)

        def finish():
            self._busy, self._job = False, None
            self.b_cancel.hide(); self.pbar.hide(); self.speed.hide(); self.sub_w.hide()
            self.top_w.setEnabled(True); self.stack.setEnabled(True); self._enable_top()

        def later():
            if self._want_uid and not self._busy:            # a device was plugged in meanwhile: show it now
                QTimer.singleShot(0, self.refresh_devices)

        def ok(r):
            finish(); done(r); later()

        def bad(msg):
            finish(); self.status.setText(msg); later()
        job.done.connect(ok)
        job.failed.connect(bad)
        self.main._run(job)
        return job

    def _progress(self, st):
        if not self._busy:
            return
        self.status.setText(st["text"])
        done, total = st.get("done"), st.get("total")
        if total:
            self.pbar.setRange(0, total); self.pbar.setValue(min(done or 0, total))
            self.pbar.setFormat(f"{done or 0} / {total}")
        else:
            self.pbar.setRange(0, 0); self.pbar.setFormat("")
        parts = []
        if st.get("speed"):
            parts.append(fmt_speed(st["speed"]))
        if st.get("eta") is not None:
            parts.append(f"{fmt_eta(st['eta'])} left")
        self.speed.setText("  ·  ".join(parts))
        sub = st.get("sub")
        if sub:
            label, frac = sub
            self.sub_label.setText(label + (f"  {frac:.0%}" if frac is not None else ""))
            self.sub_bar.setRange(0, 100 if frac is not None else 0)
            if frac is not None:
                self.sub_bar.setValue(round(frac * 100))
        self.sub_w.setVisible(bool(sub))

    def _enable_top(self):
        self.b_eject.setEnabled(bool(self.devs)); self.combo.setEnabled(bool(self.devs))

    def _do_cancel(self):
        self._cancel = True
        self.status.setText("Stopping…")

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "The player's folder (its top: where .rockbox, iPod_Control or Music is)")
        if not d:
            return
        if d not in self.cfg.device_folders:
            self.cfg.device_folders = self.cfg.device_folders + [d]; self.cfg.save()
        self.refresh_devices()

    def _eject(self):
        if not self.dev or self._busy:
            return
        dev = self.dev
        self._close_lib()
        if dev.mount in self.cfg.device_folders and not dev.block:
            self.cfg.device_folders = [x for x in self.cfg.device_folders if x != dev.mount]; self.cfg.save()
            ok, msg = True, "The folder is no longer shown."
        else:
            ok, msg = devices.eject(dev)
        self.status.setText(msg if ok else f"Could not eject: {msg}")
        self.dev = None
        self.refresh_devices()
        if hasattr(self.main, "_devices_changed"):
            self.main._devices_changed(force=True)

    def showEvent(self, e):
        super().showEvent(e)
        if not self.dev and not self._busy and not self._first:
            self.refresh_devices()
        self._first = False

    def closeEvent(self, e):
        if self._busy:
            self.hide(); e.ignore()                    # keeps working; reopening shows the progress
            return
        self._close_lib(); self.dev = None
        super().closeEvent(e)
