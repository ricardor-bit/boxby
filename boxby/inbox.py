"""Agent inbox: small JSON notes in ~/.local/state/boxby/inbox/ (0700).

Notify-only. Boxby shows a note and deletes it; it never runs, opens or
replies to anything a note says. Anyone that can write files as you can
leave a note: Claude Code and Codex hooks (via bin/boxby-notify), other
agents, cron scripts.

    {"v": 1, "from": "claude", "kind": "done", "project": "boxby",
     "text": "", "time": 1796150000.0}

kind: done (a job finished), needs-you (an agent is waiting on you),
note (anything else). Stdlib only: the hook writer imports this module
without Qt or the venv, so hooks stay fast.
"""
import json
import os
import re
import tempfile
import time
from pathlib import Path

from .paths import state_dir

INBOX = state_dir() / "inbox"
KINDS = ("done", "needs-you", "note")
MAX_TEXT = 300
MAX_FIELD = 60
MAX_NOTES = 50  # a runaway writer cannot fill the disk


def clean(s, limit) -> str:
    """One line of printable text: no control characters, no markup tricks."""
    s = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[:limit - 3].rstrip() + "..."


def write(sender, kind="note", text="", project="", inbox: Path = INBOX) -> Path | None:
    """Drop one note atomically (0600). Never raises: hooks must not fail."""
    try:
        inbox.mkdir(parents=True, exist_ok=True)
        os.chmod(inbox, 0o700)
        if len(list(inbox.glob("*.json"))) >= MAX_NOTES:
            return None
        note = {"v": 1, "from": clean(sender, MAX_FIELD) or "agent",
                "kind": kind if kind in KINDS else "note",
                "project": clean(project, MAX_FIELD), "text": clean(text, MAX_TEXT),
                "time": time.time()}
        fd, tmp = tempfile.mkstemp(prefix=".note-", suffix=".tmp", dir=inbox)
        with os.fdopen(fd, "w") as f:
            json.dump(note, f)
        dest = inbox / f"{time.time_ns()}-{os.getpid()}.json"
        os.replace(tmp, dest)  # the watcher never sees a half-written note
        return dest
    except Exception:
        return None


def read(path: Path) -> dict | None:
    """Parse and re-clean a note (whoever wrote it). None if unusable."""
    try:
        if path.stat().st_size > 8192:
            return None
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind")
    try:
        when = float(raw.get("time", 0))
    except (TypeError, ValueError):
        when = 0.0
    return {"from": clean(raw.get("from"), MAX_FIELD) or "agent",
            "kind": kind if kind in KINDS else "note",
            "project": clean(raw.get("project"), MAX_FIELD),
            "text": clean(raw.get("text"), MAX_TEXT), "time": when}


def project_name(cwd: str) -> str:
    return Path(cwd).name if cwd else ""
