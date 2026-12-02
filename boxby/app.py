"""Wires the core together: config, window, bubble, bus, plugins.

`Api` is the only surface plugins see. Keeping it small is what keeps the
core tiny: say, set_mood, jump, emit, plus run_bg/later for work that must
not block the UI, open_url for buttons, and a per-plugin saved state.
"""
import logging
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from . import config
from .bubble import Bubble
from .plugins import Bus, Event, load_enabled
from .surface import Surface

log = logging.getLogger("boxby")
MAX_QUEUE = 5
MAX_HELD = 20


class _Relay(QObject):
    """Carries background results back to the UI thread (queued signal)."""
    done = Signal(object, object, object)  # callback, result, error


class Api:
    def __init__(self, app: "BoxbyApp"):
        self._app = app
        self._google = None

    def say(self, text: str, *, mood: str | None = None, actions=(),
            unprompted: bool = False):
        """Queue a bubble. unprompted=True lines are dropped in silent mode.
        actions: [(label, callable)], shown as buttons."""
        self._app.say(text, mood=mood, actions=actions, unprompted=unprompted)

    def set_mood(self, mood: str):
        self._app.base_mood = mood
        self._app.surface.set_mood(mood)

    def jump(self):
        self._app.surface.jump()

    def heart(self):
        """A little heart pops out over his head and bursts."""
        self._app.surface.pop_heart()

    def activity(self, mood: str | None):
        """Show a temporary state over the chosen mood ("alert" while
        listening, "thinking" while working); None returns to the mood."""
        self._app.set_activity(mood)

    def quiet(self, reason: str, on: bool):
        """Hold unprompted bubbles while any reason is active (focus, shift,
        quiet hours). Held lines are summarised when the last reason ends;
        prompted bubbles (reminders, agents waiting on you) still show."""
        self._app.set_quiet(reason, on)

    @property
    def quiet_reasons(self) -> set:
        return set(self._app.quiet)

    def sweat(self, on: bool):
        self._app.surface.set_sweat(on)

    # ----- moving on his own (pet mode, follow) -------------------------------
    def free(self) -> bool:
        """True when Boxby may wander or fidget: not dragged or moving, no
        bubble or panel up, not busy listening or thinking, not asleep."""
        a = self._app
        return not (a.surface.busy_moving or a.bubble.isVisible() or a.activity
                    or a.surface.mood == "sleeping" or a.panel_open())

    def stroll(self, dx: float, on_done=None):
        """Walk dx px along the dock, staying on the current screen."""
        s = self._app.surface
        left, right = s.walk_span()
        cx = s.x() + s.width() / 2 + dx
        margin = s.width()
        s.walk_to(max(left + margin, min(cx, right - margin)), on_done)

    def level(self) -> str:
        """"bottom" on the row of screens, "top" up on the screen above."""
        return self._app.surface.level

    def climb(self, up: bool, on_done=None) -> bool:
        """Grapple up to the screen above, or abseil back down."""
        return self._app.surface.climb(up, on_done)

    def go_to_screen(self, name: str):
        """Hop to the bottom-row screen `name`, at the spot he last stood there
        (climbing down first if he's up top)."""
        s = self._app.surface
        if name == s.screen_name():
            return
        offset = self._app.state.get("offsets", {}).get(name)
        cx = s.screen_target(name, offset)
        if cx is None:
            return
        if s.level == "top":
            s.climb(False, lambda: s.walk_to(cx))
        else:
            s.walk_to(cx)

    def screen_of(self, x: float) -> str | None:
        return self._app.surface.column_screen(x)

    def current_screen(self) -> str:
        return self._app.surface.screen_name()

    def look_around(self):
        self._app.surface.look_around()

    def doze(self, on: bool):
        """Nap (pet mode, when you're away) or wake up."""
        if on:
            self._app._sleep()
        else:
            self._app._wake()

    def add_menu(self, label, fn):
        """Add an item to Boxby's right-click menu. label may be a function
        returning the text, for items that change (a focus countdown)."""
        self._app.surface.menu_items.append((label, fn))

    def anchor(self):
        """Boxby's on-screen rect, for windows that open next to him."""
        return self._app.surface.boxby_rect()

    def emit(self, evt: Event):
        self._app.bus.emit(evt)

    def run_bg(self, fn, on_done):
        """Run fn() off the UI thread; on_done(result, error) runs on it."""
        relay = self._app.relay

        def work():
            try:
                relay.done.emit(on_done, fn(), None)
            except Exception as e:  # handed to the plugin, which decides
                relay.done.emit(on_done, None, e)
        self._app.pool.submit(work)

    def later(self, seconds: float, fn) -> QTimer:
        """One-shot timer; keep the returned timer to .stop() it."""
        t = QTimer(self._app.surface, singleShot=True)
        t.timeout.connect(fn)
        t.timeout.connect(t.deleteLater)
        t.start(max(0, int(seconds * 1000)))
        return t

    def open_url(self, url: str):
        """Open https links only, in the default browser."""
        u = QUrl(url)
        if u.scheme() != "https":
            log.warning("refused to open a non-https link")
            return
        QDesktopServices.openUrl(u)

    @property
    def google(self):
        if self._google is None:
            from .google.client import Google  # only loaded if a plugin needs it
            self._google = Google(config.CONFIG_DIR)
        return self._google

    def state(self, plugin: str) -> dict:
        return self._app.state.setdefault("plugins", {}).setdefault(plugin, {})

    def save_state(self):
        config.save_state(self._app.state)


