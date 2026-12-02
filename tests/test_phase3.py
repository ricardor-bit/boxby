import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boxby import guard, hotkey, llm, voice  # noqa: E402
from boxby.plugins import Event  # noqa: E402


class Guard(unittest.TestCase):
    def kinds(self, text, terms=("ACME",)):
        return guard.findings(text, terms)

    def test_plain_question_passes(self):
        self.assertEqual(self.kinds("How do I reset a GNOME keyboard shortcut?"), [])
        self.assertEqual(self.kinds("Is the RTX 5060 Ti good for 8B models?"), [])

    def test_network_details_blocked(self):
        self.assertIn("IP address", self.kinds("why can't I ping 10.20.30.40"))
        self.assertIn("IP address", self.kinds("route to 192.168.1.0/24"))
        self.assertIn("IP address", self.kinds("host fe80::1ff:fe23:4567:890a down"))
        self.assertIn("MAC address", self.kinds("device 00:1A:2B:3C:4D:5E"))
        self.assertIn("internal host name", self.kinds("srv-print01.corp is slow"))

    def test_serials_emails_and_terms_blocked(self):
        self.assertIn("serial-like code", self.kinds("laptop 5CD1234XYZ won't boot"))
        self.assertIn("e-mail address", self.kinds("reply to ann@example.com"))
        self.assertEqual(self.kinds("the acme printer"), ["work term 'ACME'"])
        self.assertEqual(self.kinds("Acme Ltd site", ["Acme Ltd"]), ["work term 'Acme Ltd'"])

    def test_terms_match_whole_words_only(self):
        self.assertEqual(self.kinds("acmeprint is a word"), [])


class Spoken(unittest.TestCase):
    def test_markdown_and_links_removed(self):
        self.assertEqual(voice.spoken("**Yes.** See [the docs](https://x.y) or https://a.b"),
                         "Yes. See the docs or the link")

    def test_long_text_cut_at_sentence(self):
        text = "First sentence here. " * 40
        out = voice.spoken(text, limit=100)
        self.assertLessEqual(len(out), 100)
        self.assertTrue(out.endswith("."))


class FakeDaemon:
    """A one-shot unix socket server shaped like the STT/TTS daemons."""

    def __init__(self, reply):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "d.sock")
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(1)
        self.got = None
        threading.Thread(target=self._serve, args=(reply,), daemon=True).start()

    def _serve(self, reply):
        conn, _ = self.srv.accept()
        buf = b""
        while not buf.endswith(b"\n"):
            buf += conn.recv(4096)
        self.got = json.loads(buf)
        conn.sendall((json.dumps(reply) + "\n").encode())
        conn.close()

    def close(self):
        self.srv.close()
        self.dir.cleanup()


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "unix sockets (Windows uses TCP; see test_windows)")
class Speech(unittest.TestCase):
    def test_transcribe_sends_path_and_deletes_clip(self):
        d = FakeDaemon({"ok": True, "text": " hello Boxby "})
        fd, wav = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            self.assertEqual(voice.transcribe(wav, sock=d.path), "hello Boxby")
            self.assertEqual(d.got, {"wav": wav})
            self.assertFalse(os.path.exists(wav))
        finally:
            d.close()

    def test_transcribe_error(self):
        d = FakeDaemon({"ok": False, "error": "wav not found"})
        try:
            with self.assertRaises(voice.VoiceError):
                voice.transcribe("/nope.wav", sock=d.path)
        finally:
            d.close()

    def test_missing_daemon(self):
        with self.assertRaises(voice.VoiceError):
            voice.ask_socket("/tmp/boxby-no-such.sock", {}, 1)

    def test_kokoro_uses_running_daemon_and_never_stops_it(self):
        d = FakeDaemon({"ok": True, "wav": "/tmp/x.wav"})
        try:
            k = voice.Kokoro(cmd=["false"], sock=d.path)
            with mock.patch.object(k, "up", return_value=True):
                self.assertEqual(k.synth("hi"), "/tmp/x.wav")
            self.assertEqual(d.got["voice"], "af_heart")
            self.assertFalse(k.stop_if_ours())  # not started by Boxby
        finally:
            d.close()


