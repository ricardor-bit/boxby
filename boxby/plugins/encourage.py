"""Tap Boxby: jump, look happy, say a line for the time of day.

faith = true    mixes in Christian encouragement ("Jesus loves you...").
every_min = N   also says a line on his own every N minutes (0 = only on
                start and when tapped). Unprompted, so quiet hours, focus
                and silent mode hold it like any other.
A little heart pops over his head with each line.
"""
from .. import lines
from . import BasePlugin


class Plugin(BasePlugin):
    name = "encourage"

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        every = float(cfg.get("every_min", 0) or 0)
        self.tick_seconds = every * 60 if every > 0 else None

    def _line(self, unprompted: bool):
        text = lines.pick(faith=bool(self.cfg.get("faith", False)))
        self.api.say(text, mood="happy", unprompted=unprompted)
        heart = getattr(self.api, "heart", None)
        if heart:
            heart()

    def on_event(self, evt):
        if evt.type == "started" and self.cfg.get("greet_on_start", True):
            self._line(unprompted=True)

    def on_tick(self, now):
        free = getattr(self.api, "free", None)
        if free is None or free():  # not while he's busy, asleep or talking
            self._line(unprompted=True)

    def on_click(self, target):
        if target != "body":
            return False
        self.api.jump()
        self._line(unprompted=False)
        return True
