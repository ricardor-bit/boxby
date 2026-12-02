"""Build Boxby in Blender and render his sprite sheet.

    blender -b --factory-startup -P skins/blender/build_boxby.py -- OUT_DIR [--quick]

Renders, with a transparent background and a soft contact shadow:
  <mood>_<lx><ly>.png        every mood except sleeping, eyes looking in a
                             3x3 grid (lx: l c r, ly: u m d)
  <mood>_blink_<lx><ly>.png  the same with the eyes shut, for blinking
                             (moods whose eyes are open)
  sleeping.png               eyes closed
  <mood>_walk<d><n>.png      idle and happy, d = l or r (eyes lead the way),
                             eight phases of a trot: diagonal pairs swing
                             from the hip, the foot lifts on the way forward,
                             the body bobs twice a stride
  climb<n>.png               hanging from the grapple rope, four phases, no
                             ground shadow; the manifest records where the
                             rope hand is in each frame
  manifest.json              sizes and the frame list, read by boxby/skin.py

Legs: four, one at each corner (front pair flush with the face, back pair
behind them at the same x), mirrored about the body's centre.

Units are the 2D sprite's design units / 10, so both skins line up:
x is right, y is depth (back is +), z is up, feet on z = 0.
"""
import json
import math
import sys
from pathlib import Path

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
OUT = Path(argv[0] if argv else "skins/blender/frames").resolve()
QUICK = "--quick" in argv
W, H = 224, 164          # 2x the 112 x 82 sprite area, for crisp HiDPI
DEPTH = 3.0
MOODS = ("idle", "happy", "thinking", "alert", "angry")
BLINK_MOODS = ("idle", "thinking", "alert", "angry")  # happy ^ ^ is shut already
WALK_PHASES = 8
CLIMB_PHASES = 4
LEG_W, LEG_D, LEG_H = 1.5, 1.4, 2.2   # chunky square-section blocks, crisp edges
ARM_L, ARM_T = 2.3, 1.3                # arm length, and its square cross-section
IDLE_ARM = 12                          # degrees, + raises: a little up and out at rest
LEG_X = (0.6, 10 - 0.6 - LEG_W)  # mirrored: the same inset from each side
LOOK_X = {"l": -1, "c": 0, "r": 1}
LOOK_Y = {"u": -1, "m": 0, "d": 1}

ORANGE, INK, HEADSET = "#e8590c", "#1a1414", "#26242c"


# ----- scene -------------------------------------------------------------------
def srgb(hexstr):
    h = hexstr.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return (*lin, 1.0)


def material(name, colour, rough, spec=0.5, coat=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = srgb(colour)
    b.inputs["Roughness"].default_value = rough
    for key in ("Specular IOR Level", "Specular"):
        if key in b.inputs:
            b.inputs[key].default_value = spec
            break
    if coat and "Coat Weight" in b.inputs:
        b.inputs["Coat Weight"].default_value = coat
    return m


def box(name, x0, x1, y0, y1, z0, z1, mat, bevel=0.12, parent=None):
    bpy.ops.mesh.primitive_cube_add(size=1)
    o = bpy.context.object
    o.name = name
    o.scale = (x1 - x0, y1 - y0, z1 - z0)
    o.location = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        m = o.modifiers.new("bevel", "BEVEL")
        m.width, m.segments, m.limit_method = bevel, 4, "ANGLE"
    o.data.materials.append(mat)
    for poly in o.data.polygons:
        poly.use_smooth = True
    if parent:
        o.parent = parent
    return o


def curve(name, pts, radius, mat):
    """A round tube through bezier points [(co, handle_left, handle_right)]."""
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth, cu.bevel_resolution = radius, 6
    sp = cu.splines.new("BEZIER")
    sp.bezier_points.add(len(pts) - 1)
    for bp, (co, hl, hr) in zip(sp.bezier_points, pts):
        bp.co, bp.handle_left, bp.handle_right = co, hl, hr
    sp.use_endpoint_u = True
    o = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(o)
    cu.materials.append(mat)
    cu.use_fill_caps = True
    return o


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.device = "CPU"
    s.cycles.samples = 16 if QUICK else 64
    s.cycles.use_denoising = True
    s.render.film_transparent = True
    s.render.resolution_x, s.render.resolution_y = W, H
    s.render.resolution_percentage = 100
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGBA"
    s.view_settings.view_transform = "Standard"
    s.view_settings.look = "None"
    world = bpy.data.worlds.new("world")
    s.world = world
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.55, 0.58, 0.65, 1)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.45
    return s


