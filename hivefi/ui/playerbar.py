"""The player bar, as in MusicBee's player panel: one strip with the playback controls in an order of your choosing,
optionally the album art and the playing song, and the status line on the side that faces the library.

`PlayerBar` only arranges widgets the main window made (it keeps owning and updating them); `PlayerBarDialog` edits
the arrangement, which is stored in `cfg.player_bar` (see `settings`)."""
from PyQt6.QtCore import QPointF, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                             QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSizePolicy,
                             QSpinBox, QVBoxLayout, QWidget)

# id -> name shown in the editor. "spacer" may be used any number of times; everything else at most once.
ITEMS = {
    "art": "Album art",
    "nowplaying": "Now playing (title, artist, album)",
    "prev": "Previous",
    "play": "Play / Pause",
    "stop": "Stop",
    "next": "Next",
    "shuffle": "Shuffle",
    "repeat": "Repeat",
    "volume": "Volume",
    "seek": "Seek bar",
    "time": "Time (position / length)",
    "heart": "Love",
    "eq": "Equalizer button",
    "spacer": "Flexible space",
}
DEFAULT_ITEMS = ["prev", "play", "next", "shuffle", "repeat", "volume", "seek", "time", "heart"]
DEFAULTS = {"position": "bottom", "items": DEFAULT_ITEMS, "height": 0, "status": True, "borders": "skin",
            "button_color": "", "active_color": "", "bg_color": ""}          # colours: "" = the skin's
BORDERS = {"skin": "As the skin draws them", "on": "Show", "off": "Hide"}
COLORS = {"button_color": "Buttons", "active_color": "Active (shuffle / repeat on)", "bg_color": "Background"}
H_MIN, H_MAX = 36, 200          # the bar's height when set by hand (0 = automatic: as tall as its controls need)
AUTO_ART = 48                   # album art size while the height is automatic


def settings(raw) -> dict:
    """`cfg.player_bar` with defaults filled in and anything unknown or broken dropped."""
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    if raw.get("position") in ("top", "bottom"):
        out["position"] = raw["position"]
    if isinstance(raw.get("items"), list):
        seen, items = set(), []
        for k in raw["items"]:
            if k in ITEMS and (k == "spacer" or k not in seen):
                items.append(k); seen.add(k)
        out["items"] = items
    else:
        out["items"] = list(DEFAULT_ITEMS)
    try:
        h = int(raw.get("height", 0) or 0)
        out["height"] = 0 if h <= 0 else max(H_MIN, min(H_MAX, h))
    except (TypeError, ValueError):
        pass
    if "status" in raw:
        out["status"] = bool(raw["status"])
    b = raw.get("borders")
    out["borders"] = b if b in BORDERS else ("on" if b is True else "off" if b is False else "skin")
    for k in COLORS:
        v = raw.get(k)
        out[k] = QColor(v).name() if isinstance(v, str) and v and QColor(v).isValid() else ""
    return out


