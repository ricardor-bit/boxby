"""Sprite-sheet skins: Boxby drawn from pre-rendered frames (the Blender one).

A skin folder holds PNG frames and a manifest.json (see
skins/blender/build_boxby.py). Frames are picked by mood, by which of
the 3x3 eye directions is nearest the cursor, and by walking phase.
Loaded on first use and kept in a small cache, so only the frames he
actually shows sit in memory (about 150 KB each).
"""
import json
import logging
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

log = logging.getLogger("boxby.skin")
PROJECT = Path(__file__).resolve().parents[1]
NAMED = {"blender": PROJECT / "skins" / "blender" / "frames"}
CACHE = 24
ROPE_HAND = (0.9, 0.42)  # drawn skin: the right arm, raised
BUCKET = 0.33  # look beyond this (of -1..1) picks the side frame


def bucket(v: float, low: str, mid: str, high: str) -> str:
    return low if v < -BUCKET else high if v > BUCKET else mid


class Sheet:
    def __init__(self, folder: Path):
        self.dir = Path(folder)
        m = json.loads((self.dir / "manifest.json").read_text())
        self.frames = set(m["frames"])
        self.moods = set(m["moods"])
        self.walk_moods = set(m.get("walk_moods", []))
        self.phases = int(m.get("walk_phases", 4))
        self.walk_dirs = bool(m.get("walk_dirs"))
        self.blink_moods = set(m.get("blink_moods", []))
        self.climb_phases = int(m.get("climb_phases", 0))
        self.hands = m.get("rope_hand", {})
        self._cache = OrderedDict()
        if "idle_cm.png" not in self.frames:
            raise ValueError("a skin needs at least idle_cm.png")

    @classmethod
    def load(cls, name: str):
        """'drawn' -> None; 'blender' or a folder path -> Sheet, or None
        (logged) if it can't be used, so Boxby falls back to the drawn skin."""
        if not name or name == "drawn":
            return None
        try:
            return cls(NAMED.get(name, Path(name).expanduser()))
        except (OSError, ValueError, KeyError) as e:
            log.warning("skin %r not usable (%s); drawing Boxby instead", name, e)
            return None

    def name_for(self, mood: str, lx: float, ly: float, step, facing: int = 1,
                 blink: bool = False, climb: float | None = None) -> str:
        if climb is not None and self.climb_phases:
            return f"climb{int(climb * self.climb_phases) % self.climb_phases}.png"
        if step is not None and mood in self.walk_moods:
            n = int(step * self.phases) % self.phases
            d = ("l" if facing < 0 else "r") if self.walk_dirs else ""
            return f"{mood}_walk{d}{n}.png"
        if mood == "sleeping" and "sleeping.png" in self.frames:
            return "sleeping.png"
        m = mood if mood in self.moods and mood != "sleeping" else "idle"
        shut = "_blink" if blink and m in self.blink_moods else ""
        name = f"{m}{shut}_{bucket(lx, 'l', 'c', 'r')}{bucket(ly, 'u', 'm', 'd')}.png"
        return name if name in self.frames else "idle_cm.png"

    def can_climb(self) -> bool:
        return self.climb_phases > 0

    def rope_hand(self, climb: float) -> tuple[float, float]:
        """Rope hand in a climb frame, 0..1 of the frame from its top-left."""
        h = self.hands.get(self.name_for("idle", 0, 0, None, climb=climb))
        return tuple(h) if h else ROPE_HAND

    def frame(self, mood, lx, ly, step=None, facing=1, blink=False, climb=None,
              size=None) -> QPixmap | None:
        """The frame, scaled once to `size` (device pixels) and cached that
        way, so painting it is a straight copy."""
        name = self.name_for(mood, lx, ly, step, facing, blink, climb)
        key = (name, size)
        pm = self._cache.get(key)
        if pm is None:
            pm = QPixmap(str(self.dir / name))
            if pm.isNull():
                return None
            if size and (pm.width(), pm.height()) != tuple(size):
                pm = pm.scaled(size[0], size[1], Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self._cache[key] = pm
            if len(self._cache) > CACHE:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(key)
        return pm
