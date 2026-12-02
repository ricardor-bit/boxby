import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from boxby import inbox  # noqa: E402

NOTIFY = str(ROOT / "bin" / "boxby-notify")


class Inbox(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name) / "inbox"

    def tearDown(self):
        self._tmp.cleanup()

    def notes(self):
        return [json.loads(p.read_text()) for p in sorted(self.dir.glob("*.json"))]

    def test_write_is_private_and_clean(self):
        p = inbox.write("Bot", "note", "line one\nline two\x07 <b>x</b>", inbox=self.dir)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        n = self.notes()[0]
        self.assertEqual(n["text"], "line one line two <b>x</b>")
        self.assertEqual(n["kind"], "note")

    def test_long_text_and_bad_kind_bounded(self):
        inbox.write("x" * 500, "rm -rf", "y" * 5000, inbox=self.dir)
        n = self.notes()[0]
        self.assertLessEqual(len(n["from"]), inbox.MAX_FIELD)
        self.assertLessEqual(len(n["text"]), inbox.MAX_TEXT)
        self.assertEqual(n["kind"], "note")

    def test_cap_stops_runaway_writer(self):
        for _ in range(inbox.MAX_NOTES + 5):
            inbox.write("a", inbox=self.dir)
        self.assertEqual(len(list(self.dir.glob("*.json"))), inbox.MAX_NOTES)

    def test_read_rejects_junk(self):
        self.dir.mkdir()
        (self.dir / "a.json").write_text("not json")
        (self.dir / "b.json").write_text("[1,2]")
        (self.dir / "c.json").write_text(json.dumps({"from": "x", "time": "soon"}))
        self.assertIsNone(inbox.read(self.dir / "a.json"))
        self.assertIsNone(inbox.read(self.dir / "b.json"))
        self.assertEqual(inbox.read(self.dir / "c.json")["time"], 0.0)

    # ----- the hook writer, run as the hooks run it ------------------------------
    def run_notify(self, *args, stdin=""):
        env = dict(os.environ, BOXBY_STATE_DIR=str(self.dir.parent))
        return subprocess.run([NOTIFY, *args], input=stdin, capture_output=True,
                              text=True, env=env, timeout=10)

    def test_claude_stop_hook(self):
        r = self.run_notify("claude-stop", stdin=json.dumps(
            {"cwd": "/home/x/Projects/boxby", "session_id": "s", "stop_hook_active": False}))
        self.assertEqual(r.returncode, 0)
        n = self.notes()[0]
        self.assertEqual((n["from"], n["kind"], n["project"]), ("Claude", "done", "boxby"))

    def test_claude_stop_rerun_is_skipped(self):
        self.run_notify("claude-stop", stdin='{"cwd": "/a/b", "stop_hook_active": true}')
        self.assertEqual(self.notes(), [])

    def test_claude_notification_hook(self):
        self.run_notify("claude-notification", stdin=json.dumps(
            {"cwd": "/p/rob", "message": "Claude needs your permission to use Bash"}))
        n = self.notes()[0]
        self.assertEqual((n["kind"], n["project"]), ("needs-you", "rob"))

    def test_codex_notes_then_runs_original_with_same_payload(self):
        out = Path(self._tmp.name) / "got.txt"
        payload = json.dumps({"type": "agent-turn-complete", "cwd": "/p/my-app",
                              "last-assistant-message": "SECRET STUFF"})
        script = f"import sys; open({str(out)!r}, 'w').write(sys.argv[1])"
        r = self.run_notify("codex", "--", sys.executable, "-c", script, payload)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(out.read_text(), payload)  # the original hook gets it unchanged
        n = self.notes()[0]
        self.assertEqual((n["from"], n["project"]), ("Codex", "my-app"))
        self.assertNotIn("SECRET", json.dumps(n))  # no message content in notes

    def test_bad_input_never_fails(self):
        self.assertEqual(self.run_notify("claude-stop", stdin="garbage").returncode, 0)
        self.assertEqual(self.run_notify("codex", "--", "/no/such/prog", "{}").returncode, 0)
        self.assertEqual(self.run_notify().returncode, 0)


class FakeApi:
    def __init__(self):
        self.said, self.events = [], []

    def say(self, text, **kw):
        self.said.append((text, kw))

    def emit(self, e):
        self.events.append(e)

    def later(self, s, fn):
        fn()


class AgentsPlugin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication  # other tests need widgets
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from boxby.plugins import agents
        self.agents = agents
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.api = FakeApi()
        self.pl = agents.Plugin(self.api, {"ignore_projects": ["noisy"]}, inbox_dir=self.dir)

    def tearDown(self):
        self._tmp.cleanup()

    def put(self, *a, **kw):
        inbox.write(*a, inbox=self.dir, **kw)

    def texts(self):
        return [t for t, _ in self.api.said]

    def test_done_note_shown_once_and_deleted(self):
        self.put("Claude", "done", project="boxby")
        self.pl.scan()
        self.assertEqual(self.texts(), ["Claude finished in boxby."])
        self.assertTrue(self.api.said[0][1]["unprompted"])
        self.assertEqual(list(self.dir.glob("*.json")), [])
        self.assertEqual(self.api.events[0].sensitivity, "private")

    def test_repeat_merged_within_window(self):
        self.put("Claude", "done", project="boxby")
        self.pl.scan()
        self.put("Claude", "done", project="boxby")
        self.pl.scan()
        self.assertEqual(len(self.api.said), 1)

    def test_needs_you_is_prompted_and_never_merged(self):
        for _ in range(2):
            self.put("Claude", "needs-you", "permission to use Bash", project="rob")
            self.pl.scan()
        self.assertEqual(self.texts(), ["Claude needs you in rob: permission to use Bash"] * 2)
        self.assertNotIn("unprompted", self.api.said[0][1])

    def test_burst_becomes_summary(self):
        for p in ("a", "b", "c", "d"):
            self.put("Codex", "done", project=p)
        self.pl.scan()
        self.assertEqual(self.texts(), ["4 agent updates from Codex."])

    def test_old_and_ignored_notes_dropped(self):
        self.put("Claude", "done", project="noisy")
        self.put("Bot", "note", "hello")
        self.pl.scan(now=time.time() + 3 * 3600)  # both now older than 2 h
        self.assertEqual(self.said_count(), 0)
        self.put("Claude", "done", project="noisy")
        self.pl.scan()
        self.assertEqual(self.said_count(), 0)

    def said_count(self):
        return len(self.api.said)

    def test_watcher_picks_up_new_files(self):
        self.put("Bot", "note", "render done")
        self.app.processEvents()
        deadline = time.time() + 2
        while not self.api.said and time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(self.texts(), ["Bot: render done"])


if __name__ == "__main__":
    unittest.main()