# ----- Boxby ---------------------------------------------------------------------
def build():
    orange = material("orange", ORANGE, 0.42, coat=0.15)
    ink = material("ink", INK, 0.18, spec=0.7)
    headset = material("headset", HEADSET, 0.32)
    mic_mat = material("mic", "#3a3843", 0.25)

    torso = bpy.data.objects.new("torso", None)  # everything but the legs bobs
    bpy.context.collection.objects.link(torso)
    body = box("body", 0, 10, 0, DEPTH, 1.6, 7.4, orange, bevel=0.28)
    # one leg at each corner; each hangs from a hip pivot so it can swing.
    # key: (side, end) with side l/r, end f(ront)/b(ack)
    legs = {}
    for side, x in zip("lr", LEG_X):
        for end, y in (("f", 0.08), ("b", DEPTH - LEG_D - 0.1)):
            hip = bpy.data.objects.new(f"hip_{side}{end}", None)
            bpy.context.collection.objects.link(hip)
            hip.location = (x + LEG_W / 2, y + LEG_D / 2, LEG_H)
            leg = box(f"leg_{side}{end}", -LEG_W / 2, LEG_W / 2, -LEG_D / 2, LEG_D / 2,
                      -LEG_H, 0.25, orange, bevel=0.06)
            leg.parent = hip
            hip.parent = torso
            hip["base"] = tuple(hip.location)
            legs[side + end] = hip

    arms = {}
    for side in (-1, 1):
        pivot = bpy.data.objects.new(f"arm_pivot{side}", None)
        bpy.context.collection.objects.link(pivot)
        # a solid block coming out of the side, forward of the headset cup
        pivot.location = (0.2 if side < 0 else 9.8, 0.85, 3.55)
        x0, x1 = (-ARM_L, 0.3) if side < 0 else (-0.3, ARM_L)
        a = box(f"arm{side}", x0, x1, -ARM_T / 2, ARM_T / 2, -ARM_T / 2, ARM_T / 2,
                orange, bevel=0.07)
        a.parent = pivot
        arms[side] = pivot

    # headset: band over the top, two cups on the sides, a mic boom
    mid = DEPTH * 0.5
    curve("band", [((-0.55, mid, 6.4), (-0.6, mid, 5.6), (-0.5, mid, 8.2)),
                   ((5.0, mid, 9.35), (1.4, mid, 9.35), (8.6, mid, 9.35)),
                   ((10.55, mid, 6.4), (10.5, mid, 8.2), (10.6, mid, 5.6))], 0.24, headset)
    for side, x in ((-1, -0.45), (1, 10.45)):
        bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=1.25, depth=1.0,
                                            location=(x, mid, 5.3),
                                            rotation=(0, math.pi / 2, 0))
        cup = bpy.context.object
        cup.name = f"cup{side}"
        cup.scale = (1, 0.72, 1)
        m = cup.modifiers.new("bevel", "BEVEL")
        m.width, m.segments = 0.25, 5
        cup.data.materials.append(headset)
        for poly in cup.data.polygons:
            poly.use_smooth = True
    curve("boom", [((-0.7, 0.6, 4.4), (-0.7, 1.0, 4.9), (-0.6, 0.0, 3.8)),
                   ((2.3, -0.35, 3.3), (1.2, -0.35, 3.25), (2.6, -0.35, 3.3))], 0.1, headset)
    mic = box("mic", 2.2, 3.1, -0.65, -0.1, 3.05, 3.6, mic_mat, bevel=0.2)

    eyes = build_eyes(ink)
    for o in bpy.context.collection.objects:
        if o.parent is None and o is not torso and o.type in {"MESH", "CURVE", "EMPTY"}:
            o.parent = torso
    hand = bpy.data.objects.new("rope_hand", None)  # tip of the right arm
    bpy.context.collection.objects.link(hand)
    hand.parent = arms[1]
    hand.location = (ARM_L + 0.05, -0.3, 0)
    return {"body": body, "legs": legs, "arms": arms, "eyes": eyes, "mic": mic,
            "torso": torso, "hand": hand}


