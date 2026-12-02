"""The Windows layer, tested on any platform: pure logic, structure layouts
(Win64 sizes) and the parts that run everywhere. The ctypes calls into
user32/kernel32/winmm themselves need a real Windows machine."""
import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boxby import desktop, install, paths, voice, win32  # noqa: E402


class Paths(unittest.TestCase):
    def test_windows_dirs(self):
        env = {"APPDATA": r"C:\Users\a\AppData\Roaming", "LOCALAPPDATA": r"C:\Users\a\AppData\Local"}
        self.assertEqual(paths.config_dir(env, windows=True), Path(env["APPDATA"]) / "Boxby")
        self.assertEqual(paths.state_dir(env, windows=True), Path(env["LOCALAPPDATA"]) / "Boxby")

    def test_linux_dirs_and_override(self):
        self.assertEqual(paths.config_dir({"XDG_CONFIG_HOME": "/x"}, windows=False), Path("/x/boxby"))
        self.assertEqual(paths.state_dir({"BOXBY_STATE_DIR": "/s"}, windows=True), Path("/s"))


@unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, "Win64 layouts")
class Structures(unittest.TestCase):
    def test_win64_sizes(self):
        expect = {win32.LASTINPUTINFO: 8, win32.RECT: 16, win32.KBDLLHOOKSTRUCT: 24,
                  win32.WAVEFORMATEX: 18, win32.WAVEHDR: 48, win32.MEMORYSTATUSEX: 64,
                  win32.PROCESS_MEMORY_COUNTERS_EX: 80, win32.FILETIME: 8}
        for struct, size in expect.items():
            self.assertEqual(ctypes.sizeof(struct), size, struct.__name__)

    def test_filetime_value(self):
        self.assertEqual(win32.FILETIME(5, 1).value, (1 << 32) | 5)


class Keys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_parse(self):
        self.assertEqual(win32.parse("<Ctrl><Alt>space"), (0x20, [(0x11,), (0x12,)]))
        self.assertEqual(win32.parse("<Super>b"), (ord("B"), [(0x5B, 0x5C)]))
        self.assertEqual(win32.parse("F8"), (0x77, []))
        self.assertEqual(win32.parse("Pause")[0], 0x13)
        for bad in ("<Hyper>x", "<Ctrl>", "<Ctrl>nonsense"):
            with self.assertRaises(ValueError):
                win32.parse(bad)

    def hook(self, spec="<Ctrl><Alt>space"):
        k = win32.HotKey.__new__(win32.HotKey)  # skip installing a real hook
        k.spec, k.error, k.down = spec, None, False
        sig = win32._signals()(None)
        k._sig, k.pressed, k.released = sig, sig.pressed, sig.released
        k.vk, k.mods = win32.parse(spec)
        self.events = []
        k.pressed.connect(lambda: self.events.append("press"))
        k.released.connect(lambda: self.events.append("release"))
        return k

    def test_hold_and_release_swallowed(self):
        k = self.hook()
        held = {0x11, 0x12}
        down = lambda vk: vk in held  # noqa: E731
        self.assertTrue(k.handle(win32.WM_SYSKEYDOWN, 0x20, False, down))
        self.assertTrue(k.handle(win32.WM_SYSKEYDOWN, 0x20, False, down))  # repeat
        held.clear()  # modifiers let go first: still a release
        self.assertTrue(k.handle(win32.WM_KEYUP, 0x20, False, down))
        self.assertEqual(self.events, ["press", "release"])

    def test_without_modifiers_passes_through(self):
        k = self.hook()
        self.assertFalse(k.handle(win32.WM_KEYDOWN, 0x20, False, lambda vk: vk == 0x11))
        self.assertFalse(k.handle(win32.WM_KEYUP, 0x20, False, lambda vk: False))
        self.assertFalse(k.handle(win32.WM_KEYDOWN, 0x41, False, lambda vk: True))  # other key
        self.assertEqual(self.events, [])

    def test_injected_keys_ignored(self):
        k = self.hook()
        self.assertFalse(k.handle(win32.WM_KEYDOWN, 0x20, True, lambda vk: True))

    def test_either_win_key_counts(self):
        k = self.hook("<Super>space")
        self.assertTrue(k.handle(win32.WM_KEYDOWN, 0x20, False, lambda vk: vk == 0x5C))

    def test_default_talk_key_avoids_win_on_windows(self):
        with mock.patch.object(desktop, "IS_WINDOWS", True):
            self.assertNotIn("Super", desktop.default_talk_key())
        with mock.patch.object(desktop, "IS_WINDOWS", False):
            self.assertEqual(desktop.default_talk_key(), "<Ctrl><Super>space")


class Audio(unittest.TestCase):
    def test_wav_written_and_timed(self):
        with tempfile.TemporaryDirectory() as d:
            path = win32.write_wav(b"\x00\x01" * 16000, 16000, d)
            with wave.open(path) as f:
                self.assertEqual((f.getnchannels(), f.getsampwidth(), f.getframerate()),
                                 (1, 2, 16000))
            self.assertAlmostEqual(win32.wav_seconds(path), 1.0)


