"""Clipboard helper (opt-in, off by default).

Right-click > Explain clipboard reads the clipboard once, at that click,
and puts it in the Ask panel for you to send. Boxby never watches the
clipboard. Enter asks the local model; the cloud button still goes
through the work-data guard.
"""
from . import BasePlugin, Event

MAX_CHARS = 2000


class Plugin(BasePlugin):
    name = "clipboard"

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        api.add_menu("Explain clipboard", self.explain)

    def explain(self, text=None):
        if text is None:
            from PySide6.QtGui import QGuiApplication
            text = QGuiApplication.clipboard().text()
        text = " ".join((text or "").split())[:MAX_CHARS]
        if not text:
            self.api.say("The clipboard has no text in it.", mood="thinking")
            return
        self.api.emit(Event("ask.open", "clipboard",
                            {"question": f"Explain this briefly: {text}"},
                            sensitivity="private"))