def eye_box(name, cx, cz, w, h, ink, angle=0.0):
    o = box(name, cx - w / 2, cx + w / 2, -0.12, 0.02, cz - h / 2, cz + h / 2, ink, bevel=0.05)
    o.rotation_euler = (0, math.radians(angle), 0)
    return o


def build_eyes(ink):
    """One empty per mood holding its eye pieces; the empty moves to look."""
    eyes = {}
    for mood in MOODS + ("sleeping",):
        holder = bpy.data.objects.new(f"eyes_{mood}", None)
        bpy.context.collection.objects.link(holder)
        parts = []
        for cx in (3.1, 6.9):
            if mood == "idle":
                parts.append(eye_box("e", cx, 5.2, 0.8, 1.6, ink))
            elif mood == "alert":
                parts.append(eye_box("e", cx, 5.3, 0.85, 2.05, ink))
            elif mood == "thinking":
                parts.append(eye_box("e", cx + 0.15, 5.65, 0.8, 1.3, ink))
            elif mood == "sleeping":
                parts.append(eye_box("e", cx, 4.6, 1.0, 0.24, ink))
            elif mood == "happy":  # ^ ^ made of two strokes
                for sx, ang in ((-0.24, -50), (0.24, 50)):
                    parts.append(eye_box("e", cx + sx, 5.1, 0.72, 0.26, ink, angle=ang))
            elif mood == "angry":  # brows slant down to the middle
                tilt = -32 if cx < 5 else 32
                parts.append(eye_box("brow", cx, 6.0, 1.4, 0.55, ink, angle=tilt))
                parts.append(eye_box("e", cx, 4.6, 0.65, 1.3, ink, angle=tilt / 3))
        for part in parts:
            part.parent = holder
        eyes[mood] = holder
    return eyes


def lights_and_camera():
    def area(name, loc, energy, size, colour=(1, 1, 1)):
        d = bpy.data.lights.new(name, "AREA")
        d.energy, d.size, d.color = energy, size, colour
        o = bpy.data.objects.new(name, d)
        bpy.context.collection.objects.link(o)
        o.location = loc
        t = o.constraints.new("TRACK_TO")
        t.target = target
        return o

    target = bpy.data.objects.new("target", None)
    bpy.context.collection.objects.link(target)
    target.location = (5.0, DEPTH / 2, 4.3)
    area("key", (-6, -14, 16), 2600, 9, (1.0, 0.97, 0.92))
    area("fill", (18, -12, 6), 700, 10, (0.85, 0.9, 1.0))
    area("rim", (8, 14, 12), 1200, 6)

    bpy.ops.mesh.primitive_plane_add(size=60, location=(5, DEPTH / 2, 0))
    ground = bpy.context.object
    ground.is_shadow_catcher = True

    cam_data = bpy.data.cameras.new("cam")
    cam_data.type = "ORTHO"
    cam_data.ortho_scale = 15.2
    cam = bpy.data.objects.new("cam", cam_data)
    bpy.context.collection.objects.link(cam)
    yaw, pitch, dist = math.radians(-20), math.radians(16), 40
    cam.location = (target.location.x - dist * math.sin(-yaw) * math.cos(pitch) * -1,
                    target.location.y - dist * math.cos(yaw) * math.cos(pitch),
                    target.location.z + dist * math.sin(pitch))
    t = cam.constraints.new("TRACK_TO")
    t.target = target
    bpy.context.scene.camera = cam
    cam_data.shift_y = -0.02


