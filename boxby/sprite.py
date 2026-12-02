"""Boxby's look: an orange block with a headset, drawn with QPainter.

Drawn in a 100-unit design space (front face 100 x 58) as a block seen from
slightly above and to the left: visible top and right side faces, gradient
shading and a contact shadow. Every shade derives from one body colour, so
recolouring (personality settings) keeps the 3D look.
Pure drawing: no timers, no state beyond what the caller passes in.
"""
import math
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPolygonF, QRadialGradient)

MOODS = ("idle", "happy", "thinking", "alert", "angry", "sleeping")

DX, DY = 9.0, -6.0          # depth vector: how far the back edge sits
GROUND = 74.0               # y where the feet touch down
X_MIN, X_MAX = -17.0, 127.0
Y_MIN, Y_MAX = -24.0, 79.0


@dataclass
class Skin:
    body: QColor = field(default_factory=lambda: QColor("#e8590c"))
    ink: QColor = field(default_factory=lambda: QColor("#1a1414"))
    headset: QColor = field(default_factory=lambda: QColor("#26242c"))

    @property
    def top(self): return self.body.lighter(122)

    @property
    def side(self): return self.body.darker(135)

    @property
    def low(self): return self.body.darker(112)


def draw(p: QPainter, w: float, h: float, *, mood: str = "idle",
         look: QPointF = QPointF(0, 0), jump: float = 0.0,
         skin: Skin | None = None, eyes: bool = True, sweat: bool = False,
         step: float | None = None, blink: bool = False,
         climb: float | None = None) -> None:
    """Draw Boxby filling a w x h box, standing on the box's bottom edge.

    look: eye offset in -1..1 on each axis (where the cursor is).
    jump: 0..1 lift for the tap-to-jump animation.
    eyes: False draws everything but the eyes (the cacheable part); the
          eyes never overlap the headset, so they can go on top later.
    sweat: two drops on the brow, shown while the machine is under load.
    step: 0..1 phase of a walking stride, None when standing still.
    blink: eyes shut for a moment (moods with open eyes).
    climb: 0..1 phase of hanging from the grapple rope, None otherwise.
    """
    skin = skin or Skin()
    p.save()
    _enter(p, w, h, jump, shadow=climb is None)
    _legs(p, skin, jump, step, climb)
    _arm(p, skin, mood, -1, climb)
    _block(p, skin)
    _arm(p, skin, mood, 1, climb)
    if eyes:
        _eyes(p, skin, mood, look, blink)
    _headset(p, skin)
    if sweat:
        _sweat(p)
    p.restore()


def draw_sweat(p: QPainter, w: float, h: float, jump: float = 0.0) -> None:
    """Only the sweat drops, for skins drawn from images."""
    p.save()
    _enter(p, w, h, jump, shadow=False)
    _sweat(p)
    p.restore()


def _sweat(p):
    for x, y, r in ((80.0, 4.0, 3.6), (89.0, 15.0, 2.8)):
        drop = QPainterPath()
        drop.moveTo(x, y - r * 2.1)                       # pointed top
        drop.cubicTo(x + r * 0.4, y - r, x + r, y - r * 0.2, x + r, y + r * 0.25)
        drop.arcTo(QRectF(x - r, y - r * 0.75, 2 * r, 2 * r), 0, -180)
        drop.cubicTo(x - r, y - r * 0.2, x - r * 0.4, y - r, x, y - r * 2.1)
        g = QLinearGradient(x - r, y - r, x + r, y + r)
        g.setColorAt(0, QColor("#bfeaff"))
        g.setColorAt(1, QColor("#3aa0e0"))
        p.setPen(QPen(QColor("#1f6fa8"), 0.7))
        p.setBrush(g)
        p.drawPath(drop)


def draw_eyes(p: QPainter, w: float, h: float, *, mood: str = "idle",
              look: QPointF = QPointF(0, 0), jump: float = 0.0,
              skin: Skin | None = None, blink: bool = False) -> None:
    """Only the eyes, in the same place draw() would put them."""
    p.save()
    _enter(p, w, h, jump, shadow=False)
    _eyes(p, skin or Skin(), mood, look, blink)
    p.restore()


