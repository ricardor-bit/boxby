import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boxby import prices, schedule  # noqa: E402
from boxby.plugins import clipboard, focus, glance, routine  # noqa: E402

ROTA = schedule.Rota(date(2099, 1, 2))  # 4 on from Fri 2 Jan (dummy date), 08:00-20:00
NIGHT = (time(23), time(7))


class Rota(unittest.TestCase):
    def test_four_on_four_off_pattern(self):
        self.assertFalse(ROTA.is_on(date(2098, 12, 30)))   # off day 2
        self.assertTrue(ROTA.is_on(date(2099, 1, 2)))
        self.assertTrue(ROTA.is_on(date(2099, 1, 5)))
        self.assertFalse(ROTA.is_on(date(2099, 1, 6)))
        self.assertTrue(ROTA.is_on(date(2099, 1, 10)))   # next block
        self.assertTrue(ROTA.is_on(date(2098, 12, 25)))   # works backwards too

    def test_at_work_only_inside_hours(self):
        self.assertFalse(ROTA.at_work(datetime(2099, 1, 2, 7, 59)))
        self.assertTrue(ROTA.at_work(datetime(2099, 1, 2, 8, 0)))
        self.assertFalse(ROTA.at_work(datetime(2099, 1, 2, 20, 0)))

    def test_overnight_shift(self):
        r = schedule.Rota(date(2099, 1, 2), start=time(19), end=time(7))
        self.assertTrue(r.at_work(datetime(2099, 1, 6, 6, 0)))  # Mon night shift, Tue morning
        self.assertFalse(r.at_work(datetime(2099, 1, 6, 19, 30)))

    def test_describe(self):
        self.assertEqual(ROTA.describe(datetime(2098, 12, 30, 10)),
                         "Day off. Next shift Friday at 08:00.")
        self.assertEqual(ROTA.describe(datetime(2099, 1, 1, 10)),
                         "Day off. Next shift tomorrow at 08:00.")
        self.assertIn("last shift of the block", ROTA.describe(datetime(2099, 1, 5, 7)))

    def test_quiet_window_wraps_midnight(self):
        self.assertTrue(schedule.in_window(datetime(2098, 12, 30, 23, 30), *NIGHT))
        self.assertTrue(schedule.in_window(datetime(2098, 12, 31, 6, 59), *NIGHT))
        self.assertFalse(schedule.in_window(datetime(2098, 12, 31, 7, 0), *NIGHT))

    def test_next_change(self):
        n = schedule.next_change
        self.assertEqual(n(datetime(2098, 12, 30, 21), ROTA, NIGHT), datetime(2098, 12, 30, 23))
        self.assertEqual(n(datetime(2099, 1, 2, 7, 30), ROTA, NIGHT), datetime(2099, 1, 2, 8))
        self.assertEqual(n(datetime(2099, 1, 2, 9), ROTA, NIGHT), datetime(2099, 1, 2, 15))


class FakeApi:
    def __init__(self):
        self.said, self.events, self.menu, self.timers = [], [], [], []
        self.quiets, self._state, self.sweats = {}, {}, []

    def say(self, text, **kw):
        self.said.append((text, kw))

    def emit(self, e):
        self.events.append(e)

    def add_menu(self, label, fn):
        self.menu.append((label, fn))

    def later(self, s, fn):
        t = mock.Mock(seconds=s, fn=fn)
        self.timers.append(t)
        return t

    def quiet(self, reason, on):
        self.quiets[reason] = on

    def state(self, name):
        return self._state.setdefault(name, {})

    def save_state(self):
        pass

    def sweat(self, on):
        self.sweats.append(on)

    def run_bg(self, fn, done):
        try:
            done(fn(), None)
        except Exception as e:
            done(None, e)

    @property
    def google(self):
        return None


