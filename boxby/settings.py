"""Ask settings: where Boxby's answers come from.

Two choices, saved by the ask plugin (state.json), never by editing the
user's config.toml:

  On this computer   pick one of the models pulled in Ollama. If Ollama
                     isn't running the choice is greyed out, with why.
  In the cloud       Claude Code or Hermes, whichever is installed. For a
                     computer with no local models.

With a local model chosen, a cloud service can still be offered as a second
button on the Ask panel ("Also offer"). The dialog only reports what it
finds; the plugin does the looking (off the UI thread) and the saving.
"""
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog,
                               QHBoxLayout, QLabel, QPushButton, QRadioButton,
                               QVBoxLayout)

from .panel import PRIMARY, SECONDARY

W = 400
NOTE = "color:#7a6a60;font-size:11px"
WARN = "color:#b4540a;font-size:11px"


def _note(text="", style=NOTE) -> QLabel:
    lab = QLabel(text)
    lab.setTextFormat(Qt.PlainText)
    lab.setWordWrap(True)
    lab.setStyleSheet(style)
    return lab


def _light(dialog) -> None:
    """Draw the dialog light whatever the desktop theme. Under Windows dark
    mode the native style paints combo boxes and unticked radio buttons
    white-on-white on our light background; Fusion with a light palette
    draws every control from the palette instead."""
    from PySide6.QtGui import QColor, QPalette
    from PySide6.QtWidgets import QStyleFactory, QWidget
    style = QStyleFactory.create("Fusion")
    if style is None:
        return
    dialog._fusion = style  # setStyle doesn't take ownership: keep it alive
    pal = QPalette()
    for role, colour in ((QPalette.Window, "#fffaf6"), (QPalette.WindowText, "#1d1b20"),
                         (QPalette.Base, "#ffffff"), (QPalette.AlternateBase, "#fbe9dc"),
                         (QPalette.Text, "#1d1b20"), (QPalette.Button, "#fffaf6"),
                         (QPalette.ButtonText, "#1d1b20"), (QPalette.Highlight, "#e8590c"),
                         (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, "#fffaf6"),
                         (QPalette.ToolTipText, "#1d1b20"), (QPalette.PlaceholderText, "#7a6a60")):
        pal.setColor(role, QColor(colour))
    pal.setColor(QPalette.Disabled, QPalette.Text, QColor("#b9a597"))
    pal.setColor(QPalette.Disabled, QPalette.WindowText, QColor("#b9a597"))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#b9a597"))
    for w in [dialog, *dialog.findChildren(QWidget)]:  # style isn't inherited
        w.setStyle(style)
        w.setPalette(pal)


