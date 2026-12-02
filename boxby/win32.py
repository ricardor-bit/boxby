"""Windows desktop helpers over ctypes (user32, kernel32, winmm): nothing to install.

idle_seconds()     time since the last keyboard or mouse input (GetLastInputInfo)
system_times()     (busy, total) CPU ticks, the shape glance.read_stat returns
memory()           (used GB, total GB)
process_memory()   (private MB, working set MB) of a pid, for --measure
process_cpu()      CPU seconds a pid has used, for --measure
HotKey             hold-to-talk via a low-level keyboard hook: sees press AND
                   release, and swallows the key while it is Boxby's
ActiveWatch        foreground-window changes via SetWinEventHook (no polling)
WaveRecorder       16 kHz mono 16-bit microphone capture with waveIn
play_wav()         asynchronous playback with winsound

Hooks and event callbacks run on the thread that installed them, which must
pump window messages; Qt's event loop does, so install them from the GUI
thread. Integer types are pinned to their Windows sizes (DWORD = 32 bits)
so the structures are laid out the same whatever platform imports this.
"""
import ctypes
import logging
import os
import sys
import time
import wave

log = logging.getLogger("boxby.win32")
IS_WINDOWS = sys.platform == "win32"

DWORD, WORD, UINT = ctypes.c_uint32, ctypes.c_uint16, ctypes.c_uint32
LONG, INT = ctypes.c_int32, ctypes.c_int
ULONG_PTR = SIZE_T = ctypes.c_size_t
HANDLE = HWND = ctypes.c_void_p
WPARAM, LPARAM = ctypes.c_size_t, ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t

if IS_WINDOWS:
    _FUNCTYPE = ctypes.WINFUNCTYPE  # stdcall callbacks
else:  # importable (and testable) elsewhere; nothing here is called
    _FUNCTYPE = ctypes.CFUNCTYPE

CREATE_NO_WINDOW = 0x08000000  # run console tools without flashing a window


def _dll(name):
    return ctypes.WinDLL(name, use_last_error=True)


# ----- structures ------------------------------------------------------------------
class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", UINT), ("dwTime", DWORD)]


class FILETIME(ctypes.Structure):
    _fields_ = [("lo", DWORD), ("hi", DWORD)]

    @property
    def value(self) -> int:  # 100 ns units
        return (self.hi << 32) | self.lo


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", DWORD), ("dwMemoryLoad", DWORD),
                ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                ("ullAvailExtendedVirtual", ctypes.c_uint64)]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", DWORD), ("PageFaultCount", DWORD),
                ("PeakWorkingSetSize", SIZE_T), ("WorkingSetSize", SIZE_T),
                ("QuotaPeakPagedPoolUsage", SIZE_T), ("QuotaPagedPoolUsage", SIZE_T),
                ("QuotaPeakNonPagedPoolUsage", SIZE_T), ("QuotaNonPagedPoolUsage", SIZE_T),
                ("PagefileUsage", SIZE_T), ("PeakPagefileUsage", SIZE_T),
                ("PrivateUsage", SIZE_T)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", DWORD), ("scanCode", DWORD), ("flags", DWORD),
                ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class RECT(ctypes.Structure):
    _fields_ = [("left", LONG), ("top", LONG), ("right", LONG), ("bottom", LONG)]


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1  # mmreg.h packs it: 18 bytes, not 20
    _fields_ = [("wFormatTag", WORD), ("nChannels", WORD), ("nSamplesPerSec", DWORD),
                ("nAvgBytesPerSec", DWORD), ("nBlockAlign", WORD),
                ("wBitsPerSample", WORD), ("cbSize", WORD)]


class WAVEHDR(ctypes.Structure):
    pass


WAVEHDR._fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", DWORD),
                    ("dwBytesRecorded", DWORD), ("dwUser", ULONG_PTR), ("dwFlags", DWORD),
                    ("dwLoops", DWORD), ("lpNext", ctypes.POINTER(WAVEHDR)),
                    ("reserved", ULONG_PTR)]


# ----- idle, CPU, memory -----------------------------------------------------------
def idle_seconds() -> float | None:
    try:
        u, k = _dll("user32"), _dll("kernel32")
        li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        if not u.GetLastInputInfo(ctypes.byref(li)):
            return None
        k.GetTickCount.restype = DWORD
        return ((k.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
    except (OSError, AttributeError):
        return None


def system_times() -> tuple[int, int]:
    """(busy, total) in 100 ns units across all CPUs. Kernel time includes
    idle time, so total = kernel + user and busy = total - idle."""
    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
    if not _dll("kernel32").GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel),
                                           ctypes.byref(user)):
        raise OSError(ctypes.get_last_error(), "GetSystemTimes failed")
    total = kernel.value + user.value
    return total - idle.value, total


