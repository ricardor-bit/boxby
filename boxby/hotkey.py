"""Global hold-to-talk key on X11, via libX11 with ctypes (nothing to install).

XGrabKey on the root window delivers the key's press and release to Boxby
only; the key stops reaching other apps while Boxby holds the grab. Detectable
auto-repeat turns a held key into one press and one release. The X
connection is watched with a QSocketNotifier, so a held-down key costs
nothing and an idle Boxby still has no timer: the code runs only when the key
moves.

If another program already grabbed the key (GNOME does for Super+Space,
the layout switcher), X answers BadAccess and `error` says so.
"""
import ctypes
import ctypes.util
import logging

from PySide6.QtCore import QObject, QSocketNotifier, Signal

log = logging.getLogger("boxby.hotkey")

MODS = {"shift": 1, "control": 4, "ctrl": 4, "alt": 8, "mod1": 8, "super": 64,
        "mod4": 64}
LOCKS = (0, 2, 16, 18)  # none, CapsLock, NumLock, both: grab works under each
KEY_PRESS, KEY_RELEASE = 2, 3
BAD_ACCESS = 10


def parse(spec: str) -> tuple[str, int]:
    """'<Super>space' -> ('space', 64). Raises ValueError on unknown modifiers."""
    mods, rest = 0, spec.strip()
    while rest.startswith("<"):
        end = rest.index(">")
        name = rest[1:end].lower()
        if name not in MODS:
            raise ValueError(f"unknown modifier <{rest[1:end]}>")
        mods |= MODS[name]
        rest = rest[end + 1:]
    if not rest:
        raise ValueError("no key after the modifiers")
    return rest, mods


GNOME_SCHEMAS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings",
                 "org.gnome.mutter.keybindings", "org.gnome.mutter.wayland.keybindings",
                 "org.gnome.settings-daemon.plugins.media-keys")
_ALIASES = {"primary": "control", "ctrl": "control", "mod1": "alt", "mod4": "super"}


def norm(accel: str) -> tuple[str, frozenset]:
    """'<Primary><Super>D' and '<Super><Ctrl>d' compare equal."""
    mods, rest = set(), accel.strip()
    while rest.startswith("<") and ">" in rest:
        end = rest.index(">")
        m = rest[1:end].lower()
        mods.add(_ALIASES.get(m, m))
        rest = rest[end + 1:]
    return rest.lower(), frozenset(mods)


def gnome_conflict(spec: str, run=None) -> str | None:
    """Name of the GNOME shortcut already using `spec`, if any. X grabs do
    not report these clashes (GNOME just gets the key first), so check the
    settings instead. Runs gsettings once, at start-up only."""
    import re
    import subprocess
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True,
                                              timeout=5).stdout)
    want = norm(spec)
    try:
        found = []  # (shortcut name, value text)
        for schema in GNOME_SCHEMAS:
            for line in run(["gsettings", "list-recursively", schema]).splitlines():
                parts = line.split(" ", 2)
                if len(parts) == 3:
                    found.append((parts[1], parts[2]))
        custom = "org.gnome.settings-daemon.plugins.media-keys"
        for path in re.findall(r"'([^']+)'", run(["gsettings", "get", custom,
                                                    "custom-keybindings"])):
            key = f"{custom}.custom-keybinding:{path}"
            name = run(["gsettings", "get", key, "name"]).strip().strip("'")
            found.append((name, run(["gsettings", "get", key, "binding"])))
    except Exception:  # no gsettings or no GNOME: nothing to compare against
        return None
    for name, value in found:
        if any(a and norm(a) == want for a in re.findall(r"'([^']*)'", value)):
            return name
    return None


class _KeyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong),
                ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("root", ctypes.c_ulong),
                ("subwindow", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("x_root", ctypes.c_int), ("y_root", ctypes.c_int),
                ("state", ctypes.c_uint), ("keycode", ctypes.c_uint),
                ("same_screen", ctypes.c_int)]


class _XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xkey", _KeyEvent),
                ("pad", ctypes.c_long * 24)]


class _ErrorEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("display", ctypes.c_void_p),
                ("resourceid", ctypes.c_ulong), ("serial", ctypes.c_ulong),
                ("error_code", ctypes.c_ubyte), ("request_code", ctypes.c_ubyte),
                ("minor_code", ctypes.c_ubyte)]


