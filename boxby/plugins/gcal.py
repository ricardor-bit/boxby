"""Google Calendar reminders (calendar.readonly).

Fetches the next 24 hours every 10 minutes, then sets one timer per meeting
for `lead_minutes` before it starts: no per-minute polling. Skips all-day
events, cancelled events and ones you declined. A meeting moved to a new
time is reminded again; the same one never twice, even across restarts.
"""
import logging
import urllib.parse
from datetime import datetime, timedelta, timezone

from . import BasePlugin, Event, cancel

log = logging.getLogger("boxby.gcal")
API = "https://www.googleapis.com/calendar/v3/calendars/{}/events"
FIELDS = ("items(id,summary,status,start,hangoutLink,htmlLink,"
          "attendees(self,responseStatus))")
KEEP_REMINDED = 200


def parse(items: list[dict], include_declined=False) -> list[dict]:
    out = []
    for it in items:
        start = it.get("start", {}).get("dateTime")
        if not start or it.get("status") == "cancelled":
            continue  # all-day events have only start.date
        me = next((a for a in it.get("attendees", []) if a.get("self")), {})
        if me.get("responseStatus") == "declined" and not include_declined:
            continue
        when = datetime.fromisoformat(start.replace("Z", "+00:00"))
        out.append({
            "key": f"{it['id']}@{when.isoformat()}",
            "summary": it.get("summary") or "(no title)",
            "start": when,
            "join": it.get("hangoutLink"),
            "open": it.get("htmlLink"),
        })
    return out


def due(events: list[dict], now: datetime, lead_min: float, reminded) -> list[tuple]:
    """(seconds_until_reminder, event) for events not yet reminded and not
    yet started. A reminder already overdue fires now (seconds = 0)."""
    out = []
    for ev in events:
        if ev["key"] in reminded or ev["start"] <= now:
            continue
        fire = ev["start"] - timedelta(minutes=lead_min)
        out.append((max(0.0, (fire - now).total_seconds()), ev))
    return sorted(out, key=lambda x: x[0])


class Plugin(BasePlugin):
    name = "gcal"
    tick_seconds = 600

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        self.timers = []
        self.warned = set()
        st = api.state(self.name)
        self.reminded = list(st.get("reminded", []))

    def on_event(self, evt):
        if evt.type == "started":
            self.refresh()

    def on_tick(self, now):
        self.refresh()

    def refresh(self):
        if not self.api.google.signed_in():
            self._warn_once("signin", "Calendar needs Google sign-in: run boxby --google-login")
            return
        cals = self.cfg.get("calendars", ["primary"])
        g = self.api.google

        def fetch():
            now = datetime.now(timezone.utc)
            items = []
            for cal in cals:
                items += g.get(API.format(urllib.parse.quote(cal, safe="")),
                               timeMin=now.isoformat(),
                               timeMax=(now + timedelta(hours=24)).isoformat(),
                               singleEvents="true", orderBy="startTime",
                               maxResults=50, fields=FIELDS).get("items", [])
            return items
        self.api.run_bg(fetch, self._fetched)

    def _fetched(self, items, error):
        if error:
            log.warning("calendar fetch failed: %s", error)
            self._warn_once(type(error).__name__,
                            "I can't reach your calendar right now. I'll keep trying.")
            return
        for t in self.timers:
            cancel(t)  # fired ones have already deleted themselves
        events = parse(items, self.cfg.get("include_declined", False))
        lead = float(self.cfg.get("lead_minutes", 5))
        now = datetime.now(timezone.utc)
        self.timers = [self.api.later(sec, lambda ev=ev: self._remind(ev))
                       for sec, ev in due(events, now, lead, set(self.reminded))]
        log.info("calendar: %d upcoming, %d reminders set", len(events), len(self.timers))

    def _remind(self, ev):
        if ev["key"] in self.reminded:
            return
        self.reminded = (self.reminded + [ev["key"]])[-KEEP_REMINDED:]
        self.api.state(self.name)["reminded"] = self.reminded
        self.api.save_state()
        mins = round((ev["start"] - datetime.now(timezone.utc)).total_seconds() / 60)
        when = "now" if mins <= 0 else f"in {mins} min"
        actions = []
        if ev["join"]:
            actions.append(("Join", lambda u=ev["join"]: self.api.open_url(u)))
        elif ev["open"]:
            actions.append(("Open", lambda u=ev["open"]: self.api.open_url(u)))
        self.api.say(f"{ev['summary']} {when}", mood="alert", actions=actions)
        self.api.emit(Event("calendar.reminder", "gcal",
                            {"summary": ev["summary"], "start": ev["start"].isoformat()},
                            sensitivity="private"))

    def _warn_once(self, kind, text):
        if kind not in self.warned:
            self.warned.add(kind)
            self.api.say(text, mood="thinking")