class AskSettings(QDialog):
    saved = Signal(dict)     # {"backend": "local"|"cloud", "model": str, "cloud": str}
    refresh = Signal()
    closed = Signal()

    def __init__(self, cloud_names: dict):
        super().__init__(None, Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Boxby: Ask settings")
        self.setFixedWidth(W)
        self.setStyleSheet("QDialog{background:#fffaf6}QLabel,QRadioButton,QCheckBox"
                           "{color:#1d1b20}")
        self.cloud_names = cloud_names
        self.installed: dict = {}
        self._want_model = ""

        intro = QLabel("Where should Boxby's answers come from?")
        intro.setStyleSheet("font-weight:700;font-size:13px")

        self.local = QRadioButton("On this computer (Ollama)")
        self.model = QComboBox()
        self.local_note = _note("Looking for Ollama...")
        again = QPushButton("Look again")
        again.setStyleSheet(SECONDARY)
        again.clicked.connect(self._refresh)
        mrow = QHBoxLayout()
        mrow.setContentsMargins(22, 0, 0, 0)
        mrow.addWidget(self.model, 1)
        mrow.addWidget(again)

        self.cloud = QRadioButton("In the cloud")
        self.service = QComboBox()
        for key, name in cloud_names.items():
            self.service.addItem(name, key)
        self.cloud_note = _note()
        crow = QHBoxLayout()
        crow.setContentsMargins(22, 0, 0, 0)
        crow.addWidget(self.service, 1)

        self.also = QCheckBox("Also offer an \"Ask in the cloud\" button")
        self.also.setToolTip("For the odd hard question; local stays the default")
        privacy = _note("The cloud only ever gets the question you typed or said, "
                        "after a check for IP addresses, serials and your work names. "
                        "Nothing else leaves the computer.")

        self.group = QButtonGroup(self)
        self.group.addButton(self.local)
        self.group.addButton(self.cloud)
        self.group.buttonToggled.connect(lambda *_: self._update())
        self.service.currentIndexChanged.connect(lambda *_: self._update())
        self.model.currentIndexChanged.connect(lambda *_: self._update())

        self.save_btn = QPushButton("Save")
        self.save_btn.setStyleSheet(PRIMARY)
        self.save_btn.clicked.connect(self._save)
        cancel = QPushButton("Cancel")
        cancel.setStyleSheet(SECONDARY)
        cancel.clicked.connect(self.reject)
        brow = QHBoxLayout()
        brow.addStretch(1)
        brow.addWidget(cancel)
        brow.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)
        lay.addWidget(intro)
        lay.addWidget(self.local)
        lay.addLayout(mrow)
        lay.addWidget(self.local_note)
        lay.addSpacing(4)
        lay.addWidget(self.cloud)
        lay.addLayout(crow)
        lay.addWidget(self.cloud_note)
        lay.addWidget(self.also)
        lay.addSpacing(4)
        lay.addWidget(privacy)
        lay.addLayout(brow)
        self.finished.connect(lambda *_: self.closed.emit())
        _light(self)

    # ----- fed by the ask plugin --------------------------------------------
    def load(self, prefs: dict):
        """Show the current choice. Models arrive later, via set_models."""
        self._want_model = prefs.get("model", "")
        i = self.service.findData(prefs.get("cloud") or "claude")
        self.service.setCurrentIndex(max(i, 0))
        self.also.setChecked(bool(prefs.get("cloud")) and prefs.get("backend") == "local")
        self.group.setExclusive(False)  # lets "nothing chosen yet" show as such
        self.local.setChecked(prefs.get("backend") == "local")
        self.cloud.setChecked(prefs.get("backend") == "cloud")
        self.group.setExclusive(True)
        self.local_note.setText("Looking for Ollama...")
        self.local_note.setStyleSheet(NOTE)
        self._update()

    def set_models(self, models: list, error: str = ""):
        current = self.model.currentText() or self._want_model
        self.model.blockSignals(True)
        self.model.clear()
        self.model.addItems(models)
        if current in models:
            self.model.setCurrentText(current)
        self.model.blockSignals(False)
        if error:
            self.local_note.setText(f"{error}. Install Ollama and pull a model to use this.")
            self.local_note.setStyleSheet(WARN)
        elif not models:
            self.local_note.setText("Ollama is running but has no models yet. "
                                    "Pull one, e.g. `ollama pull llama3.1:8b`.")
            self.local_note.setStyleSheet(WARN)
        else:
            n = len(models)
            self.local_note.setText(f"{n} model{'s' * (n != 1)} found. Nothing leaves "
                                    "the computer.")
            self.local_note.setStyleSheet(NOTE)
        self._update()

    def set_installed(self, installed: dict):
        self.installed = dict(installed)
        self._update()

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

    # ----- internals ----------------------------------------------------------
    def choice(self) -> dict | None:
        """What Save would store, or None if it can't be saved yet."""
        key = self.service.currentData()
        if self.local.isChecked():
            if not self.model.currentText():
                return None
            return {"backend": "local", "model": self.model.currentText(),
                    "cloud": key if self.also.isChecked() else ""}
        if self.cloud.isChecked():
            return {"backend": "cloud", "model": self._want_model, "cloud": key}
        return None

    def _update(self):
        has_models = self.model.count() > 0
        self.model.setEnabled(has_models)
        self.local.setEnabled(has_models or self.local.isChecked())
        key = self.service.currentData()
        name = self.cloud_names.get(key, key)
        where = self.installed.get(key)
        if where:
            self.cloud_note.setText(f"{name} found at {where}. It uses that account's "
                                    "own sign-in; no keys are kept by Boxby.")
            self.cloud_note.setStyleSheet(NOTE)
        elif key == "claude":
            self.cloud_note.setText("Claude Code isn't on this computer's PATH. Install "
                                    "it, run `claude` once to sign in, then Look again.")
            self.cloud_note.setStyleSheet(WARN)
        else:
            self.cloud_note.setText(f"{name} isn't on this computer's PATH.")
            self.cloud_note.setStyleSheet(WARN)
        self.also.setEnabled(self.local.isChecked())
        self.also.setText(f"Also offer an \"Ask {name}\" button")
        self.save_btn.setEnabled(self.choice() is not None)

    def _refresh(self):
        self.local_note.setText("Looking for Ollama...")
        self.local_note.setStyleSheet(NOTE)
        self.refresh.emit()

    def _save(self):
        c = self.choice()
        if c is not None:
            self.saved.emit(c)
            self.accept()
