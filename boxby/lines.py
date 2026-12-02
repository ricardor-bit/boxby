"""Encouragement lines that change through the day."""
import random
from datetime import datetime

BANDS = (  # (start hour inclusive, name); wraps past midnight
    (5, "morning"), (12, "afternoon"), (17, "evening"), (22, "night"),
)

LINES = {
    "morning": [
        "Morning! One small thing first, then the rest.",
        "Fresh start. You've got this.",
        "Coffee, then conquer.",
        "Today's a blank page. Write something good.",
        "Pick the hard thing first. I'll cheer.",
    ],
    "afternoon": [
        "Halfway there. Keep going.",
        "Stretch, sip some water, carry on.",
        "You're doing better than you think.",
        "Small steps still count.",
        "Steady wins it.",
    ],
    "evening": [
        "Good work today. Really.",
        "Wrap one thing up, then rest.",
        "Nearly done. Finish strong.",
        "You showed up today. That matters.",
        "Write tomorrow's first step down, then switch off.",
    ],
    "night": [
        "It's late. The bugs will still be there tomorrow.",
        "Sleep is a feature, not a bug.",
        "Save your work and get some rest.",
        "Night owl mode. Don't forget to sleep.",
    ],
}


def band(now: datetime | None = None) -> str:
    h = (now or datetime.now()).hour
    name = BANDS[-1][1]  # before 05:00 is still night
    for start, n in BANDS:
        if h >= start:
            name = n
    return name


def pick(now: datetime | None = None, rng=random) -> str:
    return rng.choice(LINES[band(now)])