# ----- posing and rendering -------------------------------------------------------
def pose(rig, mood, look=(0, 0), step=None, facing=0, blink=False, climb=None):
    """step: 0..1 of a walking stride (facing -1 left, 1 right).
    climb: 0..1 of the hanging-from-the-rope kick cycle."""
    for name, holder in rig["eyes"].items():
        on = name == mood
        holder.location = (look[0] * 0.35, 0, -look[1] * 0.3) if on else (0, 0, 0)
        for child in holder.children:
            child.hide_render = not on
            shut = blink and not child.name.startswith("brow")
            child.scale = (1.1, 1, 0.13) if shut else (1, 1, 1)
    raise_ = 38 if mood in ("happy", "alert") else IDLE_ARM  # + raises (rig convention)
    arm = {-1: raise_, 1: raise_}
    reach = 1.0
    torso_z = 0.0
    swing = {k: 0.0 for k in rig["legs"]}
    lift = {k: 0.0 for k in rig["legs"]}
    if step is not None:
        # trot: front-left + back-right together, then the other pair
        for k in rig["legs"]:
            ph = 2 * math.pi * (step + (0.0 if k in ("lf", "rb") else 0.5))
            swing[k] = math.sin(ph)                    # + = foot ahead
            lift[k] = max(0.0, math.cos(ph)) * 0.45    # up while moving forward
        torso_z = 0.12 * abs(math.cos(2 * math.pi * step))
        arm = {-1: raise_ + 12 * math.sin(2 * math.pi * step),
               1: raise_ - 12 * math.sin(2 * math.pi * step)}
    if climb is not None:
        # right hand up on the rope, left arm reaching, legs kicking loosely
        ph = 2 * math.pi * climb
        arm = {1: 68, -1: 55 + 20 * math.sin(ph)}  # + raises (rig convention)
        reach = 2.1  # the rope arm stretches clear of the headset cup
        for k in rig["legs"]:
            swing[k] = 0.55 * math.sin(ph + (0 if k[0] == "l" else math.pi))
    rig["torso"].location.z = torso_z
    for side, pivot in rig["arms"].items():
        pivot.rotation_euler = (0, math.radians(-side * arm[side]), 0)
        pivot.scale = (reach if side == 1 else 1.0, 1, 1)
    for k, hip in rig["legs"].items():
        bx, by, bz = hip["base"]
        hip.location = (bx, by, bz + lift[k])
        # rotate about y: a positive angle swings the foot towards -x
        hip.rotation_euler = (0, math.radians(-26 * swing[k] * (facing or 1)), 0)


def render(path):
    bpy.context.scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def hand_on_frame(rig):
    """Where the rope hand lands in the frame, 0..1 from the top-left."""
    from bpy_extras.object_utils import world_to_camera_view
    bpy.context.view_layer.update()
    s = bpy.context.scene
    co = world_to_camera_view(s, s.camera, rig["hand"].matrix_world.translation)
    return [round(co.x, 4), round(1 - co.y, 4)]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    reset()
    rig = build()
    lights_and_camera()
    ground = bpy.data.objects["Plane"]
    only = set(argv[1].split(",")) if len(argv) > 1 and not argv[1].startswith("--") else None
    frames, hands = [], {}

    def shot(name, **kw):
        frames.append(name)
        if only and not any(name.startswith(o) for o in only):
            return
        pose(rig, **kw)
        render(OUT / name)

    for mood in MOODS:
        for lx, vx in LOOK_X.items():
            for ly, vy in LOOK_Y.items():
                shot(f"{mood}_{lx}{ly}.png", mood=mood, look=(vx, vy))
                if mood in BLINK_MOODS:
                    shot(f"{mood}_blink_{lx}{ly}.png", mood=mood, look=(vx, vy), blink=True)
    shot("sleeping.png", mood="sleeping")
    for mood in ("idle", "happy"):
        for d, facing in (("l", -1), ("r", 1)):
            for n in range(WALK_PHASES):
                shot(f"{mood}_walk{d}{n}.png", mood=mood, look=(facing * 0.9, 0),
                     step=n / WALK_PHASES, facing=facing)
    ground.hide_render = True  # in the air: no shadow on the floor
    for n in range(CLIMB_PHASES):
        name = f"climb{n}.png"
        shot(name, mood="alert", look=(0.4, -1), climb=n / CLIMB_PHASES)
        hands[name] = hand_on_frame(rig)
    ground.hide_render = False
    (OUT / "manifest.json").write_text(json.dumps({
        "size": [W, H], "moods": list(MOODS) + ["sleeping"],
        "look": {"x": LOOK_X, "y": LOOK_Y}, "walk_moods": ["idle", "happy"],
        "walk_phases": WALK_PHASES, "walk_dirs": True,
        "blink_moods": list(BLINK_MOODS), "climb_phases": CLIMB_PHASES,
        "rope_hand": hands, "frames": frames}, indent=1))
    print(f"rendered {len(frames)} frames to {OUT}")


main()
