"""Agent inbox and job watcher: Claude Code, Codex and any agent's notes.

Watches ~/.local/state/boxby/inbox/ with inotify (QFileSystemWatcher: no
polling, nothing runs until a file lands). Each note is shown once, then
deleted. Notify-only: a note can make Boxby speak a line, nothing more.

Repeats are merged: the same agent finishing in the same project again
within `merge_seconds` is not shown twice. Notes older than `max_age_min`
(written while Boxby was off) are dropped quietly.
"""
import logging
import time
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher

from .. import inbox as box
from . import BasePlugin, Event, cancel

log = logging.getLogger("boxby.agents")
MAX_SHOWN = 3


def line(note: dict) -> str:
    who, where = note["from"], note["project"]
    if note["kind"] == "done":
        return f"{who} finished in {where}." if where else f"{who} finished."
    if note["kind"] == "needs-you":
        head = f"{who} needs you in {where}" if where else f"{who} needs you"
        return f"{head}: {note['text']}" if note["text"] else head + "."
    return f"{who}: {note['text']}" if note["text"] else f"{who} left a note."


class Plugin(BasePlugin):
    name = "agents"

    def __init__(self, api, cfg, inbox_dir: Path | None = None):
        super().__init__(api, cfg)
        self.dir = inbox_dir or box.INBOX
        self.dir.mkdir(parents=True, exist_ok=True)
        self.dir.chmod(0o700)
        self.recent = {}  # (from, kind, project) -> last shown time
        self.pending = None
        self.watcher = QFileSystemWatcher([str(self.dir)])
        self.watcher.directoryChanged.connect(self._changed)

    def on_event(self, evt):
        if evt.type == "started":
            self.scan()
        elif evt.type == "quitting":
            self.watcher.removePaths(self.watcher.directories())

    def _changed(self, _path):
        # a burst of notes (several agents at once) becomes one scan
        cancel(self.pending)
        self.pending = self.api.later(0.25, self.scan)

    def scan(self, now=None):
        now = now or time.time()
        max_age = float(self.cfg.get("max_age_min", 120)) * 60
        merge = float(self.cfg.get("merge_seconds", 60))
        ignore = {p.lower() for p in self.cfg.get("ignore_projects", [])}
        fresh = []
        for path in sorted(self.dir.glob("*.json")):
            note = box.read(path)
            try:
                path.unlink()  # shown or not, a note is used once
            except OSError:
                pass
            if not note or now - note["time"] > max_age:
                continue
            if note["project"].lower() in ignore and note["kind"] == "done":
                continue
            key = (note["from"], note["kind"], note["project"])
            if note["kind"] == "done" and now - self.recent.get(key, 0) < merge:
                continue
            self.recent[key] = now
            fresh.append(note)
        if fresh:
            self.show(fresh)

    def show(self, notes):
        urgent = [n for n in notes if n["kind"] == "needs-you"]
        rest = [n for n in notes if n["kind"] != "needs-you"]
        for n in urgent[:MAX_SHOWN]:  # waiting on you: shown even in silent mode
            self.api.say(line(n), mood="alert")
        if len(rest) > MAX_SHOWN:
            names = ", ".join(sorted({n["from"] for n in rest}))
            self.api.say(f"{len(rest)} agent updates from {names}.", mood="happy",
                         unprompted=True)
        else:
            for n in rest:
                self.api.say(line(n), mood="happy", unprompted=True)
        for n in notes:
            self.api.emit(Event("agent.note", "agents", dict(n), sensitivity="private"))