def _enter(p, w, h, jump, shadow):
    """Set up the design-space transform (and draw the ground shadow)."""
    p.setRenderHint(QPainter.Antialiasing)
    s = min(w / (X_MAX - X_MIN), h / (Y_MAX - Y_MIN))
    p.translate(w / 2, h)
    p.scale(s, s)
    p.translate(-(X_MIN + X_MAX) / 2, -Y_MAX)
    p.setPen(Qt.NoPen)
    if shadow:
        _shadow(p, jump)
    p.translate(0, -jump * 16)


def _shadow(p, jump):
    k = 1 - 0.45 * jump  # shadow shrinks and fades as Boxby lifts off
    cx, cy, rx = 54, GROUND + 1, 62 * k
    g = QRadialGradient(QPointF(cx, cy), rx)
    g.setColorAt(0, QColor(0, 0, 0, int(95 * k)))
    g.setColorAt(1, QColor(0, 0, 0, 0))
    p.save()
    p.translate(cx, cy)
    p.scale(1, 0.09)
    p.translate(-cx, -cy)
    p.setBrush(g)
    p.drawEllipse(QPointF(cx, cy), rx, rx)
    p.restore()


def _face(p, pts, c0, c1, a, b):
    g = QLinearGradient(a, b)
    g.setColorAt(0, c0)
    g.setColorAt(1, c1)
    p.setBrush(g)
    p.drawPolygon(QPolygonF([QPointF(*xy) for xy in pts]))


def _block(p, skin):
    # right side face
    _face(p, [(100, 0), (100 + DX, DY), (100 + DX, 58 + DY), (100, 58)],
          skin.side.lighter(110), skin.side.darker(115),
          QPointF(100, 0), QPointF(100, 58))
    # top face
    _face(p, [(0, 0), (DX, DY), (100 + DX, DY), (100, 0)],
          skin.top.lighter(106), skin.top,
          QPointF(0, DY), QPointF(100, 0))
    # front face: light from above, darker towards the feet
    g = QLinearGradient(0, 0, 0, 58)
    g.setColorAt(0, skin.body.lighter(110))
    g.setColorAt(0.75, skin.body)
    g.setColorAt(1, skin.low)
    p.setBrush(g)
    p.drawRoundedRect(QRectF(0, 0, 100, 58), 1.6, 1.6)
    # bevel highlight on the top-front edge
    p.setPen(QPen(QColor(255, 255, 255, 70), 0.9))
    p.drawLine(QPointF(1.5, 0.6), QPointF(99, 0.6))
    p.setPen(QPen(QColor(255, 255, 255, 40), 0.7))
    p.drawLine(QPointF(100.4, 1), QPointF(100.4, 56))
    p.setPen(Qt.NoPen)


FRONT_LEGS = (6, 81)        # one at each front corner: 6 in from either side
BACK_LEGS = (11, 86)        # the back pair, behind them (shifted by the depth)
LEG_W = 13


def _legs(p, skin, jump, step=None, climb=None):
    tuck = jump * 6
    # walking: diagonal pairs (front-left + back-right, then the other two)
    # lift in turn, like a trotting table; climbing: they dangle and kick
    swing = math.sin(step * 2 * math.pi) if step is not None else 0.0
    lift = {6: max(0.0, swing) * 5, 86: max(0.0, swing) * 5,
            81: max(0.0, -swing) * 5, 11: max(0.0, -swing) * 5}
    if climb is not None:
        k = math.sin(climb * 2 * math.pi) * 3
        lift = {6: k, 11: k, 81: -k, 86: -k}
    # back pair first, peeking out behind the front pair
    for x in BACK_LEGS:
        h = GROUND - 52 - tuck - lift[x] - 4
        _face(p, [(x, 48), (x + 12, 48), (x + 12, 48 + h), (x, 48 + h)],
              skin.side, skin.side.darker(120), QPointF(0, 48), QPointF(0, 70))
    for x in FRONT_LEGS:
        h = GROUND - 52 - tuck - lift[x]
        _face(p, [(x + LEG_W, 52), (x + LEG_W + 3, 50), (x + LEG_W + 3, 52 + h - 2),
                  (x + LEG_W, 52 + h)],
              skin.side, skin.side.darker(125), QPointF(0, 52), QPointF(0, 74))
        g = QLinearGradient(0, 52, 0, 52 + h)
        g.setColorAt(0, skin.low.darker(108))
        g.setColorAt(0.25, skin.body)
        g.setColorAt(1, skin.low)
        p.setBrush(g)
        p.drawRoundedRect(QRectF(x, 52, LEG_W, h), 1.2, 1.2)


