import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime
from importlib import reload
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QRect  # noqa: E402  (QRect needs no QApplication)

from boxby import lines  # noqa: E402
from boxby.plugins import BasePlugin, Bus, Event, load_enabled  # noqa: E402
from boxby.surface import bottom_row, place  # noqa: E402

# An example four-monitor layout: DP-4 on top, three screens along the bottom row,
# 37px dock reserved at the bottom of each.
SCREENS = [
    ("DP-4", QRect(1920, 0, 1920, 1080), QRect(1920, 0, 1920, 1043)),
    ("DP-2", QRect(0, 1080, 1920, 1080), QRect(0, 1080, 1920, 1043)),
    ("HDMI-0", QRect(1920, 1080, 1920, 1080), QRect(1920, 1080, 1920, 1043)),
    ("DP-0", QRect(3840, 1080, 1920, 1080), QRect(3840, 1080, 1920, 1043)),
]


class Lines(unittest.TestCase):
    def test_bands_cover_the_day(self):
        expect = {4: "night", 5: "morning", 11: "morning", 12: "afternoon",
                  17: "evening", 21: "evening", 22: "night", 0: "night"}
        for h, name in expect.items():
            self.assertEqual(lines.band(datetime(2026, 12, 1, h)), name, h)

    def test_no_em_dashes(self):
        for band in lines.LINES.values():
            for line in band:
                self.assertNotIn("—", line)


class Placement(unittest.TestCase):
    def test_bottom_row_skips_the_top_screen(self):
        self.assertEqual([s[0] for s in bottom_row(SCREENS)], ["DP-2", "HDMI-0", "DP-0"])

    def test_stands_on_the_dock(self):
        name, x, y = place(2880, bottom_row(SCREENS), 112, 98)
        self.assertEqual(name, "HDMI-0")
        self.assertEqual(x, 2880 - 56)
        # work area bottom is 1080+1043-1 = 2122; feet 2px above the dock
        self.assertEqual(y + 98, 2123 - 2)

    def test_clamped_to_row_ends(self):
        row = bottom_row(SCREENS)
        self.assertEqual(place(-500, row, 112, 98)[1], 0)
        self.assertEqual(place(99999, row, 112, 98)[1], 5647)  # right edge 5759 - 112


class Config(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["BOXBY_CONFIG_DIR"] = self.tmp.name + "/cfg"
        os.environ["BOXBY_STATE_DIR"] = self.tmp.name + "/state"
        from boxby import config
        self.config = reload(config)

    def tearDown(self):
        del os.environ["BOXBY_CONFIG_DIR"], os.environ["BOXBY_STATE_DIR"]
        self.tmp.cleanup()

    def test_first_run_writes_private_defaults(self):
        cfg = self.config.load()
        self.assertEqual(cfg["boxby"]["chattiness"], "normal")
        mode = stat.S_IMODE(os.stat(self.config.CONFIG_FILE).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.config.CONFIG_DIR).st_mode), 0o700)

    def test_user_values_override_defaults(self):
        self.config.load()
        self.config.CONFIG_FILE.write_text('[boxby]\nscale = 0.8\n')
        cfg = self.config.load()
        self.assertEqual(cfg["boxby"]["scale"], 0.8)
        self.assertEqual(cfg["boxby"]["name"], "Boxby")  # default survives

    def test_state_round_trip_is_private(self):
        self.config.save_state({"position": {"screen": "HDMI-0", "offset": 960}})
        self.assertEqual(self.config.load_state()["position"]["offset"], 960)
        mode = stat.S_IMODE(os.stat(self.config.STATE_FILE).st_mode)
        self.assertEqual(mode, 0o600)


class FakeApi:
    def __init__(self):
        self.said, self.jumps = [], 0

    def say(self, text, **kw):
        self.said.append((text, kw))

    def jump(self):
        self.jumps += 1

    def heart(self):
        self.hearts = getattr(self, "hearts", 0) + 1


class Plugins(unittest.TestCase):
    def test_faith_lines_mix_in_only_when_on(self):
        import random
        from boxby import lines
        rng = random.Random(1)
        faith = {t for v in lines.FAITH.values() for t in v}
        off = {lines.pick(rng=rng) for _ in range(200)}
        on = {lines.pick(rng=rng, faith=True) for _ in range(200)}
        self.assertFalse(off & faith)
        self.assertTrue(on & faith)
        self.assertTrue(on - faith)  # the everyday lines still turn up

    def test_encourage_line_pops_a_heart_and_can_repeat(self):
        api = FakeApi()
        (pl,) = load_enabled({"plugins": {"encourage": {
            "enabled": True, "faith": True, "every_min": 45}}}, api)
        self.assertEqual(pl.tick_seconds, 45 * 60)
        pl.on_tick(None)
        self.assertEqual(api.hearts, 1)
        self.assertTrue(api.said[0][1]["unprompted"])
        (quiet,) = load_enabled({"plugins": {"encourage": {"enabled": True}}}, FakeApi())
        self.assertIsNone(quiet.tick_seconds)  # no timer unless asked

    def test_home_offset(self):
        from boxby.surface import home_offset
        self.assertEqual(home_offset("centre", 1920, 100), 960)
        self.assertEqual(home_offset("right", 1920, 100), 1920 - 56)
        self.assertEqual(home_offset("left", 1920, 100), 56)

    def test_heart_pops_swells_and_bursts(self):
        from boxby.heart import BURST, size_at
        self.assertEqual(size_at(0), 0)
        self.assertAlmostEqual(size_at(0.5), 1.0)
        self.assertGreater(size_at(BURST - 0.01), 1.3)
        self.assertEqual(size_at(BURST + 0.01), 0)  # gone: only the flecks

    def test_disabled_plugins_are_not_loaded(self):
        api = FakeApi()
        cfg = {"plugins": {"encourage": {"enabled": False}}}
        self.assertEqual(load_enabled(cfg, api), [])

    def test_missing_plugin_is_skipped_not_fatal(self):
        cfg = {"plugins": {"nope": {"enabled": True}, "encourage": {"enabled": True}}}
        with self.assertLogs("boxby.plugins", "ERROR"):
            loaded = load_enabled(cfg, FakeApi())
        self.assertEqual([p.name for p in loaded], ["encourage"])

    def test_encourage_tap_jumps_and_speaks(self):
        api = FakeApi()
        (pl,) = load_enabled({"plugins": {"encourage": {"enabled": True}}}, api)
        self.assertTrue(pl.on_click("body"))
        self.assertEqual(api.jumps, 1)
        self.assertEqual(api.said[0][1]["mood"], "happy")
        self.assertFalse(api.said[0][1].get("unprompted", False))

    def test_greeting_is_unprompted(self):
        api = FakeApi()
        (pl,) = load_enabled({"plugins": {"encourage": {"enabled": True}}}, api)
        pl.on_event(Event("started"))
        self.assertTrue(api.said[0][1]["unprompted"])

    def test_bus_survives_a_failing_subscriber(self):
        bus, seen = Bus(), []
        bus.subscribe(lambda e: 1 / 0)
        bus.subscribe(lambda e: seen.append(e.type))
        with self.assertLogs("boxby.plugins", "ERROR"):
            bus.emit(Event("x"))
        self.assertEqual(seen, ["x"])

    def test_base_plugin_has_no_timer(self):
        self.assertIsNone(BasePlugin.tick_seconds)


if __name__ == "__main__":
    unittest.main()
