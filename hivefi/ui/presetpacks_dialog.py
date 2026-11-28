"""View → Visualizer Style → Download Preset Packs: fetch the original MilkDrop presets published by projectM."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QProgressBar,
                             QPushButton, QVBoxLayout)

from .. import presetpacks, vizfx

NOTE = ("These are the original preset files, downloaded from the projectM project's GitHub repositories when you "
        "ask for them; they are not part of Hivefi. MilkDrop presets were never released under a specific licence: "
        "each author keeps the copyright, and projectM treats them as freely shared. Every pack keeps its LICENSE / "
        "README next to the presets. Presets built on MilkDrop 2 pixel shaders look different in Hivefi.")


class PresetPacksDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Download Preset Packs")
        self.resize(640, 420)
        self.root = vizfx.preset_dir()
        self._worker = None; self._cancel = False
        lay = QVBoxLayout(self)
        note = QLabel(NOTE); note.setWordWrap(True); note.setObjectName("hint")
        lay.addWidget(note)
        box = QGroupBox("Preset packs"); grid = QGridLayout(box); grid.setColumnStretch(0, 1)
        self.rows = {}
        for r, pack in enumerate(presetpacks.PACKS):
            title = QLabel(f"<b>{pack.title}</b> · {pack.size}<br><span>{pack.about}</span>"); title.setWordWrap(True)
            status = QLabel(); status.setMinimumWidth(110)
            get = QPushButton(); rem = QPushButton("Remove")
            get.clicked.connect(lambda _c=False, p=pack: self._download(p))
            rem.clicked.connect(lambda _c=False, p=pack: self._remove(p))
            grid.addWidget(title, r, 0); grid.addWidget(status, r, 1); grid.addWidget(get, r, 2); grid.addWidget(rem, r, 3)
            self.rows[pack.id] = (status, get, rem)
        lay.addWidget(box)
        self.bar = QProgressBar(); self.bar.hide(); self.msg = QLabel(""); self.msg.setWordWrap(True)
        row = QHBoxLayout(); row.addWidget(self.bar, 1)
        self.stop = QPushButton("Cancel"); self.stop.hide(); self.stop.clicked.connect(lambda: setattr(self, "_cancel", True))
        row.addWidget(self.stop)
        lay.addLayout(row); lay.addWidget(self.msg); lay.addStretch()
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close); bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._refresh()

    def _refresh(self):
        busy = self._worker is not None
        for pack in presetpacks.PACKS:
            status, get, rem = self.rows[pack.id]
            n = presetpacks.installed(self.root, pack)
            status.setText(f"{n:,} presets" if n else "not installed")
            get.setText("Update" if n else "Download"); get.setEnabled(not busy)
            rem.setEnabled(bool(n) and not busy)

    def _download(self, pack):
        from .main_window import Worker
        self._cancel = False
        self.bar.setRange(0, 0); self.bar.show(); self.stop.show()
        self.msg.setText(f"Downloading {pack.title}…")

        def job(report):
            def progress(got, total):
                report(f"{got}/{total}")
            return presetpacks.download(self.root, pack, progress, cancelled=lambda: self._cancel)
        w = self._worker = Worker(job, self)
        w.progress.connect(self._progress)
        w.done.connect(lambda n, p=pack: self._finished(p, n, None))
        w.failed.connect(lambda e, p=pack: self._finished(p, 0, e))
        self.win._run(w)
        self._refresh()

    def _progress(self, text):
        got, _, total = text.partition("/")
        got, total = int(got), int(total or 0)
        if total:
            self.bar.setRange(0, total); self.bar.setValue(got)
        self.bar.setFormat(f"{got / 1e6:.1f} MB")

    def _finished(self, pack, n, error):
        self._worker = None
        self.bar.hide(); self.stop.hide()
        if error:
            self.msg.setText(f"{pack.title}: {error}")
        else:
            self.msg.setText(f"{pack.title}: {n:,} presets ready. Find them under Effects → Presets (full screen: "
                             "View → Full-screen Visualizer effect menu, or ← / → while it runs).")
        self._refresh()

    def _remove(self, pack):
        presetpacks.remove(self.root, pack)
        self.msg.setText(f"Removed {pack.title}.")
        self._refresh()

    def reject(self):
        if self._worker is not None:                     # a download in flight: stop it first
            self._cancel = True
        super().reject()
