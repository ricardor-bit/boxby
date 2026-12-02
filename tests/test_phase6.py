import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boxby.plugins import follow, pet  # noqa: E402


class FakeApi:
    def __init__(self):
        self.calls, self.said, self._state, self.timers = [], [], {}, []
        self.is_free, self.quiet_reasons, self.screen = True, set(), "DP-0"
        self.where = "bottom"

    def __getattr__(self, name):  # record any movement/mood call
        if name in ("jump", "stroll", "look_around", "doze", "activity", "go_to_screen",
                    "climb"):
            return lambda *a, **k: self.calls.append((name, a))
        raise AttributeError(name)

    def add_menu(self, label, fn):
        pass

    def state(self, name):
        return self._state.setdefault(name, {})

    def save_state(self):
        pass

    def say(self, text, **kw):
        self.said.append((text, kw))

    def later(self, s, fn):
        t = mock.Mock(seconds=s, fn=fn)
        self.timers.append(t)
        return t

    def free(self):
        return self.is_free

    def level(self):
        return self.where

    def screen_of(self, x):
        return "DP-2" if x < 1920 else "HDMI-0" if x < 3840 else "DP-0"

    def current_screen(self):
        return self.screen


class Rng:
    def __init__(self, r):
        self.r = r

    def random(self):
        return self.r

    def uniform(self, a, b):
        return a

    def choice(self, seq):
        return seq[0]


class Pet(unittest.TestCase):
    def make(self, r=0.0, idle=5.0, clock=1000.0):
        self.api = FakeApi()
        self.now = [clock]
        self.idle = [idle]
        return pet.Plugin(self.api, {}, rng=Rng(r), idle=lambda: self.idle[0],
                          clock=lambda: self.now[0])

    def names(self):
        return [c[0] for c in self.api.calls]

    def test_strolls_when_free(self):
        pl = self.make(r=0.0)
        pl.on_tick(None)
        self.assertEqual(self.api.calls[0], ("stroll", (-80,)))

    def test_climbs_now_and_then_and_comes_back_down(self):
        odds = pet.ODDS
        before_climb = sum(v for k, v in odds.items() if k != "climb")
        pl = self.make(r=before_climb + 0.001)
        pl.on_tick(None)
        self.assertEqual(self.api.calls, [("climb", (True,))])
        self.api.calls, self.api.where = [], "top"
        pl.rng.r = 0.01
        pl.on_tick(None)
        self.assertEqual(self.api.calls, [("climb", (False,))])

    def test_climbing_can_be_switched_off(self):
        api = FakeApi()
        pl = pet.Plugin(api, {"climb": False}, rng=Rng(0.0), idle=lambda: 5.0,
                        clock=lambda: 1000.0)
        api.where = "top"
        pl.on_tick(None)
        self.assertEqual(api.calls[0][0], "stroll")  # no abseil roll either

    def test_owns_sleep(self):
        self.assertTrue(pet.Plugin.owns_sleep)

    def test_settings_apply_at_once_and_beat_config(self):
        pl = self.make()
        self.assertEqual(pl.prefs(), {"liveliness": 1.0, "nap_after_min": 10})
        pl.save_prefs({"liveliness": 2.0, "nap_after_min": 30})
        self.assertAlmostEqual(pl.odds["stroll"], pet.ODDS["stroll"] * 2)
        self.assertEqual(self.api._state["pet"]["prefs"],
                         {"liveliness": 2.0, "nap_after_min": 30})
        self.idle[0] = 20 * 60  # 20 min away: awake, since naps are now at 30
        pl.on_tick(None)
        self.assertNotIn("doze", self.names())
        self.idle[0] = 31 * 60
        pl.on_tick(None)
        self.assertIn("doze", self.names())

    def test_nap_never(self):
        pl = self.make(idle=10 * 3600)
        pl.save_prefs({"liveliness": 1.0, "nap_after_min": 0})
        pl.on_tick(None)
        self.assertNotIn("doze", self.names())

    def test_pet_settings_words(self):
        from boxby.pet_settings import describe
        self.assertEqual(describe(0), "Sits still.")
        self.assertIn("about every 68 seconds", describe(1.0))
        self.assertIn("about every 34 seconds", describe(2.0))

    def test_mostly_does_nothing(self):
        pl = self.make(r=0.99)
        pl.on_tick(None)
        self.assertEqual(self.api.calls, [])

    def test_not_while_busy_or_focused(self):
        pl = self.make(r=0.0)
        self.api.is_free = False
        pl.on_tick(None)
        self.api.is_free, self.api.quiet_reasons = True, {"focus"}
        pl.on_tick(None)
        self.assertEqual(self.api.calls, [])

    def test_naps_when_away_and_wakes_on_return(self):
        pl = self.make(idle=900)
        pl.on_tick(None)
        pl.on_tick(None)  # still away: doze only once
        self.idle[0] = 3
        pl.on_tick(None)
        self.assertEqual(self.names(), ["doze", "doze", "jump"])
        self.assertEqual([c[1] for c in self.api.calls[:2]], [(True,), (False,)])

    def test_hunger_grows_then_nags_once_then_feeding_helps(self):
        pl = self.make(r=0.99)
        self.now[0] += 5 * 3600  # 5 h: 20 + 60 = 80
        pl.on_tick(None)
        self.assertEqual(self.api.said[0][0], "I'm getting peckish.")
        self.assertTrue(self.api.said[0][1]["unprompted"])
        pl.on_tick(None)
        self.assertEqual(len(self.api.said), 1)  # not again for 3 h
        pl.feed()
        self.assertLess(pl.st["hunger"], 30)
        self.assertIn("jump", self.names())

    def test_no_nag_while_quiet(self):
        pl = self.make(r=0.99)
        self.now[0] += 10 * 3600
        self.api.quiet_reasons = {"shift"}
        pl.on_tick(None)
        self.assertEqual(self.api.said, [])

    def test_play_resets_boredom(self):
        pl = self.make()
        pl.st["boredom"] = 90
        pl.play()
        self.assertEqual(pl.st["boredom"], 0)
        self.assertEqual(len(self.api.timers), 2)


