import base64
import hashlib
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boxby.google import oauth  # noqa: E402
from boxby.google.client import Google, HttpError, NotSignedIn  # noqa: E402
from boxby.plugins import gcal, gmail  # noqa: E402

CLIENT = {"installed": {"client_id": "cid.apps.googleusercontent.com",
                        "client_secret": "not-a-real-secret",
                        "token_uri": "https://oauth2.googleapis.com/token"}}
BOTH = " ".join(oauth.SCOPES)


class TmpDir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        (self.dir / "client_secret.json").write_text(json.dumps(CLIENT))

    def tearDown(self):
        self._tmp.cleanup()


class OAuth(TmpDir):
    def test_pkce_is_s256(self):
        v, c = oauth.pkce_pair()
        want = base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=")
        self.assertEqual(c, want.decode())

    def test_auth_url_asks_only_read_only_scopes(self):
        q = urllib.parse.parse_qs(urllib.parse.urlparse(
            oauth.auth_url("cid", "http://127.0.0.1:1", "ch", "st")).query)
        self.assertEqual(set(q["scope"][0].split()), set(oauth.SCOPES))
        self.assertEqual(q["access_type"], ["offline"])
        self.assertNotIn("client_secret", q)

    def test_wider_scope_is_refused(self):
        with self.assertRaises(oauth.AuthError):
            oauth.check_scopes(BOTH + " https://mail.google.com/")

    def test_unticked_scope_is_reported(self):
        self.assertEqual(oauth.check_scopes(oauth.SCOPES[0]), [oauth.SCOPES[1]])

    def test_web_client_is_rejected(self):
        (self.dir / "client_secret.json").write_text('{"web": {}}')
        with self.assertRaises(oauth.AuthError):
            oauth.load_client(self.dir)

    def test_client_secret_permissions_tightened(self):
        os.chmod(self.dir / "client_secret.json", 0o644)
        oauth.load_client(self.dir)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir / "client_secret.json").st_mode), 0o600)

    def test_pasted_client_saved_private_and_loadable(self):
        (self.dir / "client_secret.json").unlink()
        oauth.save_client(self.dir, "x.apps.googleusercontent.com", "GOCSPX-" + "a" * 20)
        self.assertEqual(stat.S_IMODE(os.stat(self.dir / "client_secret.json").st_mode), 0o600)
        self.assertEqual(oauth.load_client(self.dir)["client_id"], "x.apps.googleusercontent.com")

    def test_pasted_client_shape_checked(self):
        with self.assertRaises(oauth.AuthError):
            oauth.save_client(self.dir, "nope", "GOCSPX-" + "a" * 20)
        with self.assertRaises(oauth.AuthError):
            oauth.save_client(self.dir, "x.apps.googleusercontent.com", "short")

    def test_full_login_over_loopback(self):
        def browser(url):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            back = (q["redirect_uri"][0] + "/?code=abc&state="
                    + urllib.parse.quote(q["state"][0]))
            threading.Thread(target=lambda: (time.sleep(0.1),
                                             urllib.request.urlopen(back).read())).start()
        posted = {}

        def fake_post(url, form):
            posted.update(form)
            return {"access_token": "at1", "refresh_token": "rt1",
                    "expires_in": 3599, "scope": BOTH}
        with mock.patch.object(oauth, "_post", fake_post), \
                mock.patch("builtins.print"):
            missing = oauth.login(self.dir, open_browser=browser, timeout=10)
        self.assertEqual(missing, [])
        self.assertEqual(posted["code"], "abc")
        self.assertIn("code_verifier", posted)
        tok = self.dir / "token.json"
        self.assertEqual(stat.S_IMODE(os.stat(tok).st_mode), 0o600)
        self.assertEqual(json.loads(tok.read_text())["refresh_token"], "rt1")

    def test_refresh_keeps_refresh_token(self):
        with mock.patch.object(oauth, "_post", lambda u, f: {
                "access_token": "at2", "expires_in": 3599, "scope": BOTH}):
            tok = oauth.refresh(self.dir, {"refresh_token": "rt1", "scope": BOTH})
        self.assertEqual((tok["access_token"], tok["refresh_token"]), ("at2", "rt1"))


