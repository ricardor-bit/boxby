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


# `faith = true` under [plugins.encourage]: Christian encouragement, mixed in.
FAITH = {
    "morning": [
        "Good morning! Jesus loves you. Keep going.",
        "His mercies are new every morning.",
        "This is the day the Lord has made. Rejoice!",
        "Start with a little prayer. He's listening.",
        "God goes before you today.",
    ],
    "afternoon": [
        "Jesus loves you. Keep going.",
        "You are never alone. God is with you.",
        "I can do all things through Christ who strengthens me.",
        "Cast your cares on Him. He cares for you.",
        "You are loved more than you know.",
        "Grace for today. One step at a time.",
    ],
    "evening": [
        "Well done today. God is proud of you.",
        "Be still, and know that He is God.",
        "Give Him today's worries. Rest in His peace.",
        "The Lord is my shepherd; I shall not want.",
        "Thank Him for today's little blessings.",
    ],
    "night": [
        "Rest now. He watches over you tonight.",
        "In peace I will lie down and sleep.",
        "Jesus loves you. Sleep well.",
        "Tomorrow is in God's hands. Rest easy.",
    ],
}
FAITH_SHARE = 0.65  # with faith on: chance a line comes from FAITH


def band(now: datetime | None = None) -> str:
    h = (now or datetime.now()).hour
    name = BANDS[-1][1]  # before 05:00 is still night
    for start, n in BANDS:
        if h >= start:
            name = n
    return name


def pick(now: datetime | None = None, rng=random, faith: bool = False) -> str:
    b = band(now)
    if faith and rng.random() < FAITH_SHARE:
        return rng.choice(FAITH[b])
    return rng.choice(LINES[b])