class Keys(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(hotkey.parse("<Ctrl><Super>space"), ("space", 4 | 64))
        self.assertEqual(hotkey.parse("Pause"), ("Pause", 0))
        with self.assertRaises(ValueError):
            hotkey.parse("<Hyper>x")

    def test_norm_treats_spellings_alike(self):
        self.assertEqual(hotkey.norm("<Primary><Super>D"), hotkey.norm("<Super><Ctrl>d"))

    def test_gnome_conflict(self):
        out = {
            ("gsettings", "list-recursively", "org.gnome.desktop.wm.keybindings"):
                "org.gnome.desktop.wm.keybindings switch-input-source ['<Super>space']\n",
            ("gsettings", "get", "org.gnome.settings-daemon.plugins.media-keys",
             "custom-keybindings"): "['/custom0/']",
        }

        def run(args):
            if args[-1] == "name":
                return "'Read selection aloud'\n"
            if args[-1] == "binding":
                return "'Pause'\n"
            return out.get(tuple(args), "")
        self.assertEqual(hotkey.gnome_conflict("<Super>space", run), "switch-input-source")
        self.assertEqual(hotkey.gnome_conflict("Pause", run), "Read selection aloud")
        self.assertIsNone(hotkey.gnome_conflict("<Ctrl><Super>space", run))


class Backends(unittest.TestCase):
    def test_ollama_request_is_local_small_and_short_lived(self):
        sent = {}

        def opener(req, timeout):
            sent.update(json.loads(req.data), url=req.full_url)
            return io.BytesIO(json.dumps({"message": {
                "content": "<think>hmm</think> Lisbon."}}).encode())
        self.assertEqual(llm.ollama("capital?", model="m", opener=opener), "Lisbon.")
        self.assertEqual(sent["url"], "http://127.0.0.1:11434/api/chat")
        self.assertEqual((sent["options"]["num_ctx"], sent["keep_alive"]), (4096, "2m"))
        self.assertEqual(sent["messages"][-1], {"role": "user", "content": "capital?"})

    def test_ollama_refuses_remote_url(self):
        with self.assertRaises(llm.LLMError):
            llm.ollama("q", model="m", url="https://example.com")

    def test_cloud_question_on_stdin_by_default(self):
        seen = {}

        def run(cmd, **kw):
            seen.update(cmd=cmd, **kw)
            return mock.Mock(returncode=0, stdout="ok\n")
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(llm.cloud("secretless q", workdir=Path(d) / "c", run=run), "ok")
            self.assertEqual(oct((Path(d) / "c").stat().st_mode & 0o777), "0o700")
        self.assertEqual(seen["input"], "secretless q")
        self.assertNotIn("secretless q", seen["cmd"])
        self.assertIn("--no-session-persistence", seen["cmd"])

    def test_cloud_inline_placeholder(self):
        seen = {}

        def run(cmd, **kw):
            seen.update(cmd=cmd, input=kw["input"])
            return mock.Mock(returncode=0, stdout="ok")
        with tempfile.TemporaryDirectory() as d:
            llm.cloud("q1", cmd=["hermes", "-z", "{question}"], workdir=Path(d), run=run)
        self.assertEqual((seen["cmd"], seen["input"]), (["hermes", "-z", "q1"], None))

    def test_ollama_models_lists_pulled_models(self):
        seen = {}

        def opener(url, timeout):
            seen["url"] = url
            return io.BytesIO(json.dumps({"models": [{"name": "qwen3:4b"},
                                                     {"name": "llama3.1:8b"}]}).encode())
        self.assertEqual(llm.ollama_models(opener=opener), ["llama3.1:8b", "qwen3:4b"])
        self.assertEqual(seen["url"], "http://127.0.0.1:11434/api/tags")

    def test_ollama_models_local_only_and_clear_when_missing(self):
        with self.assertRaises(llm.LLMError):
            llm.ollama_models(url="http://10.0.0.5:11434")

        def refused(url, timeout):
            raise ConnectionRefusedError()
        with self.assertRaisesRegex(llm.LLMError, "not running"):
            llm.ollama_models(opener=refused)

    def test_cloud_installed_looks_up_the_command(self):
        which = {"claude": "C:/npm/claude.cmd"}.get
        self.assertEqual(llm.cloud_installed("claude", which=which), "C:/npm/claude.cmd")
        self.assertIsNone(llm.cloud_installed("hermes", which=which))
        self.assertIsNone(llm.cloud_installed("nope", which=which))


class FakePanel:
    def __init__(self):
        self.status, self.answer, self.visible = "", "", True

    def busy(self, s):
        self.status = s

    def done(self, a, s):
        self.answer, self.status = a, s

    def isVisible(self):
        return self.visible

    def open_at(self, anchor, q=""):
        self.q = q

    def configure(self, source, extra):
        self.source, self.extra = source, extra


class FakeDialog:
    def __init__(self):
        self.opened, self.prefs, self.models, self.installed = 0, None, None, None

    def load(self, prefs):
        self.prefs = prefs

    def open_near(self, anchor):
        self.opened += 1

    def set_installed(self, d):
        self.installed = d

    def set_models(self, models, error=""):
        self.models = (models, error)


class FakeApi:
    def __init__(self):
        self.events, self.said, self.acts, self.menu = [], [], [], []
        self.jobs, self.st, self.saves = [], {}, 0

    def state(self, plugin):
        return self.st.setdefault(plugin, {})

    def save_state(self):
        self.saves += 1

    def add_menu(self, label, fn):
        self.menu.append(label)

    def activity(self, m):
        self.acts.append(m)

    def run_bg(self, fn, done):
        self.jobs.append(fn)
        try:
            done(fn(), None)
        except Exception as e:
            done(None, e)

    def emit(self, e):
        self.events.append(e)

    def say(self, text, **kw):
        self.said.append(text)

    def anchor(self):
        return None


class AskPlugin(unittest.TestCase):
    def setUp(self):
        from boxby.plugins import ask
        self.ask = ask
        self.api = FakeApi()
        self.pl = ask.Plugin(self.api, {"backend": "local", "cloud": "claude",
                                        "work_terms": ["ACME"]})
        self.pl.panel = FakePanel()
        self.pl.dialog = FakeDialog()

    def fresh(self, cfg=None):
        api = FakeApi()
        pl = self.ask.Plugin(api, cfg or {})
        pl.panel, pl.dialog = FakePanel(), FakeDialog()
        return api, pl

    def test_menu_items_added(self):
        self.assertEqual(self.api.menu, ["Ask Boxby...", "Ask settings..."])

    def test_first_question_with_no_choice_opens_settings_not_a_backend(self):
        api, pl = self.fresh()
        with mock.patch.object(self.ask.llm, "ollama") as o, \
             mock.patch.object(self.ask.llm, "cloud") as c:
            pl.ask("hello", via="voice")
        o.assert_not_called()
        c.assert_not_called()
        self.assertEqual(pl.dialog.opened, 1)
        self.assertEqual(pl.pending, ("hello", "voice"))
        self.assertEqual(pl.dialog.prefs["backend"], "")

    def test_choosing_cloud_answers_the_waiting_question(self):
        api, pl = self.fresh()
        pl.ask("what colour is the sky?")
        with mock.patch.object(self.ask.llm, "cloud", return_value="Blue.") as c:
            pl.save_prefs({"backend": "cloud", "model": "", "cloud": "claude"})
        self.assertEqual(c.call_args.args, ("what colour is the sky?",))
        self.assertEqual(c.call_args.kwargs["cmd"], llm.CLOUD_CMD)
        self.assertEqual(api.st["ask"], {"backend": "cloud", "model": "", "cloud": "claude"})
        self.assertEqual((api.saves, pl.pending, pl.panel.answer), (1, None, "Blue."))

    def test_cancelled_first_choice_drops_the_question(self):
        api, pl = self.fresh()
        pl.ask("hi")
        pl._settings_closed()
        self.assertIsNone(pl.pending)
        self.assertIn("Choose", pl.panel.status)

    def test_cloud_backend_takes_main_button_and_voice(self):
        api, pl = self.fresh({"backend": "cloud", "cloud": "claude"})
        with mock.patch.object(self.ask.llm, "ollama") as o, \
             mock.patch.object(self.ask.llm, "cloud", return_value="Hi.") as c:
            pl.on_event(Event("voice.heard", "voice", {"text": "hello"}, "private"))
        o.assert_not_called()
        self.assertEqual(c.call_args.args, ("hello",))
        self.assertEqual(api.events[0].data["via"], "voice")

    def test_cloud_voice_still_guarded_and_says_so(self):
        api, pl = self.fresh({"backend": "cloud", "cloud": "claude"})
        with mock.patch.object(self.ask.llm, "cloud") as c:
            pl.ask("reboot 10.1.2.3", via="voice")
        c.assert_not_called()
        self.assertIn("Not sent", pl.panel.status)
        self.assertNotIn("ask locally", pl.panel.status)
        self.assertIn("IP address", api.said[0])

    def test_saved_choice_wins_over_config(self):
        self.api.st["ask"] = {"backend": "local", "model": "qwen3:4b", "cloud": ""}
        self.assertEqual(self.pl.prefs(), {"backend": "local", "model": "qwen3:4b",
                                           "cloud": ""})
        with mock.patch.object(self.ask.llm, "cloud") as c:
            self.pl.ask_cloud("hi")  # cloud button switched off in settings
        c.assert_not_called()
        with mock.patch.object(self.ask.llm, "ollama", return_value="ok") as o:
            self.pl.ask("hi")
        self.assertEqual(o.call_args.kwargs["model"], "qwen3:4b")

    def test_cloud_without_a_service_is_never_saved(self):
        self.pl.save_prefs({"backend": "cloud", "model": "", "cloud": ""})
        self.assertEqual((self.api.st.get("ask", {}), self.api.saves), ({}, 0))

    def test_panel_shows_source_and_extra_button_only_for_local(self):
        self.pl._refresh_panel()
        self.assertEqual(self.pl.panel.extra, "Ask Claude")
        self.assertIn("llama3.1:8b, on this computer", self.pl.panel.source)
        self.pl.save_prefs({"backend": "cloud", "model": "", "cloud": "claude"})
        self.assertIsNone(self.pl.panel.extra)
        self.assertIn("Claude, in the cloud", self.pl.panel.source)

    def test_settings_get_models_and_installs(self):
        with mock.patch.object(self.ask.llm, "ollama_models", return_value=["a", "b"]), \
             mock.patch.object(self.ask.llm, "cloud_installed", return_value=None):
            self.pl.open_settings()
        self.assertEqual(self.pl.dialog.models, (["a", "b"], ""))
        self.assertEqual(self.pl.dialog.installed, {"claude": None, "hermes": None})
        with mock.patch.object(self.ask.llm, "ollama_models",
                               side_effect=llm.LLMError("Ollama is not running")):
            self.pl.open_settings()
        self.assertEqual(self.pl.dialog.models, ([], "Ollama is not running"))

    def test_custom_cloud_cmd_from_config_kept(self):
        api, pl = self.fresh({"backend": "cloud", "cloud": "hermes",
                              "cloud_cmd": ["my-hermes", "{question}"]})
        with mock.patch.object(self.ask.llm, "cloud", return_value="ok") as c:
            pl.ask("hi")
        self.assertEqual(c.call_args.kwargs["cmd"], ["my-hermes", "{question}"])

    def test_local_answer_flows_to_panel_and_bus(self):
        with mock.patch.object(self.ask.llm, "ollama", return_value="Lisbon."):
            self.pl.ask_local("capital?", via="voice")
        self.assertEqual(self.pl.panel.answer, "Lisbon.")
        self.assertEqual(self.api.acts, ["thinking", None])
        e = self.api.events[0]
        self.assertEqual((e.type, e.data["via"]), ("ask.answer", "voice"))

    def test_guard_stops_cloud_before_anything_runs(self):
        with mock.patch.object(self.ask.llm, "cloud") as cloud:
            self.pl.ask_cloud("the ACME switch at 10.0.0.1 is down")
        cloud.assert_not_called()
        self.assertEqual(self.api.jobs, [])
        self.assertIn("Not sent", self.pl.panel.status)
        self.assertIn("IP address", self.pl.panel.status)

    def test_clean_question_goes_to_cloud_alone(self):
        with mock.patch.object(self.ask.llm, "cloud", return_value="Blue.") as cloud:
            self.pl.ask_cloud("what colour is the sky?")
        self.assertEqual(cloud.call_args.args, ("what colour is the sky?",))
        self.assertEqual(self.pl.panel.answer, "Blue.")

    def test_no_cloud_button_means_no_cloud(self):
        pl = self.ask.Plugin(self.api, {"cloud": ""})
        pl.panel = FakePanel()
        with mock.patch.object(self.ask.llm, "cloud") as cloud:
            pl.ask_cloud("hi")
        cloud.assert_not_called()

    def test_voice_question_opens_panel_and_asks_locally(self):
        with mock.patch.object(self.ask.llm, "ollama", return_value="Hi.") as o:
            self.pl.on_event(Event("voice.heard", "voice", {"text": "hello"}, "private"))
        self.assertEqual(self.pl.panel.q, "hello")
        o.assert_called_once()

    def test_local_failure_reported(self):
        with mock.patch.object(self.ask.llm, "ollama",
                               side_effect=llm.LLMError("Ollama is not reachable")):
            self.pl.ask_local("q", via="voice")
        self.assertIn("not reachable", self.pl.panel.status)
        self.assertFalse(self.pl.busy)
        self.assertTrue(self.api.said)


class SettingsDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make(self, prefs):
        from boxby.settings import AskSettings
        d = AskSettings({"claude": "Claude", "hermes": "Hermes"})
        d.load(prefs)
        return d

    def test_local_model_picked_from_list(self):
        d = self.make({"backend": "local", "model": "qwen3:4b", "cloud": "claude"})
        d.set_installed({"claude": "/usr/bin/claude"})
        d.set_models(["llama3.1:8b", "qwen3:4b"])
        self.assertEqual(d.choice(), {"backend": "local", "model": "qwen3:4b",
                                      "cloud": "claude"})
        d.also.setChecked(False)
        self.assertEqual(d.choice()["cloud"], "")
        got = []
        d.saved.connect(got.append)
        d._save()
        self.assertEqual(got, [d.choice()])

    def test_no_ollama_means_cloud_only(self):
        d = self.make({"backend": "", "model": "llama3.1:8b", "cloud": ""})
        d.set_installed({"claude": None})
        d.set_models([], "Ollama is not running on this computer")
        self.assertFalse(d.local.isEnabled())
        self.assertIn("Install Ollama", d.local_note.text())
        self.assertIn("run `claude` once", d.cloud_note.text())
        self.assertIsNone(d.choice())        # nothing chosen yet
        self.assertFalse(d.save_btn.isEnabled())
        d.cloud.setChecked(True)
        self.assertEqual(d.choice(), {"backend": "cloud", "model": "llama3.1:8b",
                                      "cloud": "claude"})
        self.assertTrue(d.save_btn.isEnabled())
        self.assertFalse(d.also.isEnabled())

    def test_panel_extra_button_follows_configure(self):
        from boxby.panel import AskPanel
        p = AskPanel()
        p.configure("Answers come from Claude, in the cloud.", None)
        self.assertTrue(p.cloud_btn.isHidden())
        p.configure("Answers come from m, on this computer.", "Ask Claude")
        self.assertFalse(p.cloud_btn.isHidden())
        self.assertEqual(p.cloud_btn.text(), "Ask Claude")


class Timers(unittest.TestCase):
    def test_cancel_tolerates_fired_timer(self):
        from boxby.plugins import cancel
        t = mock.Mock()
        t.stop.side_effect = RuntimeError("Internal C++ object already deleted")
        cancel(t)
        cancel(None)


if __name__ == "__main__":
    unittest.main()