class Client(TmpDir):
    def _token(self, expiry):
        (self.dir / "token.json").write_text(json.dumps(
            {"access_token": "old", "refresh_token": "rt", "expiry": expiry}))

    def test_not_signed_in(self):
        with self.assertRaises(NotSignedIn):
            Google(self.dir, transport=lambda u, h: {}).get("https://x")

    def test_refreshes_when_expired(self):
        self._token(time.time() - 10)
        seen = []
        g = Google(self.dir, transport=lambda u, h: seen.append(h) or {},
                   refresher=lambda d, t: dict(t, access_token="new", expiry=time.time() + 3600))
        g.get("https://x", a=1)
        self.assertEqual(seen[0]["Authorization"], "Bearer new")

    def test_401_retries_once_with_fresh_token(self):
        self._token(time.time() + 3600)
        calls = []

        def transport(u, h):
            calls.append(h["Authorization"])
            if len(calls) == 1:
                raise HttpError(401)
            return {"ok": 1}
        g = Google(self.dir, transport=transport,
                   refresher=lambda d, t: dict(t, access_token="new", expiry=time.time() + 3600))
        self.assertEqual(g.get("https://x"), {"ok": 1})
        self.assertEqual(calls, ["Bearer old", "Bearer new"])

    def test_other_errors_are_not_retried(self):
        self._token(time.time() + 3600)
        calls = []

        def transport(u, h):
            calls.append(1)
            raise HttpError(403)
        with self.assertRaises(HttpError):
            Google(self.dir, transport=transport).get("https://x")
        self.assertEqual(len(calls), 1)


NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def ev(id_, start, **kw):
    return dict({"id": id_, "summary": id_, "start": {"dateTime": start}}, **kw)


class Calendar(unittest.TestCase):
    def test_parse_skips_all_day_cancelled_declined(self):
        items = [ev("a", "2026-12-01T10:00:00Z"),
                 {"id": "allday", "start": {"date": "2026-12-01"}},
                 ev("c", "2026-12-01T11:00:00Z", status="cancelled"),
                 ev("d", "2026-12-01T12:00:00Z",
                    attendees=[{"self": True, "responseStatus": "declined"}])]
        self.assertEqual([e["summary"] for e in gcal.parse(items)], ["a"])

    def test_due_times(self):
        events = gcal.parse([ev("soon", "2026-12-01T09:20:00Z"),
                             ev("inside", "2026-12-01T09:03:00+00:00"),
                             ev("started", "2026-12-01T08:59:00Z")])
        got = {e["summary"]: s for s, e in gcal.due(events, NOW, 5, set())}
        self.assertEqual(got, {"soon": 15 * 60, "inside": 0})

    def test_reminded_skipped_but_moved_meeting_reminds_again(self):
        first = gcal.parse([ev("m", "2026-12-01T09:20:00Z")])
        moved = gcal.parse([ev("m", "2026-12-01T09:40:00Z")])
        reminded = {first[0]["key"]}
        self.assertEqual(gcal.due(first, NOW, 5, reminded), [])
        self.assertEqual(len(gcal.due(moved, NOW, 5, reminded)), 1)

    def test_offset_times_compare_correctly(self):
        # 10:20 in UTC+1 is 09:20 UTC
        (s, _), = gcal.due(gcal.parse([ev("x", "2026-12-01T10:20:00+01:00")]), NOW, 5, set())
        self.assertEqual(s, 15 * 60)


def added(id_, *labels):
    return {"messagesAdded": [{"message": {"id": id_, "threadId": "t" + id_,
                                           "labelIds": list(labels)}}]}


class FakeGmail:
    def __init__(self, history, history_404=False):
        self.history, self.history_404, self.urls = history, history_404, []

    def get(self, url, **p):
        self.urls.append(url)
        if url.endswith("/profile"):
            return {"emailAddress": "me@example.com", "historyId": "500"}
        if url.endswith("/history"):
            if self.history_404:
                raise HttpError(404)
            return {"history": self.history, "historyId": "600"}
        mid = url.rsplit("/", 1)[1]
        return {"id": mid, "threadId": "t" + mid, "payload": {"headers": [
            {"name": "From", "value": f'"Ann {mid}" <ann@example.com>'},
            {"name": "Subject", "value": f"Hello {mid}"}]}}


