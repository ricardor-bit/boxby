"""Follow your active screen.

When the focused window has stayed on another bottom screen for
`after_seconds`, Boxby hops over to it and stands where he last stood
there. A window on the top screen counts as the screen beneath it.
Driven by X focus-change events (no polling); Boxby's own windows, quick
alt-tabs and a Boxby you're dragging are ignored.
"""
import logging
import os

from . import BasePlugin, cancel

log = logging.getLogger("boxby.follow")


class Plugin(BasePlugin):
    name = "follow"

    def __init__(self, api, cfg, watch=None):
        super().__init__(api, cfg)
        self.pending, self.target = None, None
        if watch is None:
            from ..desktop import ActiveWatch
            watch = ActiveWatch()
        self.watch = watch
        if getattr(watch, "ok", True):
            watch.changed.connect(self.focused)

    def on_event(self, evt):
        if evt.type == "quitting" and hasattr(self.watch, "close"):
            self.watch.close()

    def focused(self, x, y, pid):
        if pid == os.getpid():
            return  # the Ask panel or a bubble
        screen = self.api.screen_of(x)
        if screen is None or screen == self.api.current_screen():
            cancel(self.pending)
            self.pending, self.target = None, None
            return
        if screen == self.target:
            return  # already counting down for this screen
        cancel(self.pending)
        self.target = screen
        self.pending = self.api.later(float(self.cfg.get("after_seconds", 20)), self._go)

    def _go(self):
        screen, self.target, self.pending = self.target, None, None
        if screen and self.api.free():
            log.info("following you to %s", screen)
            self.api.go_to_screen(screen)