class TcpSpeech(unittest.TestCase):
    def test_address(self):
        self.assertEqual(voice.address("tcp://127.0.0.1:5761"),
                         (socket.AF_INET, ("127.0.0.1", 5761)))
        with self.assertRaises(voice.VoiceError):
            voice.address("tcp://10.0.0.5:5761")  # speech never leaves the machine

    def test_round_trip_over_tcp(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            c, _ = srv.accept()
            buf = b""
            while not buf.endswith(b"\n"):
                buf += c.recv(4096)
            c.sendall((json.dumps({"ok": True, "text": json.loads(buf)["wav"]}) + "\n").encode())
            c.close()
        threading.Thread(target=serve, daemon=True).start()
        addr = f"tcp://127.0.0.1:{port}"
        self.assertTrue(voice.listening(addr))
        threading.Thread(target=serve, daemon=True).start()
        fd, wav = tempfile.mkstemp()
        os.close(fd)
        self.assertEqual(voice.transcribe(wav, sock=addr), wav)
        srv.close()
        self.assertFalse(voice.listening(addr))


class SingleInstance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_poke_and_quit_reach_the_running_one(self):
        from boxby import instance
        with mock.patch.object(instance, "name", lambda: f"boxby-test-{os.getpid()}"):
            self.assertFalse(instance.send("poke", 200))  # nobody yet
            srv = instance.Server()
            got = []
            srv.poke.connect(lambda: got.append("poke"))
            srv.quit.connect(lambda: got.append("quit"))
            for cmd in ("poke", "quit", "rm -rf"):
                t = threading.Thread(target=instance.send, args=(cmd, 2000))
                t.start()
                while t.is_alive():
                    self.app.processEvents()
                for _ in range(50):
                    self.app.processEvents()
            srv.close()
        self.assertEqual(got, ["poke", "quit"])


class Install(unittest.TestCase):
    def test_shortcuts(self):
        sc = install.windows_shortcuts(appdata=r"C:\Users\a\AppData\Roaming")
        names = [Path(s["lnk"]).name for s in sc]
        self.assertEqual(names, ["Boxby.lnk", "Quit Boxby.lnk"])
        self.assertTrue(all("Startup" not in str(s["lnk"]) for s in sc))
        self.assertEqual([s["args"] for s in sc], ["-m boxby --show", "-m boxby --quit"])
        self.assertTrue(sc[0]["icon"].endswith("boxby.ico"))

    def test_install_starts_no_program_and_skips_startup(self):
        made = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(subprocess, "Popen", side_effect=AssertionError("spawned")), \
                mock.patch("builtins.print"):
            self.assertEqual(install.run(autostart=True, windows=True, make=made.append,
                                         appdata=d), 0)
            self.assertEqual([Path(s["lnk"]).name for s in made], ["Boxby.lnk", "Quit Boxby.lnk"])
            self.assertFalse((Path(d) / install.OLD_STARTUP).parent.exists())

    def test_uninstall_also_removes_old_startup_shortcut(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            old = Path(d) / install.OLD_STARTUP
            old.parent.mkdir(parents=True)
            old.write_bytes(b"x")
            self.assertEqual(install.run(remove=True, windows=True, appdata=d), 0)
            self.assertFalse(old.exists())

    @unittest.skipUnless(sys.platform == "win32", "needs the Windows shell")
    def test_real_shortcut_is_written(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            self.assertEqual(install.run(windows=True, appdata=d), 0)
            lnk = Path(d) / "Microsoft/Windows/Start Menu/Programs/Boxby/Boxby.lnk"
            data = lnk.read_bytes()
            self.assertEqual(data[:4], b"\x4c\x00\x00\x00")  # shell link header
            self.assertIn("-m boxby --show".encode("utf-16-le"), data)

    def test_icon_is_a_multi_size_ico(self):
        data = install.ICON.read_bytes()
        self.assertEqual(data[:4], b"\x00\x00\x01\x00")
        self.assertGreaterEqual(int.from_bytes(data[4:6], "little"), 5)


class Taskbar(unittest.TestCase):
    def test_no_xprop_on_windows(self):
        from boxby import surface
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(surface.subprocess, "run") as run:
            self.assertEqual(surface.work_areas(), [])  # availableGeometry is used
        run.assert_not_called()


class NoConsole(unittest.TestCase):
    def test_pythonw_logs_go_to_a_file(self):
        from boxby import __main__ as m
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            path = m._log_to_file_without_console(Path(d), max_bytes=3)
            print("first")
            sys.stderr.close()
            self.assertIn("first", path.read_text(encoding="utf-8"))
            sys.stdout = sys.stderr = None  # a fresh pythonw launch
            m._log_to_file_without_console(Path(d), max_bytes=3)  # past the cap
            sys.stderr.close()
            self.assertEqual(path.read_text(encoding="utf-8"), "")

    def test_console_left_alone(self):
        from boxby import __main__ as m
        self.assertIsNone(m._log_to_file_without_console(Path("unused")))


class WinPlayback(unittest.TestCase):
    def test_timer_stands_in_for_finished(self):
        from boxby.plugins import voice as vp
        done, timers = [], []
        api = mock.Mock(later=lambda s, fn: timers.append((s, fn)) or mock.Mock())
        with mock.patch.object(win32, "play_wav", return_value=2.0), \
                mock.patch.object(win32, "stop_sound") as stop:
            p = vp._WinPlay(api, "x.wav", lambda: done.append(1))
            self.assertTrue(p.running)
            self.assertAlmostEqual(timers[0][0], 2.2)
            p.stop()
            stop.assert_called_once()
            timers[0][1]()  # a late timer after stop does nothing more
        self.assertEqual(done, [1])


if __name__ == "__main__":
    unittest.main()
