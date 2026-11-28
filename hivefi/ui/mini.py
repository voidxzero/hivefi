from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QSizePolicy, QSlider, QStyle, QToolButton, QVBoxLayout,
                             QWidget)

from .icons import icon
from .models import fmt_time
from .panels import ArtLabel


class _Elided(QLabel):
    """A label that shortens its text with … instead of making the window wider."""

    def __init__(self, text=""):
        super().__init__(); self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred); self.setText(text)

    def setText(self, text):
        self._full = text or ""; self.setToolTip(self._full); self._fit()

    def resizeEvent(self, e):
        super().resizeEvent(e); self._fit()

    def _fit(self):
        super().setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(10, self.width())))


class MiniPlayer(QWidget):
    restoreRequested = pyqtSignal()

    def __init__(self, player):
        super().__init__()
        self.player = player
        self.setWindowTitle("Hivefi – Mini Player")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.art = ArtLabel(); self.art.setFixedSize(84, 84); self.art.setMinimumSize(84, 84)
        self.title = _Elided(); f = self.title.font(); f.setBold(True); self.title.setFont(f)
        self.title.setText("Nothing playing")
        self.sub = _Elided()
        S = QStyle.StandardPixmap
        def btn(sp, fn):
            b = QToolButton(); b.setIcon(icon(self, sp)); b.setAutoRaise(True); b.setIconSize(QSize(20, 20))
            b.clicked.connect(fn); return b
        self.b_play = btn(S.SP_MediaPlay, player.toggle)
        row = QHBoxLayout()
        row.addWidget(btn(S.SP_MediaSkipBackward, player.previous)); row.addWidget(self.b_play)
        row.addWidget(btn(S.SP_MediaSkipForward, player.next)); row.addStretch()
        full = QToolButton(); full.setText("⤢"); full.setToolTip("Back to full window"); full.setAutoRaise(True)
        full.clicked.connect(self.restoreRequested.emit); row.addWidget(full)
        self.seek = QSlider(Qt.Orientation.Horizontal); self.seek.sliderMoved.connect(player.seek)
        self.time = QLabel("0:00"); self._dur = 0
        srow = QHBoxLayout(); srow.addWidget(self.seek, 1); srow.addWidget(self.time)
        col = QVBoxLayout(); col.addWidget(self.title); col.addWidget(self.sub); col.addLayout(row); col.addLayout(srow)
        lay = QHBoxLayout(self); lay.addWidget(self.art); lay.addLayout(col, 1)
        self.setStyleSheet("QToolButton { background: transparent; border: 0; padding: 4px; }"   # flat, like the
                           "QToolButton:hover { background: palette(midlight); border-radius: 3px; }")  # player bar
        self.resize(420, 110)
        player.stateChanged.connect(lambda pl: self.b_play.setIcon(
            icon(self, S.SP_MediaPause if pl else S.SP_MediaPlay)))
        player.positionChanged.connect(self._pos)
        player.durationChanged.connect(self._duration)
        player.trackChanged.connect(self.set_track)

    def set_track(self, t):
        self.title.setText(t["title"] if t else "Nothing playing")
        self.sub.setText(f'{t["artist"]} — {t["album"]}' if t else "")
        self._dur = 0                                                     # a radio stream has no length
        self._duration(int((t.get("duration") or 0) * 1000) if t else 0)   # a paused, restored track sends none

    def _duration(self, ms):
        if ms > 0 or not self._dur:
            self._dur = ms; self.seek.setRange(0, max(0, ms))
        self.time.setText(f"{fmt_time(self.seek.value() / 1000)} / {fmt_time(self._dur / 1000)}")

    def _pos(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self.time.setText(f"{fmt_time(ms / 1000)} / {fmt_time(self._dur / 1000)}")

    def closeEvent(self, e):
        e.ignore(); self.restoreRequested.emit()
