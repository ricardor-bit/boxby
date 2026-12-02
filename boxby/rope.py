"""The grapple rope: a thin see-through window from Boxby's hand up to the hook.

Shown only while he climbs between the bottom row and the screen above it.
Clicks pass straight through it, and it never takes focus.
"""
import math

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

PAD = 14  # room either side of the rope for the hook's prongs and the sway


class Rope(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hook = QPointF()   # screen point the hook bites (top)
        self.hand = QPointF()   # screen point in Boxby's hand (bottom)
        self.sway = 0.0         # -1..1 slack wobble, for the shot and the snap
        self.hook_on = True

    def span(self, hook: QPointF, hand: QPointF, sway: float = 0.0, hook_on=True):
        """Stretch the rope between two screen points and show it."""
        self.hook, self.hand, self.sway, self.hook_on = hook, hand, sway, hook_on
        top = int(min(hook.y(), hand.y())) - PAD
        bottom = int(max(hook.y(), hand.y())) + 4
        left = int(min(hook.x(), hand.x())) - PAD
        right = int(max(hook.x(), hand.x())) + PAD
        self.setGeometry(QRect(left, top, max(1, right - left), max(1, bottom - top)))
        if not self.isVisible():
            self.show()
        self.update()

    def paintEvent(self, _e):
        o = QPointF(self.x(), self.y())
        a, b = self.hook - o, self.hand - o
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath(b)
        mid = (a + b) / 2 + QPointF(self.sway * 9, 0)
        path.quadTo(mid, a)
        for width, colour in ((3.6, QColor(70, 48, 22, 230)), (2.0, QColor(196, 160, 104))):
            p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap))
            p.drawPath(path)
        if self.hook_on:
            self._hook(p, a)
        p.end()

    def _hook(self, p, at):
        """A small three-pronged grappling hook, prongs curling up and over."""
        p.setPen(QPen(QColor(40, 42, 48), 2.4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(at, at + QPointF(0, 7))
        for ang in (-50, 0, 50):
            r = math.radians(ang)
            tip = at + QPointF(math.sin(r) * 8, -math.cos(r) * 5)
            curl = QPainterPath(at)
            curl.quadTo(at + QPointF(math.sin(r) * 9, 2), tip)
            p.drawPath(curl)
        p.setPen(QPen(QColor(150, 155, 165), 1.0))
        p.drawPoint(at + QPointF(-1, 2))
