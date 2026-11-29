"""The Files tab of the Devices window: the folders and files on a player that is plain storage (Rockbox, Android,
any USB player or drive), to arrange as you like.

New folders, rename in place (F2 or a slow second click), delete, move by dragging or Cut / Paste, copy files in
(from the computer, by dragging them in from a file manager, or tracks dragged from the library) and out. Anything
that can take a while runs as a job of the Devices window, with its progress bar; renames and new folders are
immediate. What a sync put on the device is tracked by path, so moves, renames and deletions are noted there too."""
import json
import os
import shutil
from pathlib import Path

from PyQt6.QtCore import QDir, QModelIndex, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QDesktopServices, QFileSystemModel, QKeySequence
from PyQt6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMenu, QMessageBox,
                             QPushButton, QTreeView, QVBoxLayout, QWidget)

from .. import devicesync
from ..progress import copy_file, report
from .models import MIME


def _unique(path: Path) -> Path:
    """path, or 'name (2).ext', 'name (3).ext'... when that is taken."""
    if not path.exists():
        return path
    stem, suf = (path.stem, path.suffix) if path.is_file() or path.suffix else (path.name, "")
    n = 2
    while True:
        p = path.with_name(f"{stem} ({n}){suf}")
        if not p.exists():
            return p
        n += 1


def _files_under(paths):
    """[(source file, path relative to the item it belongs to)] for files and whole folders."""
    out = []
    for p in map(Path, paths):
        if p.is_dir():
            for dp, _dns, fns in os.walk(p):
                for f in fns:
                    full = Path(dp) / f
                    out.append((full, Path(p.name) / full.relative_to(p)))
        elif p.exists():
            out.append((p, Path(p.name)))
    return out


def copy_into(sources, target, progress=None, cancelled=lambda: False, verb="Copying"):
    """Copy files and folders into the folder `target` (names that are taken get ' (2)'). Returns (done, errors)."""
    target = Path(target)
    items = _files_under(sources)
    tops = {}
    done, errors = 0, []
    for n, (src, rel) in enumerate(items):
        if cancelled():
            break
        top = rel.parts[0]
        if top not in tops:                                     # a name clash is settled once per dropped item
            tops[top] = _unique(target / top).name
        dest = target / tops[top] / Path(*rel.parts[1:]) if len(rel.parts) > 1 else target / tops[top]
        label = f"{verb} {n + 1}/{len(items)}"
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            copy_file(src, dest, progress, label, n + 1, len(items))
            done += 1
        except OSError as e:
            errors.append(f"{src.name}: {e}")
        report(progress, label, n + 1, len(items))
    return done, errors


def move_into(sources, target, root, progress=None, cancelled=lambda: False):
    """Move files and folders on the device into `target`. A rename where the device allows it, else copy and delete
    (MTP phones can't always move between folders). Returns (done, errors)."""
    target, done, errors = Path(target), 0, []
    for n, src in enumerate(map(Path, sources)):
        if cancelled():
            break
        dest = target / src.name
        if dest == src or target == src or src in target.parents:
            continue                                            # onto itself or into itself
        dest = _unique(dest)
        report(progress, f"Moving {n + 1}/{len(sources)}", n + 1, len(sources))
        try:
            try:
                os.rename(src, dest)
            except OSError:
                d, errs = copy_into([src], target, progress, cancelled, "Moving")
                if errs:
                    raise OSError("; ".join(errs[:3]))
                shutil.rmtree(src) if src.is_dir() else src.unlink()
            devicesync.manifest_moved(root, os.path.relpath(src, root), os.path.relpath(dest, root))
            done += 1
        except OSError as e:
            errors.append(f"{src.name}: {e}")
    return done, errors


def delete(paths, root, progress=None, cancelled=lambda: False):
    """Delete files and folders from the device. Returns (done, errors)."""
    done, errors = 0, []
    for n, p in enumerate(map(Path, paths)):
        if cancelled():
            break
        report(progress, f"Deleting {n + 1}/{len(paths)}", n + 1, len(paths))
        try:
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
            devicesync.manifest_removed(root, os.path.relpath(p, root))
            done += 1
        except OSError as e:
            errors.append(f"{p.name}: {e}")
    return done, errors