def memory() -> tuple[float, float]:
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if not _dll("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
        raise OSError(ctypes.get_last_error(), "GlobalMemoryStatusEx failed")
    gb = 1024 ** 3
    return (m.ullTotalPhys - m.ullAvailPhys) / gb, m.ullTotalPhys / gb


_QUERY = 0x1000 | 0x0010  # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ


def _open(pid):
    k = _dll("kernel32")
    k.OpenProcess.restype = HANDLE
    h = k.OpenProcess(_QUERY, False, pid)
    if not h:
        raise OSError(ctypes.get_last_error(), f"cannot open process {pid}")
    return k, h


def process_memory(pid: int) -> tuple[float, float]:
    """(private bytes, working set) in MB. Private bytes is the closest
    Windows figure to Linux PSS for the budget check."""
    k, h = _open(pid)
    try:
        c = PROCESS_MEMORY_COUNTERS_EX()
        c.cb = ctypes.sizeof(c)
        if not k.K32GetProcessMemoryInfo(HANDLE(h), ctypes.byref(c), c.cb):
            raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo failed")
        return c.PrivateUsage / 2 ** 20, c.WorkingSetSize / 2 ** 20
    finally:
        k.CloseHandle(HANDLE(h))


def process_cpu(pid: int) -> float:
    k, h = _open(pid)
    try:
        t = [FILETIME() for _ in range(4)]  # creation, exit, kernel, user
        if not k.GetProcessTimes(HANDLE(h), *map(ctypes.byref, t)):
            raise OSError(ctypes.get_last_error(), "GetProcessTimes failed")
        return (t[2].value + t[3].value) / 1e7
    finally:
        k.CloseHandle(HANDLE(h))


# ----- talk key ------------------------------------------------------------------------
VK_MODS = {"control": (0x11,), "ctrl": (0x11,), "primary": (0x11,), "alt": (0x12,),
           "mod1": (0x12,), "shift": (0x10,), "super": (0x5B, 0x5C), "mod4": (0x5B, 0x5C)}
VK_NAMES = {"space": 0x20, "return": 0x0D, "tab": 0x09, "escape": 0x1B, "backspace": 0x08,
            "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "page_up": 0x21,
            "page_down": 0x22, "pause": 0x13, "scroll_lock": 0x91, "menu": 0x5D,
            "print": 0x2C, "grave": 0xC0, "backslash": 0xDC, "minus": 0xBD, "equal": 0xBB,
            "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "semicolon": 0xBA,
            "apostrophe": 0xDE, "bracketleft": 0xDB, "bracketright": 0xDD}
WH_KEYBOARD_LL = 13
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x100, 0x101, 0x104, 0x105
LLKHF_INJECTED = 0x10


def parse(spec: str) -> tuple[int, list[tuple[int, ...]]]:
    """'<Ctrl><Alt>space' -> (0x20, [(0x11,), (0x12,)]): the key's virtual-key
    code and, per modifier, the VKs that satisfy it (either Win key)."""
    mods, rest = [], spec.strip()
    while rest.startswith("<"):
        end = rest.index(">")
        name = rest[1:end].lower()
        if name not in VK_MODS:
            raise ValueError(f"unknown modifier <{rest[1:end]}>")
        mods.append(VK_MODS[name])
        rest = rest[end + 1:]
    key = rest.lower()
    if not key:
        raise ValueError("no key after the modifiers")
    if key in VK_NAMES:
        vk = VK_NAMES[key]
    elif len(key) == 1 and key.isalnum():
        vk = ord(key.upper())
    elif key[0] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x6F + int(key[1:])  # F1 = 0x70
    else:
        raise ValueError(f"unknown key '{rest}'")
    return vk, mods


def _signals():
    from PySide6.QtCore import QObject, Signal

    class _HotKeySignals(QObject):
        pressed = Signal()
        released = Signal()
    return _HotKeySignals


_HOOKPROC = _FUNCTYPE(LRESULT, INT, WPARAM, LPARAM)


class HotKey:
    """Same interface as the X11 HotKey: .pressed/.released signals, .ok,
    .error, .close(). While the combination is down, the key itself is
    swallowed so other apps don't also see it (the modifiers pass)."""

    def __init__(self, spec: str, parent=None):
        self.spec, self.error, self.down, self._hook = spec, None, False, None
        self._sig = _signals()(parent)
        self.pressed, self.released = self._sig.pressed, self._sig.released
        try:
            self.vk, self.mods = parse(spec)
            self._install()
        except (OSError, ValueError, AttributeError) as e:
            self.error = str(e)
            log.warning("talk key %s not available: %s", spec, e)

    @property
    def ok(self):
        return self.error is None

    def _install(self):
        u, k = _dll("user32"), _dll("kernel32")
        self._u = u
        u.SetWindowsHookExW.restype = HANDLE
        u.SetWindowsHookExW.argtypes = [INT, _HOOKPROC, HANDLE, DWORD]
        u.CallNextHookEx.restype = LRESULT
        u.CallNextHookEx.argtypes = [HANDLE, INT, WPARAM, LPARAM]
        u.GetAsyncKeyState.restype = ctypes.c_short
        k.GetModuleHandleW.restype = HANDLE
        self._proc = _HOOKPROC(self._on_key)  # kept alive for the hook's life
        self._hook = u.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc,
                                         k.GetModuleHandleW(None), 0)
        if not self._hook:
            raise OSError(ctypes.get_last_error(), "SetWindowsHookEx failed")

    def mods_held(self, is_down=None) -> bool:
        is_down = is_down or (lambda vk: self._u.GetAsyncKeyState(vk) & 0x8000)
        return all(any(is_down(vk) for vk in alts) for alts in self.mods)

    def handle(self, msg: int, vk: int, injected: bool, is_down=None) -> bool:
        """Pure decision logic (tested on any platform). True = swallow."""
        if vk != self.vk or injected:
            return False
        if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
            if self.down:
                return True  # auto-repeat while held
            if self.mods_held(is_down):
                self.down = True
                self.pressed.emit()
                return True
        elif msg in (WM_KEYUP, WM_SYSKEYUP) and self.down:
            self.down = False
            self.released.emit()
            return True
        return False

    def _on_key(self, code, wparam, lparam):
        if code == 0:
            kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            try:
                if self.handle(wparam, kb.vkCode, bool(kb.flags & LLKHF_INJECTED)):
                    return 1
            except Exception:  # never let an error escape into the hook chain
                log.exception("talk key hook failed")
        return self._u.CallNextHookEx(None, code, wparam, lparam)

    def close(self):
        if self._hook:
            self._u.UnhookWindowsHookEx(HANDLE(self._hook))
            self._hook = None