class Routine(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.pl = routine.Plugin(self.api, {"shift_anchor": "2099-01-02"})

    def test_quiet_on_shift_and_at_night(self):
        self.pl.apply(datetime(2099, 1, 2, 10))
        self.assertEqual(self.api.quiets, {"shift": True, "night": False})
        self.pl.apply(datetime(2099, 1, 2, 23, 30))
        self.assertEqual(self.api.quiets, {"shift": False, "night": True})
        # next change is 07:00, 7.5 h away, but the timer re-checks within 6 h
        self.assertAlmostEqual(self.api.timers[-1].seconds, 6 * 3600 + 1)

    def test_brief_times(self):
        self.assertEqual(self.pl.brief_time(date(2099, 1, 2)), datetime(2099, 1, 2, 7))
        self.assertEqual(self.pl.brief_time(date(2098, 12, 30)), datetime(2098, 12, 30, 9))

    def test_late_start_briefs_soon_but_not_after_noon(self):
        due = self.pl.schedule_brief(datetime(2098, 12, 30, 10, 30))
        self.assertEqual(due, datetime(2098, 12, 30, 10, 30, 4))
        due = self.pl.schedule_brief(datetime(2098, 12, 30, 13))
        self.assertEqual(due, datetime(2098, 12, 31, 9))

    def test_already_briefed_waits_for_tomorrow(self):
        self.pl.st["last_brief"] = "2099-01-01"
        self.assertEqual(self.pl.schedule_brief(datetime(2099, 1, 1, 9, 30)),
                         datetime(2099, 1, 2, 7))

    def test_compose(self):
        t = routine.compose(datetime(2099, 1, 2, 7), ROTA, {
            "events": [(datetime(2099, 1, 2, 9, 30), "Dentist")], "unread": 0,
            "prices": "BTC $1"})
        self.assertEqual(t.splitlines(), [
            "Good morning. Friday 2 January.",
            "On shift today, 08:00 to 20:00 (shift 1 of 4).",
            "Today: 09:30 Dentist.", "Inbox clear.", "BTC $1"])

    def test_briefing_survives_missing_sources(self):
        with mock.patch.object(routine.prices, "fetch", side_effect=OSError):
            self.pl.brief(scheduled=False)
        self.assertRegex(self.api.said[0][0], r"^(Good \w+|Hello)\. ")  # depends on the hour
        self.assertEqual(self.api.events[0].sensitivity, "private")


class Focus(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.banners = True
        self.calls = []

        def run(args, **kw):
            self.calls.append(args)
            if args[1] == "get":
                return mock.Mock(returncode=0, stdout="true\n" if self.banners else "false\n")
            self.banners = args[-1] == "true"
            return mock.Mock(returncode=0)
        self.pl = focus.Plugin(self.api, {}, run=run)

    def test_focus_cycle_restores_dnd(self):
        self.pl.toggle()
        self.assertEqual((self.pl.phase, self.banners, self.api.quiets["focus"]),
                         ("work", False, True))
        self.assertTrue(self.api._state["focus"]["dnd_prev"])
        self.assertIn("min left", self.pl.label())
        self.api.timers[-1].fn()  # work block ends
        self.assertEqual((self.pl.phase, self.banners, self.api.quiets["focus"]),
                         ("break", True, False))
        self.assertNotIn("dnd_prev", self.api._state["focus"])
        self.api.timers[-1].fn()
        self.assertIsNone(self.pl.phase)

    def test_dnd_already_on_stays_on(self):
        self.banners = False  # the user had DND on before
        self.pl.start()
        self.pl.stop()
        self.assertFalse(self.banners)

    def test_crash_recovery_on_start(self):
        from boxby.plugins import Event
        self.api._state["focus"]["dnd_prev"] = True  # the dict the plugin holds
        self.banners = False
        self.pl.on_event(Event("started"))
        self.assertTrue(self.banners)

    def test_no_dnd_when_disabled(self):
        pl = focus.Plugin(self.api, {"gnome_dnd": False}, run=lambda a, **k: self.fail(a))
        pl.start()
        pl.stop()


class Glance(unittest.TestCase):
    def test_cpu_and_mem(self):
        self.assertEqual(glance.cpu_pct((100, 400), (200, 600)), 50.0)
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("MemTotal: 67108864 kB\nMemFree: 1 kB\nMemAvailable: 50331648 kB\n")
        used, total = glance.mem(f.name)
        self.assertEqual((round(used), round(total)), (16, 64))

    def test_read_stat(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("cpu  10 0 10 70 10 0 0 0 0 0\ncpu0 1 2 3 4\n")
        self.assertEqual(glance.read_stat(f.name), (20, 100))

    def test_gpu_parse(self):
        run = lambda *a, **k: mock.Mock(stdout="3, 1738, 16311\n")  # noqa: E731
        util, used, total = glance.gpu(run)
        self.assertEqual((util, round(used, 1), round(total)), (3.0, 1.7, 16))
        self.assertIsNone(glance.gpu(lambda *a, **k: mock.Mock(stdout="")))

    def test_sweat_under_load(self):
        api = FakeApi()
        pl = glance.Plugin(api, {})
        pl.last = (0, 100)
        with mock.patch.object(glance, "read_stat", return_value=(90, 200)), \
                mock.patch.object(glance, "mem", return_value=(10, 64)):
            pl.on_tick(None)
        self.assertEqual(api.sweats, [True])

    def test_hover_bubble(self):
        api = FakeApi()
        pl = glance.Plugin(api, {"crypto": False})
        from boxby.plugins import Event
        with mock.patch.object(glance, "gpu", return_value=(5.0, 1.7, 16.0)), \
                mock.patch.object(glance, "mem", return_value=(21.2, 62.8)):
            pl.on_event(Event("hover"))
            pl.on_event(Event("hover"))  # within 10 s: not repeated
        self.assertEqual(len(api.said), 1)
        self.assertIn("RAM 21/63 GB", api.said[0][0])
        self.assertIn("VRAM 1.7/16 GB", api.said[0][0])

    def test_price_alert_every_n_minutes(self):
        api, now = FakeApi(), [1000.0]
        pl = glance.Plugin(api, {"crypto": True, "crypto_every_min": 20, "sweat": False},
                           clock=lambda: now[0])
        self.assertEqual(pl.tick_seconds, 60)  # a timer only because alerts are on
        data = {"bitcoin": (97000.0, 1.2)}
        with mock.patch.object(glance.prices, "fetch", return_value=data):
            pl.on_tick(None)          # straight after start: nothing yet
            now[0] += 19 * 60
            pl.on_tick(None)
            self.assertEqual(api.said, [])
            now[0] += 60              # 20 minutes in
            pl.on_tick(None)
            pl.on_tick(None)          # once per interval
        self.assertEqual(len(api.said), 1)
        self.assertEqual(api.said[0][0], "BTC $97,000 (+1.2%)")
        self.assertTrue(api.said[0][1]["unprompted"])

    def test_no_price_alert_unless_asked(self):
        self.assertEqual(glance.Plugin(FakeApi(), {"crypto": True}).alert_s, 0)
        self.assertIsNone(glance.Plugin(FakeApi(), {"sweat": False}).tick_seconds)


class Prices(unittest.TestCase):
    def test_fetch_sends_only_ids_and_caches(self):
        prices._cache.clear()
        urls = []

        def opener(req, timeout):
            urls.append(req.full_url)
            return io.BytesIO(json.dumps({"bitcoin": {"usd": 46340.5, "usd_24h_change": 2.9},
                                          "ethereum": {"usd": 1291.2}}).encode())
        d = prices.fetch(opener=opener, now=1000)
        prices.fetch(opener=opener, now=1000 + 60)  # cached
        self.assertEqual(len(urls), 1)
        self.assertTrue(urls[0].startswith("https://api.coingecko.com/api/v3/simple/price?"))
        self.assertEqual(prices.line(d), "BTC $46,340 (+2.9%), ETH $1,291 (+0.0%)")
        prices.fetch(opener=opener, now=1000 + prices.TTL + 1)
        self.assertEqual(len(urls), 2)


class Clipboard(unittest.TestCase):
    def test_fills_ask_panel_without_sending(self):
        api = FakeApi()
        pl = clipboard.Plugin(api, {})
        pl.explain("  some\nerror   text ")
        e = api.events[0]
        self.assertEqual((e.type, e.data["question"]), ("ask.open",
                                                        "Explain this briefly: some error text"))
        self.assertEqual(e.sensitivity, "private")
        pl.explain("")
        self.assertIn("no text", api.said[0][0])


class CoreQuiet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qapp = QApplication.instance() or QApplication([])

    def test_held_lines_summarised_when_quiet_ends(self):
        import os
        from boxby import config
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(config, "CONFIG_DIR", Path(d)), \
                    mock.patch.object(config, "CONFIG_FILE", Path(d) / "c.toml"), \
                    mock.patch.object(config, "STATE_DIR", Path(d)), \
                    mock.patch.object(config, "STATE_FILE", Path(d) / "s.json"):
                from boxby.app import BoxbyApp
                app = BoxbyApp()
                shown = []
                app._show = lambda text, mood, actions: shown.append(text)
                app.set_quiet("focus", True)
                for i in range(4):
                    app.say(f"line {i}", unprompted=True)
                app.say("Meeting in 5 min")  # prompted: shows now
                self.assertEqual(shown, ["Meeting in 5 min"])
                app.set_quiet("focus", False)
                self.assertEqual(shown[-1], "4 things happened while you were busy. "
                                            "Latest: line 3")
                os.environ.pop("BOXBY_STATS", None)


if __name__ == "__main__":
    unittest.main()
