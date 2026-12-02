"""One place that picks the Linux (X11) or Windows implementation.

Plugins import from here instead of x11.py, hotkey.py or win32.py, so each
feature works on both platforms or degrades with a clear message.
"""
import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"


def HotKey(spec: str, parent=None):
    if IS_WINDOWS:
        from .win32 import HotKey as K
    else:
        from .hotkey import HotKey as K
    return K(spec, parent)


def shortcut_conflict(spec: str) -> str | None:
    """Name of a desktop shortcut already using `spec` (GNOME only)."""
    if IS_WINDOWS:
        return None  # Windows has no list to read; the hook wins regardless
    from .hotkey import gnome_conflict
    return gnome_conflict(spec)


def idle_seconds() -> float | None:
    if IS_WINDOWS:
        from .win32 import idle_seconds as f
    else:
        from .x11 import idle_seconds as f
    return f()


def ActiveWatch(parent=None):
    if IS_WINDOWS:
        from .win32 import ActiveWatch as W
    else:
        from .x11 import ActiveWatch as W
    return W(parent)


def Recorder(clip_dir=None):
    if IS_WINDOWS:
        from .win32 import WaveRecorder
        return WaveRecorder(clip_dir)
    from .voice import Recorder as R
    return R()


def run_quiet(args, **kw):
    """subprocess.run that never flashes a console window on Windows."""
    if IS_WINDOWS:
        from .win32 import CREATE_NO_WINDOW
        kw.setdefault("creationflags", CREATE_NO_WINDOW)
    return subprocess.run(args, **kw)


def default_talk_key() -> str:
    # Windows: Win+Space and Ctrl+Win+Space switch input language, and a
    # swallowed key with Win held can pop the Start menu, so avoid Win there.
    return "<Ctrl><Alt>space" if IS_WINDOWS else "<Ctrl><Super>space"