# ----- active window -------------------------------------------------------------------
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0000
_WINEVENTPROC = _FUNCTYPE(None, HANDLE, DWORD, HWND, LONG, LONG, DWORD, DWORD)


class ActiveWatch:
    """changed(centre_x, centre_y, pid) when another window comes to the front.
    Coordinates are converted from physical pixels to Qt's logical ones."""

    def __init__(self, parent=None, to_logical=None):
        from PySide6.QtCore import QObject, Signal

        class _Sig(QObject):
            changed = Signal(int, int, int)
        self._sig = _Sig(parent)
        self.changed = self._sig.changed
        self.ok, self._hook = False, None
        self.to_logical = to_logical or _to_logical
        try:
            u = self._u = _dll("user32")
            u.SetWinEventHook.restype = HANDLE
            u.SetWinEventHook.argtypes = [DWORD, DWORD, HANDLE, _WINEVENTPROC,
                                          DWORD, DWORD, DWORD]
            self._proc = _WINEVENTPROC(self._on_event)
            self._hook = u.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND,
                                           None, self._proc, 0, 0, WINEVENT_OUTOFCONTEXT)
            self.ok = bool(self._hook)
        except (OSError, AttributeError) as e:
            log.warning("cannot watch the foreground window: %s", e)

    def _on_event(self, _hook, _event, hwnd, _obj, _child, _thread, _time):
        try:
            r = RECT()
            if not hwnd or not self._u.GetWindowRect(HWND(hwnd), ctypes.byref(r)):
                return
            pid = DWORD()
            self._u.GetWindowThreadProcessId(HWND(hwnd), ctypes.byref(pid))
            x, y = self.to_logical((r.left + r.right) // 2, (r.top + r.bottom) // 2)
            self.changed.emit(int(x), int(y), int(pid.value))
        except Exception:
            log.exception("foreground event failed")

    def close(self):
        if self._hook:
            self._u.UnhookWinEvent(HANDLE(self._hook))
            self._hook = None


def _to_logical(x, y):
    """Physical -> Qt logical pixels using the screen the point is on."""
    from PySide6.QtGui import QGuiApplication
    for s in QGuiApplication.screens():
        g, dpr = s.geometry(), s.devicePixelRatio()
        # Qt keeps each screen's top-left in physical units and scales within it
        px, py = g.x(), g.y()
        if px <= x < px + g.width() * dpr and py <= y < py + g.height() * dpr:
            return px + (x - px) / dpr, py + (y - py) / dpr
    return x, y


# ----- audio ---------------------------------------------------------------------------
WAVE_MAPPER = 0xFFFFFFFF
MAX_TALK_S = 60  # one buffer holds the longest press


def _winmm():
    """winmm with argument types pinned: the device id is a UINT and the
    callback fields are pointer-sized, so nothing is left to int defaults."""
    w = _dll("winmm")
    P = ctypes.POINTER(WAVEHDR)
    w.waveInOpen.argtypes = [ctypes.POINTER(HANDLE), UINT, ctypes.POINTER(WAVEFORMATEX),
                             ULONG_PTR, ULONG_PTR, DWORD]
    for f in ("waveInPrepareHeader", "waveInAddBuffer", "waveInUnprepareHeader"):
        getattr(w, f).argtypes = [HANDLE, P, UINT]
    for f in ("waveInStart", "waveInReset", "waveInClose"):
        getattr(w, f).argtypes = [HANDLE]
    for f in ("waveInOpen", "waveInPrepareHeader", "waveInAddBuffer", "waveInUnprepareHeader",
              "waveInStart", "waveInReset", "waveInClose"):
        getattr(w, f).restype = UINT
    return w


class WaveRecorder:
    """Records the default microphone into one buffer until stop(); writes a
    16 kHz mono 16-bit WAV. Same interface as voice.Recorder."""
    RATE = 16000

    def __init__(self, clip_dir=None):
        self.clip_dir = clip_dir
        self._h = self._hdr = self._buf = None
        self.path, self.t0 = None, 0.0

    @property
    def active(self):
        return self._h is not None

    def start(self):
        w = _winmm()
        fmt = WAVEFORMATEX(1, 1, self.RATE, self.RATE * 2, 2, 16, 0)
        h = HANDLE()
        if w.waveInOpen(ctypes.byref(h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0):
            raise OSError("no microphone available (waveInOpen failed)")
        size = self.RATE * 2 * MAX_TALK_S
        self._buf = ctypes.create_string_buffer(size)
        self._hdr = WAVEHDR(ctypes.cast(self._buf, ctypes.c_void_p), size, 0, 0, 0, 0, None, 0)
        n = ctypes.sizeof(WAVEHDR)
        if w.waveInPrepareHeader(h, ctypes.byref(self._hdr), n) or \
                w.waveInAddBuffer(h, ctypes.byref(self._hdr), n) or w.waveInStart(h):
            w.waveInClose(h)
            raise OSError("could not start recording")
        self._h, self._w, self.t0 = h, w, time.monotonic()

    def stop(self) -> tuple[str, float]:
        h, self._h = self._h, None
        held = time.monotonic() - self.t0
        if h is None:
            return self.path, held
        w = self._w
        w.waveInReset(h)  # returns the buffer with what was recorded so far
        w.waveInUnprepareHeader(h, ctypes.byref(self._hdr), ctypes.sizeof(WAVEHDR))
        w.waveInClose(h)
        pcm = self._buf.raw[:self._hdr.dwBytesRecorded]
        self.path = write_wav(pcm, self.RATE, self.clip_dir)
        self._buf = self._hdr = None
        return self.path, held


def write_wav(pcm: bytes, rate: int, folder=None) -> str:
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".wav", prefix="talk-", dir=folder)
    os.close(fd)
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm)
    return path


def wav_seconds(path: str) -> float:
    with wave.open(path, "rb") as f:
        return f.getnframes() / float(f.getframerate() or 1)


def play_wav(path: str) -> float:
    """Start playing asynchronously; returns the clip length in seconds."""
    import winsound
    winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    return wav_seconds(path)


def stop_sound():
    import winsound
    winsound.PlaySound(None, 0)
