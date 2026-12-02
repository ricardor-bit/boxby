"""Speech plumbing, Qt-free: record, transcribe, synthesise.

Integrates with speech daemons you already run; Boxby bundles no model:
  record      pw-record (PipeWire), 16 kHz mono wav, only while the key is held
  transcribe  a speech-to-text daemon on a unix socket (e.g. faster-whisper),
              protocol: {"wav": path, "model"?} -> {"ok", "text"}
  speak       a text-to-speech daemon on a unix socket (e.g. Kokoro),
              protocol: {"text", "voice", "lang", "speed"} -> {"ok", "wav"}.
              If `tts_start_cmd` is set, Boxby starts it on demand and stops
              it after idle, but only if Boxby started it.
See README.md, "Voice".
Clips live in $XDG_RUNTIME_DIR/boxby (0700) and are deleted after use.
"""
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

log = logging.getLogger("boxby.voice")

if sys.platform == "win32":
    STT_SOCK, TTS_SOCK = "tcp://127.0.0.1:5761", "tcp://127.0.0.1:5762"
else:
    STT_SOCK, TTS_SOCK = "/tmp/stt-daemon.sock", "/tmp/kokoro-daemon.sock"
MAX_SPOKEN = 400  # characters; the panel holds the full answer


class VoiceError(Exception):
    pass


def clip_dir() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    d = base / "boxby"
    d.mkdir(exist_ok=True)
    os.chmod(d, 0o700)
    return d


LOOPBACK = ("127.0.0.1", "localhost", "::1", "[::1]")


def address(addr: str):
    """'tcp://127.0.0.1:5761' -> (AF_INET, ('127.0.0.1', 5761)); anything else
    is a unix socket path. TCP is loopback-only: speech never leaves the
    machine. Windows Python may lack unix sockets, so it uses TCP."""
    if addr.startswith("tcp://"):
        host, _, port = addr[6:].rpartition(":")
        if host not in LOOPBACK:
            raise VoiceError(f"speech daemons must be on this machine, not {host}")
        fam = socket.AF_INET6 if host in ("::1", "[::1]") else socket.AF_INET
        return fam, (host.strip("[]"), int(port))
    if not hasattr(socket, "AF_UNIX"):
        raise VoiceError(f"unix sockets aren't available here; use tcp://127.0.0.1:PORT")
    return socket.AF_UNIX, addr


def ask_socket(path: str, req: dict, timeout: float) -> dict:
    """One JSON line out, one JSON line back (the shape both daemons use)."""
    fam, target = address(path)
    with socket.socket(fam, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect(target)
        except OSError as e:
            raise VoiceError(f"daemon not reachable at {path}") from e
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    try:
        return json.loads(buf.decode())
    except ValueError as e:
        raise VoiceError("daemon sent an unreadable reply") from e


SO_ACCEPTCON = 0x10000


def listening(path: str, table="/proc/net/unix") -> bool:
    """Is a server listening on this address? For a unix socket on Linux,
    read the kernel's table rather than connecting (a bare connect makes the
    Kokoro daemon log a failed request); for TCP, try a quick connect."""
    if path.startswith("tcp://"):
        try:
            fam, target = address(path)
            with socket.socket(fam, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                s.connect(target)
            return True
        except (OSError, VoiceError, ValueError):
            return False
    try:
        with open(table) as f:
            next(f)
            for line in f:
                parts = line.split()
                if len(parts) >= 8 and parts[7] == path and int(parts[3], 16) & SO_ACCEPTCON:
                    return True
    except (OSError, ValueError, StopIteration):
        pass
    return False


class Recorder:
    def __init__(self, cmd=("pw-record", "--rate", "16000", "--channels", "1",
                            "--format", "s16")):
        self.cmd, self.proc, self.path, self.t0 = list(cmd), None, None, 0.0

    @property
    def active(self):
        return self.proc is not None

    def start(self):
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="talk-", dir=clip_dir())
        os.close(fd)
        self.path, self.t0 = path, time.monotonic()
        self.proc = subprocess.Popen(self.cmd + [path], stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)

    def stop(self) -> tuple[str, float]:
        """Stop and return (wav path, seconds held)."""
        proc, self.proc = self.proc, None
        held = time.monotonic() - self.t0
        if proc:
            proc.send_signal(signal.SIGINT)  # pw-record finalises the header
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        return self.path, held


def transcribe(wav: str, model: str = "", sock: str = STT_SOCK, timeout=60) -> str:
    try:
        req = {"wav": wav}
        if model:
            req["model"] = model
        r = ask_socket(sock, req, timeout)
    finally:
        try:
            os.unlink(wav)
        except OSError:
            pass
    if not r.get("ok"):
        raise VoiceError(r.get("error") or "transcription failed")
    return (r.get("text") or "").strip()


def spoken(text: str, limit: int = MAX_SPOKEN) -> str:
    """Markdown and links out, cut at a sentence end near `limit`."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"https?://\S+", "the link", t)
    t = re.sub(r"[*_`#>|]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[:end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + "."


class Kokoro:
    """Client for a Kokoro-style TTS daemon, optionally starting it on demand
    with `cmd` (a list, e.g. ["python", "/path/to/tts-daemon.py"])."""

    def __init__(self, cmd=None, sock=TTS_SOCK, start_timeout=60):
        self.cmd, self.sock, self.start_timeout = cmd or None, sock, start_timeout
        self.proc = None  # set only when Boxby started the daemon

    def up(self) -> bool:
        return listening(self.sock)

    def ensure(self):
        """Blocking; call off the UI thread."""
        if self.up():
            return
        if not self.cmd:
            raise VoiceError(f"no speech daemon on {self.sock}, and tts_start_cmd is not set")
        if self.proc is None or self.proc.poll() is not None:
            log.info("starting the Kokoro daemon")
            self.proc = subprocess.Popen(self.cmd, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL,
                                         start_new_session=True)
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:  # bounded wait, only during start-up
            if self.proc.poll() is not None:
                raise VoiceError("the Kokoro daemon exited while starting")
            if self.up():
                return
            time.sleep(0.25)
        raise VoiceError("the Kokoro daemon did not start in time")

    def synth(self, text, voice="af_heart", lang="a", speed=1.0) -> str:
        self.ensure()
        r = ask_socket(self.sock, {"text": text, "voice": voice, "lang": lang,
                                   "speed": speed}, timeout=120)
        if not r.get("ok") or not r.get("wav"):
            raise VoiceError(r.get("error") or "speech synthesis failed")
        return r["wav"]

    def stop_if_ours(self) -> bool:
        """Stop the daemon only if Boxby started it. True if it stopped one."""
        proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return False
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.info("stopped the Kokoro daemon after idle")
        return True