class FakeWatch:
    def __init__(self):
        self.ok, self.slots = True, []
        self.changed = mock.Mock(connect=self.slots.append)


class Follow(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi()
        self.pl = follow.Plugin(self.api, {"after_seconds": 20}, watch=FakeWatch())

    def test_follows_after_dwell(self):
        self.pl.focused(500, 1500, 123)  # a window on DP-2
        self.assertEqual(self.api.timers[0].seconds, 20)
        self.api.timers[0].fn()
        self.assertEqual(self.api.calls, [("go_to_screen", ("DP-2",))])

    def test_quick_alt_tab_back_cancels(self):
        self.pl.focused(500, 1500, 123)
        self.pl.focused(4000, 1500, 123)  # back on Boxby's screen
        self.api.timers[0].stop.assert_called()
        self.assertIsNone(self.pl.target)

    def test_ignores_own_windows_and_waits_if_busy(self):
        self.pl.focused(500, 1500, os.getpid())
        self.assertEqual(self.api.timers, [])
        self.pl.focused(500, 1500, 1)
        self.api.is_free = False
        self.api.timers[0].fn()
        self.assertEqual(self.api.calls, [])

    def test_top_screen_window_counts_as_screen_below(self):
        self.pl.focused(2880, 500, 1)  # DP-4 sits above HDMI-0
        self.api.timers[0].fn()
        self.assertEqual(self.api.calls, [("go_to_screen", ("HDMI-0",))])


class Walking(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_stride_lifts_legs_and_draws(self):
        from PySide6.QtGui import QImage, QPainter
        from boxby import sprite
        frames = []
        for step in (None, 0.25, 0.75):
            img = QImage(112, 82, QImage.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            sprite.draw(p, 112, 82, step=step)
            p.end()
            frames.append(img)
        self.assertNotEqual(frames[0], frames[1])
        self.assertNotEqual(frames[1], frames[2])


if __name__ == "__main__":
    unittest.main()


class Legs(unittest.TestCase):
    def test_front_legs_mirror_about_the_middle(self):
        from boxby import sprite
        left, right = sprite.FRONT_LEGS
        self.assertEqual(left, 100 - (right + sprite.LEG_W))  # same inset each side

    def test_rope_hand_is_up_on_the_right(self):
        from boxby import skin
        sheet = skin.Sheet.load("blender")
        for n in range(4):
            x, y = sheet.rope_hand(n / 4)
            self.assertGreater(x, 0.7)
            self.assertLess(y, 0.5)


class Grapple(unittest.TestCase):
    """Up to the screen above and back down, on a made-up two-storey layout."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_top_row_finds_the_screen_above(self):
        from PySide6.QtCore import QRect
        from boxby.surface import bottom_row, top_row
        screens = [("DP-2", QRect(0, 1080, 1920, 1080), QRect(0, 1080, 1920, 1043)),
                   ("HDMI-0", QRect(1920, 1080, 1920, 1080), QRect(1920, 1080, 1920, 1043)),
                   ("DP-4", QRect(1920, 0, 1920, 1080), QRect(1920, 0, 1920, 1043))]
        low = bottom_row(screens)
        self.assertEqual([s[0] for s in low], ["DP-2", "HDMI-0"])
        self.assertEqual([s[0] for s in top_row(screens, low)], ["DP-4"])

    def test_climbs_up_and_abseils_down(self):
        from PySide6.QtCore import QRect
        from PySide6.QtTest import QTest
        from boxby import surface
        s = surface.Surface({"skin": "blender"})
        s._rows = {"bottom": [("HDMI-0", QRect(1920, 1080, 1920, 1080),
                               QRect(1920, 1080, 1920, 1043))],
                   "top": [("DP-4", QRect(1920, 0, 1920, 1080), QRect(1920, 0, 1920, 1043))]}
        s.dock("HDMI-0", 900)
        floor = s.y()
        moved = []
        s.moved.connect(lambda *a: moved.append(a))
        with mock.patch.object(surface, "CLIMB_SPEED", 8000), \
                mock.patch.object(surface, "ABSEIL_SPEED", 8000):
            self.assertTrue(s.climb(True))
            self.assertTrue(s.busy_moving)
            for _ in range(100):
                if not s.climbing:
                    break
                QTest.qWait(50)
            self.assertEqual(s.level, "top")
            self.assertEqual(s.y() + s.height(), 1043 - surface.DOCK_MARGIN)
            self.assertEqual(moved[-1][0], "DP-4")
            self.assertEqual(s.screen_name(), "HDMI-0")  # same column for follow
            self.assertFalse(s.climb(True))  # already up
            self.assertTrue(s.climb(False))
            for _ in range(100):
                if not s.climbing:
                    break
                QTest.qWait(50)
        self.assertEqual(s.level, "bottom")
        self.assertEqual(s.y(), floor)
        self.assertFalse(s.rope.isVisible())
        s.dock("DP-4", 500)  # a saved spot up top puts him back up there
        self.assertEqual(s.level, "top")

    def test_swing_target_is_the_far_end(self):
        from boxby.surface import swing_target
        self.assertEqual(swing_target(1700, 0, 1920, 100), 150)    # right half: to the left
        self.assertEqual(swing_target(200, 0, 1920, 100), 1770)    # left half: to the right

    def test_one_screen_swings_up_and_across(self):
        from PySide6.QtCore import QRect
        from PySide6.QtTest import QTest
        from boxby import surface
        s = surface.Surface({"skin": "blender"})
        s._rows = {"bottom": [("eDP-1", QRect(0, 0, 1920, 1080), QRect(0, 0, 1920, 1032))],
                   "top": []}
        s.dock("eDP-1", 1600)
        floor, start = s.y(), s.x() + s.width() / 2
        top_seen = []
        with mock.patch.object(surface, "CLIMB_SPEED", 8000), \
                mock.patch.object(surface, "ABSEIL_SPEED", 8000):
            self.assertTrue(s.climb(True))  # nothing above: the swing instead
            for _ in range(150):
                if not s.climbing:
                    break
                top_seen.append(s.y())
                QTest.qWait(40)
        self.assertLess(min(top_seen), 100)  # reached the top of the screen
        self.assertEqual(s.level, "bottom")
        self.assertEqual(s.y(), floor)
        end = s.x() + s.width() / 2
        self.assertGreater(start, 960)  # started on the right...
        self.assertLess(end, 960)       # ...and ended on the far (left) side
        self.assertFalse(s.rope.isVisible())
        self.assertFalse(s.line.isVisible())


class SheetSkin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from boxby import skin
        self.skin = skin
        self.sheet = skin.Sheet.load("blender")

    def test_rendered_sheet_is_complete(self):
        self.assertIsNotNone(self.sheet)
        # 45 looks + 36 blinks + sleeping + 32 walk (2 moods x 2 ways x 8) + 4 climb
        self.assertEqual(len(self.sheet.frames), 118)
        for f in self.sheet.frames:
            self.assertTrue((self.sheet.dir / f).exists(), f)

    def test_frame_choice(self):
        n = self.sheet.name_for
        self.assertEqual(n("idle", 0, 0, None), "idle_cm.png")
        self.assertEqual(n("angry", 0.9, -0.8, None), "angry_ru.png")
        self.assertEqual(n("thinking", -0.8, 0.1, None), "thinking_lm.png")
        self.assertEqual(n("sleeping", 1, 1, None), "sleeping.png")
        self.assertEqual(n("happy", 0, 0, 0.6), "happy_walkr4.png")
        self.assertEqual(n("idle", 0, 0, 0.6, facing=-1), "idle_walkl4.png")
        self.assertEqual(n("idle", 0.9, 0, None, blink=True), "idle_blink_rm.png")
        self.assertEqual(n("happy", 0, 0, None, blink=True), "happy_cm.png")  # ^ ^ stays
        self.assertEqual(n("idle", 0, 0, None, climb=0.5), "climb2.png")
        self.assertEqual(n("angry", 0, 0, 0.6), "angry_cm.png")  # no angry walk: stands
        self.assertEqual(n("confused", 0, 0, None), "idle_cm.png")

    def test_frames_load_and_cache_is_bounded(self):
        pm = self.sheet.frame("idle", 0, 0)
        self.assertEqual((pm.width(), pm.height()), (224, 164))
        for mood in ("idle", "happy", "thinking", "alert", "angry"):
            for x in (-1, 0, 1):
                for y in (-1, 0, 1):
                    self.sheet.frame(mood, x, y)
        self.assertLessEqual(len(self.sheet._cache), self.skin.CACHE)

    def test_bad_skin_falls_back_to_drawn(self):
        with self.assertLogs("boxby.skin", "WARNING"):
            self.assertIsNone(self.skin.Sheet.load("/no/such/skin"))
        self.assertIsNone(self.skin.Sheet.load("drawn"))
