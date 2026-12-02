"""Small X11 helpers over ctypes (libX11, libXss): nothing to install.

idle_seconds()   time since the last keyboard/mouse input (XScreenSaver ext)
ActiveWatch      emits when the focused window changes: the root window's
                 _NET_ACTIVE_WINDOW property, delivered as an X event and
                 read through a QSocketNotifier, so it costs nothing between
                 focus changes. No polling.

Xlib's default error handler calls exit(); a window can vanish between
the event and the query, so a handler that only logs is installed once.
"""
import ctypes
import ctypes.util
import logging
import os

from PySide6.QtCore import QObject, QSocketNotifier, Signal

log = logging.getLogger("boxby.x11")
vp, ul, i, ui = ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_uint
PROPERTY_NOTIFY = 28
PROPERTY_CHANGE_MASK = 1 << 22

_x = _xss = None
_handler = None


class _ErrorEvent(ctypes.Structure):
    _fields_ = [("type", i), ("display", vp), ("resourceid", ul), ("serial", ul),
                ("error_code", ctypes.c_ubyte), ("request_code", ctypes.c_ubyte),
                ("minor_code", ctypes.c_ubyte)]


_ERR = ctypes.CFUNCTYPE(i, vp, ctypes.POINTER(_ErrorEvent))


class _PropertyEvent(ctypes.Structure):
    _fields_ = [("type", i), ("serial", ul), ("send_event", i), ("display", vp),
                ("window", ul), ("atom", ul), ("time", ul), ("state", i)]


class _XEvent(ctypes.Union):
    _fields_ = [("type", i), ("xproperty", _PropertyEvent), ("pad", ctypes.c_long * 24)]


class _SSInfo(ctypes.Structure):
    _fields_ = [("window", ul), ("state", i), ("kind", i), ("til_or_since", ul),
                ("idle", ul), ("event_mask", ul)]


def lib():
    global _x, _handler
    if _x is None:
        x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        sig = {"XOpenDisplay": ([ctypes.c_char_p], vp), "XCloseDisplay": ([vp], i),
               "XDefaultRootWindow": ([vp], ul), "XInternAtom": ([vp, ctypes.c_char_p, i], ul),
               "XSelectInput": ([vp, ul, ctypes.c_long], i), "XFlush": ([vp], i),
               "XPending": ([vp], i), "XNextEvent": ([vp, ctypes.POINTER(_XEvent)], i),
               "XConnectionNumber": ([vp], i), "XSetErrorHandler": ([vp], vp),
               "XFree": ([vp], i),
               "XGetWindowProperty": ([vp, ul, ul, ctypes.c_long, ctypes.c_long, i, ul,
                                       ctypes.POINTER(ul), ctypes.POINTER(i),
                                       ctypes.POINTER(ul), ctypes.POINTER(ul),
                                       ctypes.POINTER(vp)], i),
               "XGetGeometry": ([vp, ul, ctypes.POINTER(ul), ctypes.POINTER(i),
                                 ctypes.POINTER(i), ctypes.POINTER(ui), ctypes.POINTER(ui),
                                 ctypes.POINTER(ui), ctypes.POINTER(ui)], i),
               "XTranslateCoordinates": ([vp, ul, ul, i, i, ctypes.POINTER(i),
                                          ctypes.POINTER(i), ctypes.POINTER(ul)], i)}
        for name, (args, res) in sig.items():
            f = getattr(x, name)
            f.argtypes, f.restype = args, res

        def on_error(_d, ev):
            log.debug("X error %d (request %d) ignored", ev.contents.error_code,
                      ev.contents.request_code)
            return 0
        _handler = _ERR(on_error)  # kept alive for the life of the process
        x.XSetErrorHandler(ctypes.cast(_handler, vp))
        _x = x
    return _x


_idle_dpy = None
_ss_info = None


