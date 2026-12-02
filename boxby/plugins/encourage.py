"""Tap Boxby: jump, look happy, say a line for the time of day."""
from .. import lines
from . import BasePlugin


class Plugin(BasePlugin):
    name = "encourage"

    def on_event(self, evt):
        if evt.type == "started" and self.cfg.get("greet_on_start", True):
            self.api.say(lines.pick(), mood="happy", unprompted=True)

    def on_click(self, target):
        if target != "body":
            return False
        self.api.jump()
        self.api.say(lines.pick(), mood="happy")
        return True
