"""Pet settings: how lively Boxby is and when he naps.

Saved by the pet plugin in state.json (over the config.toml values), never
by editing the user's config.toml, and applied at once: no restart.
"""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QPushButton, QSpinBox, QVBoxLayout)

from .panel import PRIMARY, SECONDARY
from .settings import NOTE, _light

W = 360


def describe(lively: float) -> str:
    """Plain words for a liveliness value."""
    if lively <= 0:
        return "Sits still."
    stroll = 15 / min(1.0, 0.22 * lively)   # seconds between strolls, about
    swing = 15 / min(1.0, 0.012 * lively) / 60
    when = f"about every {stroll:.0f} seconds" if stroll < 90 else \
        f"about every {stroll / 60:.0f} minutes"
    return (f"A stroll {when}, a swing or climb about every {swing:.0f} minutes.")


class PetSettings(QDialog):
    saved = Signal(dict)   # {"liveliness": float, "nap_after_min": int}

    def __init__(self):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Boxby: Pet settings")
        self.setFixedWidth(W)
        self.setStyleSheet("QDialog{background:#fffaf6}QLabel{color:#1d1b20}")

        intro = QLabel("How lively should Boxby be?")
        intro.setStyleSheet("font-weight:700;font-size:13px")
        self.lively = QDoubleSpinBox(minimum=0.0, maximum=3.0, singleStep=0.5, decimals=1)
        self.lively.setToolTip("1.0 = normal, 2.0 = twice as busy, 0 = sits still")
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(NOTE)
        self.lively.valueChanged.connect(lambda v: self.hint.setText(describe(v)))
        self.nap = QSpinBox(minimum=0, maximum=240, singleStep=5, suffix=" min")
        self.nap.setSpecialValueText("Never")
        self.nap.setToolTip("Naps after this long with no keyboard or mouse use")

        form = QFormLayout()
        form.addRow("Liveliness", self.lively)
        form.addRow("", self.hint)
        form.addRow("Nap after", self.nap)
        note = QLabel("He naps when nobody has used the keyboard or mouse for "
                      "this long, and wakes when you're back.")
        note.setWordWrap(True)
        note.setStyleSheet(NOTE)

        save = QPushButton("Save")
        save.setStyleSheet(PRIMARY)
        save.clicked.connect(self._save)
        cancel = QPushButton("Cancel")
        cancel.setStyleSheet(SECONDARY)
        cancel.clicked.connect(self.reject)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(cancel)
        brow.addWidget(save)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addLayout(brow)
        _light(self)

    def load(self, prefs: dict):
        self.lively.setValue(float(prefs.get("liveliness", 1.0)))
        self.nap.setValue(int(prefs.get("nap_after_min", 10)))
        self.hint.setText(describe(self.lively.value()))

    def choice(self) -> dict:
        return {"liveliness": round(self.lively.value(), 1),
                "nap_after_min": int(self.nap.value())}

    def _save(self):
        self.saved.emit(self.choice())
        self.accept()

    def open_near(self, anchor: QRectF | None):
        self.adjustSize()
        if anchor is not None:
            screen = QGuiApplication.screenAt(anchor.center().toPoint()) or self.screen()
            geo = screen.availableGeometry()
            x = max(geo.left() + 8, min(anchor.center().x() - W / 2, geo.right() - W - 8))
            y = max(geo.top() + 8, anchor.top() - self.height() - 40)
            self.move(int(x), int(y))
        self.show()
        self.raise_()
        self.activateWindow()
