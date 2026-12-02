"""One Boxby per user, on Linux and Windows.

The running Boxby listens on a per-user local socket (a unix socket on
Linux, a named pipe on Windows, both restricted to this user). Starting
Boxby again sends it "poke" (he hops and says hello) and exits; `--quit`
sends "quit". This is what the app grid, Start menu and login entries use.
"""
import getpass
import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("boxby.instance")
COMMANDS = (b"poke", b"quit")


def name() -> str:
    user = "".join(c for c in getpass.getuser() if c.isalnum()) or "user"
    return f"boxby-{user}"


def send(cmd: str, timeout_ms: int = 800) -> bool:
    """Tell a running Boxby to `cmd`. False if none is running."""
    from PySide6.QtCore import QCoreApplication
    _app = QCoreApplication.instance() or QCoreApplication([])  # noqa: F841
    s = QLocalSocket()
    s.connectToServer(name())
    if not s.waitForConnected(timeout_ms):
        return False
    s.write(cmd.encode() + b"\n")
    s.waitForBytesWritten(timeout_ms)
    s.disconnectFromServer()
    return True


class Server(QObject):
    poke = Signal()
    quit = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._srv = QLocalServer(self)
        self._srv.setSocketOptions(QLocalServer.UserAccessOption)
        QLocalServer.removeServer(name())  # a stale socket left by a crash
        self.ok = self._srv.listen(name())
        if not self.ok:
            log.warning("single-instance socket unavailable: %s", self._srv.errorString())
        self._srv.newConnection.connect(self._accept)

    def _accept(self):
        while self._srv.hasPendingConnections():
            c = self._srv.nextPendingConnection()
            c.readyRead.connect(lambda c=c: self._read(c))
            c.disconnected.connect(c.deleteLater)

    def _read(self, c):
        line = bytes(c.readLine(16)).strip()
        if line == b"poke":
            self.poke.emit()
        elif line == b"quit":
            self.quit.emit()
        c.disconnectFromServer()

    def close(self):
        self._srv.close()
