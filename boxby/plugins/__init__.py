"""Plugin contract and loader.

A plugin is a module in boxby/plugins/ exposing `Plugin`, a subclass of
BasePlugin. It is loaded only if `[plugins.<name>] enabled = true`.
Plugins never draw; they talk to Boxby through `api` (say, set_mood, emit).

    tick_seconds  None = no timer at all (the default; keeps idle at 0% CPU)
    on_tick(now)  called every tick_seconds if set
    on_event(evt) every bus event, including other plugins' events
    on_click(target) "body" for a tap on Boxby; return True if handled
"""
import importlib
import logging
from dataclasses import dataclass, field
from datetime import datetime

log = logging.getLogger("boxby.plugins")


@dataclass
class Event:
    type: str                     # e.g. "started", "clicked", "mail.new"
    source: str = "core"
    data: dict = field(default_factory=dict)
    sensitivity: str = "public"   # public | private | work; gates LLM/TTS later


def cancel(timer) -> None:
    """Stop a timer from api.later. One that already fired has deleted
    itself, and touching it would raise; that is fine, it is done."""
    try:
        if timer is not None:
            timer.stop()
    except RuntimeError:
        pass


class BasePlugin:
    name = "base"
    tick_seconds: float | None = None

    def __init__(self, api, cfg: dict):
        self.api, self.cfg = api, cfg

    def on_tick(self, now: datetime) -> None: ...
    def on_event(self, evt: Event) -> None: ...
    def on_click(self, target: str) -> bool:
        return False


class Bus:
    """Synchronous in-process pub/sub. Plugin errors are logged, not fatal."""

    def __init__(self):
        self._subs = []

    def subscribe(self, fn):
        self._subs.append(fn)

    def emit(self, evt: Event):
        for fn in list(self._subs):
            try:
                fn(evt)
            except Exception:
                log.exception("subscriber failed on %s", evt.type)


def load_enabled(config: dict, api) -> list[BasePlugin]:
    plugins = []
    for name, cfg in config.get("plugins", {}).items():
        if not cfg.get("enabled"):
            continue
        try:
            mod = importlib.import_module(f"{__name__}.{name}")
            plugins.append(mod.Plugin(api, cfg))
        except Exception:
            log.exception("plugin %s failed to load; skipping it", name)
    return plugins