def idle_seconds() -> float | None:
    """Seconds since the last input on this X display, or None if unknown."""
    global _xss, _idle_dpy, _ss_info
    try:
        x = lib()
        if _xss is None:
            _xss = ctypes.CDLL(ctypes.util.find_library("Xss") or "libXss.so.1")
            _xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_SSInfo)
            _xss.XScreenSaverQueryInfo.argtypes = [vp, ul, ctypes.POINTER(_SSInfo)]
            _idle_dpy = x.XOpenDisplay(None)
            _ss_info = _xss.XScreenSaverAllocInfo()
        if not _idle_dpy:
            return None
        root = x.XDefaultRootWindow(_idle_dpy)
        if not _xss.XScreenSaverQueryInfo(_idle_dpy, root, _ss_info):
            return None
        return _ss_info.contents.idle / 1000.0
    except OSError:
        return None


def _card(x, dpy, win, atom) -> int | None:
    """First 32-bit value of a window property (a WINDOW or CARDINAL)."""
    typ, fmt, n, after, data = ul(), i(), ul(), ul(), vp()
    if x.XGetWindowProperty(dpy, win, atom, 0, 1, 0, 0, ctypes.byref(typ),
                            ctypes.byref(fmt), ctypes.byref(n), ctypes.byref(after),
                            ctypes.byref(data)) != 0 or not data.value:
        return None
    try:
        return ctypes.cast(data, ctypes.POINTER(ul))[0] if n.value else None
    finally:
        x.XFree(data)


class ActiveWatch(QObject):
    """changed(centre_x, centre_y, pid): the newly focused window."""
    changed = Signal(int, int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ok = False
        try:
            x = self._x = lib()
            self._dpy = x.XOpenDisplay(None)
            if not self._dpy:
                return
            self._root = x.XDefaultRootWindow(self._dpy)
            self._active = x.XInternAtom(self._dpy, b"_NET_ACTIVE_WINDOW", 0)
            self._pid = x.XInternAtom(self._dpy, b"_NET_WM_PID", 0)
            x.XSelectInput(self._dpy, self._root, PROPERTY_CHANGE_MASK)
            x.XFlush(self._dpy)
            self._n = QSocketNotifier(x.XConnectionNumber(self._dpy),
                                      QSocketNotifier.Read, self)
            self._n.activated.connect(self._drain)
            self.ok = True
        except OSError as e:
            log.warning("cannot watch the active window: %s", e)

    def _drain(self, *_):
        x, ev, hit = self._x, _XEvent(), False
        while self._dpy and x.XPending(self._dpy):
            x.XNextEvent(self._dpy, ctypes.byref(ev))
            if ev.type == PROPERTY_NOTIFY and ev.xproperty.atom == self._active:
                hit = True
        if hit:  # several focus hops in one burst: only the last one counts
            where = self.active()
            if where:
                self.changed.emit(*where)

    def active(self):
        x, d = self._x, self._dpy
        win = _card(x, d, self._root, self._active)
        if not win:
            return None
        rx, gx, gy = ul(), i(), i()
        w, h, bw, depth = ui(), ui(), ui(), ui()
        ax, ay, child = i(), i(), ul()
        if not x.XGetGeometry(d, win, ctypes.byref(rx), ctypes.byref(gx), ctypes.byref(gy),
                              ctypes.byref(w), ctypes.byref(h), ctypes.byref(bw),
                              ctypes.byref(depth)):
            return None
        if not x.XTranslateCoordinates(d, win, self._root, 0, 0, ctypes.byref(ax),
                                       ctypes.byref(ay), ctypes.byref(child)):
            return None
        pid = _card(x, d, win, self._pid) or 0
        return ax.value + w.value // 2, ay.value + h.value // 2, int(pid)

    def close(self):
        if getattr(self, "_n", None):
            self._n.setEnabled(False)
        if getattr(self, "_dpy", None):
            self._x.XCloseDisplay(self._dpy)
            self._dpy = None


def own_pid() -> int:
    return os.getpid()