class ArtButton(QWidget):
    """The playing track's cover; a click goes to its album."""
    clicked = pyqtSignal()

    def __init__(self, size=56):
        super().__init__()
        self._pm: QPixmap | None = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Go to the album")
        self.set_size(size)

    def set_size(self, size):
        self.setFixedSize(size, size); self.update()

    def set_art(self, pm):
        self._pm = pm if pm is not None and not pm.isNull() else None
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = self.rect()
        if self._pm is None:
            p.fillRect(r, QColor(128, 128, 128, 40))
            f = QFont(self.font()); f.setPointSize(max(9, r.height() // 3)); p.setFont(f)
            p.setPen(QColor(128, 128, 128, 160)); p.drawText(r, Qt.AlignmentFlag.AlignCenter, "♪")
            return
        sz = self._pm.size().scaled(r.size(), Qt.AspectRatioMode.KeepAspectRatio)
        p.drawPixmap(QRect((r.width() - sz.width()) // 2, (r.height() - sz.height()) // 2, sz.width(), sz.height()),
                     self._pm)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class NowText(QWidget):
    """Title on the first line, artist — album under it, elided to fit. The title and the album go to the album,
    the artist to the artist's albums."""
    clicked = pyqtSignal()
    linkClicked = pyqtSignal(str)                      # "album" / "artist"

    def __init__(self):
        super().__init__()
        self.title = self.sub = ""
        self.parts: list = []                          # (text, kind) of the second line, when it is artist — album
        self._links: list = []; self._hot = None
        self.setCursor(Qt.CursorShape.PointingHandCursor); self.setMouseTracking(True)
        self.setMinimumWidth(110)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)

    def set_track(self, t):
        if not t:
            self.title = self.sub = ""; self.parts = []
        else:
            self.title = t.get("title") or ""
            self.parts = [(x, k) for x, k in ((t.get("artist") or "", "artist"), (t.get("album") or "", "album")) if x]
            if t.get("source") not in ("local", "remote"):
                self.parts = [(x, None) for x, _k in self.parts]   # radio, podcasts: nowhere to go
            self.sub = "  —  ".join(x for x, _k in self.parts)
        self.setToolTip("\n".join(x for x in (self.title, self.sub) if x))
        self.update()

    def set_stream_title(self, text):
        """Internet radio: the stream's own "Artist - Song" announcement."""
        if text:
            self.sub = text; self.parts = [(text, None)]; self.update()

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(260, fm.height() * 2 + 6)

    def paintEvent(self, _e):
        if not (self.title or self.sub):
            return
        p = QPainter(self); w, h = self.width(), self.height()
        f = QFont(self.font()); f.setBold(True); p.setFont(f)
        fm = p.fontMetrics(); lh = fm.height(); y = max(0, (h - 2 * lh) // 2)
        p.setPen(self.palette().windowText().color())
        p.drawText(QRect(0, y, w, lh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.title, Qt.TextElideMode.ElideRight, w))
        dim = QColor(self.palette().windowText().color()); dim.setAlpha(150)
        self._links = []; x = 0; sep = "  —  "; VC = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for n, (text, kind) in enumerate(self.parts):
            p.setFont(self.font()); fm = p.fontMetrics()
            if n:
                p.setPen(dim); p.drawText(QRect(x, y + lh, w - x, lh), VC, sep); x += fm.horizontalAdvance(sep)
            if x >= w - 8:
                break
            hot = kind is not None and kind == self._hot
            lf = QFont(self.font()); lf.setUnderline(hot); p.setFont(lf)
            p.setPen(self.palette().windowText().color() if hot else dim)
            shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, w - x)
            r = QRect(x, y + lh, fm.horizontalAdvance(shown), lh)
            p.drawText(r, VC, shown)
            if kind:
                self._links.append((r, kind))
            x = r.right() + 1

    def _link_at(self, pos):
        return next((k for r, k in self._links if r.contains(pos)), None)

    def mouseMoveEvent(self, e):
        hot = self._link_at(e.position().toPoint())
        if hot != self._hot:
            self._hot = hot; self.update()

    def leaveEvent(self, e):
        self._hot = None; self.update(); super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            link = self._link_at(e.position().toPoint())
            if link:
                self.linkClicked.emit(link)
            else:
                self.clicked.emit()


def art_size(height):
    return AUTO_ART if not height else max(24, height - 8)


class _Grip(QWidget):
    """The thin strip on the player bar's inner edge: drag it to make the bar taller or shorter, double-click for
    the automatic height."""
    pressed = pyqtSignal()
    dragged = pyqtSignal(int)            # change in pixels since the press (positive: downwards)
    released = pyqtSignal()
    reset = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setObjectName("player_grip")
        self.setFixedHeight(5); self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setToolTip("Drag to resize the player bar; double-click for the automatic height")
        self._y0 = None

    def paintEvent(self, _e):
        p = QPainter(self); c = QColor(self.palette().windowText().color()); c.setAlpha(90)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(c)
        x0, y = self.width() // 2 - 10, self.height() // 2
        for i in range(6):                                  # a short row of dots, like the panels' splitter handles
            p.drawEllipse(QPointF(x0 + i * 4, y), 1, 1)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._y0 = e.globalPosition().y(); self.pressed.emit()

    def mouseMoveEvent(self, e):
        if self._y0 is not None:
            self.dragged.emit(int(e.globalPosition().y() - self._y0))

    def mouseReleaseEvent(self, e):
        if self._y0 is not None:
            self._y0 = None; self.released.emit()

    def mouseDoubleClickEvent(self, e):
        self._y0 = None; self.reset.emit()


class PlayerBar(QWidget):
    """Lays out the parts in the chosen order, with the status bar above (bar at the bottom) or below (at the top)."""
    contextRequested = pyqtSignal(object)              # global pos
    heightChosen = pyqtSignal(int)                     # a drag on the grip ended at this height (0 = automatic)

    def __init__(self, status, parts: dict):
        super().__init__()
        self.setObjectName("player_bar")
        self.status, self.parts = status, parts
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.row = QWidget(); self.row.setObjectName("player_row")
        self.row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)      # so a background colour shows
        self.row_lay = QHBoxLayout(self.row); self.row_lay.setContentsMargins(6, 3, 6, 3); self.row_lay.setSpacing(4)
        self.lay = QVBoxLayout(self); self.lay.setContentsMargins(0, 0, 0, 0); self.lay.setSpacing(0)
        self.shown: list[str] = []
        self.top = False; self.height_set = 0; self._h0 = 0
        self.grip = _Grip()
        self.grip.dragged.connect(self._drag); self.grip.released.connect(lambda: self.heightChosen.emit(self.height_set))
        self.grip.reset.connect(lambda: (self.set_height(0), self.heightChosen.emit(0)))
        self.grip.pressed.connect(lambda: setattr(self, "_h0", self.row.height()))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.contextRequested.emit(self.mapToGlobal(pos)))

    def arrange(self, s: dict):
        while self.row_lay.count():
            self.row_lay.takeAt(0)
        for w in self.parts.values():
            w.hide()
        self.shown = []
        for key in s["items"]:
            if key == "spacer":
                self.row_lay.addStretch(1); self.shown.append(key); continue
            w = self.parts.get(key)
            if w is None or key in self.shown:
                continue
            self.row_lay.addWidget(w, 1 if key == "seek" else 0, Qt.AlignmentFlag.AlignVCenter)
            w.show(); self.shown.append(key)
        while self.lay.count():
            self.lay.takeAt(0)
        self.top = s["position"] == "top"
        # the grip on the edge that faces the library, then the status line, then the controls
        order = (self.row, self.status, self.grip) if self.top else (self.grip, self.status, self.row)
        for w in order:
            self.lay.addWidget(w)
        self.status.setVisible(bool(s["status"]))
        self.set_height(s["height"])

    def set_style(self, s: dict, tokens: dict):
        """Button borders and colours, as a style sheet on the controls row (it beats the skin's application-wide
        sheet there and nowhere else). The icons take their colour from the window's shared colour dict."""
        fg, ac, bg = s["button_color"], s["active_color"], s["bg_color"]
        line = fg or tokens.get("border") or tokens.get("dim") or "#808080"
        rules = []
        if bg:
            rules.append(f"QWidget#player_row {{ background: {bg}; }}")
        if fg:
            rules.append(f"QWidget#player_row QLabel, QWidget#player_row QToolButton, QWidget#player_row QPushButton,"
                         f" QWidget#player_row NowText {{ color: {fg}; }}")
        if ac:
            rules.append(f"QWidget#player_row QPushButton:checked {{ color: {ac}; }}")
        btn = "QWidget#player_row QToolButton, QWidget#player_row QPushButton"
        if s["borders"] == "on":
            rules.append(f"{btn} {{ border: 1px solid {line}; border-radius: 4px; background: transparent;"
                         f" padding: 3px 7px; margin: 0 1px; }}")
            rules.append(f"QWidget#player_row QPushButton:checked {{ border-color: {ac or tokens.get('accent', line)}; }}")
        elif s["borders"] == "off":
            rules.append(f"{btn} {{ border: 0; background: transparent; padding: 4px 8px; margin: 0 1px; }}")
        if s["borders"] != "skin":
            hover = QColor(fg or tokens.get("text", "#808080")); hover.setAlpha(40)
            rules.append(f"QWidget#player_row QToolButton:hover, QWidget#player_row QPushButton:hover {{ background:"
                         f" rgba({hover.red()},{hover.green()},{hover.blue()},40); }}")
        self.row.setStyleSheet("\n".join(rules))
        for w in self.parts.values():
            w.update()

    def set_height(self, h):
        """0: as tall as the controls need. Otherwise the controls row is exactly that tall and the art follows."""
        self.height_set = h
        if h:
            self.row.setFixedHeight(h)
        else:
            self.row.setMinimumHeight(0); self.row.setMaximumHeight(16777215)
        if "art" in self.parts:
            self.parts["art"].set_size(art_size(h))

    def _drag(self, dy):
        # at the bottom the grip is on top: dragging it up makes the bar taller; at the top it is the other way round
        self.set_height(max(H_MIN, min(H_MAX, self._h0 + (dy if self.top else -dy))))


