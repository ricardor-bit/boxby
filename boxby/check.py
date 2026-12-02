"""`boxby --check`: try each platform piece once and print OK or FAIL.

Meant for a new machine (and for bug reports): it touches nothing outside
Boxby, sends nothing over the network, and prints no personal data, just
which pieces work. The microphone check records half a second and throws
it away; the talk-key check installs the hook and removes it again.
"""
import platform
import sys
import time
import traceback

from . import desktop, voice


def _try(name, fn, results):
    t0 = time.monotonic()
    try:
        detail = fn()
        results.append((name, True, detail or ""))
    except Exception as e:  # report and carry on with the next check
        results.append((name, False, f"{type(e).__name__}: {e}"))
        if "-v" in sys.argv:
            traceback.print_exc()
    results[-1] += (time.monotonic() - t0,)


def run() -> int:
    from PySide6 import __version__ as pyside
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    results = []

    def screens():
        out = []
        for s in app.screens():
            g, a = s.geometry(), s.availableGeometry()
            out.append(f"{g.width()}x{g.height()}@{s.devicePixelRatio():g} "
                       f"work {a.width()}x{a.height()}")
        return "; ".join(out)
    _try("screens", screens, results)

    def idle():
        v = desktop.idle_seconds()
        if v is None:
            raise RuntimeError("no idle time available")
        return f"{v:.1f} s since last input"
    _try("idle time", idle, results)

    def vitals():
        from .plugins import glance
        a = glance.read_stat()
        time.sleep(0.3)
        cpu = glance.cpu_pct(a, glance.read_stat())
        used, total = glance.mem()
        g = glance.gpu()
        return (f"CPU {cpu:.0f}%, RAM {used:.1f}/{total:.1f} GB, "
                + (f"GPU {g[0]:.0f}% VRAM {g[1]:.1f}/{g[2]:.0f} GB" if g else "no NVIDIA GPU"))
    _try("CPU, RAM, GPU", vitals, results)

    def talk_key():
        k = desktop.HotKey(desktop.default_talk_key())
        try:
            if not k.ok:
                raise RuntimeError(k.error)
            return f"{desktop.default_talk_key()} hooked"
        finally:
            k.close()
    _try("talk key", talk_key, results)

    def active():
        w = desktop.ActiveWatch()
        try:
            if not getattr(w, "ok", False):
                raise RuntimeError("could not watch the active window")
            return "watching"
        finally:
            w.close()
    _try("active window", active, results)

    def mic():
        import os
        r = desktop.Recorder(voice.clip_dir())
        r.start()
        time.sleep(0.5)
        path, held = r.stop()
        size = os.path.getsize(path)
        os.unlink(path)
        if size <= 44:
            raise RuntimeError("recorded nothing (is a microphone connected and allowed?)")
        return f"{held:.1f} s, {size} bytes, deleted"
    _try("microphone", mic, results)

    def single():
        from . import instance
        return "another Boxby is running" if instance.send("ping", 300) else "none running"
    _try("single instance", single, results)

    def speech():
        out = []
        for label, addr in (("stt", voice.STT_SOCK), ("tts", voice.TTS_SOCK)):
            out.append(f"{label} {'up' if voice.listening(addr) else 'not running'} at {addr}")
        return "; ".join(out) + " (optional)"
    _try("speech daemons", speech, results)

    print(f"Boxby check: {platform.system()} {platform.release()}, Python "
          f"{platform.python_version()}, PySide6 {pyside}")
    width = max(len(n) for n, *_ in results)
    for name, ok, detail, secs in results:
        print(f"  {'OK  ' if ok else 'FAIL'}  {name:<{width}}  {detail}  ({secs:.2f}s)")
    failed = [n for n, ok, *_ in results if not ok]
    print("All good." if not failed else f"{len(failed)} failed: {', '.join(failed)}. "
          "Run with --check -v for details.")
    return 0 if not failed else 1
