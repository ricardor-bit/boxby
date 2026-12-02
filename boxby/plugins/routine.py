"""Personality and rhythm: shift rota, quiet hours, and the daily briefing.

Quiet   during a shift (if mute_on_shift) and in quiet hours, unprompted
        bubbles are held and summarised afterwards. Reminders and agents
        waiting on you still show. One timer, set to the next change.
Brief   once a day: on shift days `brief_before_shift_min` before the shift,
        on days off at `brief_off_day`. If Boxby starts later that morning,
        he briefs on start instead. Right-click > Briefing any time.
        Shift, today's calendar, unread count and prices. On screen only.
"""
import logging
from datetime import datetime, timedelta, timezone

from .. import lines, prices, schedule
from . import BasePlugin, Event, cancel

log = logging.getLogger("boxby.routine")
BRIEF_LATEST_HOUR = 12  # a missed morning briefing is not shown after noon


class Plugin(BasePlugin):
    name = "routine"

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        self.rota = schedule.Rota.from_cfg(cfg)
        qh = cfg.get("quiet_hours", "23:00-07:00")
        self.quiet_hours = (tuple(schedule.parse_time(t) for t in qh.split("-"))
                            if qh else None)
        self.st = api.state(self.name)
        self.change_timer = self.brief_timer = None
        api.add_menu("Briefing", lambda: self.brief(scheduled=False))

    def on_event(self, evt):
        if evt.type == "started":
            self.apply()
            self.schedule_brief()

    # ----- quiet ------------------------------------------------------------
    def apply(self, now=None):
        now = now or datetime.now()
        on_shift = bool(self.rota and self.cfg.get("mute_on_shift", True)
                        and self.rota.at_work(now))
        night = bool(self.quiet_hours and schedule.in_window(now, *self.quiet_hours))
        self.api.quiet("shift", on_shift)
        self.api.quiet("night", night)
        cancel(self.change_timer)
        nxt = schedule.next_change(now, self.rota, self.quiet_hours)
        self.change_timer = self.api.later((nxt - now).total_seconds() + 1, self.apply)

    # ----- briefing ---------------------------------------------------------
    def brief_time(self, day):
        """When the briefing for `day` is due."""
        if self.rota and self.rota.is_on(day):
            start = self.rota.window(day)[0]
            return start - timedelta(minutes=int(self.cfg.get("brief_before_shift_min", 60)))
        t = schedule.parse_time(self.cfg.get("brief_off_day", "09:00"))
        return datetime.combine(day, t)

    def schedule_brief(self, now=None):
        now = now or datetime.now()
        cancel(self.brief_timer)
        today = now.date()
        due = self.brief_time(today)
        if self.st.get("last_brief") == today.isoformat():
            due = self.brief_time(today + timedelta(days=1))
        elif due <= now:
            if now.hour < BRIEF_LATEST_HOUR:
                due = now + timedelta(seconds=4)  # started late in the morning
            else:
                due = self.brief_time(today + timedelta(days=1))
        self.brief_timer = self.api.later((due - now).total_seconds(), self.brief)
        log.info("next briefing %s", due.strftime("%a %d %b %H:%M"))
        return due

    def brief(self, scheduled=True):
        now = datetime.now()
        if scheduled:
            self.st["last_brief"] = now.date().isoformat()
            self.api.save_state()
            self.schedule_brief(now)
        g = self.api.google if self.cfg.get("brief_google", True) else None
        coins = self.cfg.get("coins", ["bitcoin", "ethereum"]) if self.cfg.get(
            "brief_prices", False) else []
        currency = self.cfg.get("currency", "usd")
        self.api.run_bg(lambda: gather(g, coins, currency, now),
                        lambda r, e: self._show(now, r, e))

    def _show(self, now, parts, error):
        if error:
            log.warning("briefing data failed: %s", error)
            parts = {}
        text = compose(now, self.rota, parts)
        self.api.say(text, mood="happy")
        self.api.emit(Event("briefing", "routine", {"text": text}, sensitivity="private"))


def gather(g, coins, currency, now) -> dict:
    """Runs off the UI thread. Each source is optional; failures are skipped."""
    out = {}
    if g is not None and g.signed_in():
        from .gcal import API, FIELDS, parse
        from .gmail import BASE
        try:
            start = datetime.now(timezone.utc)
            local_end = datetime.combine(now.date() + timedelta(days=1),
                                         datetime.min.time()).astimezone()
            items = g.get(API.format("primary"), timeMin=start.isoformat(),
                          timeMax=local_end.astimezone(timezone.utc).isoformat(),
                          singleEvents="true", orderBy="startTime", maxResults=10,
                          fields=FIELDS).get("items", [])
            out["events"] = [(e["start"].astimezone(), e["summary"]) for e in parse(items)]
        except Exception as e:
            log.info("briefing: calendar skipped (%s)", type(e).__name__)
        try:
            out["unread"] = int(g.get(f"{BASE}/labels/INBOX",
                                      fields="messagesUnread").get("messagesUnread", 0))
        except Exception as e:
            log.info("briefing: mail skipped (%s)", type(e).__name__)
    if coins:
        try:
            out["prices"] = prices.line(prices.fetch(tuple(coins), currency), currency)
        except Exception as e:
            log.info("briefing: prices skipped (%s)", type(e).__name__)
    return out


def compose(now, rota, parts) -> str:
    greet = {"morning": "Good morning", "afternoon": "Good afternoon",
             "evening": "Good evening", "night": "Hello"}[lines.band(now)]
    out = [f"{greet}. {now:%A} {now.day} {now:%B}."]
    if rota:
        out.append(rota.describe(now))
    if "events" in parts:
        ev = parts["events"]
        if not ev:
            out.append("Nothing in your calendar today.")
        else:
            shown = "; ".join(f"{t:%H:%M} {s}" for t, s in ev[:3])
            more = f" and {len(ev) - 3} more" if len(ev) > 3 else ""
            out.append(f"Today: {shown}{more}.")
    if "unread" in parts:
        n = parts["unread"]
        out.append("Inbox clear." if n == 0 else f"{n} unread in your inbox.")
    if parts.get("prices"):
        out.append(parts["prices"])
    return "\n".join(out)