def _arm(p, skin, mood, side, climb=None):
    raise_ = -35 if mood in ("happy", "alert") else 25
    if climb is not None:
        raise_ = -72 if side > 0 else -40  # rope hand up, the other reaching
    p.save()
    p.translate(2 if side < 0 else 100 + DX / 2, 36 + (DY / 2 if side > 0 else 0))
    p.rotate(side * raise_)
    r = QRectF(-15 if side < 0 else 0, -5, 15, 10)
    g = QLinearGradient(r.topLeft(), r.bottomLeft())
    base = skin.body if side < 0 else skin.side.lighter(115)
    g.setColorAt(0, base.lighter(112))
    g.setColorAt(1, base.darker(118))
    p.setBrush(g)
    p.drawRoundedRect(r, 1.8, 1.8)
    p.restore()


BLINK_MOODS = ("idle", "thinking", "alert", "angry")


def _eyes(p, skin, mood, look, blink=False):
    dx, dy = look.x() * 3.5, look.y() * 3.0
    p.setBrush(skin.ink)
    shut = blink and mood in BLINK_MOODS
    for cx in (31, 69):
        x, y = cx - 4 + dx, 14 + dy
        if shut:  # a closed lid: a short bar where the eye's middle was
            p.drawRoundedRect(QRectF(x - 0.5, y + 7, 9, 2.2), 1, 1)
        elif mood == "sleeping":
            p.drawRoundedRect(QRectF(x - 1, 27, 10, 2.4), 1, 1)
        elif mood == "happy":
            p.setPen(QPen(skin.ink, 2.6, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
            path = QPainterPath(QPointF(x - 1, 26))
            path.lineTo(x + 4, 20)
            path.lineTo(x + 9, 26)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.setPen(Qt.NoPen)
            p.setBrush(skin.ink)
        elif mood == "angry":
            # brows slant down towards the middle, short eyes tucked under
            tilt = 32 if cx < 50 else -32
            for rect, angle, yy in ((QRectF(-7, -2.75, 14, 5.5), tilt, 14),
                                    (QRectF(-3.25, -6.5, 6.5, 13), tilt / 3, 28)):
                p.save()
                p.translate(cx + dx, yy + dy)
                p.rotate(angle)
                p.drawRect(rect)
                p.restore()
        elif mood == "alert":
            p.drawRect(QRectF(x, y - 3, 8, 20))
        elif mood == "thinking":
            p.drawRect(QRectF(x + 1.5, 11, 8, 13))
        else:
            p.drawRect(QRectF(x, y, 8, 16))


def _cup(p, skin, rect):
    g = QRadialGradient(rect.center() + QPointF(-2, -5), rect.height() * 0.75)
    g.setColorAt(0, skin.headset.lighter(185))
    g.setColorAt(0.45, skin.headset.lighter(120))
    g.setColorAt(1, skin.headset.darker(130))
    p.setBrush(g)
    p.drawRoundedRect(rect, 5.5, 5.5)


def _headset(p, skin):
    # band arcs over the top face, from the left cup to the right cup
    p.setBrush(Qt.NoBrush)
    for width, colour in ((4.6, skin.headset.darker(140)), (3.4, skin.headset.lighter(150))):
        p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap))
        band = QPainterPath(QPointF(-3, 10))
        band.cubicTo(-2, -22, 108, -26, 105, 6)
        p.drawPath(band)
    # mic boom from the left cup towards the mouth
    p.setPen(QPen(skin.headset, 1.8, Qt.SolidLine, Qt.RoundCap))
    boom = QPainterPath(QPointF(-1, 30))
    boom.cubicTo(4, 40, 12, 42, 24, 41)
    p.drawPath(boom)
    p.setPen(Qt.NoPen)
    mic = QRectF(22, 38, 9, 5.5)
    g = QRadialGradient(mic.center() + QPointF(-1.5, -1.2), 5)
    g.setColorAt(0, skin.headset.lighter(200))
    g.setColorAt(1, skin.headset.darker(120))
    p.setBrush(g)
    p.drawRoundedRect(mic, 2.75, 2.75)
    # right cup sits on the side face (further back), left one in front
    _cup(p, skin, QRectF(100 + DX / 2 - 3, 4, 11, 23))
    _cup(p, skin, QRectF(-9, 6, 12, 25))