class PlayerBarDialog(QDialog):
    """View → Customize Player Bar: position, the status line, height, button borders, colours and which controls, in what order.
    Every change shows in the window straight away; Cancel puts back what was there."""

    def __init__(self, current: dict, apply, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Customize Player Bar")
        self._apply, self._orig = apply, settings(current)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.pos = QComboBox(); self.pos.addItems(["Bottom of the window", "Top of the window"])
        self.status = QCheckBox("Show the status line next to the player bar")
        self.h_spin = QSpinBox(); self.h_spin.setRange(H_MIN - 1, H_MAX); self.h_spin.setSuffix(" px")
        self.h_spin.setSpecialValueText("Automatic")            # the lowest value stands for "automatic"
        self.h_spin.setToolTip("You can also drag the edge of the player bar; the album art follows its height")
        form.addRow("Position:", self.pos); form.addRow("", self.status); form.addRow("Height:", self.h_spin)
        self.borders = QComboBox()
        for k, label in BORDERS.items():
            self.borders.addItem(label, k)
        form.addRow("Button borders:", self.borders)
        self.colors: dict[str, str] = {}
        self.color_btns: dict[str, QPushButton] = {}
        for key, label in COLORS.items():
            pick, reset = QPushButton(), QPushButton("Skin colour")
            pick.setMinimumWidth(120); pick.clicked.connect(lambda _c=False, k=key: self._pick(k))
            reset.setToolTip("Use the skin's own colour"); reset.clicked.connect(lambda _c=False, k=key: self.set_color(k, ""))
            row = QHBoxLayout(); row.addWidget(pick); row.addWidget(reset); row.addStretch(1)
            self.color_btns[key] = pick
            form.addRow(f"{label}:", row)
        lay.addLayout(form)
        grid = QGridLayout()
        grid.addWidget(QLabel("Available"), 0, 0); grid.addWidget(QLabel("In the player bar (left to right)"), 0, 2)
        self.avail = QListWidget(); self.used = QListWidget()
        self.used.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.used.model().rowsMoved.connect(lambda *_a: self._changed())
        self.avail.itemDoubleClicked.connect(lambda _i: self._add())
        self.used.itemDoubleClicked.connect(lambda _i: self._remove())
        mid = QVBoxLayout(); mid.addStretch(1)
        self.b_add, self.b_rem = QPushButton("Add →"), QPushButton("← Remove")
        self.b_up, self.b_down = QPushButton("Move up"), QPushButton("Move down")
        for b, fn in ((self.b_add, self._add), (self.b_rem, self._remove),
                      (self.b_up, lambda: self._move(-1)), (self.b_down, lambda: self._move(1))):
            b.clicked.connect(fn); mid.addWidget(b)
        mid.addStretch(1)
        grid.addWidget(self.avail, 1, 0); grid.addLayout(mid, 1, 1); grid.addWidget(self.used, 1, 2)
        lay.addLayout(grid)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
                              | QDialogButtonBox.StandardButton.RestoreDefaults)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(lambda: self._load(DEFAULTS))
        lay.addWidget(bb)
        self._loading = False
        self._load(self._orig)
        self.pos.currentIndexChanged.connect(lambda _i: self._changed())
        self.status.toggled.connect(lambda _on: self._changed())
        self.h_spin.valueChanged.connect(lambda _v: self._changed())
        self.borders.currentIndexChanged.connect(lambda _i: self._changed())
        self.resize(640, 560)

    @staticmethod
    def _item(key):
        it = QListWidgetItem(ITEMS[key]); it.setData(Qt.ItemDataRole.UserRole, key)
        return it

    def _load(self, s):
        s = settings(s)
        self._loading = True
        self.pos.setCurrentIndex(1 if s["position"] == "top" else 0)
        self.status.setChecked(s["status"]); self.h_spin.setValue(s["height"] or self.h_spin.minimum())
        self.borders.setCurrentIndex(self.borders.findData(s["borders"]))
        for k in COLORS:
            self.set_color(k, s[k])
        self.used.clear()
        for k in s["items"]:
            self.used.addItem(self._item(k))
        self._fill_avail()
        self._loading = False
        self._changed()

    def _fill_avail(self):
        used = set(self.items())
        self.avail.clear()
        for k in ITEMS:
            if k == "spacer" or k not in used:
                self.avail.addItem(self._item(k))

    def items(self):
        return [self.used.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.used.count())]

    def value(self) -> dict:
        return {"position": "top" if self.pos.currentIndex() == 1 else "bottom", "items": self.items(),
                "height": 0 if self.h_spin.value() == self.h_spin.minimum() else self.h_spin.value(),
                "status": self.status.isChecked(), "borders": self.borders.currentData(), **self.colors}

    def set_color(self, key, value):
        self.colors[key] = value
        b = self.color_btns[key]
        if value:
            light = QColor(value).lightness() > 140
            b.setText(value); b.setStyleSheet(f"background: {value}; color: {'#000' if light else '#fff'};")
        else:
            b.setText("Skin"); b.setStyleSheet("")
        self._changed()

    def _pick(self, key):
        from PyQt6.QtWidgets import QColorDialog
        c = QColorDialog.getColor(QColor(self.colors.get(key) or "#ffffff"), self, COLORS[key])
        if c.isValid():
            self.set_color(key, c.name())

    def _add(self):
        it = self.avail.currentItem()
        if it is None:
            return
        row = self.used.currentRow() + 1 if self.used.currentRow() >= 0 else self.used.count()
        self.used.insertItem(row, self._item(it.data(Qt.ItemDataRole.UserRole))); self.used.setCurrentRow(row)
        self._fill_avail(); self._changed()

    def _remove(self):
        row = self.used.currentRow()
        if row < 0:
            return
        self.used.takeItem(row)
        self._fill_avail(); self._changed()

    def _move(self, step):
        row = self.used.currentRow(); to = row + step
        if row < 0 or not 0 <= to < self.used.count():
            return
        it = self.used.takeItem(row); self.used.insertItem(to, it); self.used.setCurrentRow(to)
        self._changed()

    def _changed(self):
        if not self._loading:
            self._apply(self.value())

    def reject(self):
        self._apply(self._orig)
        super().reject()