_ERR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p,
                                ctypes.POINTER(_ErrorEvent))


def _lib():
    x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
    vp, ul, i, ui = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint
    sig = {"XOpenDisplay": ([ctypes.c_char_p], vp), "XCloseDisplay": ([vp], i),
           "XDefaultRootWindow": ([vp], ul), "XStringToKeysym": ([ctypes.c_char_p], ul),
           "XKeysymToKeycode": ([vp, ul], ctypes.c_ubyte),
           "XGrabKey": ([vp, i, ui, ul, i, i, i], i),
           "XUngrabKey": ([vp, i, ui, ul], i), "XSync": ([vp, i], i),
           "XFlush": ([vp], i), "XPending": ([vp], i),
           "XNextEvent": ([vp, ctypes.POINTER(_XEvent)], i),
           "XConnectionNumber": ([vp], i), "XSetErrorHandler": ([vp], vp),
           "XkbSetDetectableAutoRepeat": ([vp, i, vp], i)}
    for name, (args, res) in sig.items():
        f = getattr(x, name)
        f.argtypes, f.restype = args, res
    return x


class HotKey(QObject):
    pressed = Signal()
    released = Signal()

    def __init__(self, spec: str, parent=None):
        super().__init__(parent)
        self.spec, self.error, self.down = spec, None, False
        self._x = self._dpy = self._notifier = None
        try:
            self._grab(*parse(spec))
        except (OSError, ValueError) as e:
            self.error = str(e)
        if self.error:
            log.warning("talk key %s not available: %s", spec, self.error)
            self.close()

    @property
    def ok(self):
        return self.error is None

    def _grab(self, key, mods):
        self._x = x = _lib()
        self._dpy = x.XOpenDisplay(None)
        if not self._dpy:
            raise OSError("cannot open the X display")
        sym = x.XStringToKeysym(key.encode())
        code = x.XKeysymToKeycode(self._dpy, sym) if sym else 0
        if not code:
            raise ValueError(f"unknown key '{key}'")
        self._code, self._mods, self._root = code, mods, x.XDefaultRootWindow(self._dpy)

        errors = []

        def on_error(_dpy, ev):
            errors.append(ev.contents.error_code)
            return 0
        handler = _ERR_HANDLER(on_error)  # Xlib's default handler would exit()
        old = x.XSetErrorHandler(ctypes.cast(handler, ctypes.c_void_p))
        try:
            for lock in LOCKS:
                x.XGrabKey(self._dpy, code, mods | lock, self._root, 1, 1, 1)
            x.XSync(self._dpy, 0)
        finally:
            x.XSetErrorHandler(old)
        if errors:
            for lock in LOCKS:
                x.XUngrabKey(self._dpy, code, mods | lock, self._root)
            x.XSync(self._dpy, 0)
            raise OSError("another program already uses this key"
                          if BAD_ACCESS in errors else f"X error {errors[0]}")
        x.XkbSetDetectableAutoRepeat(self._dpy, 1, None)
        x.XFlush(self._dpy)
        self._notifier = QSocketNotifier(x.XConnectionNumber(self._dpy),
                                         QSocketNotifier.Read, self)
        self._notifier.activated.connect(self._drain)

    def _drain(self, *_):
        ev = _XEvent()
        while self._dpy and self._x.XPending(self._dpy):
            self._x.XNextEvent(self._dpy, ctypes.byref(ev))
            if ev.type not in (KEY_PRESS, KEY_RELEASE) or ev.xkey.keycode != self._code:
                continue
            if ev.type == KEY_PRESS and not self.down:
                self.down = True
                self.pressed.emit()
            elif ev.type == KEY_RELEASE and self.down:
                self.down = False
                self.released.emit()

    def close(self):
        if self._notifier:
            self._notifier.setEnabled(False)
            self._notifier = None
        if self._dpy:
            if self.ok:
                for lock in LOCKS:
                    self._x.XUngrabKey(self._dpy, self._code, self._mods | lock, self._root)
            self._x.XCloseDisplay(self._dpy)
            self._dpy = None
