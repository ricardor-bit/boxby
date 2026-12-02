import argparse
import os
import sys


def main() -> int:
    ap = argparse.ArgumentParser(prog="boxby", description="Boxby desktop companion")
    ap.add_argument("--measure", nargs="?", type=float, const=600, metavar="SECONDS",
                    help="run Boxby and log RAM/CPU/paints over time (default 600s)")
    ap.add_argument("--interval", type=float, default=5, help="measure sample interval")
    ap.add_argument("--budget-mb", type=float, default=65,
                    help="PSS budget the measure verdict checks (Phase 1: 65)")
    ap.add_argument("--render", metavar="PNG", help="render Boxby to a PNG and exit")
    ap.add_argument("--mood", default="idle")
    ap.add_argument("--google-login", action="store_true",
                    help="sign in to Google (calendar.readonly + gmail.metadata)")
    ap.add_argument("--google-client", action="store_true",
                    help="paste a Desktop OAuth client ID + secret (when the JSON "
                         "can't be downloaded); input is hidden, file is chmod 600")
    ap.add_argument("--show", action="store_true",
                    help="start Boxby, or if he's running make him say hello")
    ap.add_argument("--quit", action="store_true", help="quit a running Boxby")
    ap.add_argument("--install", action="store_true",
                    help="add Start menu (Windows) or app grid (Linux) entries")
    ap.add_argument("--autostart", action="store_true", help="with --install: start at login")
    ap.add_argument("--uninstall", action="store_true", help="remove those entries")
    ap.add_argument("--check", action="store_true",
                    help="test each platform piece (keys, mic, idle, screens) and exit")
    args, _ = ap.parse_known_args()  # --check -v

    if args.check:
        from . import check
        return check.run()

    if args.install or args.uninstall:
        from . import install
        return install.run(remove=args.uninstall, autostart=args.autostart)

    if args.quit:
        from . import instance
        print("Boxby told to quit." if instance.send("quit") else "Boxby isn't running.")
        return 0

    if args.google_client:
        import getpass
        from . import config
        from .google import oauth
        config.private_dir(config.CONFIG_DIR)
        cid = input("Client ID: ").strip()
        secret = getpass.getpass("Client secret (hidden): ").strip()
        try:
            path = oauth.save_client(config.CONFIG_DIR, cid, secret)
        except oauth.AuthError as e:
            print(f"not saved: {e}")
            return 1
        print("Saved", path, "(chmod 600). Next: boxby --google-login")
        return 0

    if args.google_login:
        from . import config
        from .google import oauth
        config.private_dir(config.CONFIG_DIR)
        try:
            missing = oauth.login(config.CONFIG_DIR)
        except oauth.AuthError as e:
            print(f"sign-in failed: {e}")
            return 1
        print("Signed in. Token saved to", config.CONFIG_DIR / "token.json", "(chmod 600).")
        for s in missing:
            print("Not granted (that plugin will not work):", s.rsplit("/", 1)[-1])
        print("Now set enabled = true under [plugins.gcal] and [plugins.gmail]"
              " in", config.CONFIG_FILE, "and restart Boxby.")
        return 0

    if args.measure:
        from . import measure
        return measure.run(args.measure, args.interval, args.budget_mb)

    # Widgets only; never let the xcb plugin open a GL context on the NVIDIA card.
    os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")

    if args.render:
        return _render(args.render, args.mood)

    import logging
    _log_to_file_without_console()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv)
    from . import instance
    if instance.send("poke"):  # already running: he says hello instead
        return 0
    from .app import BoxbyApp
    app.setQuitOnLastWindowClosed(False)  # the bubble hiding must not quit
    boxby = BoxbyApp(mood=args.mood)
    app.aboutToQuit.connect(boxby.quit)  # plugins stop what they started
    server = instance.Server(app)
    server.poke.connect(boxby.poke)
    server.quit.connect(app.quit)
    _quit_on_signals(app, poke=boxby.poke)
    boxby.start()
    return app.exec()


def _log_to_file_without_console(folder=None, max_bytes=1_000_000):
    """pythonw.exe (the Start menu shortcuts) has no console: sys.stderr is
    None and every log line and traceback would vanish. Send them to
    boxby.log in the state folder instead (started afresh past ~1 MB).
    Returns the path, or None when there is a console."""
    if sys.stderr is not None:
        return None
    from .paths import state_dir
    folder = folder or state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "boxby.log"
    big = path.exists() and path.stat().st_size > max_bytes
    f = open(path, "w" if big else "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f
    return path


def _quit_on_signals(app, poke=None):
    """SIGINT/SIGTERM quit cleanly (so Boxby's Kokoro daemon is stopped too);
    SIGUSR1 pokes him on Linux (Windows uses the instance socket instead).
    Python only runs signal handlers when it gets control, and an idle Boxby
    has no timer to give it any; a wakeup socket watched by Qt does it
    instead (a socket pair, because Windows only accepts sockets here)."""
    import signal
    import socket
    from PySide6.QtCore import QSocketNotifier
    r, w = socket.socketpair()
    r.setblocking(False)
    w.setblocking(False)
    signal.set_wakeup_fd(w.fileno())
    for sig in (signal.SIGINT, getattr(signal, "SIGTERM", None)):
        if sig is not None:
            signal.signal(sig, lambda *_: app.quit())
    if poke and hasattr(signal, "SIGUSR1"):
        signal.signal(signal.SIGUSR1, lambda *_: poke())

    def drain(*_):
        try:
            r.recv(64)  # the handlers run once this returns to Python
        except OSError:
            pass
    n = QSocketNotifier(r.fileno(), QSocketNotifier.Read, app)
    n.activated.connect(drain)
    app._signal_notifier, app._signal_socks = n, (r, w)


def _render(path, mood):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from . import sprite
    _app = QGuiApplication([])
    moods = sprite.MOODS if mood == "all" else (mood,)
    w, h = 300, 232
    img = QImage(w * len(moods), h, QImage.Format_ARGB32)
    img.fill(Qt.white)
    p = QPainter(img)
    for i, m in enumerate(moods):
        p.save()
        p.translate(i * w, 0)
        sprite.draw(p, w, h, mood=m)
        p.restore()
    p.end()
    img.save(path)
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
