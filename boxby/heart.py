"""A little heart: pops out over Boxby's head (left side), floats up, swells
and bursts like a balloon. A small see-through window, like the rope:
clicks pass through it, it never takes focus, and it animates only while
the heart is up (about 1.7 s).
"""
import math

from PySide6.QtCore import QPointF, QVariantAnimation, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

W, H = 34, 64        # window, at scale 1
DURATION_MS = 1700
SWELL, BURST = 0.74, 0.84   # phases of t: swell before the pop, then burst
RED = QColor(232, 52, 92)


def heart_path(r: float) -> QPainterPath:
    """A heart centred on (0, 0), about 2r wide."""
    p = QPainterPath(QPointF(0, r * 0.95))
    p.cubicTo(-r * 1.7, -r * 0.15, -r * 0.95, -r * 1.55, 0, -r * 0.55)
    p.cubicTo(r * 0.95, -r * 1.55, r * 1.7, -r * 0.15, 0, r * 0.95)
    return p


def size_at(t: float) -> float:
    """Heart size (1 = normal): pops in, settles, swells, then 0 once burst."""
    if t < 0.12:
        return t / 0.12 * 1.15
    if t < 0.22:
        return 1.15 - (t - 0.12) / 0.10 * 0.15
    if t < SWELL:
        return 1.0
    if t < BURST:
        return 1.0 + (t - SWELL) / (BURST - SWELL) * 0.4
    return 0.0


class Heart(QWidget):
    def __init__(self, scale: float = 1.0):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.s = scale
        self.setFixedSize(max(1, int(W * scale)), max(1, int(H * scale)))
        self.t = 0.0
        self.anim = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=DURATION_MS)
        self.anim.valueChanged.connect(self._step)
        self.anim.finished.connect(self.hide)

    def pop(self, x: int, y: int):
        """Start a heart whose bottom-centre sits at screen point (x, y)."""
        self.move(int(x - self.width() / 2), int(y - self.height()))
        self.anim.stop()
        self.t = 0.0
        self.show()
        self.raise_()
        self.anim.start()

    def _step(self, t):
        self.t = t
        self.update()

    def centre(self) -> QPointF:
        s, t = self.s, self.t
        rise = min(1.0, t / BURST)
        rise = 1 - (1 - rise) ** 2  # quick out, slowing as it floats
        y = self.height() - 11 * s - rise * (self.height() - 30 * s)
        x = self.width() / 2 + math.sin(t * 3 * math.pi) * 3 * s
        return QPointF(x, y)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, s, t = self.centre(), self.s, self.t
        k = size_at(t)
        if k > 0:
            r = 6.5 * s * k
            p.translate(c)
            p.setPen(QPen(RED.darker(135), 1.0 * s))
            p.setBrush(RED)
            p.drawPath(heart_path(r))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 170))
            p.drawEllipse(QPointF(-r * 0.5, -r * 0.55), r * 0.26, r * 0.18)
        elif t >= BURST:  # burst: a ring of little flecks flying out and fading
            u = (t - BURST) / (1 - BURST)
            col = QColor(RED)
            col.setAlphaF(max(0.0, 1 - u))
            p.setPen(QPen(col, 1.6 * s, Qt.SolidLine, Qt.RoundCap))
            for i in range(8):
                a = i * math.pi / 4 + 0.3
                d0, d1 = (4 + 9 * u) * s, (7 + 11 * u) * s
                p.drawLine(c + QPointF(math.cos(a) * d0, math.sin(a) * d0),
                           c + QPointF(math.cos(a) * d1, math.sin(a) * d1))
        p.end()