class Gmail(unittest.TestCase):
    def test_filters(self):
        h = [added("1", "INBOX", "UNREAD"), added("2", "INBOX"),
             added("3", "INBOX", "UNREAD", "CATEGORY_PROMOTIONS"),
             added("4", "SENT", "INBOX", "UNREAD"), added("1", "INBOX", "UNREAD")]
        ids = [m["id"] for m in gmail.new_inbox_ids(h, gmail.DEFAULT_SKIP)]
        self.assertEqual(ids, ["1"])

    def test_sender(self):
        self.assertEqual(gmail.sender('"Ann Smith" <a@x.com>'), "Ann Smith")
        self.assertEqual(gmail.sender("a@x.com"), "a@x.com")
        self.assertEqual(gmail.sender(""), "someone")

    def test_first_poll_starts_from_now(self):
        upd, msgs, total = gmail.Plugin._poll(FakeGmail([]), None, [])
        self.assertEqual((upd["history_id"], msgs, total), ("500", [], 0))

    def test_poll_returns_newest_first_metadata_only(self):
        g = FakeGmail([added("1", "INBOX", "UNREAD"), added("2", "INBOX", "UNREAD")])
        upd, msgs, total = gmail.Plugin._poll(g, "500", [])
        self.assertEqual(upd["history_id"], "600")
        self.assertEqual([m["subject"] for m in msgs], ["Hello 2", "Hello 1"])
        self.assertEqual(msgs[0]["from"], "Ann 2")
        self.assertEqual(total, 2)

    def test_expired_history_resets(self):
        upd, msgs, _ = gmail.Plugin._poll(FakeGmail([], history_404=True), "1", [])
        self.assertEqual((upd["history_id"], msgs), ("500", []))


class FakeApi:
    def __init__(self):
        self.said, self.events, self.saved, self._state = [], [], 0, {}

    def say(self, text, **kw):
        self.said.append((text, kw))

    def emit(self, e):
        self.events.append(e)

    def state(self, name):
        return self._state.setdefault(name, {})

    def save_state(self):
        self.saved += 1

    def open_url(self, url):
        self.opened = url


class GmailBubbles(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.pl = gmail.Plugin(self.api, {})
        self.pl.st["email"] = "me@example.com"

    def msgs(self, n):
        return [{"thread": f"t{i}", "from": f"P{i}", "subject": f"S{i}"} for i in range(n)]

    def test_few_mails_one_bubble_each_with_open(self):
        self.pl._polled(({"history_id": "7"}, self.msgs(2), 2), None)
        self.assertEqual([t for t, _ in self.api.said], ["P1: S1", "P0: S0"])
        self.assertTrue(all(kw["unprompted"] for _, kw in self.api.said))
        _, kw = self.api.said[0]
        kw["actions"][0][1]()
        self.assertTrue(self.api.opened.startswith("https://mail.google.com/"))
        self.assertTrue(self.api.opened.endswith("#inbox/t1"))

    def test_many_mails_one_summary(self):
        self.pl._polled(({"history_id": "7"}, self.msgs(5), 9), None)
        self.assertEqual(len(self.api.said), 1)
        self.assertIn("9 new emails", self.api.said[0][0])

    def test_mail_event_is_private(self):
        self.pl._polled(({"history_id": "7"}, self.msgs(1), 1), None)
        self.assertEqual(self.api.events[0].sensitivity, "private")
        self.assertEqual(self.pl.st["history_id"], "7")

    def test_error_warns_once(self):
        with self.assertLogs("boxby.gmail", "WARNING"):
            for _ in range(3):
                self.pl._polled(None, HttpError(500))
        self.assertEqual(len(self.api.said), 1)


if __name__ == "__main__":
    unittest.main()