class BoxbyApp:
    def __init__(self, mood: str = "idle"):
        self.cfg = config.load()
        self.boxby_cfg = self.cfg["boxby"]
        self.state = config.load_state()
        self.base_mood = mood
        self.activity = None
        self.quiet = set()
        self.held = deque(maxlen=MAX_HELD)
        self.bus = Bus()
        self.relay = _Relay()
        self.relay.done.connect(self._finish_bg)
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="boxby-bg")
        self.queue = deque(maxlen=MAX_QUEUE)
        self.surface = Surface(self.boxby_cfg)
        self.surface.set_mood(mood)
        self.bubble = Bubble()
        self.api = Api(self)
        self.plugins = load_enabled(self.cfg, self.api)
        for pl in self.plugins:
            self.bus.subscribe(pl.on_event)
            if pl.tick_seconds:  # timers exist only for plugins that ask
                t = QTimer(self.surface, interval=int(pl.tick_seconds * 1000))
                t.timeout.connect(lambda pl=pl: self._tick(pl))
                t.start()

        self.surface.clicked.connect(self._clicked)
        self.surface.moved.connect(self._moved)
        self.surface.mood_requested.connect(self.api.set_mood)
        self.surface.interacted.connect(self._wake)
        self.surface.dwelled.connect(lambda: self.bus.emit(Event("hover")))
        self.bubble.closed.connect(self._bubble_closed)

        mins = float(self.boxby_cfg.get("sleep_after_min", 10))
        if any(getattr(pl, "owns_sleep", False) for pl in self.plugins):
            mins = 0  # pet mode naps him when you're away; no idle doze on top
        self._doze = QTimer(self.surface, singleShot=True, timeout=self._sleep)
        self._doze_ms = int(mins * 60_000)

    def start(self):
        pos = self.state.get("position", {})
        self.surface.dock(pos.get("screen"), pos.get("offset"))
        self.surface.show()
        self._wake()
        self.bus.emit(Event("started"))
        log.info("started with plugins: %s", [p.name for p in self.plugins])

    # ----- bubbles ---------------------------------------------------------
    def say(self, text, *, mood=None, actions=(), unprompted=False):
        if unprompted and self.boxby_cfg.get("chattiness") == "silent":
            return
        if unprompted and self.quiet:
            self.held.append(text)  # summarised when the quiet ends
            return
        if self.bubble.isVisible():
            self.queue.append((text, mood, actions))  # oldest drops when full
            return
        self._show(text, mood, actions)

    def _show(self, text, mood, actions):
        if mood:
            self._wake()
            self.surface.set_mood(mood)
        self.bubble.show_text(text, self.surface.boxby_rect(),
                              float(self.boxby_cfg.get("bubble_seconds", 6)), actions)

    def _bubble_closed(self):
        if self.queue:
            QTimer.singleShot(350, lambda: self._show(*self.queue.popleft())
                              if self.queue and not self.bubble.isVisible() else None)
        else:
            self.surface.set_mood(self._rest_mood())

    def set_activity(self, mood):
        self.activity = mood
        if mood:
            self._wake()
        if not self.bubble.isVisible():
            self.surface.set_mood(self._rest_mood())
        self.surface.set_thinking(mood == "thinking")

    def poke(self):
        """You asked for him (app grid, launcher): wake up, hop, say so.
        Prompted, so it shows even while quiet."""
        self._wake()
        self.surface.jump()
        self.say("I'm right here!", mood="happy")

    def set_quiet(self, reason, on):
        before = bool(self.quiet)
        (self.quiet.add if on else self.quiet.discard)(reason)
        if before != bool(self.quiet):
            log.info("quiet: %s", sorted(self.quiet) or "off")
            self.bus.emit(Event("quiet", data={"reasons": sorted(self.quiet)}))
        if not self.quiet and self.held:
            held, self.held = list(self.held), deque(maxlen=MAX_HELD)
            if len(held) <= 2:
                for text in held:
                    self.say(text, mood="happy")
            else:
                self.say(f"{len(held)} things happened while you were busy. "
                         f"Latest: {held[-1]}", mood="happy")

    def panel_open(self) -> bool:
        from PySide6.QtWidgets import QApplication
        return any(w.isVisible() and type(w).__name__ == "AskPanel"
                   for w in QApplication.topLevelWidgets())

    def _rest_mood(self):
        return self.activity or self.base_mood

    def quit(self):
        self.bus.emit(Event("quitting"))
        self.pool.shutdown(wait=False, cancel_futures=True)

    # ----- plugins ---------------------------------------------------------
    def _tick(self, pl):
        try:
            pl.on_tick(datetime.now())
        except Exception:
            log.exception("plugin %s failed on tick", pl.name)

    def _finish_bg(self, cb, result, error):
        try:
            cb(result, error)
        except Exception:
            log.exception("background callback failed")

    def _clicked(self):
        self.bus.emit(Event("clicked", data={"target": "body"}))
        for pl in self.plugins:
            try:
                if pl.on_click("body"):
                    return
            except Exception:
                log.exception("plugin %s failed on click", pl.name)

    # ----- position and sleep ----------------------------------------------
    def _moved(self, screen, offset):
        self.bubble.dismiss()
        self.state["position"] = {"screen": screen, "offset": round(offset, 1)}
        self.state.setdefault("offsets", {})[screen] = round(offset, 1)
        config.save_state(self.state)

    def _wake(self):
        if self.surface.mood == "sleeping":
            self.surface.set_mood(self._rest_mood() if self._rest_mood() != "sleeping"
                                  else "idle")
        if self._doze_ms > 0:
            self._doze.start(self._doze_ms)

    def _sleep(self):
        if not self.bubble.isVisible() and not self.activity:
            self.surface.set_mood("sleeping")
