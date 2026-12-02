"""The on-screen window: frameless, translucent, always on top, standing on
the dock along the bottom row of monitors.

Redraw policy: paint only when something visible changes (eyes moved, mood,
an animation frame). The only always-on timer is a cheap cursor poll, which
slows to 4 Hz when the cursor is far away and never repaints by itself.
"""
import math
import os
import random
import subprocess
import sys

from PySide6.QtCore import (QEasingCurve, QPoint, QPointF, QRect, QRectF, Qt,
                            QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import QAction, QCursor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QWidget

from . import sprite
from .rope import Rope
from .skin import ROPE_HAND

BASE_W, BASE_H = 112, 82
HEADROOM = 16          # extra px above Boxby so a jump never clips
DOCK_MARGIN = 2        # gap between Boxby's feet and the top of the dock
NEAR_PX = 240          # cursor closer than this: eyes follow
HOVER_DWELL_MS = 900   # rest the cursor on Boxby this long for the glance
STRIDE_PX = 26         # one walking stride; the legs cycle once per stride
WALK_SPEED = 70        # px/s for a stroll along the dock
HOP_PX = 420           # trips longer than this are a big hop, not a walk
DRAG_PX = 4            # press-move further than this is a drag, not a tap
# near 10 Hz; far 1 Hz keeps idle CPU near 0. Follow mode parks Boxby on the
# screen you work on, so "near" is common: 20 Hz there cost ~0.7% CPU.
POLL_NEAR_MS, POLL_FAR_MS = 100, 1000
POLL_STILL_MS = 250    # near, but the cursor hasn't moved for a second
STILL_TICKS = 10
LOOK_STEP = 0.18  # ~half a pixel of eye travel at default size; finer is invisible
BLINK_MS = 130                 # eyes shut this long
BLINK_GAP_S = (2.5, 6.5)       # between blinks, picked at random each time
CLIMB_SPEED = 620              # px/s hauled up the rope
ABSEIL_SPEED = 480             # px/s let down it
CLIMB_CYCLE_PX = 70            # one kick of the legs per this much rope
# TODO(XInput2): replace the poll with raw-motion events (needs python-xlib)


def work_areas() -> list[QRect]:
    """Per-monitor work areas (screen minus dock/panels) from Mutter.

    On multi-monitor X11 Qt only sees one desktop-wide _NET_WORKAREA, so
    availableGeometry() ignores the dock. Mutter publishes per-monitor work
    areas in _GTK_WORKAREAS_D0; read it once at startup. Windows has no
    such gap: Qt's availableGeometry() already leaves out the taskbar.
    """
    if sys.platform == "win32":
        return []
    try:
        out = subprocess.run(["xprop", "-root", "_GTK_WORKAREAS_D0"],
                             capture_output=True, text=True, timeout=2).stdout
        nums = [int(n) for n in out.split("=", 1)[1].split(",")]
        return [QRect(*nums[i:i + 4]) for i in range(0, len(nums) - 3, 4)]
    except (OSError, IndexError, ValueError, subprocess.SubprocessError):
        return []


def bottom_row(screens: list[tuple[str, QRect, QRect]]):
    """Screens whose bottom edge is the lowest: the ones Boxby can walk along.

    screens: (name, geometry, work_area). Returned sorted left to right.
    """
    low = max(g.bottom() for _, g, _ in screens)
    return sorted((s for s in screens if s[1].bottom() == low),
                  key=lambda s: s[1].left())


def top_row(screens, bottom):
    """Screens sitting directly on top of a bottom-row screen: the ones Boxby
    can reach by grapple. Sorted left to right."""
    lows = [g for _, g, _ in bottom]
    return sorted((s for s in screens if s not in bottom and any(
        b.top() == s[1].bottom() + 1 and b.left() < s[1].right() and s[1].left() < b.right()
        for b in lows)), key=lambda s: s[1].left())


def home_offset(home: str, screen_w: float, w: float) -> float:
    """Where he stands when he has no saved spot (or is sent home), in px
    from the screen's left: "right" is the corner by the clock."""
    if home == "right":
        return screen_w - w / 2 - 6
    if home == "left":
        return w / 2 + 6
    return screen_w / 2


def swing_target(cx: float, left: float, right: float, w: float) -> float:
    """Where a swing across one screen lands: near the far end of the dock
    from where he stands (the left end if he's right of the middle)."""
    margin = w * 1.5
    return left + margin if cx > (left + right) / 2 else right - margin


def place(center_x: float, row, w: int, h: int):
    """Clamp Boxby's centre to the walkable row; return (name, x, y)."""
    left = row[0][1].left() + w / 2
    right = row[-1][1].right() - w / 2
    cx = max(left, min(center_x, right))
    name, _, work = next((s for s in row if s[1].left() <= cx <= s[1].right()), row[0])
    return name, int(cx - w / 2), work.bottom() + 1 - h - DOCK_MARGIN


class Surface(QWidget):
    clicked = Signal()
    moved = Signal(str, float)      # screen name, x offset within that screen
    mood_requested = Signal(str)
    interacted = Signal()           # any hover/tap/drag; resets the doze timer
    dwelled = Signal()              # cursor rested on Boxby for HOVER_DWELL_MS

    def __init__(self, cfg: dict):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool
                         | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        scale = float(cfg.get("scale", 1.0))
        self.headroom = int(HEADROOM * scale)
        self.setFixedSize(int(BASE_W * scale), int(BASE_H * scale) + self.headroom)
        self.skin = sprite.Skin(body=_colour(cfg.get("colour")))
        from .skin import Sheet
        self.sheet = Sheet.load(cfg.get("skin", "drawn"))  # None: draw him
        self.mood, self.look, self.jump_h, self.hover_h = "idle", QPointF(), 0.0, 0.0
        self.paints = 0
        self._cache, self._cache_key = None, None
        self._stats = os.environ.get("BOXBY_STATS")  # set by `boxby --measure`
        self._press = None
        self._dragging = False
        self.level = "bottom"  # or "top": standing on a screen above the row
        self._rows = self._scan_screens()
        self.facing = 1        # -1 walking left, 1 right (picks the walk frames)
        self.blinking = False
        self.climb_phase = None  # 0..1 while hanging on the rope
        self.rope = None
        self.line = None         # second rope, for the swing across one screen
        self.heart = None        # the little popping heart, made on first use
        self.scale = scale
        self.home = str(cfg.get("home", "centre")).lower()  # centre | left | right
        self._seq,self._seq_anim, self._seq_done = [], None, None

        self._jump = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=520)
        self._jump.valueChanged.connect(self._on_jump)
        self._hover = QVariantAnimation(self, duration=140,
                                        easingCurve=QEasingCurve.OutCubic)
        self._hover.valueChanged.connect(self._on_hover)
        self._poll = QTimer(self, interval=POLL_FAR_MS, timeout=self._track_cursor)
        self._poll.start()
        # eyes drift side to side, looking up, while an answer is being worked
        # out; runs only then, and repaints only the face
        self._think = QVariantAnimation(self, startValue=0.0, endValue=1.0,
                                        duration=2200, loopCount=-1)
        self._think.valueChanged.connect(self._on_think)
        self.menu_items = []  # (label or label(), fn) added by plugins
        self.step = None      # walking stride phase, None when standing
        self._walk = QVariantAnimation(self)
        self._walk.valueChanged.connect(self._on_walk)
        self._walk.finished.connect(self._walk_finished)
        self._walk_from, self._hop, self._walk_cb = 0.0, False, None
        self._peek = False    # eyes looking around for fun (pet mode)
        self._thinking = False
        self.sweat = False
        self._dwell = QTimer(self, singleShot=True, interval=HOVER_DWELL_MS,
                             timeout=self.dwelled.emit)
        self._blink = QTimer(self, singleShot=True, timeout=self._blink_now)
        self._next_blink()

    # ----- placement -------------------------------------------------------
    def _scan_screens(self):
        areas = work_areas()
        screens = []
        for s in QGuiApplication.screens():
            g = s.geometry()
            work = next((a for a in areas if g.contains(a.topLeft())), s.availableGeometry())
            screens.append((s.name(), g, work))
        low = bottom_row(screens)
        return {"bottom": low, "top": top_row(screens, low)}

    @property
    def _row(self):
        return self._rows[self.level]

    def dock(self, screen_name: str | None = None, offset: float | None = None):
        """Stand on the saved screen/offset, else the primary's centre."""
        self.level = "top" if any(n == screen_name for n, _, _ in self._rows["top"]) \
            else "bottom"
        row = self._row
        geo = next((g for n, g, _ in row if n == screen_name), None)
        if geo is None or offset is None:
            self.level, row = "bottom", self._rows["bottom"]
            prim = QGuiApplication.primaryScreen().geometry()
            geo = next((g for _, g, _ in row if g == prim), row[len(row) // 2][1])
            offset = home_offset(self.home, geo.width(), self.width())
        self._move_center(geo.left() + offset)

    def _move_center(self, cx: float):
        _, x, y = place(cx, self._row, self.width(), self.height())
        self.move(x, y)

    def boxby_rect(self) -> QRectF:
        """Boxby's body on screen (excludes the jump headroom)."""
        g = self.geometry()
        return QRectF(g.x(), g.y() + self.headroom, g.width(), g.height() - self.headroom)

    # ----- drawing ---------------------------------------------------------
    def set_mood(self, mood: str):
        if mood != self.mood:
            self.mood = mood
            self.update()

    def jump(self):
        self._jump.stop()
        self._jump.start()

    # ----- moving on his own -------------------------------------------------
    @property
    def busy_moving(self) -> bool:
        return (self._dragging or self._walk.state() == QVariantAnimation.Running
                or self._jump.state() == QVariantAnimation.Running or self.climbing)

    @property
    def climbing(self) -> bool:
        return bool(self._seq_anim)

    def screen_name(self) -> str:
        """The bottom-row screen in his column (on the top screen too)."""
        return self.column_screen(self.x() + self.width() / 2) or self._where()[0]

    def walk_span(self) -> tuple[float, float]:
        """Left and right edges of the screen he is standing on."""
        cx = self.x() + self.width() / 2
        _, geo, _ = next((s for s in self._row if s[1].left() <= cx <= s[1].right() + 1),
                         self._row[0])
        return geo.left(), geo.right()

    def screen_target(self, name: str, offset: float | None) -> float | None:
        """Centre x for `offset` px along screen `name` (None: its middle)."""
        geo = next((g for n, g, _ in self._rows["bottom"] if n == name), None)
        if geo is None:
            return None
        return geo.left() + (geo.width() / 2 if offset is None else offset)

    def column_screen(self, x: float) -> str | None:
        """The bottom-row screen under x (a window on the top screen counts
        as the bottom screen beneath it)."""
        return next((n for n, g, _ in self._rows["bottom"] if g.left() <= x <= g.right()),
                    None)

    def walk_to(self, cx: float, on_done=None):
        """Stroll to centre x, or hop there if it is far. Animates only
        while moving; ends by saving the new position."""
        if self._dragging or self.climbing:
            return
        start = self.x() + self.width() / 2
        dist = abs(cx - start)
        if dist < 2:
            if on_done:
                on_done()
            return
        self.facing = 1 if cx > start else -1
        self._walk.stop()
        self._hop = dist > HOP_PX
        self._walk_from, self._walk_cb, self._walk_last = start, on_done, -1e9
        self._walk.setStartValue(float(start))
        self._walk.setEndValue(float(cx))
        self._walk.setEasingCurve(QEasingCurve.InOutSine if self._hop else QEasingCurve.Linear)
        self._walk.setDuration(900 if self._hop else int(dist / WALK_SPEED * 1000))
        self._walk.start()

    def _on_walk(self, v):
        if self._hop:
            t = self._walk.currentTime() / max(1, self._walk.duration())
            self.jump_h, self.step = 4 * t * (1 - t), None
            self._move_center(v)
            self.update()
            return
        # A stroll at 60 animation ticks/s would repaint 60 times a second.
        # Move the window every 2 px and repaint only when the legs change
        # pose (8 poses a stride): about a third of the work.
        if abs(v - getattr(self, "_walk_last", -1e9)) < 2 and v != self._walk.endValue():
            return
        self._walk_last = v
        self._move_center(v)
        step = round((abs(v - self._walk_from) / STRIDE_PX) % 1.0 * 8) / 8 % 1.0
        if step != self.step:
            self.step = step
            self.update()

    def _walk_finished(self):
        self.step, self.jump_h = None, 0.0
        self.update()
        self.moved.emit(*self._where())
        cb, self._walk_cb = self._walk_cb, None
        if cb:
            cb()

    # ----- the grapple: up to the screen above, and back down -----------------
    def top_screen(self):
        """(name, geometry, work area) of the screen above his column, or None."""
        cx = self.x() + self.width() / 2
        tops = self._rows["top"]
        return next((s for s in tops if s[1].left() <= cx <= s[1].right()),
                    tops[0] if tops else None)

    def climb(self, up: bool, on_done=None) -> bool:
        """Grapple up to the screen above (walking under it first) or abseil
        back down. Returns False if there is nowhere to go."""
        if self.climbing or self._dragging or (self.level == "top") == up:
            return False
        top = self.top_screen()
        if top is None:
            return self.swing_across(on_done) if up else False
        if self._walk.state() == QVariantAnimation.Running:
            self._walk.stop()  # mid-stroll: stop where he is, then go
            self.step, self.jump_h, self._walk_cb = None, 0.0, None
        if not up:
            self._run(self._abseil(top), on_done)
            return True
        _, geo, _ = top
        margin = self.width() * 1.5
        cx = self.x() + self.width() / 2
        x = max(geo.left() + margin, min(cx, geo.right() - margin))
        self.walk_to(x, lambda: self._run(self._grapple(top), on_done))
        return True

    def _hand(self, phase=0.0) -> QPointF:
        """Screen point of the rope hand in climb frame `phase`."""
        hx, hy = (self.sheet.rope_hand(phase) if self.sheet and self.sheet.can_climb()
                  else ROPE_HAND)
        bh = self.height() - self.headroom
        return QPointF(self.x() + hx * self.width(), self.y() + self.headroom + hy * bh)

    @staticmethod
    def _ledge(top):
        """Screen y of the top screen's bottom edge: where the hook bites."""
        return top[1].bottom() + 1

    def _hang_y(self, top):
        """Window y with the rope hand just under the ledge."""
        return self._ledge(top) + 6 - (self._hand().y() - self.y())

    def _stand_y(self, work):
        return work.bottom() + 1 - self.height() - DOCK_MARGIN

    def _grapple(self, top):
        x0, y0 = self.x(), self.y()
        ledge, hang = self._ledge(top), self._hang_y(top)
        stand = self._stand_y(top[2])
        hook_x = self._hand().x()
        hook = QPointF(hook_x, ledge - 2)
        rope = self._ensure_rope()
        haul = abs(y0 - hang)

        def aim(_t):  # arm up, eyes on the ledge
            self._frame(climb=0.0)

        def shoot(t):  # the line whips up and the hook bites the ledge
            hand = self._hand()
            tip = QPointF(hook_x, hand.y() + (hook.y() - hand.y()) * t)
            rope.span(tip, hand, sway=math.sin(t * 9) * (1 - t))
            self.raise_()

        def bite(t):
            rope.span(hook, self._hand(), sway=math.sin(t * 14) * 0.5 * (1 - t))

        def pull(t):
            y = y0 + (hang - y0) * t
            self.move(x0, int(y))
            self._frame(climb=round((abs(y - y0) / CLIMB_CYCLE_PX) % 1.0 * 4) / 4 % 1.0)
            rope.span(hook, self._hand(self.climb_phase))
            self.raise_()

        def clamber(t):  # over the lip and onto the dock up there
            if rope.isVisible():
                rope.hide()
            y = hang + (stand - hang) * t - math.sin(math.pi * t) * 26
            self.move(x0, int(y))
            self.climb_phase, self.step = None, round(t * 2 * 8) / 8 % 1.0
            self.update()

        def land(_t):
            self.level, self.step = "top", None
            self._move_center(self.x() + self.width() / 2)
            self.update()
            self.jump()

        return [(420, None, aim), (380, QEasingCurve.OutCubic, shoot),
                (240, None, bite),
                (int(haul / CLIMB_SPEED * 1000), QEasingCurve.InOutSine, pull),
                (520, QEasingCurve.OutQuad, clamber), (0, None, land)]

    def _abseil(self, top):
        x0, y0 = self.x(), self.y()
        ledge, hang = self._ledge(top), self._hang_y(top)
        cx = self.x() + self.width() / 2
        below = next((s for s in self._rows["bottom"]
                      if s[1].left() <= cx <= s[1].right()), self._rows["bottom"][0])
        floor = self._stand_y(below[2])
        hook = QPointF(self._hand().x(), ledge - 2)
        rope = self._ensure_rope()
        drop = abs(floor - hang)

        def hop_off(t):  # a little hop over the lip, hook set behind him
            y = y0 + (hang - y0) * t - math.sin(math.pi * t) * 18
            self.move(x0, int(y))
            self._frame(climb=0.0)
            if self._hand().y() > ledge:
                rope.span(hook, self._hand())
                self.raise_()

        def lower(t):
            y = hang + (floor - hang) * t
            self.move(x0, int(y))
            self._frame(climb=round((abs(y - hang) / CLIMB_CYCLE_PX) % 1.0 * 4) / 4 % 1.0)
            rope.span(hook, self._hand(self.climb_phase))
            self.raise_()

        def touch_down(_t):
            self.level, self.climb_phase = "bottom", None
            self._move_center(self.x() + self.width() / 2)
            self.update()
            self.jump()

        def reel_in(t):  # flick the hook free; it drops back into his hand
            hand = self._hand()
            tip = QPointF(hook.x(), hook.y() + (hand.y() - hook.y()) * t)
            rope.span(tip, hand, sway=math.sin(t * 10) * (1 - t), hook_on=t < 0.95)

        return [(380, QEasingCurve.InOutQuad, hop_off),
                (int(drop / ABSEIL_SPEED * 1000), QEasingCurve.InOutSine, lower),
                (0, None, touch_down), (420, QEasingCurve.InQuad, reel_in)]

    # ----- one screen, nothing above: up to the top edge and down the far side --
    def swing_across(self, on_done=None) -> bool:
        """Grapple diagonally up to the top of the screen he stands on, hang
        there a moment, then shoot a line down to the far side of the dock and
        slide down it. For a single screen (or one with nothing above it)."""
        if self.climbing or self._dragging:
            return False
        if self._walk.state() == QVariantAnimation.Running:
            self._walk.stop()
            self.step, self.jump_h, self._walk_cb = None, 0.0, None
        cx = self.x() + self.width() / 2
        _, _, work = next((s for s in self._row if s[1].left() <= cx <= s[1].right() + 1),
                          self._row[0])
        self._run(self._swing(work, swing_target(cx, work.left(), work.right(), self.width())),
                  on_done)
        return True

    def _swing(self, work, far_cx):
        x0, y0 = self.x(), self.y()
        w = self.width()
        off = self._hand() - QPointF(x0, y0)  # rope hand within the window
        cx = x0 + w / 2
        self.facing = 1 if far_cx > cx else -1
        hook = QPointF((cx + far_cx) / 2, work.top() + 2)  # bites the top edge
        hang_x, hang_y = hook.x() - off.x(), hook.y() + 6 - off.y()
        end_x, floor = far_cx - w / 2, self._stand_y(work)
        anchor = QPointF(end_x + off.x() + self.facing * w * 0.6, work.bottom() - 1)
        rope, line = self._ensure_rope(), self._ensure_line()
        up = math.hypot(hang_x - x0, hang_y - y0)
        down = math.hypot(end_x - hang_x, floor - hang_y)

        def phase(dist):
            return round((dist / CLIMB_CYCLE_PX) % 1.0 * 4) / 4 % 1.0

        def aim(_t):  # arm up, eyes on the top corner
            self._frame(climb=0.0)

        def shoot(t):  # the line whips up diagonally and the hook bites
            hand = self._hand()
            rope.span(hand + (hook - hand) * t, hand, sway=math.sin(t * 9) * (1 - t))
            self.raise_()

        def bite(t):
            rope.span(hook, self._hand(), sway=math.sin(t * 14) * 0.5 * (1 - t))

        def pull(t):  # hauled up along the diagonal
            self.move(int(x0 + (hang_x - x0) * t), int(y0 + (hang_y - y0) * t))
            self._frame(climb=phase(up * t))
            rope.span(hook, self._hand(self.climb_phase))
            self.raise_()

        def hang(t):  # dangles under the hook, legs kicking
            self._frame(climb=phase(t * CLIMB_CYCLE_PX * 2))
            rope.span(hook, self._hand(self.climb_phase), sway=math.sin(t * 8) * 0.4 * (1 - t))

        def shoot_down(t):  # a second line out to the far end of the dock
            hand = self._hand(self.climb_phase)
            line.span(hand + (anchor - hand) * t, hand, sway=math.sin(t * 9) * (1 - t))
            rope.span(hook, hand)
            line.raise_()
            self.raise_()

        def slide(t):  # lets go up top and slides down the new line
            if rope.isVisible():
                rope.hide()
            self.move(int(hang_x + (end_x - hang_x) * t), int(hang_y + (floor - hang_y) * t))
            self._frame(climb=phase(down * t))
            line.span(anchor, self._hand(self.climb_phase))
            self.raise_()

        def touch_down(_t):
            self.climb_phase = None
            self._move_center(far_cx)
            self.update()
            self.jump()

        def reel_in(t):  # flick the far hook free; it comes back to his hand
            hand = self._hand()
            line.span(anchor + (hand - anchor) * t, hand, sway=math.sin(t * 10) * (1 - t),
                      hook_on=t < 0.95)

        return [(420, None, aim), (380, QEasingCurve.OutCubic, shoot),
                (240, None, bite),
                (int(up / CLIMB_SPEED * 1000), QEasingCurve.InOutSine, pull),
                (900, None, hang), (380, QEasingCurve.OutCubic, shoot_down),
                (int(down / ABSEIL_SPEED * 1000), QEasingCurve.InOutSine, slide),
                (0, None, touch_down), (420, QEasingCurve.InQuad, reel_in)]

    def pop_heart(self):
        """A little heart pops out over the left of his head, floats up and
        bursts like a balloon."""
        if not self.isVisible():
            return
        if self.heart is None:
            from .heart import Heart
            self.heart = Heart(self.scale)
        r = self.boxby_rect()
        lift = self.jump_h * r.height() * 0.155
        self.heart.pop(int(r.left() + r.width() * 0.2), int(r.top() + r.height() * 0.1 - lift))

    def _ensure_line(self):
        if getattr(self, "line", None) is None:
            self.line = Rope()
        return self.line

    def _ensure_rope(self):
        if self.rope is None:
            self.rope = Rope()
        return self.rope

    def _frame(self, climb=None):
        if climb != self.climb_phase:
            self.climb_phase = climb
            self.update()

    def _run(self, steps, on_done):
        """Play [(ms, easing, fn(t))] one after another, then on_done."""
        self._seq, self._seq_done = list(steps), on_done
        self._seq_anim = True  # climbing from here on
        self._seq_next()

    def _seq_next(self):
        if not self._seq:
            self._seq_anim, self.climb_phase, self.step = None, None, None
            for r in (self.rope, getattr(self, "line", None)):
                if r:
                    r.hide()
            self.update()
            self.moved.emit(*self._where())
            cb, self._seq_done = self._seq_done, None
            if cb:
                cb()
            return
        ms, curve, fn = self._seq.pop(0)
        if ms <= 0:
            fn(1.0)
            self._seq_next()
            return
        a = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=ms)
        if curve is not None:
            a.setEasingCurve(curve)
        a.valueChanged.connect(fn)
        a.finished.connect(a.deleteLater)
        a.finished.connect(self._seq_next)
        self._seq_anim = a
        a.start()

    # ----- blinking ------------------------------------------------------------
    def _next_blink(self):
        self._blink.start(int(random.uniform(*BLINK_GAP_S) * 1000))

    def _blink_now(self, again=True):
        if (self.mood in sprite.BLINK_MOODS and not self.climbing and self.step is None
                and self.isVisible()):
            self.blinking = True
            self.update(self._face_rect())
            QTimer.singleShot(BLINK_MS, self._unblink)
            if again and random.random() < 0.18:  # now and then a double blink
                QTimer.singleShot(BLINK_MS + 160, lambda: self._blink_now(False))
        if again:
            self._next_blink()

    def _unblink(self):
        self.blinking = False
        self.update(self._face_rect())

    def _on_jump(self, t):
        # one smooth arc up and down; a little squash at take-off/landing
        self.jump_h = 4 * t * (1 - t)
        self.update()

    def set_thinking(self, on: bool):
        self._thinking = on
        self._set_eye_sweep(on or self._peek)

    def look_around(self, ms=2600):
        """Eyes sweep side to side for a moment (pet mode)."""
        self._peek = True
        self._set_eye_sweep(True)
        QTimer.singleShot(ms, self._end_peek)

    def _end_peek(self):
        self._peek = False
        self._set_eye_sweep(self._thinking)

    def _set_eye_sweep(self, on: bool):
        running = self._think.state() == QVariantAnimation.Running
        if on and not running:
            self._think.start()
        elif not on and running:
            self._think.stop()
            self.look = QPointF()
            self.update(self._face_rect())

    def set_sweat(self, on: bool):
        if on != self.sweat:
            self.sweat = on
            self.update()

    def _on_think(self, t):
        look = QPointF(round(math.sin(t * 2 * math.pi) * 0.8, 1), -0.75)
        if look != self.look:  # quantised: about 16 repaints a cycle, not 60/s
            self.look = look
            self.update(self._face_rect())

    def _on_hover(self, v):
        self.hover_h = v
        self.update()

    def paintEvent(self, _e):
        self.paints += 1
        w, h = self.width(), self.height() - self.headroom
        lift = round(min(1.0, self.jump_h + self.hover_h), 3)
        p = QPainter(self)
        if self.sheet and self._paint_sheet(p, w, h, lift):
            pass
        elif (self._jump.state() == QVariantAnimation.Running
                or self._walk.state() == QVariantAnimation.Running or self.climbing):
            # every jump or walk frame differs, so caching would only add work
            p.translate(0, self.headroom)
            sprite.draw(p, w, h, mood=self.mood, look=self.look, jump=lift, skin=self.skin,
                        sweat=self.sweat, step=self.step, climb=self.climb_phase)
        else:
            # Eye-tracking repaints at up to 30 Hz: blit the cached body and
            # draw only the two eyes on top, instead of every gradient.
            p.drawPixmap(0, 0, self._body(w, h, lift))
            p.translate(0, self.headroom)
            sprite.draw_eyes(p, w, h, mood=self.mood, look=self.look, jump=lift,
                             skin=self.skin, blink=self.blinking)
        p.end()
        if self._stats:
            with open(self._stats, "w") as f:
                f.write(str(self.paints))

    def _paint_sheet(self, p, w, h, lift) -> bool:
        dpr = self.devicePixelRatioF()
        pm = self.sheet.frame(self.mood, self.look.x(), self.look.y(), self.step,
                              self.facing, self.blinking, self.climb_phase,
                              size=(round(w * dpr), round(h * dpr)))
        if pm is None:
            return False
        pm.setDevicePixelRatio(dpr)
        up = lift * h * 0.155  # same rise as the drawn sprite's jump
        p.drawPixmap(QPointF(0, self.headroom - up), pm)  # pre-scaled: a plain copy
        if self.sweat:
            p.translate(0, self.headroom)
            sprite.draw_sweat(p, w, h, jump=lift)
        return True

    def _face_rect(self):
        """Window area the eyes can occupy, with margin for every mood."""
        w, h = self.width(), self.height() - self.headroom
        return QRect(int(w * 0.18), self.headroom, int(w * 0.6), int(h * 0.6))

    def _body(self, w, h, lift):
        """One-entry cache of Boxby without eyes; ~45 KB at default size."""
        dpr = self.devicePixelRatioF()
        key = (w, h, dpr, self.mood, lift, self.skin.body.rgb(), self.sweat)
        if self._cache_key != key:
            pm = QPixmap(int(self.width() * dpr), int(self.height() * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            cp = QPainter(pm)
            cp.translate(0, self.headroom)
            sprite.draw(cp, w, h, mood=self.mood, jump=lift, skin=self.skin, eyes=False,
                        sweat=self.sweat)
            cp.end()
            self._cache, self._cache_key = pm, key
        return self._cache

    # ----- cursor ----------------------------------------------------------
    def _track_cursor(self):
        if (self._dragging or self.mood == "sleeping"
                or self._think.state() == QVariantAnimation.Running):
            return
        c = QCursor.pos()
        if c == getattr(self, "_last_cursor", None):
            self._still = getattr(self, "_still", 0) + 1
            if self._still == STILL_TICKS and self._poll.interval() == POLL_NEAR_MS:
                self._poll.setInterval(POLL_STILL_MS)  # resting nearby: look less often
            return
        self._last_cursor, self._still = c, 0
        r = self.boxby_rect()
        ex, ey = r.center().x(), r.top() + r.height() * 0.35  # eye line
        dx, dy = c.x() - ex, c.y() - ey
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < NEAR_PX:
            self._poll.setInterval(POLL_NEAR_MS)
            k = 1 / max(dist, 60)  # inside 60px the eyes are fully turned
            look = QPointF(max(-1, min(1, dx * k)), max(-1, min(1, dy * k)))
        else:
            self._poll.setInterval(POLL_FAR_MS)
            look = QPointF()
        if (look - self.look).manhattanLength() > LOOK_STEP or (
                look.isNull() and not self.look.isNull()):
            same_frame = self.sheet and self.sheet.name_for(
                self.mood, look.x(), look.y(), None) == self.sheet.name_for(
                self.mood, self.look.x(), self.look.y(), None)
            self.look = look
            if not same_frame:
                self.update(self._face_rect())  # only the eyes changed

    # ----- input -----------------------------------------------------------
    def enterEvent(self, _e):
        self.interacted.emit()
        self._poll.setInterval(POLL_NEAR_MS)  # don't wait up to 1s for the eyes
        self._animate_hover(0.12)
        self._dwell.start()

    def leaveEvent(self, _e):
        self._dwell.stop()
        self._animate_hover(0.0)

    def _animate_hover(self, to):
        self._hover.stop()
        self._hover.setStartValue(self.hover_h)
        self._hover.setEndValue(to)
        self._hover.start()

    def mousePressEvent(self, e):
        self._dwell.stop()  # a click or drag is not a glance
        if self.climbing:
            return  # hands full: no grabbing him off the rope
        if self._walk.state() == QVariantAnimation.Running:
            self._walk.stop()  # grabbed mid-stroll: stop where he is
            self.step, self.jump_h = None, 0.0
            self.update()
        if e.button() == Qt.LeftButton:
            self._press = (e.globalPosition().toPoint(), self.x())
            self._dragging = False

    def mouseMoveEvent(self, e):
        if not self._press:
            return
        start, x0 = self._press
        d = e.globalPosition().toPoint() - start
        if not self._dragging and abs(d.x()) + abs(d.y()) > DRAG_PX:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
        if self._dragging:
            self._move_center(x0 + d.x() + self.width() / 2)

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or not self._press:
            return
        self.interacted.emit()
        if self._dragging:
            self.unsetCursor()
            self.moved.emit(*self._where())
        else:
            self.clicked.emit()
        self._press, self._dragging = None, False

    def contextMenuEvent(self, e):
        m = QMenu(self)
        for label, fn in self.menu_items:
            m.addAction(label() if callable(label) else label, fn)
        if self.menu_items:
            m.addSeparator()
        moods = m.addMenu("Mood")
        for mood in sprite.MOODS:
            a = QAction(mood.capitalize(), moods)
            a.triggered.connect(lambda _=False, md=mood: self.mood_requested.emit(md))
            moods.addAction(a)
        m.addSeparator()
        if self._rows["top"] and not self.climbing:
            if self.level == "bottom":
                m.addAction("Grapple up to the top screen", lambda: self.climb(True))
            else:
                m.addAction("Climb down", lambda: self.climb(False))
        elif not self.climbing:
            m.addAction("Swing across the screen", lambda: self.swing_across())
        m.addAction("Back home" if self.home in ("left", "right") else "Back to centre",
                    lambda: None if self.climbing else (
            self.dock(), self.moved.emit(*self._where())))
        m.addAction("Quit Boxby", QGuiApplication.quit)
        m.exec(e.globalPos())

    def _where(self):
        cx = self.x() + self.width() / 2
        name, geo, _ = next((s for s in self._row if s[1].left() <= cx <= s[1].right() + 1),
                            self._row[0])
        return name, cx - geo.left()


def _colour(value):
    from PySide6.QtGui import QColor
    c = QColor(value or "#e8590c")
    return c if c.isValid() else QColor("#e8590c")
