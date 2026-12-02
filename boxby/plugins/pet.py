"""Pet mode: Boxby has a little life of his own. Cosmetic only.

Every 15 seconds (one timer, nothing else) he may, if you're around and he
isn't busy: stroll along the dock, look around, stretch, yawn or hop, and
now and then grapple up to the screen above (and later abseil back down).
About one stroll a minute at the default liveliness. He naps when you've been away from the keyboard a while and wakes
when you're back. Hunger and boredom creep up over hours; Feed and Play
in the right-click menu put them right. He mentions it at most once every
few hours, and never while Boxby is quiet (focus, shift, night).
"""
import logging
import random
import time

from .. import desktop
from . import BasePlugin

log = logging.getLogger("boxby.pet")
HUNGER_PER_H = 12.0    # full to peckish (70) in about six hours
BOREDOM_PER_H = 15.0
NAG_EVERY_S = 3 * 3600
TICK_S = 15
# odds per tick at liveliness 1.0; stroll first, so the commonest is cheapest
ODDS = {"stroll": 0.22, "look": 0.07, "stretch": 0.03, "yawn": 0.02, "hop": 0.03,
        "climb": 0.012}
ODDS_UP_TOP = 0.05  # while on the top screen: chance a tick he heads back down


class Plugin(BasePlugin):
    name = "pet"
    tick_seconds = TICK_S
    owns_sleep = True  # naps follow your keyboard, not whether you petted him

    def __init__(self, api, cfg, rng=None, idle=desktop.idle_seconds, clock=time.time):
        super().__init__(api, cfg)
        self.rng, self.idle, self.clock = rng or random.Random(), idle, clock
        self.st = api.state(self.name)
        self.st.setdefault("hunger", 20.0)
        self.st.setdefault("boredom", 20.0)
        self.st.setdefault("updated", clock())
        self.napping = False
        self.dialog = None
        self._apply()
        api.add_menu("Feed Boxby", self.feed)
        api.add_menu("Play with Boxby", self.play)
        api.add_menu("Pet settings...", self.open_settings)

    # ----- settings (Pet settings... in the menu; saved over config.toml) -----
    def prefs(self) -> dict:
        saved = self.st.get("prefs", {})
        return {"liveliness": float(saved.get("liveliness",
                                              self.cfg.get("liveliness", 1.0))),
                "nap_after_min": float(saved.get("nap_after_min",
                                                 self.cfg.get("nap_after_min", 10)))}

    def _apply(self):
        lively = max(0.0, self.prefs()["liveliness"])  # 0 = still, 2 = busy
        self.odds = {k: v * lively for k, v in ODDS.items()}
        if not self.cfg.get("climb", True):
            self.odds.pop("climb")
        self.down_odds = ODDS_UP_TOP * lively

    def save_prefs(self, p: dict):
        self.st["prefs"] = {"liveliness": max(0.0, min(3.0, float(p["liveliness"]))),
                            "nap_after_min": max(0, int(p["nap_after_min"]))}
        self.api.save_state()
        self._apply()

    def open_settings(self):
        if self.dialog is None:
            from ..pet_settings import PetSettings
            self.dialog = PetSettings()
            self.dialog.saved.connect(self.save_prefs)
        self.dialog.load(self.prefs())
        self.dialog.open_near(self.api.anchor())

    # ----- needs --------------------------------------------------------------
    def _decay(self):
        now = self.clock()
        hours = max(0.0, (now - self.st["updated"]) / 3600)
        self.st["hunger"] = min(100.0, self.st["hunger"] + hours * HUNGER_PER_H)
        self.st["boredom"] = min(100.0, self.st["boredom"] + hours * BOREDOM_PER_H)
        self.st["updated"] = now

    def feed(self):
        self._decay()
        full = self.st["hunger"] < 15
        self.st["hunger"] = max(0.0, self.st["hunger"] - 60)
        self.api.save_state()
        self.api.jump()
        getattr(self.api, "heart", lambda: None)()
        self.api.say("I'm full, but thank you." if full else "Yum! Thank you.",
                     mood="happy")

    def play(self):
        self._decay()
        self.st["boredom"] = 0.0
        self.api.save_state()
        self.api.jump()
        getattr(self.api, "heart", lambda: None)()
        self.api.later(0.6, self.api.jump)
        self.api.later(1.3, lambda: self.api.stroll(self.rng.choice((-90, 90))))
        self.api.say("Wheee! Again sometime?", mood="happy")

    # ----- the minute tick ----------------------------------------------------
    def on_tick(self, now):
        self._decay()
        away = self.idle()
        away_after = self.prefs()["nap_after_min"] * 60
        if away is not None and away_after > 0 and away >= away_after:
            if not self.napping:
                self.napping = True
                self.api.doze(True)
            return
        if self.napping:
            self.napping = False
            self.api.doze(False)
            self.api.jump()  # pleased you're back
            return
        if not self.api.free():
            return
        quiet = self.api.quiet_reasons
        if not quiet and self._nag():
            return
        if "focus" in quiet or "night" in quiet:
            return  # no fidgeting while you concentrate or sleep
        self._fidget()

    def _nag(self) -> bool:
        if self.clock() - self.st.get("nagged", 0) < NAG_EVERY_S:
            return False
        if self.st["hunger"] >= 70:
            line, act = "I'm getting peckish.", ("Feed", self.feed)
        elif self.st["boredom"] >= 80:
            line, act = "Play with me?", ("Play", self.play)
        else:
            return False
        self.st["nagged"] = self.clock()
        self.api.save_state()
        self.api.say(line, mood="thinking", unprompted=True, actions=[act])
        return True

    def _fidget(self):
        r = self.rng.random()
        if self.api.level() == "top" and "climb" in self.odds:
            if r < self.down_odds:
                log.debug("pet: abseil down")
                self.api.climb(False)
                return
            r -= self.down_odds
        for what, p in self.odds.items():
            if r < p:
                log.debug("pet: %s", what)
                getattr(self, "_" + what)()
                return
            r -= p

    def _stroll(self):
        dist = self.rng.uniform(80, 520) * self.rng.choice((-1, 1))
        self.api.stroll(dist)

    def _climb(self):
        if self.api.level() == "bottom":
            self.api.climb(True)

    def _hop(self):
        self.api.jump()

    def _look(self):
        self.api.look_around()

    def _stretch(self):
        self.api.activity("happy")  # arms up
        self.api.later(1.6, lambda: self.api.activity(None))

    def _yawn(self):
        self.api.activity("sleeping")  # eyes shut a moment
        self.api.later(1.4, lambda: self.api.activity(None))
