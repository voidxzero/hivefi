"""Small, quick animations: a widget fading in after a jump or a tab switch. They stay out of the way: short,
skipped while Settings → General → Animations is off, and never stacked on a widget that already has an effect."""
from PyQt6.QtCore import QEasingCurve, QPropertyAnimation
from PyQt6.QtWidgets import QGraphicsOpacityEffect, QWidget

ENABLED = [True]                                     # Settings → General → Animations


def fade_in(w: QWidget, ms: int = 180, start: float = 0.0):
    """Fade w in from `start` opacity. The effect is removed again at the end: an opacity effect makes every
    repaint go through an offscreen buffer, fine for a moment but not for good."""
    if not ENABLED[0] or w is None or not w.isVisible():
        return None
    old = w.graphicsEffect()
    if old is not None and old.objectName() != "hivefi_fade":
        return None                                  # someone else's effect (a skin's shadow...): leave it alone
    eff = QGraphicsOpacityEffect(w); eff.setObjectName("hivefi_fade"); eff.setOpacity(start)
    w.setGraphicsEffect(eff)                         # replaces (and deletes) a fade still running
    a = QPropertyAnimation(eff, b"opacity", eff)
    a.setDuration(ms); a.setStartValue(start); a.setEndValue(1.0)
    a.setEasingCurve(QEasingCurve.Type.OutCubic)

    def done():
        if w.graphicsEffect() is eff:
            w.setGraphicsEffect(None)
    a.finished.connect(done)
    a.start()
    return a