class _Model(QFileSystemModel):
    """Renames done here (to report errors and keep the sync record right) and drops turned into requests: files
    from this device are moved, files from elsewhere and library tracks are copied - by the widget, as jobs."""
    dropRequested = pyqtSignal(str, list, list)       # target folder, device paths to move, outside paths to copy
    tracksDropped = pyqtSignal(str, list)             # target folder, library track ids
    renamed = pyqtSignal(str, str)
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.root = ""
        self.setReadOnly(False)
        self.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot)

    def mimeTypes(self):
        return super().mimeTypes() + [MIME]

    def supportedDropActions(self):
        return Qt.DropAction.MoveAction | Qt.DropAction.CopyAction

    def canDropMimeData(self, data, action, row, column, parent):
        return data.hasUrls() or data.hasFormat(MIME)

    def _target(self, parent):
        p = self.filePath(parent) if parent.isValid() else self.root
        return p if os.path.isdir(p) else os.path.dirname(p)

    def dropMimeData(self, data, action, row, column, parent):
        target = self._target(parent)
        if data.hasFormat(MIME):
            try:
                ids = json.loads(bytes(data.data(MIME)).decode())
            except ValueError:
                ids = []
            self.tracksDropped.emit(target, ids)
            return True
        paths = [u.toLocalFile() for u in data.urls() if u.isLocalFile()]
        inside = [p for p in paths if self.root and (p == self.root or p.startswith(self.root.rstrip("/") + "/"))]
        outside = [p for p in paths if p not in inside]
        self.dropRequested.emit(target, inside, outside)
        return False                                   # the widget does the work: the view must not delete anything

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or index.column() != 0:
            return False
        old = self.filePath(index)
        name = str(value).strip()
        if not name or name == os.path.basename(old):
            return False
        if "/" in name or name in (".", ".."):
            self.failed.emit(f"“{name}” can't be used as a name."); return False
        new = os.path.join(os.path.dirname(old), name)
        if os.path.exists(new):
            self.failed.emit(f"There is already something called “{name}” there."); return False
        try:
            os.rename(old, new)
        except OSError as e:
            self.failed.emit(f"Could not rename “{os.path.basename(old)}”: {e.strerror or e}"); return False
        if self.root:
            devicesync.manifest_moved(self.root, os.path.relpath(old, self.root), os.path.relpath(new, self.root))
        self.renamed.emit(old, new)
        return True


