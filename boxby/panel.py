"""The Ask Boxby panel: a question box, the answer, and where it came from.

Built on first use and then hidden, never destroyed. Enter (or Ask) uses the
backend chosen in Ask settings, which the line under the title names. When
that is a local model and a cloud service is set, a second button ("Ask
Claude") sends the same question to the cloud, after the work-data guard;
the panel says what the guard found when it refuses. The gear opens settings.
"""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

W = 380
PRIMARY = ("QPushButton{background:#e8590c;color:white;border:0;border-radius:9px;"
           "padding:4px 14px;font-weight:600}QPushButton:hover{background:#ff6b1a}"
           "QPushButton:disabled{background:#c9a48e}")
SECONDARY = ("QPushButton{background:transparent;color:#5a3a26;border:1px solid #d9b59c;"
             "border-radius:9px;padding:3px 12px}QPushButton:hover{background:#fbe9dc}"
             "QPushButton:disabled{color:#b9a597}")


class AskPanel(QWidget):
    ask_main = Signal(str)
    ask_cloud = Signal(str)
    settings = Signal()

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(W)
        title = QLabel("Ask Boxby")
        title.setStyleSheet("color:#1d1b20;font-weight:700;font-size:13px")
        close = QPushButton("×")
        close.setFixedSize(22, 22)
        close.setStyleSheet("QPushButton{border:0;color:#6b5a50;font-size:16px}"
                            "QPushButton:hover{color:#e8590c}")
        close.clicked.connect(self.hide)
        gear = QPushButton("⚙")
        gear.setFixedSize(22, 22)
        gear.setToolTip("Ask settings: local model or cloud")
        gear.setStyleSheet("QPushButton{border:0;color:#6b5a50;font-size:14px}"
                           "QPushButton:hover{color:#e8590c}")
        gear.clicked.connect(self.settings.emit)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(gear)
        head.addWidget(close)
        self.source = QLabel()
        self.source.setTextFormat(Qt.PlainText)
        self.source.setWordWrap(True)
        self.source.setStyleSheet("color:#7a6a60;font-size:11px")

        self.question = QLineEdit(placeholderText="Ask me something, then Enter")
        self.question.setStyleSheet("QLineEdit{border:1px solid #d9b59c;border-radius:8px;"
                                    "padding:5px 8px;background:white;color:#1d1b20}")
        self.question.returnPressed.connect(self._main)
        self.answer = QPlainTextEdit(readOnly=True)
        self.answer.setMaximumHeight(220)
        self.answer.setMinimumHeight(70)
        self.answer.setStyleSheet("QPlainTextEdit{border:0;background:transparent;"
                                  "color:#1d1b20;font-size:13px}")
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color:#7a6a60;font-size:11px")

        self.main_btn = QPushButton("Ask")
        self.main_btn.setStyleSheet(PRIMARY)
        self.main_btn.clicked.connect(self._main)
        self.cloud_btn = QPushButton()
        self.cloud_btn.setStyleSheet(SECONDARY)
        self.cloud_btn.setToolTip("Sends only this question, after the work-data check")
        self.cloud_btn.clicked.connect(self._cloud)
        self.cloud_btn.setVisible(False)
        copy = QPushButton("Copy")
        copy.setStyleSheet(SECONDARY)
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(
            self.answer.toPlainText()))
        row = QHBoxLayout()
        row.addWidget(self.main_btn)
        row.addWidget(self.cloud_btn)
        row.addStretch(1)
        row.addWidget(copy)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(8)
        lay.addLayout(head)
        lay.addWidget(self.source)
        lay.addWidget(self.question)
        lay.addWidget(self.answer)
        lay.addWidget(self.status)
        lay.addLayout(row)

    # ----- driven by the ask plugin -----------------------------------------
    def open_at(self, anchor: QRectF, question: str = ""):
        if question:
            self.question.setText(question)
        self.adjustSize()
        screen = QGuiApplication.screenAt(anchor.center().toPoint()) or self.screen()
        geo = screen.availableGeometry()
        x = anchor.center().x() - W / 2
        x = max(geo.left() + 8, min(x, geo.right() - W - 8))
        self.move(int(x), int(anchor.top() - self.height() - 6))
        self.show()
        self.raise_()
        self.activateWindow()
        self.question.setFocus()

    def configure(self, source: str, cloud_label: str | None):
        """Name where answers come from; show the extra cloud button or not."""
        self.source.setText(source)
        self.cloud_btn.setText(cloud_label or "")
        self.cloud_btn.setVisible(bool(cloud_label))
        if self.isVisible():
            self.adjustSize()

    def busy(self, text: str):
        self.answer.setPlainText("")
        self.status.setText(text)
        self.main_btn.setEnabled(False)
        self.cloud_btn.setEnabled(False)

    def done(self, answer: str, status: str):
        self.answer.setPlainText(answer)
        self.status.setText(status)
        self.main_btn.setEnabled(True)
        self.cloud_btn.setEnabled(True)

    # ----- internals ----------------------------------------------------------
    def _main(self):
        q = self.question.text().strip()
        if q and self.main_btn.isEnabled():
            self.ask_main.emit(q)

    def _cloud(self):
        q = self.question.text().strip()
        if q and self.cloud_btn.isEnabled():
            self.ask_cloud.emit(q)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path.translated(0, 2), QColor(0, 0, 0, 40))
        p.fillPath(path, QColor("#fffaf6"))
        p.setPen(QPen(QColor("#e8590c"), 1.5))
        p.drawPath(path)
