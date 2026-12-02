"""Focus mode: a Pomodoro (25 min work, 5 min break by default).

While focusing, unprompted bubbles are held (a summary comes at the
break) and GNOME's Do Not Disturb is on if `gnome_dnd`. Do Not Disturb is
put back exactly as it was when the work block ends, when you stop, when
Boxby quits, and on the next start if Boxby was killed mid-focus.
"""
import logging
import subprocess
import time

from . import BasePlugin, cancel

log = logging.getLogger("boxby.focus")
SCHEMA = ("org.gnome.desktop.notifications", "show-banners")


def get_banners(run=subprocess.run) -> bool | None:
    try:
        r = run(["gsettings", "get", *SCHEMA], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() == "true" if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def set_banners(on: bool, run=subprocess.run) -> bool:
    try:
        return run(["gsettings", "set", *SCHEMA, "true" if on else "false"],
                   capture_output=True, timeout=3).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class Plugin(BasePlugin):
    name = "focus"

    def __init__(self, api, cfg, run=subprocess.run):
        super().__init__(api, cfg)
        self.run = run
        self.work = float(cfg.get("work_min", 25))
        self.rest = float(cfg.get("break_min", 5))
        self.dnd = bool(cfg.get("gnome_dnd", True))
        self.st = api.state(self.name)
        self.phase, self.ends, self.timer = None, 0.0, None
        api.add_menu(self.label, self.toggle)

    def label(self) -> str:
        left = max(1, round((self.ends - time.time()) / 60))
        if self.phase == "work":
            return f"Stop focus ({left} min left)"
        if self.phase == "break":
            return f"Skip break ({left} min left)"
        return f"Focus {self.work:g} min"

    def on_event(self, evt):
        if evt.type == "started":
            self._restore_dnd()  # left over from a crash mid-focus
        elif evt.type == "quitting" and self.phase:
            self._restore_dnd()

    def toggle(self):
        if self.phase == "work":
            self.stop()
            self.api.say("Focus stopped.", mood="idle")
        else:
            self.start()

    def start(self):
        cancel(self.timer)
        self.phase, self.ends = "work", time.time() + self.work * 60
        self.api.quiet("focus", True)
        if self.dnd and "dnd_prev" not in self.st:
            prev = get_banners(self.run)
            if prev is not None and set_banners(False, self.run):
                self.st["dnd_prev"] = prev  # saved first, so a crash can undo it
                self.api.save_state()
        self.timer = self.api.later(self.work * 60, self._work_done)
        self.api.say(f"Focus on for {self.work:g} minutes. I'll hold the small stuff.",
                     mood="happy")

    def _work_done(self):
        self._release()
        self.phase, self.ends = "break", time.time() + self.rest * 60
        self.timer = self.api.later(self.rest * 60, self._break_done)
        self.api.say(f"Nice work. Take {self.rest:g} minutes.", mood="happy",
                     actions=[("Skip break", self.start)])

    def _break_done(self):
        self.phase = None
        self.api.say("Break's over. Another round?", mood="alert",
                     actions=[("Focus again", self.start)])

    def stop(self):
        cancel(self.timer)
        self.phase = None
        self._release()

    def _release(self):
        self.api.quiet("focus", False)
        self._restore_dnd()

    def _restore_dnd(self):
        if "dnd_prev" in self.st:
            if set_banners(bool(self.st["dnd_prev"]), self.run):
                del self.st["dnd_prev"]
                self.api.save_state()
            else:
                log.warning("could not restore GNOME notification banners")