class DeviceFiles(QWidget):
    """run(fn, done, text): the Devices window's background job runner. main: the main window (library tracks)."""
    changed = pyqtSignal()                            # something on the device was added, moved or removed

    def __init__(self, run, main):
        super().__init__()
        self.run, self.main = run, main
        self.root = ""
        self._clip = []                                # Cut: device paths waiting for Paste
        self.model = _Model()
        self.model.dropRequested.connect(self._dropped)
        self.model.tracksDropped.connect(self._tracks_dropped)
        self.model.renamed.connect(lambda *_a: self.changed.emit())
        self.model.failed.connect(lambda msg: QMessageBox.warning(self, "Files", msg))
        v = self.view = QTreeView()
        v.setModel(self.model)
        v.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        v.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        v.setDefaultDropAction(Qt.DropAction.MoveAction)
        v.setDragEnabled(True); v.setAcceptDrops(True); v.setDropIndicatorShown(True)
        v.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.SelectedClicked)
        v.setSortingEnabled(True); v.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        v.setAlternatingRowColors(True); v.setUniformRowHeights(True)
        v.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        v.header().setStretchLastSection(False)
        v.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        v.customContextMenuRequested.connect(self._menu)
        v.selectionModel().selectionChanged.connect(self._enable)

        self.acts = {}
        for key, text, keys, fn in (
                ("new", "New Folder", "Ctrl+Shift+N", self.new_folder),
                ("rename", "Rename", "F2", self.rename),
                ("delete", "Delete…", "Del", self.delete),
                ("cut", "Cut", "Ctrl+X", self.cut),
                ("paste", "Paste", "Ctrl+V", self.paste),
                ("add", "Add Files…", "", self.add_files),
                ("addlib", "Add Library Selection Here", "", self.add_library_selection),
                ("out", "Copy to Computer…", "", self.copy_out),
                ("open", "Open in File Manager", "", self.open_folder)):
            a = QAction(text, self); a.triggered.connect(fn)
            if keys:
                a.setShortcut(QKeySequence(keys)); a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.addAction(a); self.acts[key] = a
        bar = QHBoxLayout()
        for key in ("new", "rename", "delete", "add", "out"):
            b = QPushButton(self.acts[key].text()); b.clicked.connect(self.acts[key].trigger)
            b.setToolTip(self.acts[key].shortcut().toString() or "")
            bar.addWidget(b); setattr(self, f"b_{key}", b)
        bar.addStretch(1)
        b = QPushButton("Open in File Manager"); b.clicked.connect(self.open_folder); bar.addWidget(b)
        self.hint = QLabel("Drag to move, drop files or library tracks onto a folder to copy them there, F2 renames.")
        self.hint.setObjectName("hint")
        lay = QVBoxLayout(self)
        lay.addLayout(bar); lay.addWidget(self.view, 1); lay.addWidget(self.hint)
        self._enable()

    # ---- where
    def set_root(self, path):
        self.root = str(path or "")
        self.model.root = self.root
        self._clip = []
        if self.root:
            self.model.setRootPath(self.root)
            self.view.setRootIndex(self.model.index(self.root))
            for c, w in ((1, 90), (2, 110), (3, 150)):
                self.view.setColumnWidth(c, w)
        self._enable()

    def selected(self) -> list:
        rows = self.view.selectionModel().selectedRows(0) if self.view.selectionModel() else []
        return [self.model.filePath(i) for i in rows]

    def target_folder(self) -> str:
        """The folder new things go into: the selected folder, the folder of the selected file, or the top."""
        cur = self.view.currentIndex()
        sel = self.view.selectionModel().selectedRows(0)
        if cur.isValid() and sel:
            p = self.model.filePath(cur)
            return p if os.path.isdir(p) else os.path.dirname(p)
        return self.root

    def _enable(self, *_a):
        n = len(self.selected()) if self.root else 0
        self.acts["rename"].setEnabled(n == 1); self.acts["delete"].setEnabled(n > 0); self.acts["cut"].setEnabled(n > 0)
        self.acts["paste"].setEnabled(bool(self._clip)); self.acts["out"].setEnabled(n > 0)
        for k in ("new", "add", "addlib", "open"):
            self.acts[k].setEnabled(bool(self.root))
        for k in ("new", "rename", "delete", "add", "out"):
            getattr(self, f"b_{k}").setEnabled(self.acts[k].isEnabled())

    # ---- actions
    def new_folder(self):
        parent = Path(self.target_folder())
        path = _unique(parent / "New Folder")
        try:
            path.mkdir()
        except OSError as e:
            QMessageBox.warning(self, "New Folder", f"Could not make a folder here: {e.strerror or e}"); return
        idx = self.model.index(str(path))
        self.view.expand(self.model.index(str(parent)))
        self.view.setCurrentIndex(idx); self.view.scrollTo(idx)
        self.view.edit(idx)                            # type the name straight away
        self.changed.emit()

    def rename(self):
        idx = self.view.currentIndex()
        if idx.isValid():
            self.view.edit(idx.siblingAtColumn(0))

    def delete(self):
        paths = self.selected()
        if not paths:
            return
        what = f"“{os.path.basename(paths[0])}”" if len(paths) == 1 else f"these {len(paths)} items"
        folders = any(os.path.isdir(p) for p in paths)
        if QMessageBox.question(self, "Delete", f"Delete {what} from the device{' (with everything in them)' if folders else ''}? "
                                "This can't be undone.") != QMessageBox.StandardButton.Yes:
            return
        root = self.root
        self.run(lambda prog: delete(paths, root, prog), self._done("Deleted"), "Deleting…")

    def cut(self):
        self._clip = self.selected()
        self._enable()

    def paste(self):
        if self._clip:
            clip, self._clip = self._clip, []
            self._move(self.target_folder(), clip)

    def _move(self, target, paths):
        root = self.root
        self.run(lambda prog: move_into(paths, target, root, prog), self._done("Moved"), "Moving…")

    def _copy_in(self, target, paths):
        self.run(lambda prog: copy_into(paths, target, prog), self._done("Copied"), "Copying to the device…")

    def _dropped(self, target, inside, outside):
        if inside:
            self._move(target, inside)
        elif outside:
            self._copy_in(target, outside)

    def _tracks_dropped(self, target, ids):
        tracks = [t for t in (self.main.db.track(i) for i in ids) if t]
        self._copy_tracks(target, tracks)

    def _copy_tracks(self, target, tracks):
        paths = [t["path"] for t in tracks if t.get("source") == "local" and t.get("path") and os.path.exists(t["path"])]
        if not paths:
            QMessageBox.information(self, "Files", "Only tracks that are files on this computer can be copied here.")
            return
        self._copy_in(target, paths)

    def add_files(self):
        files, _f = QFileDialog.getOpenFileNames(self, "Copy files to the device", os.path.expanduser("~/Music"))
        if files:
            self._copy_in(self.target_folder(), files)

    def add_library_selection(self):
        sel = self.main._selected()
        if not sel:
            QMessageBox.information(self, "Files", "Select tracks in the main window first."); return
        self._copy_tracks(self.target_folder(), sel)

    def copy_out(self):
        paths = self.selected()
        if not paths:
            return
        dest = QFileDialog.getExistingDirectory(self, "Copy to which folder?", os.path.expanduser("~/Music"))
        if dest:
            self.run(lambda prog: copy_into(paths, dest, prog), self._done("Copied", changed=False),
                     "Copying to the computer…")

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.target_folder() or self.root))

    def _done(self, verb, changed=True):
        def done(r):
            n, errors = r
            if changed:
                self.changed.emit()
            self.window().status.setText(f"{verb} {n} item(s)." if hasattr(self.window(), "status") else "")
            if errors:
                QMessageBox.warning(self, "Files", "\n".join(errors[:12]) + ("\n…" if len(errors) > 12 else ""))
        return done

    def _menu(self, pos):
        idx = self.view.indexAt(pos)
        if idx.isValid() and not self.view.selectionModel().isSelected(idx):
            self.view.setCurrentIndex(idx)
        elif not idx.isValid():
            self.view.clearSelection(); self.view.setCurrentIndex(QModelIndex())
        self._enable()
        m = QMenu(self)
        for key in ("new", "rename", "delete", None, "cut", "paste", None, "add", "addlib", "out", None, "open"):
            m.addSeparator() if key is None else m.addAction(self.acts[key])
        m.exec(self.view.viewport().mapToGlobal(pos))
