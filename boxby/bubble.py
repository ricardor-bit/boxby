"""Speech bubble: a small translucent window above Boxby with optional buttons.

Hidden (not destroyed) between messages so showing one costs no allocation
churn. Hides itself after a timeout; hovering it holds it open.
"""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

TAIL = 9
PAD = 11
MAX_TEXT_W = 240


class Bubble(QWidget):
    closed = Signal()

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool
                         | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.tail_x = 40.0
        self._label = QLabel(wordWrap=True)
        self._label.setTextFormat(Qt.PlainText)  # notes come from other programs
        self._label.setMaximumWidth(MAX_TEXT_W)
        self._label.setStyleSheet("color:#1d1b20; font-size:13px;")
        self._buttons = QHBoxLayout()
        self._buttons.setSpacing(6)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(PAD, PAD - 2, PAD, PAD + TAIL - 1)
        lay.setSpacing(7)
        lay.addWidget(self._label)
        lay.addLayout(self._buttons)
        self._timer = QTimer(self, singleShot=True, timeout=self.dismiss)

    def show_text(self, text, anchor: QRectF, seconds: float, actions=()):
        """anchor: Boxby's on-screen rect; the tail points at its top centre."""
        self._label.setText(text)
        while self._buttons.count():
            w = self._buttons.takeAt(0).widget()  # the stretch has no widget
            if w:
                w.deleteLater()
        for label, fn in actions:
            b = QPushButton(label)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet("QPushButton{background:#e8590c;color:white;border:0;"
                            "border-radius:9px;padding:3px 12px;font-weight:600}"
                            "QPushButton:hover{background:#ff6b1a}")
            b.clicked.connect(lambda _=False, f=fn: (f(), self.dismiss()))
            self._buttons.addWidget(b)
        self._buttons.addStretch(1)
        self.adjustSize()
        x = anchor.center().x() - self.width() / 2
        screen = self.screen().geometry() if self.screen() else None
        if screen:
            x = max(screen.left() + 4, min(x, screen.right() - self.width() - 4))
        self.move(int(x), int(anchor.top() - self.height() + 4))
        self.tail_x = anchor.center().x() - x
        self.show()
        self.update()
        self._timer.start(int(max(seconds, 2.5 + len(text) / 14) * 1000))

    def dismiss(self):
        self._timer.stop()
        if self.isVisible():
            self.hide()
            self.closed.emit()

    def enterEvent(self, _e):
        self._timer.stop()

    def leaveEvent(self, _e):
        self._timer.start(2500)

    def mouseReleaseEvent(self, _e):
        self.dismiss()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(1.5, 1.5, self.width() - 3, self.height() - TAIL - 3)
        tx = max(body.left() + 16, min(self.tail_x, body.right() - 16))
        path = QPainterPath()
        path.addRoundedRect(body, 11, 11)
        tail = QPainterPath(QPointF(tx - 8, body.bottom() - 1))
        tail.lineTo(tx, body.bottom() + TAIL - 1)
        tail.lineTo(tx + 8, body.bottom() - 1)
        tail.closeSubpath()
        path = path.united(tail)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 40))  # soft drop shadow
        p.drawPath(path.translated(0, 1.5))
        p.setBrush(QColor("#fffaf3"))
        p.setPen(QPen(QColor("#e8590c"), 1.4))
        p.drawPath(path)
        p.end()
