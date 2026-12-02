"""Shift pattern and quiet hours. Pure functions: no Qt, no clock of its own.

A rota of `on` working days then `off` days, repeating from `anchor` (the
first on-day of any block). Shifts may cross midnight (19:00-07:00).
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta


def parse_time(s: str) -> time:
    h, m = s.strip().split(":")
    return time(int(h), int(m))


@dataclass(frozen=True)
class Rota:
    anchor: date
    on: int = 4
    off: int = 4
    start: time = time(8, 0)
    end: time = time(20, 0)

    @classmethod
    def from_cfg(cls, cfg: dict):
        a = cfg.get("shift_anchor")
        if not a:
            return None
        return cls(date.fromisoformat(a), int(cfg.get("days_on", 4)),
                   int(cfg.get("days_off", 4)),
                   parse_time(cfg.get("shift_start", "08:00")),
                   parse_time(cfg.get("shift_end", "20:00")))

    def day(self, d: date) -> int:
        """Position in the cycle: 0..on-1 working, on..on+off-1 off."""
        return (d - self.anchor).days % (self.on + self.off)

    def is_on(self, d: date) -> bool:
        return self.day(d) < self.on

    def window(self, d: date):
        """(start, end) of the shift that starts on d, or None on an off day."""
        if not self.is_on(d):
            return None
        s = datetime.combine(d, self.start)
        e = datetime.combine(d, self.end)
        return s, e if e > s else e + timedelta(days=1)

    def at_work(self, now: datetime) -> bool:
        for d in (now.date(), now.date() - timedelta(days=1)):  # overnight shifts
            w = self.window(d)
            if w and w[0] <= now < w[1]:
                return True
        return False

    def next_start(self, now: datetime) -> datetime:
        d = now.date()
        for i in range(self.on + self.off + 1):
            w = self.window(d + timedelta(days=i))
            if w and w[0] > now:
                return w[0]
        raise ValueError("rota has no working days")

    def describe(self, now: datetime) -> str:
        """One line for the briefing."""
        today = now.date()
        w = self.window(today)
        if w:
            n = self.day(today) + 1
            which = "last shift of the block" if n == self.on else f"shift {n} of {self.on}"
            return f"On shift today, {w[0]:%H:%M} to {w[1]:%H:%M} ({which})."
        nxt = self.next_start(now)
        days = (nxt.date() - today).days
        when = "tomorrow" if days == 1 else f"{nxt:%A}"
        return f"Day off. Next shift {when} at {nxt:%H:%M}."


def in_window(now: datetime, start: time, end: time) -> bool:
    """Daily window that may wrap midnight (23:00-07:00)."""
    t = now.time()
    return start <= t < end if start < end else (t >= start or t < end)


def next_change(now: datetime, rota: Rota | None, quiet: tuple | None) -> datetime:
    """The next moment at_work() or in_window() can flip, so one timer is
    enough: no polling. Capped at six hours as a safety net."""
    cands = [now + timedelta(hours=6)]
    for i in range(0, 3):
        d = now.date() + timedelta(days=i - 1)
        if rota:
            w = rota.window(d)
            if w:
                cands += list(w)
        if quiet:
            cands += [datetime.combine(d, quiet[0]), datetime.combine(d, quiet[1])]
    return min(c for c in cands if c > now)
