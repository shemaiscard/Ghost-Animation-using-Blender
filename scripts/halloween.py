"""
halloween.py - build the one-minute Halloween film on the base scene in Ghost.blend.

    blender -b Ghost.blend --factory-startup -P scripts/halloween.py -- [--engine EEVEE|CYCLES]
            [--smoke-res N] [--face holes|glow] [--out PATH]

The base scene is the hall, the sheet and its colliders. This script builds everything else: arched windows with moonlight,
jack-o'-lanterns, candles, cobwebs, a moon with bare branches and bats outside, ground mist,
a smoke simulation that pours off the ghost's hem, five camera shots and the lighting cues.

It can be run again on its own output. Everything it adds lives in the HALLOWEEN collection,
which is deleted and rebuilt on each run, and every setting it changes on a base object is set
to an absolute value, so a second run gives the same file as the first.

All timing comes from scripts/timing.json, which scripts/make_audio.py reads too.
After this script: scripts/bake_cloth.py, then scripts/bake_smoke.py, then scripts/render.sh.
"""
import bpy, bmesh, sys, os, json, math, random
from mathutils import Vector, Matrix, Euler

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "timing.json")) as fh:
    TM = json.load(fh)

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def arg(name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


ENGINE = arg("--engine", "EEVEE").upper()
SMOKE_RES = int(arg("--smoke-res", "96"))
FACE = arg("--face", "holes")
OUT = arg("--out", None)

sc = bpy.context.scene
D = bpy.data
FPS = TM["fps"]
SETTLE = TM["settle"][1]
FS, FE = TM["film"]
SHOT = TM["shots"]
GH = TM["ghost"]
RNG = random.Random(1031)


def log(msg):
    print("  [halloween] " + msg, flush=True)


# ============================================================ 0. reset what a previous run added
HW = "HALLOWEEN"


def reset():
    col = D.collections.get(HW)
    if col:
        for ob in list(col.all_objects):
            D.objects.remove(ob, do_unlink=True)
        for ch in list(col.children_recursive):
            D.collections.remove(ch)
        D.collections.remove(col)
    # datablocks this script names HW_* would otherwise come back as HW_x.001 on a rerun
    for coll in (D.meshes, D.curves, D.materials, D.lights, D.cameras, D.textures, D.node_groups, D.actions):
        for idb in list(coll):
            if idb.name.startswith("HW_") and idb.users == 0:
                coll.remove(idb)
    col = D.collections.new(HW)
    sc.collection.children.link(col)
    return col


COL = reset()


def sub(name):
    c = D.collections.new("HW_" + name)
    COL.children.link(c)
    return c


def link(ob, coll):
    coll.objects.link(ob)
    return ob


# ============================================================ helpers: materials
def new_mat(name):
    m = D.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (600, 0)
    return m, nt, out


def principled(name, color, rough=0.5, emit=None, estr=0.0, sss=0.0, sss_radius=(1.0, 0.3, 0.1), alpha=1.0):
    m, nt, out = new_mat(name)
    p = nt.nodes.new("ShaderNodeBsdfPrincipled")
    p.inputs["Base Color"].default_value = (*color, 1.0)
    p.inputs["Roughness"].default_value = rough
    if emit is not None:
        p.inputs["Emission Color"].default_value = (*emit, 1.0)
        p.inputs["Emission Strength"].default_value = estr
    if sss:
        p.inputs["Subsurface Weight"].default_value = sss
        p.inputs["Subsurface Radius"].default_value = sss_radius
    if alpha < 1.0:
        p.inputs["Alpha"].default_value = alpha
    nt.links.new(p.outputs[0], out.inputs["Surface"])
    return m


def obj_attr(nt, name, loc=(-600, 0)):
    """Attribute node reading a custom property of the object being shaded."""
    a = nt.nodes.new("ShaderNodeAttribute")
    a.attribute_type = "OBJECT"
    a.attribute_name = name
    a.location = loc
    return a


def math_node(nt, op, a=None, b=None, loc=(0, 0)):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.location = loc
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            nt.links.new(v, n.inputs[i])
    return n


def flicker_emission(name, base, emit, strength, rough=0.7):
    """Principled with its emission scaled by the object's animated 'flicker' property, so one
    material can sit on many lanterns and candles that each flicker on their own."""
    m, nt, out = new_mat(name)
    p = nt.nodes.new("ShaderNodeBsdfPrincipled")
    p.inputs["Base Color"].default_value = (*base, 1.0)
    p.inputs["Roughness"].default_value = rough
    p.inputs["Emission Color"].default_value = (*emit, 1.0)
    fl = obj_attr(nt, "flicker", (-500, -200))
    mul = math_node(nt, "MULTIPLY", fl.outputs["Fac"], strength, (-250, -200))
    nt.links.new(mul.outputs[0], p.inputs["Emission Strength"])
    nt.links.new(p.outputs[0], out.inputs["Surface"])
    return m


# ============================================================ helpers: animation
def key(idb, path, frame, value, index=-1):
    if index >= 0:
        getattr(idb, path)[index] = value
    else:
        setattr(idb, path, value) if not path.startswith("[") else idb.__setitem__(path[2:-2], value)
    idb.keyframe_insert(path if not path.startswith("[") else path, frame=frame, index=index)


def prop_key(ob, prop, frame, value):
    ob[prop] = value
    ob.keyframe_insert(f'["{prop}"]', frame=frame)


def fcurve(idb, path, index=0):
    ad = idb.animation_data
    if not ad or not ad.action:
        return None
    return ad.action.fcurves.find(path, index=index)


def add_noise(fc, scale, strength, phase, start=None, end=None, blend=0):
    n = fc.modifiers.new("NOISE")
    n.scale = scale
    n.strength = strength
    n.phase = phase
    n.depth = 1
    if start is not None:
        n.use_restricted_range = True
        n.frame_start = start
        n.frame_end = end
        n.blend_in = blend
        n.blend_out = blend
    return n


def linear_keys(idb):
    ad = idb.animation_data
    if ad and ad.action:
        for fc in ad.action.fcurves:
            for k in fc.keyframe_points:
                k.interpolation = "LINEAR"


# ============================================================ props: jack-o'-lanterns
FACES = {
    "triangle": {
        "eyes": [[(-0.47, 0.12), (-0.17, 0.12), (-0.30, 0.40)], [(0.17, 0.12), (0.47, 0.12), (0.30, 0.40)]],
        "nose": [(-0.08, -0.03), (0.08, -0.03), (0.0, 0.10)],
    },
    "slant": {
        "eyes": [[(-0.50, 0.30), (-0.16, 0.16), (-0.22, 0.34)], [(0.16, 0.16), (0.50, 0.30), (0.22, 0.34)]],
        "nose": [(-0.07, -0.02), (0.07, -0.02), (0.0, 0.09)],
    },
}
MOUTH = [(-0.56, -0.10), (-0.36, -0.21), (-0.26, -0.14), (-0.15, -0.24), (0.0, -0.16), (0.15, -0.24),
         (0.26, -0.14), (0.36, -0.21), (0.56, -0.10), (0.42, -0.36), (0.22, -0.45), (0.11, -0.36),
         (0.0, -0.46), (-0.11, -0.36), (-0.22, -0.45), (-0.42, -0.36)]


def prism_mesh(name, polys, y0=-1.6, y1=-0.35):
    """Extrude 2D polygons (x, z) along -y: the cutters for the carved face."""
    bm = bmesh.new()
    for poly in polys:
        front = [bm.verts.new((x, y0, z)) for x, z in poly]
        back = [bm.verts.new((x, y1, z)) for x, z in poly]
        bm.faces.new(front)
        bm.faces.new(list(reversed(back)))
        for i in range(len(poly)):
            j = (i + 1) % len(poly)
            bm.faces.new((front[i], front[j], back[j], back[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = D.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    return me


def pumpkin_shell_mesh(name, g):
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=64, v_segments=32, radius=1.0)
    ribs = g.choice((8, 10, 12))
    depth = g.uniform(0.05, 0.08)
    squash = g.uniform(0.72, 0.84)
    for v in bm.verts:
        x, y, z = v.co
        th = math.atan2(y, x)
        lobe = 1.0 - depth * (1.0 - abs(math.cos(ribs * th / 2.0)) ** 0.5)
        dimple = 0.16 * math.exp(-(math.hypot(x, y) / 0.32) ** 2)
        v.co = Vector((x * lobe, y * lobe, z * squash - math.copysign(dimple, z)))
    me = D.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    return me, ribs, squash


PUMPKIN_MATS = {}


def pumpkin_materials():
    if PUMPKIN_MATS:
        return PUMPKIN_MATS
    m, nt, out = new_mat("HW_PumpkinSkin")
    p = nt.nodes.new("ShaderNodeBsdfPrincipled")
    p.location = (300, 0)
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-1100, 0)
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep.location = (-900, 0)
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    th = math_node(nt, "ARCTAN2", sep.outputs["Y"], sep.outputs["X"], (-700, 0))
    ribs = obj_attr(nt, "ribs", (-900, -250))
    half = math_node(nt, "MULTIPLY", ribs.outputs["Fac"], 0.5, (-700, -250))
    k_th = math_node(nt, "MULTIPLY", th.outputs[0], half.outputs[0], (-500, 0))
    cs = math_node(nt, "COSINE", k_th.outputs[0], None, (-350, 0))
    ab = math_node(nt, "ABSOLUTE", cs.outputs[0], None, (-200, 0))
    pw = math_node(nt, "POWER", ab.outputs[0], 0.35, (-50, 0))         # 0 in the groove, 1 on the lobe
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.location = (-500, 300)
    noise.inputs["Scale"].default_value = 5.0
    noise.inputs["Detail"].default_value = 6.0
    nt.links.new(tc.outputs["Object"], noise.inputs["Vector"])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.location = (-200, 250)
    ramp.color_ramp.elements[0].color = (0.30, 0.06, 0.005, 1)
    ramp.color_ramp.elements[1].color = (0.78, 0.24, 0.02, 1)
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.location = (100, 200)
    mix.inputs["Factor"].default_value = 0.35
    nt.links.new(pw.outputs[0], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], mix.inputs["A"])
    nt.links.new(noise.outputs["Color"], mix.inputs["B"])
    nt.links.new(mix.outputs["Result"], p.inputs["Base Color"])
    p.inputs["Roughness"].default_value = 0.42
    p.inputs["Subsurface Weight"].default_value = 0.12
    p.inputs["Subsurface Radius"].default_value = (1.0, 0.35, 0.1)
    p.inputs["Subsurface Scale"].default_value = 0.05
    nt.links.new(p.outputs[0], out.inputs["Surface"])
    PUMPKIN_MATS["skin"] = m
    PUMPKIN_MATS["inner"] = flicker_emission("HW_PumpkinInner", (0.95, 0.55, 0.12), (1.0, 0.42, 0.07), 2.5, 0.8)
    PUMPKIN_MATS["cut"] = flicker_emission("HW_PumpkinCut", (1.0, 0.72, 0.30), (1.0, 0.55, 0.14), 4.0, 0.6)
    PUMPKIN_MATS["stem"] = principled("HW_PumpkinStem", (0.10, 0.085, 0.03), 0.8)
    return PUMPKIN_MATS


def jack_o_lantern(name, loc, radius, yaw_deg, coll, seed, light_w, light_col=(1.0, 0.42, 0.08)):
    """A ribbed pumpkin shell with a carved face, an emissive inside and a flickering
    point light in its middle. Returns (pumpkin object, light object)."""
    g = random.Random(seed)
    mats = pumpkin_materials()
    me, ribs, squash = pumpkin_shell_mesh("HW_" + name, g)
    ob = link(D.objects.new("HW_" + name, me), coll)
    ob.location = loc
    ob.rotation_euler = (0, 0, math.radians(yaw_deg))
    ob.scale = (radius, radius, radius)
    ob["ribs"] = float(ribs)
    ob["flicker"] = 1.0
    for mm in (mats["skin"], mats["inner"]):
        me.materials.append(mm)
    sol = ob.modifiers.new("Shell", "SOLIDIFY")
    sol.thickness = 0.07
    sol.offset = -1.0
    sol.use_even_offset = True
    sol.material_offset = 1                       # the inside face gets the glowing flesh
    style = FACES[g.choice(sorted(FACES))]
    cut_me = prism_mesh("HW_" + name + "_cut", style["eyes"] + [style["nose"], MOUTH])
    cut_me.materials.append(mats["cut"])
    cutter = link(D.objects.new("HW_" + name + "_cut", cut_me), coll)
    cutter.parent = ob
    cutter.hide_render = True
    cutter.display_type = "WIRE"
    bo = ob.modifiers.new("Carve", "BOOLEAN")
    bo.operation = "DIFFERENCE"
    bo.solver = "EXACT"
    bo.object = cutter
    bo.material_mode = "TRANSFER"                 # the cut walls take the cutter's flesh material
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    baked = D.meshes.new_from_object(ob.evaluated_get(dg))
    baked.name = "HW_" + name + "_baked"
    ob.modifiers.clear()
    ob.data = baked
    D.objects.remove(cutter, do_unlink=True)
    D.meshes.remove(cut_me)
    D.meshes.remove(me)
    # stem
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=10, radius1=0.10, radius2=0.06, depth=0.34)
    for v in bm.verts:
        v.co.x += 0.25 * (v.co.z + 0.17) ** 2       # a little bend
    sme = D.meshes.new("HW_" + name + "_stem")
    bm.to_mesh(sme)
    bm.free()
    sme.materials.append(mats["stem"])
    stem = link(D.objects.new("HW_" + name + "_stem", sme), coll)
    stem.parent = ob
    stem.location = (0, 0, squash - 0.12)
    stem.rotation_euler = (0, 0, g.uniform(0, 6.28))
    # the candle inside
    ld = D.lights.new("HW_" + name + "_candle", "POINT")
    ld.color = light_col
    ld.energy = light_w
    ld.shadow_soft_size = 0.12 * radius
    lt = link(D.objects.new("HW_" + name + "_candle", ld), coll)
    lt.parent = ob
    lt.location = (0, 0, -0.15)
    return ob, lt


# ============================================================ props: candles
def candle_materials():
    wax = principled("HW_Wax", (0.82, 0.78, 0.66), 0.45, sss=0.35, sss_radius=(1.0, 0.8, 0.5))
    wick = principled("HW_Wick", (0.02, 0.015, 0.01), 0.9)
    m, nt, out = new_mat("HW_Flame")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].color = (1.0, 0.85, 0.45, 1)
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = (1.0, 0.32, 0.04, 1)
    nt.links.new(sep.outputs["Z"], ramp.inputs["Fac"])
    em = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(ramp.outputs["Color"], em.inputs["Color"])
    fl = obj_attr(nt, "flicker", (-500, -200))
    mul = math_node(nt, "MULTIPLY", fl.outputs["Fac"], 18.0, (-250, -200))
    nt.links.new(mul.outputs[0], em.inputs["Strength"])
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    return wax, wick, m


CANDLE_MATS = []


def candle_cluster(name, loc, n, scale, coll, seed, light_w):
    """n candles of mixed heights round loc and one flickering light above them.
    Returns (parent empty, light object, list of flame objects)."""
    g = random.Random(seed)
    if not CANDLE_MATS:
        CANDLE_MATS.extend(candle_materials())
    wax, wick, flame_mat = CANDLE_MATS
    root = link(D.objects.new("HW_" + name, None), coll)
    root.location = loc
    root.empty_display_size = 0.3 * scale
    root["flicker"] = 1.0
    flames, top = [], 0.0
    for i in range(n):
        h = g.uniform(0.45, 1.3) * scale
        r = g.uniform(0.085, 0.13) * scale
        ang, rad = g.uniform(0, 6.283), (0.0 if i == 0 else g.uniform(0.15, 0.38) * scale)
        px, py = rad * math.cos(ang), rad * math.sin(ang)
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=20, radius1=r, radius2=r * 0.96, depth=h)
        for v in bm.verts:                         # a slumped, uneven rim
            if v.co.z > 0:
                v.co.z -= g.uniform(0.0, 0.06) * scale
        me = D.meshes.new(f"HW_{name}_wax{i}")
        bm.to_mesh(me)
        bm.free()
        for p in me.polygons:
            p.use_smooth = True
        me.materials.append(wax)
        c = link(D.objects.new(f"HW_{name}_wax{i}", me), coll)
        c.parent = root
        c.location = (px, py, h / 2)
        wbm = bmesh.new()
        bmesh.ops.create_cone(wbm, cap_ends=True, segments=6, radius1=0.008 * scale, radius2=0.006 * scale, depth=0.07 * scale)
        wme = D.meshes.new(f"HW_{name}_wick{i}")
        wbm.to_mesh(wme)
        wbm.free()
        wme.materials.append(wick)
        w = link(D.objects.new(f"HW_{name}_wick{i}", wme), coll)
        w.parent = root
        w.location = (px, py, h + 0.02 * scale)
        fbm = bmesh.new()
        bmesh.ops.create_uvsphere(fbm, u_segments=16, v_segments=10, radius=1.0)
        for v in fbm.verts:                        # teardrop: pinch the top
            if v.co.z > 0:
                k = 1.0 - 0.75 * v.co.z
                v.co.x *= k
                v.co.y *= k
                v.co.z *= 1.6
        fme = D.meshes.new(f"HW_{name}_flame{i}")
        fbm.to_mesh(fme)
        fbm.free()
        for p in fme.polygons:
            p.use_smooth = True
        fme.materials.append(flame_mat)
        f = link(D.objects.new(f"HW_{name}_flame{i}", fme), coll)
        f.parent = root
        f.location = (px, py, h + 0.08 * scale)
        f.scale = (0.03 * scale, 0.03 * scale, 0.055 * scale)
        f["flicker"] = 1.0
        f.visible_shadow = False
        flames.append(f)
        top = max(top, h)
    ld = D.lights.new("HW_" + name + "_light", "POINT")
    ld.color = (1.0, 0.62, 0.26)
    ld.energy = light_w
    ld.shadow_soft_size = 0.06 * scale
    lt = link(D.objects.new("HW_" + name + "_light", ld), coll)
    lt.parent = root
    lt.location = (0, 0, top + 0.2 * scale)
    return root, lt, flames


# ============================================================ props: cobwebs
def cobweb(name, corner, u, v, size, coll, seed, mat):
    """Radial threads from a corner between two edges u and v, with sagging spiral rungs."""
    g = random.Random(seed)
    cu = D.curves.new("HW_" + name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 0.0025 * size
    cu.bevel_resolution = 0
    u, v = u.normalized(), v.normalized()
    nrad = g.randint(6, 9)
    angles = sorted(g.uniform(0.04, 0.96) * math.pi / 2 for _ in range(nrad - 2)) + [0.0, math.pi / 2]
    angles = sorted(angles)
    lens = [size * g.uniform(0.75, 1.1) for _ in angles]
    dirs = [(u * math.cos(a) + v * math.sin(a)).normalized() for a in angles]
    for d, L in zip(dirs, lens):
        sp = cu.splines.new("POLY")
        sp.points.add(1)
        sp.points[0].co = (*corner, 1)
        sp.points[1].co = (*(corner + d * L), 1)
    sag_dir = Vector((0.0, 0.0, -1.0))
    for ring in range(g.randint(6, 9)):
        f = 0.18 + ring * g.uniform(0.09, 0.12)
        if f > 0.95:
            break
        sp = cu.splines.new("POLY")
        pts = []
        for i in range(len(dirs) - 1):
            a = corner + dirs[i] * lens[i] * f
            b = corner + dirs[i + 1] * lens[i + 1] * f
            mid = (a + b) / 2 + sag_dir * (a - b).length * 0.12
            pts += ([a] if i == 0 else []) + [mid, b]
        sp.points.add(len(pts) - 1)
        for p, q in zip(sp.points, pts):
            p.co = (*q, 1)
    cu.materials.append(mat)
    ob = link(D.objects.new("HW_" + name, cu), coll)
    ob.visible_shadow = False
    return ob


# ============================================================ props: bats
def bat(name, coll, mat):
    """A black silhouette with flapping wings. The wings are children of the body."""
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=12, v_segments=8, radius=1.0)
    bmesh.ops.scale(bm, vec=(0.10, 0.26, 0.10), verts=bm.verts)
    for ex in (-1, 1):                              # ears
        e = bmesh.ops.create_cone(bm, cap_ends=True, segments=4, radius1=0.035, radius2=0.0, depth=0.09)
        bmesh.ops.translate(bm, vec=(0.04 * ex, 0.2, 0.09), verts=e["verts"])
    me = D.meshes.new("HW_" + name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    body = link(D.objects.new("HW_" + name, me), coll)
    wing_pts = [(0.0, 0.12), (0.30, 0.20), (0.62, 0.10), (0.78, -0.08), (0.62, -0.02), (0.52, -0.14),
                (0.38, -0.05), (0.26, -0.16), (0.14, -0.05), (0.0, -0.12)]
    for side in (-1, 1):
        wbm = bmesh.new()
        vs = [wbm.verts.new((side * x, y, 0.0)) for x, y in wing_pts]
        wbm.faces.new(vs if side > 0 else list(reversed(vs)))
        wme = D.meshes.new(f"HW_{name}_wing{side}")
        wbm.to_mesh(wme)
        wbm.free()
        wme.materials.append(mat)
        w = link(D.objects.new(f"HW_{name}_wing{side}", wme), coll)
        w.parent = body
        w.location = (side * 0.07, 0.0, 0.02)
        w.rotation_mode = "XYZ"
        # flap: two keys and a Cycles modifier repeat them forever
        w.rotation_euler = (0, math.radians(-38 * side), 0)
        w.keyframe_insert("rotation_euler", index=1, frame=1)
        w.rotation_euler = (0, math.radians(32 * side), 0)
        w.keyframe_insert("rotation_euler", index=1, frame=3)
        w.rotation_euler = (0, math.radians(-38 * side), 0)
        w.keyframe_insert("rotation_euler", index=1, frame=5)
        fc = fcurve(w, "rotation_euler", 1)
        fc.modifiers.new("CYCLES")
    return body


# ============================================================ props: bare trees
def bare_tree(name, base, height, coll, seed, mat):
    """Recursive branching curve: a black silhouette against the moonlit sky."""
    g = random.Random(seed)
    cu = D.curves.new("HW_" + name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 1.0
    cu.bevel_resolution = 1
    cu.use_fill_caps = True

    def branch(p, d, length, radius, depth):
        sp = cu.splines.new("POLY")
        n = 5
        sp.points.add(n - 1)
        q = p.copy()
        for i in range(n):
            r = radius * (1.0 - 0.45 * i / (n - 1))
            sp.points[i].co = (*q, 1)
            sp.points[i].radius = r
            if i < n - 1:
                d = (d + Vector((g.uniform(-.35, .35), g.uniform(-.35, .35), g.uniform(-.15, .25)))).normalized()
                q = q + d * (length / (n - 1))
        if depth == 0:
            return
        for _ in range(g.choice((2, 2, 3))):
            nd = (d + Vector((g.uniform(-1, 1), g.uniform(-1, 1), g.uniform(-0.2, 0.9))) * 0.75).normalized()
            branch(q, nd, length * g.uniform(0.6, 0.78), radius * 0.55, depth - 1)

    branch(Vector(base), Vector((0, 0, 1)), height * 0.38, height * 0.035, 5)
    cu.materials.append(mat)
    ob = link(D.objects.new("HW_" + name, cu), coll)
    return ob


# ============================================================ props: the moon
def moon(name, loc, radius, coll):
    m, nt, out = new_mat("HW_Moon")
    em = nt.nodes.new("ShaderNodeEmission")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 2.2
    noise.inputs["Detail"].default_value = 8.0
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.42
    ramp.color_ramp.elements[0].color = (0.55, 0.60, 0.70, 1)       # the darker maria
    ramp.color_ramp.elements[1].position = 0.62
    ramp.color_ramp.elements[1].color = (0.95, 0.97, 1.0, 1)
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], em.inputs["Color"])
    em.inputs["Strength"].default_value = 6.0
    nt.links.new(em.outputs[0], out.inputs["Surface"])
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=48, v_segments=24, radius=1.0)
    me = D.meshes.new("HW_" + name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(m)
    ob = link(D.objects.new("HW_" + name, me), coll)
    ob.location = loc
    ob.scale = (radius, radius, radius)
    ob.visible_shadow = False
    return ob


# ============================================================ 1. the set, measured from the base scene
# The base "corridor" is a hall: a walkway (grnd1, y -12.6..11.9, z 0.083) between two low
# curbs (column at y -13.4, top z 2.12; ccolumn at y 12.7, top z 1.83), side floors out to
# walls at y -38.75 (wall 1) and y +37.94 (wall 2), 23 units high, and no ceiling. Floors and
# walls run from x +28 to x -310 through Array modifiers.
FLOOR_Z = 0.083
CURB_N = (-13.37, 2.12)          # (y, top z) of the -y curb
CURB_P = (12.74, 1.83)           # (y, top z) of the +y curb
WALL_Y = 37.94                   # inner face of the new window wall
HALL_X = (-312.0, 28.6)
CEIL_Z = 22.6
for nm in ("column", "ccolumn", "grnd1", "wall 1", "wall 2", "CLOTH", "Sphere", "GHOST_ROOT", "CAM_AIM"):
    assert nm in D.objects, f"base object {nm!r} missing: run this on the Ghost.blend in this repository"

# the moon: light travels along MOON_D (from +y, a little from +x, 21.6 degrees up)
MOON_D = Vector((-0.24, -0.90, -0.37)).normalized()
LIGHTNING_D = Vector((-0.50, -0.75, -0.43)).normalized()


def yaw_to(src, dst):
    """Yaw that turns a prop's local -Y (its carved face) toward dst."""
    return math.degrees(math.atan2(dst[0] - src[0], -(dst[1] - src[1])))


def box_mesh(name, lo, hi, mat=None):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co = Vector(tuple(lo[i] + (v.co[i] + 0.5) * (hi[i] - lo[i]) for i in range(3)))
    me = D.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    if mat:
        me.materials.append(mat)
    return me


# ============================================================ 2. world: night sky, stars, moon glow
w = sc.world
w.use_nodes = True
wn = w.node_tree
wn.animation_data_clear()                 # a rerun must not inherit the previous lightning keys
wn.nodes.clear()
wout = wn.nodes.new("ShaderNodeOutputWorld")
wbg = wn.nodes.new("ShaderNodeBackground")
wtc = wn.nodes.new("ShaderNodeTexCoord")
wsep = wn.nodes.new("ShaderNodeSeparateXYZ")
wn.links.new(wtc.outputs["Generated"], wsep.inputs[0])
wramp = wn.nodes.new("ShaderNodeValToRGB")                 # horizon to zenith
wramp.color_ramp.elements[0].position = 0.0
wramp.color_ramp.elements[0].color = (0.020, 0.030, 0.060, 1)
wramp.color_ramp.elements[1].position = 0.55
wramp.color_ramp.elements[1].color = (0.003, 0.005, 0.014, 1)
wn.links.new(wsep.outputs["Z"], wramp.inputs["Fac"])
vor = wn.nodes.new("ShaderNodeTexVoronoi")                 # stars
vor.inputs["Scale"].default_value = 420.0
wn.links.new(wtc.outputs["Generated"], vor.inputs["Vector"])
star = math_node(wn, "LESS_THAN", vor.outputs["Distance"], 0.045)
above = math_node(wn, "GREATER_THAN", wsep.outputs["Z"], 0.06)
smask = math_node(wn, "MULTIPLY", star.outputs[0], above.outputs[0])
sbright = math_node(wn, "MULTIPLY", smask.outputs[0], 0.9)
dotn = wn.nodes.new("ShaderNodeVectorMath")                # glow round the moon
dotn.operation = "DOT_PRODUCT"
dotn.inputs[1].default_value = tuple(-MOON_D)
wn.links.new(wtc.outputs["Generated"], dotn.inputs[0])
glow = wn.nodes.new("ShaderNodeMapRange")
glow.inputs["From Min"].default_value = 0.93
glow.inputs["From Max"].default_value = 1.0
wn.links.new(dotn.outputs["Value"], glow.inputs["Value"])
gpow = math_node(wn, "POWER", glow.outputs["Result"], 3.0)
gcol = wn.nodes.new("ShaderNodeMix")
gcol.data_type = "RGBA"
gcol.blend_type = "ADD"
gcol.inputs["B"].default_value = (0.10, 0.14, 0.24, 1)
wn.links.new(gpow.outputs[0], gcol.inputs["Factor"])
wn.links.new(wramp.outputs["Color"], gcol.inputs["A"])
scol = wn.nodes.new("ShaderNodeMix")
scol.data_type = "RGBA"
scol.blend_type = "ADD"
scol.inputs["B"].default_value = (0.9, 0.92, 1.0, 1)
wn.links.new(sbright.outputs[0], scol.inputs["Factor"])
wn.links.new(gcol.outputs["Result"], scol.inputs["A"])
wn.links.new(scol.outputs["Result"], wbg.inputs["Color"])
wflash = wn.nodes.new("ShaderNodeValue")                   # keyed by the lightning cues
wflash.name = "LightningSky"
wflash.outputs[0].default_value = 1.0
wn.links.new(wflash.outputs[0], wbg.inputs["Strength"])
wn.links.new(wbg.outputs[0], wout.inputs["Surface"])
log("world: night sky with stars and moon glow; strength keyed for lightning")


# ============================================================ 3. the hall: window wall, ceiling, ends
SET = sub("Set")
D.objects["wall 2"].hide_render = True                     # replaced by the window wall below
D.objects["wall 2"].hide_viewport = True

stone, snt, sout = new_mat("HW_WallStone")
sp = snt.nodes.new("ShaderNodeBsdfPrincipled")
stc = snt.nodes.new("ShaderNodeTexCoord")
smap = snt.nodes.new("ShaderNodeMapping")
smap.inputs["Scale"].default_value = (0.55, 0.55, 1.3)
snt.links.new(stc.outputs["Object"], smap.inputs["Vector"])
sbrick = snt.nodes.new("ShaderNodeTexBrick")
sbrick.inputs["Scale"].default_value = 1.0
sbrick.inputs["Color1"].default_value = (0.20, 0.20, 0.215, 1)
sbrick.inputs["Color2"].default_value = (0.13, 0.13, 0.145, 1)
sbrick.inputs["Mortar"].default_value = (0.04, 0.04, 0.045, 1)
sbrick.inputs["Mortar Size"].default_value = 0.03
sxyz = snt.nodes.new("ShaderNodeSeparateXYZ")              # bricks run along x and z, whatever the face
snt.links.new(smap.outputs["Vector"], sxyz.inputs[0])
sxz = snt.nodes.new("ShaderNodeCombineXYZ")
snt.links.new(sxyz.outputs["X"], sxz.inputs["X"])
snt.links.new(sxyz.outputs["Z"], sxz.inputs["Y"])
snt.links.new(sxz.outputs[0], sbrick.inputs["Vector"])
snt.links.new(sbrick.outputs["Color"], sp.inputs["Base Color"])
sp.inputs["Roughness"].default_value = 0.85
sbump = snt.nodes.new("ShaderNodeBump")
sbump.inputs["Strength"].default_value = 0.25
sbump.inputs["Distance"].default_value = 0.05
snt.links.new(sbrick.outputs["Fac"], sbump.inputs["Height"])
snt.links.new(sbump.outputs["Normal"], sp.inputs["Normal"])
snt.links.new(sp.outputs[0], sout.inputs["Surface"])
dark_stone = principled("HW_DarkStone", (0.03, 0.03, 0.034), 0.9)
iron = principled("HW_Iron", (0.015, 0.014, 0.013), 0.55)

WIN_X = [18.0 - 15.0 * i for i in range(12)]               # window centres, x +18 to -147
WIN_W, WIN_SILL, WIN_SPRING, WIN_APEX = 7.0, 3.5, 14.0, 19.5


def arch_poly(cx, seg=12):
    """Pointed (two-centred) gothic arch in the x-z plane: jambs at cx +- WIN_W/2 from the sill
    to the springline, then two arcs that meet at the apex."""
    hw, H = WIN_W / 2, WIN_APEX - WIN_SPRING
    r = (hw * hw + H * H) / (2 * hw)            # radius that runs from the jamb top to the apex
    a_top = math.atan2(H, r - hw)
    pts = [(cx - hw, WIN_SILL), (cx + hw, WIN_SILL), (cx + hw, WIN_SPRING)]
    for k in range(1, seg + 1):                 # right arc, centred left of the right jamb
        a = a_top * k / seg
        pts.append((cx + hw - r + r * math.cos(a), WIN_SPRING + r * math.sin(a)))
    for k in range(1, seg + 1):                 # left arc, mirrored, down to the left jamb
        a = a_top * (seg - k) / seg
        pts.append((cx - hw + r - r * math.cos(a), WIN_SPRING + r * math.sin(a)))
    return pts


wall_me = box_mesh("HW_WindowWall", (HALL_X[0], WALL_Y, -1.0), (HALL_X[1] + 1.4, WALL_Y + 1.5, CEIL_Z + 1.0), stone)
wall = link(D.objects.new("HW_WindowWall", wall_me), SET)
cut_bm = bmesh.new()
for cx in WIN_X:
    poly = arch_poly(cx)
    front = [cut_bm.verts.new((x, WALL_Y - 1.0, z)) for x, z in poly]
    back = [cut_bm.verts.new((x, WALL_Y + 2.5, z)) for x, z in poly]
    cut_bm.faces.new(front)
    cut_bm.faces.new(list(reversed(back)))
    for i in range(len(poly)):
        j = (i + 1) % len(poly)
        cut_bm.faces.new((front[i], front[j], back[j], back[i]))
bmesh.ops.recalc_face_normals(cut_bm, faces=cut_bm.faces)
cut_me = D.meshes.new("HW_WindowCut")
cut_bm.to_mesh(cut_me)
cut_bm.free()
cutter = link(D.objects.new("HW_WindowCut", cut_me), SET)
cutter.hide_render = True
bo = wall.modifiers.new("Windows", "BOOLEAN")
bo.operation = "DIFFERENCE"
bo.solver = "EXACT"
bo.object = cutter
dg = bpy.context.evaluated_depsgraph_get()
dg.update()
baked = D.meshes.new_from_object(wall.evaluated_get(dg))
baked.name = "HW_WindowWall_baked"
wall.modifiers.clear()
wall.data = baked
D.objects.remove(cutter, do_unlink=True)
D.meshes.remove(cut_me)

for i, cx in enumerate(WIN_X):                              # mullion, transoms and sill
    for nm, lo, hi in (
        ("mull", (cx - 0.22, WALL_Y + 0.55, WIN_SILL), (cx + 0.22, WALL_Y + 0.95, WIN_APEX)),
        ("tra1", (cx - WIN_W / 2, WALL_Y + 0.55, 10.3), (cx + WIN_W / 2, WALL_Y + 0.95, 10.7)),
        ("tra2", (cx - WIN_W / 2, WALL_Y + 0.55, 6.7), (cx + WIN_W / 2, WALL_Y + 0.95, 6.95)),
        ("sill", (cx - WIN_W / 2 - 0.4, WALL_Y - 0.6, WIN_SILL - 0.35), (cx + WIN_W / 2 + 0.4, WALL_Y + 0.2, WIN_SILL)),
    ):
        link(D.objects.new(f"HW_Win{i}_{nm}", box_mesh(f"HW_Win{i}_{nm}", lo, hi, iron if nm != "sill" else stone)), SET)

link(D.objects.new("HW_Ceiling", box_mesh("HW_Ceiling", (HALL_X[0], -40.0, CEIL_Z), (HALL_X[1] + 1.4, WALL_Y + 1.5, CEIL_Z + 1.0), dark_stone)), SET)
link(D.objects.new("HW_EndNear", box_mesh("HW_EndNear", (HALL_X[1], -40.0, -1.0), (HALL_X[1] + 1.4, WALL_Y + 1.5, CEIL_Z + 1.0), stone)), SET)
link(D.objects.new("HW_EndFar", box_mesh("HW_EndFar", (HALL_X[0] - 1.4, -40.0, -1.0), (HALL_X[0], WALL_Y + 1.5, CEIL_Z + 1.0), stone)), SET)

# the walkway reads better a little damp: tighten the roughness range of the base floor
fm = D.materials.get("Material.002")
if fm and fm.use_nodes:
    for n in fm.node_tree.nodes:
        if n.type == "MAP_RANGE":
            n.inputs["To Min"].default_value = 0.12
            n.inputs["To Max"].default_value = 0.5
log(f"set: window wall with {len(WIN_X)} arched windows, ceiling at z {CEIL_Z}, end walls; wall 2 hidden")


# ============================================================ 4. outside: moon, bare trees, bats
OUTSIDE = sub("Outside")
MOON_POS = Vector((-20.0, 0.0, 10.0)) - MOON_D * 400.0
moon("Moon", MOON_POS, 14.0, OUTSIDE)
black = principled("HW_Silhouette", (0.004, 0.004, 0.005), 0.9)
for i, (bx, by, hgt) in enumerate(((-8.0, 112.0, 62.0), (24.0, 128.0, 70.0), (-34.0, 98.0, 55.0),
                                   (52.0, 140.0, 66.0), (8.0, 150.0, 58.0))):
    bare_tree(f"Tree{i}", (bx, by, FLOOR_Z - 2.0), hgt, OUTSIDE, 70 + i, black)
BATS = []
for i in range(4):
    b = bat(f"Bat{i}", OUTSIDE, black)
    b.scale = (6.0, 6.0, 6.0)
    BATS.append(b)
log("outside: moon, 5 bare trees, 4 bats")


# ============================================================ 5. props in the hall
PROPS = sub("Props")
PUMPKINS = {}
pumpkin_spots = [
    # name, (x, y, z of the surface), radius, face target
    ("P01", (5.5, -6.0, FLOOR_Z), 0.85, (14.0, -8.0)),
    ("P02", (-4.5, 6.5, FLOOR_Z), 0.70, (12.0, -9.0)),
    ("P03", (8.5, 5.0, FLOOR_Z), 0.60, (14.0, -8.0)),
    ("P04", (2.0, CURB_P[0], CURB_P[1]), 0.75, (8.0, -9.0)),
    ("P05", (-9.0, CURB_N[0], CURB_N[1]), 0.80, (-6.0, 0.0)),
    ("P06", (-15.0, CURB_P[0], CURB_P[1]), 0.70, (-13.0, -11.0)),
    ("P07", (-22.0, CURB_N[0], CURB_N[1]), 0.75, (-18.0, 0.0)),
    ("P08", (-28.0, 9.0, FLOOR_Z), 0.65, (-26.0, -11.0)),
    ("P09", (-33.0, -6.5, FLOOR_Z), 0.80, (-52.0, 14.0)),
    ("P10", (-40.0, -7.5, FLOOR_Z), 0.70, (-52.0, 14.0)),
    ("P11", (-45.0, -3.5, FLOOR_Z), 0.65, (-52.0, 14.0)),
    ("P12", (-44.5, 5.5, FLOOR_Z), 0.75, (-52.0, 14.0)),
    ("P13", (-35.0, 7.0, FLOOR_Z), 0.70, (-52.0, 14.0)),
]
OUT_ORDER = ["P10", "P13", "P11", "P09", "P12"]
for i, (nm, (x, y, z), r, tgt) in enumerate(pumpkin_spots):
    squash_guess = 0.78
    ob, lt = jack_o_lantern(f"Pumpkin_{nm}", (x, y, z + r * squash_guess - 0.02), r, yaw_to((x, y), tgt),
                            PROPS, 500 + i, light_w=55.0 * r * r)
    PUMPKINS[nm] = (ob, lt)
candle_spots = [
    ("C1", (3.0, -9.0, FLOOR_Z), 4), ("C2", (-6.0, CURB_P[0], CURB_P[1]), 3),
    ("C3", (-12.0, CURB_N[0], CURB_N[1]), 5), ("C4", (-18.5, CURB_P[0], CURB_P[1]), 3),
    ("C5", (-25.5, CURB_N[0], CURB_N[1]), 4), ("C6", (-31.0, CURB_P[0], CURB_P[1]), 3),
    ("C7", (-41.5, -10.5, FLOOR_Z), 4), ("C8", (-36.5, 10.0, FLOOR_Z), 3),
]
CANDLES = {}
for i, (nm, loc, n) in enumerate(candle_spots):
    CANDLES[nm] = candle_cluster(f"Candles_{nm}", loc, n, 1.0, PROPS, 800 + i, light_w=14.0 * n)
web = principled("HW_Web", (0.75, 0.77, 0.80), 0.4, emit=(0.6, 0.7, 0.9), estr=0.05, alpha=0.7)
web.surface_render_method = "DITHERED"
for i, cx in enumerate(WIN_X[:6]):
    hw = WIN_W / 2
    cobweb(f"WebL{i}", Vector((cx - hw + 0.05, WALL_Y + 0.3, WIN_SILL + 0.05)), Vector((1, 0, 0)), Vector((0, 0, 1)),
           2.6, PROPS, 900 + i, web)
    if i % 2 == 0:
        cobweb(f"WebR{i}", Vector((cx + hw - 0.05, WALL_Y + 0.3, WIN_SILL + 0.05)), Vector((-1, 0, 0)), Vector((0, 0, 1)),
               2.2, PROPS, 950 + i, web)
log(f"props: {len(PUMPKINS)} jack-o'-lanterns, {len(CANDLES)} candle clusters, cobwebs in 6 windows")


# ============================================================ 6. lights
LIGHTS = sub("Lights")
for nm in [o.name for o in D.objects if o.name.startswith(("PRAC_", "PRACb_"))] + ["RIM_Back"]:
    if nm in D.objects:
        D.objects.remove(D.objects[nm], do_unlink=True)
sun = D.objects["KEY_Moon"]
sun.rotation_mode = "QUATERNION"
sun.rotation_quaternion = MOON_D.to_track_quat("-Z", "Y")
sun.data.energy = 2.2
sun.data.color = (0.56, 0.69, 1.0)
sun.data.angle = math.radians(1.2)
sun.data.use_shadow = True
fill = D.objects.get("FILL_Bounce")
if fill:
    fill.data.energy = 25.0                    # kept low: an even fill flattens the light pools
ld = D.lights.new("HW_LightningSun", "SUN")
ld.color = (0.80, 0.87, 1.0)
ld.energy = 0.0
ld.angle = math.radians(2.0)
lsun = link(D.objects.new("HW_LightningSun", ld), LIGHTS)
lsun.rotation_mode = "QUATERNION"
lsun.rotation_quaternion = LIGHTNING_D.to_track_quat("-Z", "Y")
ember = D.objects["Light"]                     # the point light inside the sheet is its cold glow
ember.data.color = (0.55, 0.80, 1.0)
ember.data.shadow_soft_size = 0.5
log("lights: 10 floating practicals and the back rim removed; moon through the windows; lightning sun")


# ============================================================ 7. haze and ground mist
VOL = sub("Volumes")
fog = D.objects["FOG_Volume"]
fog.location = ((HALL_X[0] + HALL_X[1]) / 2, (WALL_Y - 38.75) / 2, CEIL_Z / 2)
fog.scale = (HALL_X[1] - HALL_X[0], WALL_Y + 38.75, CEIL_Z)
fmat = D.materials["CorridorFog"]
fnt_ = fmat.node_tree
fgeo = fnt_.nodes.get("HW_Pos") or fnt_.nodes.new("ShaderNodeNewGeometry")
fgeo.name = "HW_Pos"
for n in fnt_.nodes:
    if n.type == "TEX_NOISE":
        fnt_.links.new(fgeo.outputs["Position"], n.inputs["Vector"])
for n in fmat.node_tree.nodes:
    if n.type == "MATH" and n.operation == "MULTIPLY":
        n.inputs[1].default_value = 0.0055
    if n.type == "PRINCIPLED_VOLUME":
        n.inputs["Color"].default_value = (0.62, 0.72, 0.92, 1)
        n.inputs["Anisotropy"].default_value = 0.55
    if n.type == "TEX_NOISE":
        n.inputs["Scale"].default_value = 0.055
    if n.type == "VALTORGB":
        n.color_ramp.elements[0].position = 0.36
        n.color_ramp.elements[1].position = 0.86

mist_me = box_mesh("HW_GroundMist", (-80.0, -37.5, FLOOR_Z - 0.2), (HALL_X[1], 37.0, FLOOR_Z + 2.6))
mm, mnt, mout = new_mat("HW_GroundMist")
mtc = mnt.nodes.new("ShaderNodeTexCoord")
mmap = mnt.nodes.new("ShaderNodeMapping")
mnt.links.new(mtc.outputs["Object"], mmap.inputs["Vector"])
mnoise = mnt.nodes.new("ShaderNodeTexNoise")
mnoise.noise_dimensions = "4D"
mnoise.inputs["Scale"].default_value = 0.11
mnoise.inputs["Detail"].default_value = 4.0
mnoise.inputs["Roughness"].default_value = 0.6
mnt.links.new(mmap.outputs["Vector"], mnoise.inputs["Vector"])
mramp = mnt.nodes.new("ShaderNodeValToRGB")
mramp.color_ramp.elements[0].position = 0.40
mramp.color_ramp.elements[1].position = 0.74
mnt.links.new(mnoise.outputs["Fac"], mramp.inputs["Fac"])
msep = mnt.nodes.new("ShaderNodeSeparateXYZ")
mnt.links.new(mtc.outputs["Generated"], msep.inputs[0])
minv = math_node(mnt, "SUBTRACT", 1.0, msep.outputs["Z"])
mfall = math_node(mnt, "POWER", minv.outputs[0], 2.4)
mdens = math_node(mnt, "MULTIPLY", mramp.outputs["Color"], mfall.outputs[0])
mscale = math_node(mnt, "MULTIPLY", mdens.outputs[0], 0.30)
mpv = mnt.nodes.new("ShaderNodeVolumePrincipled")
mpv.inputs["Color"].default_value = (0.72, 0.78, 0.90, 1)
mpv.inputs["Anisotropy"].default_value = 0.35
mnt.links.new(mscale.outputs[0], mpv.inputs["Density"])
mnt.links.new(mpv.outputs["Volume"], mout.inputs["Volume"])
mist_me.materials.append(mm)
mist = link(D.objects.new("HW_GroundMist", mist_me), VOL)
mist.display_type = "WIRE"
mist.visible_shadow = False
# the mist drifts down the hall and keeps changing shape
mmap.inputs["Location"].default_value = (0, 0, 0)
mmap.inputs["Location"].keyframe_insert("default_value", frame=1)
mmap.inputs["Location"].default_value = (-9.0, 1.5, 0)
mmap.inputs["Location"].keyframe_insert("default_value", frame=FE)
mnoise.inputs["W"].default_value = 0.0
mnoise.inputs["W"].keyframe_insert("default_value", frame=1)
mnoise.inputs["W"].default_value = 2.6
mnoise.inputs["W"].keyframe_insert("default_value", frame=FE)
linear_keys(mm.node_tree)
log("volumes: haze fills the whole hall; rolling ground mist up to 2.5 units")


# ============================================================ 8. the ghost
root = D.objects["GHOST_ROOT"]
head = D.objects["Sphere"]
cloth = D.objects["CLOTH"]
cm = next(m for m in cloth.modifiers if m.type == "CLOTH")
HOVER = 3.8                                   # root height that keeps the hem off the floor
TRIM_UV = 0.45                                # sheet radius round the crown, in UV units
DROP = GH["release"][1] + 8                   # the head and body colliders are gone by here

if root.animation_data:
    root.animation_data_clear()
root.rotation_mode = "XYZ"


def rk(frame, loc, rz=0.0):
    root.location = loc
    root.rotation_euler = (0, 0, math.radians(rz))
    root.keyframe_insert("location", frame=frame)
    root.keyframe_insert("rotation_euler", frame=frame)


g0, g1 = GH["stir"]
h0, h1 = GH["notice_hold"]
r0, r1 = GH["rise"]
# rz 155: the face points at the opening cameras on the +x side. It turns to face down the
# hall (rz about 0) as the drift starts, and keeps facing its direction of travel after that.
PATH = [
    (1, (0, 0, 0), 155), (SETTLE, (0, 0, 0), 155), (SHOT["SH01b_reveal"] + 70, (0, 0, 0), 155),
    (225, (0.02, -0.03, 0.05), 158),                                # a twitch before the rise
    (232, (0, 0, 0), 155),
    (g0 + 8, (0, 0, 0), 155), (g0 + 30, (0.12, -0.18, 0.32), 146), (h0, (0.2, -0.25, 0.55), 140),
    (h1, (0.22, -0.25, 0.58), 140),                                 # it noticed us
    (r0 + 40, (0.5, -0.1, HOVER * 0.75), 152), (400, (0.7, 0.0, HOVER + 0.45), 160),
    (r1, (0.6, 0.05, HOVER), 158), (520, (0.0, 0.2, HOVER + 0.1), 155),
    (SHOT["SH03_drift"], (-2.0, 0.3, HOVER), 112),                  # turns to face down the hall
    (640, (-4.6, 0.9, HOVER + 0.1), 32),
    (680, (-7.0, 1.3, HOVER + 0.15), 7), (790, (-11.5, 0.1, HOVER - 0.1), -6),
    (880, (-15.4, -0.8, HOVER + 0.1), 5), (SHOT["SH04_approach"] - 1, (-19.0, -0.2, HOVER), 0),
    (1060, (-24.5, 0.4, HOVER + 0.15), -4), (1141, (-29.0, 0.1, HOVER), 0),
    (1190, (-33.0, 0.0, HOVER + 0.05), 0), (1232, (-37.5, 0.0, HOVER - 0.35), 0),   # the lunge
    (SHOT["SH05_vanish"] + 20, (-37.3, 0.05, HOVER - 0.1), 2), (GH["hesitate"][1], (-37.2, 0.0, HOVER + 0.05), 0),
    (GH["release"][0], (-37.25, 0.0, HOVER + 0.35), 0),             # a breath in before it lets go
    (GH["release"][1], (-37.3, 0.0, HOVER - 1.2), 0), (DROP, (-37.4, 0.0, -12.0), 0),
    (FE, (-37.4, 0.0, -12.0), 0),
]
for f, loc, rz in PATH:
    rk(f, loc, rz)
HOLDS = {1, SETTLE, SHOT["SH01b_reveal"] + 70, 232, g0 + 8, h0, h1, DROP, FE}
for fc in root.animation_data.action.fcurves:
    for k in fc.keyframe_points:
        k.interpolation = "BEZIER"
        k.easing = "EASE_IN_OUT"
        if int(k.co.x) in HOLDS:
            k.handle_left_type = k.handle_right_type = "VECTOR"
        if int(k.co.x) == GH["release"][1]:
            k.interpolation = "LINEAR"           # straight down: the cloth is left in mid-air
fz = fcurve(root, "location", 2)
add_noise(fz, 34.0, 0.38, 3.1, r1, GH["release"][0] - 10, 30)
fy = fcurve(root, "location", 1)
add_noise(fy, 52.0, 0.25, 8.4, r1, GH["release"][0] - 10, 30)

cs = cm.settings
if cloth.animation_data and cloth.animation_data.action:
    for fc in list(cloth.animation_data.action.fcurves):
        if any(k in fc.data_path for k in ("pin_stiffness", "SmokeFlow", "PinRelease")):
            cloth.animation_data.action.fcurves.remove(fc)
cs.pin_stiffness = 1.0
cs.keyframe_insert("pin_stiffness", frame=1)
cs.keyframe_insert("pin_stiffness", frame=GH["release"][0])
cs.pin_stiffness = 0.0
cs.keyframe_insert("pin_stiffness", frame=GH["release"][1])
# Pin stiffness only acts on partly weighted pins: vertices at full weight are locked to the
# object and would follow the root down through the floor. This modifier, ahead of the cloth
# in the stack, fades the whole PIN group to zero, and the cloth reads the weights every frame.
for m in [m for m in cloth.modifiers if m.name == "PinRelease"]:
    cloth.modifiers.remove(m)
rel = cloth.modifiers.new("PinRelease", "VERTEX_WEIGHT_MIX")
rel.vertex_group_a = "PIN"
rel.default_weight_b = 0.0
rel.mix_mode = "SET"
rel.mix_set = "A"
rel.mask_constant = 0.0
rel.keyframe_insert("mask_constant", frame=GH["release"][0])
rel.mask_constant = 1.0
rel.keyframe_insert("mask_constant", frame=GH["release"][1])
with bpy.context.temp_override(object=cloth, active_object=cloth):
    bpy.ops.object.modifier_move_to_index(modifier="PinRelease", index=0)
pc = cm.point_cache
pc.frame_start = 1
pc.frame_end = FE
pc.use_disk_cache = True
log(f"ghost: hover at +{HOVER} (hem off the floor), {len(PATH)} keys, pin released {GH['release']}")

# the hem: weight rises toward the edge of the sheet in UV space; it feeds the smoke
uvl = cloth.data.uv_layers.active.data
vuv = {}
for poly in cloth.data.polygons:
    for li, vi in zip(poly.loop_indices, poly.vertices):
        vuv[vi] = uvl[li].uv
pin = cloth.vertex_groups["PIN"]
crown = [v.index for v in cloth.data.vertices if any(gg.group == pin.index and gg.weight > 0.99 for gg in v.groups)]
cu_ = sum(vuv[i][0] for i in crown) / len(crown)
cv_ = sum(vuv[i][1] for i in crown) / len(crown)
CROWN_UV = (cu_, cv_)
# The base sheet is 17 units square over a head 0.9 wide. Its corners would hang 12 units from
# the crown and drag on the floor at any hover height, so cut it to a round hem with a ragged
# edge, about 7.6 units from the crown along the cloth. A rerun finds nothing more to cut.
bm = bmesh.new()
bm.from_mesh(cloth.data)
uvb = bm.loops.layers.uv.active


def hem_radius(ang):
    return TRIM_UV + 0.018 * math.sin(5 * ang + 0.7) + 0.010 * math.sin(11 * ang + 2.1)


cut = []
for v in bm.verts:
    if v.link_loops:
        du, dv = (v.link_loops[0][uvb].uv - Vector(CROWN_UV))
        if math.hypot(du, dv) > hem_radius(math.atan2(dv, du)):
            cut.append(v)
if cut:
    bmesh.ops.delete(bm, geom=cut, context="VERTS")
    bm.to_mesh(cloth.data)
    cloth.data.update()
bm.free()
uvl = cloth.data.uv_layers.active.data          # the old reference died with the old mesh
vuv = {}
for poly in cloth.data.polygons:
    for li, vi in zip(poly.loop_indices, poly.vertices):
        vuv[vi] = uvl[li].uv
log(f"ghost: sheet cut to a ragged round hem ({len(cut)} vertices removed, {len(cloth.data.vertices)} left)")
if "HEM" in cloth.vertex_groups:
    cloth.vertex_groups.remove(cloth.vertex_groups["HEM"])
hem = cloth.vertex_groups.new(name="HEM")
for vi, uv in vuv.items():
    d = math.hypot(uv[0] - cu_, uv[1] - cv_)
    wgt = min(1.0, max(0.0, (d - (TRIM_UV - 0.13)) / 0.11))
    if wgt > 0:
        hem.add([vi], wgt * wgt * (3 - 2 * wgt), "REPLACE")
log(f"ghost: crown at UV ({cu_:.3f}, {cv_:.3f}); HEM group for the smoke")


def ghost_material():
    """Translucent sheet with a cold rim glow, a thinning hem and a face drawn in UV space.
    FACE_UV holds the eye and mouth centres; scripts/place_face.py rewrites them from the
    baked cloth so the face sits where the head actually is."""
    m = D.materials["Material"]
    nt = m.node_tree
    nt.animation_data_clear()
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (1400, 0)
    uvn = nt.nodes.new("ShaderNodeUVMap")
    uvn.location = (-1400, 0)
    # base: translucent fabric plus a dull diffuse layer
    trans = nt.nodes.new("ShaderNodeBsdfTranslucent")
    trans.inputs["Color"].default_value = (0.70, 0.80, 0.95, 1)
    diff = nt.nodes.new("ShaderNodeBsdfPrincipled")
    diff.inputs["Base Color"].default_value = (0.80, 0.84, 0.90, 1)
    diff.inputs["Roughness"].default_value = 0.8
    diff.inputs["Sheen Weight"].default_value = 0.4
    fab = nt.nodes.new("ShaderNodeMixShader")
    fab.inputs["Fac"].default_value = 0.55
    nt.links.new(diff.outputs[0], fab.inputs[1])
    nt.links.new(trans.outputs[0], fab.inputs[2])
    # cold rim glow, broken up by slow 4D noise
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs["Blend"].default_value = 0.32
    rim_ramp = nt.nodes.new("ShaderNodeValToRGB")
    rim_ramp.color_ramp.elements[0].position = 0.10
    rim_ramp.color_ramp.elements[1].position = 0.85
    nt.links.new(lw.outputs["Fresnel"], rim_ramp.inputs["Fac"])
    shim = nt.nodes.new("ShaderNodeTexNoise")
    shim.noise_dimensions = "4D"
    shim.inputs["Scale"].default_value = 3.2
    shim.inputs["Detail"].default_value = 4.0
    shim.inputs["W"].default_value = 0.0
    shim.inputs["W"].keyframe_insert("default_value", frame=1)
    shim.inputs["W"].default_value = 24.0
    shim.inputs["W"].keyframe_insert("default_value", frame=FE)
    glow_amt = math_node(nt, "MULTIPLY_ADD", rim_ramp.outputs["Color"], 3.2)
    glow_amt.inputs[2].default_value = 0.18                  # a faint glow everywhere
    glow_n = math_node(nt, "MULTIPLY", glow_amt.outputs[0], shim.outputs["Fac"])
    gk = nt.nodes.new("ShaderNodeValue")
    gk.name = "GhostGlow"
    gk.outputs[0].default_value = 1.0
    glow_k = math_node(nt, "MULTIPLY", glow_n.outputs[0], gk.outputs[0])
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = (0.42, 0.74, 1.0, 1)
    nt.links.new(glow_k.outputs[0], em.inputs["Strength"])
    body = nt.nodes.new("ShaderNodeAddShader")
    nt.links.new(fab.outputs[0], body.inputs[0])
    nt.links.new(em.outputs[0], body.inputs[1])
    # face masks in UV space
    sepuv = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(uvn.outputs["UV"], sepuv.inputs[0])

    def value(name, v):
        n_ = nt.nodes.new("ShaderNodeValue")
        n_.name = name
        n_.outputs[0].default_value = v
        return n_.outputs[0]

    # FaceJ maps a UV offset to face units (left, up) in scene units. place_face.py measures
    # it on the baked cloth, so an eye keeps its shape however the UV map stretches there.
    ja, jb, jc, jd = (value("FaceJ_" + k, v) for k, v in (("a", 1.0), ("b", 0.0), ("c", 0.0), ("d", 1.0)))

    def lin(p, q, u_, v_):
        m1 = math_node(nt, "MULTIPLY", p, u_)
        m2 = math_node(nt, "MULTIPLY_ADD", q, v_)
        nt.links.new(m1.outputs[0], m2.inputs[2])
        return m2.outputs[0]

    def ellipse(name, cu, cv, rx, ry, soft=0.25):
        du = math_node(nt, "SUBTRACT", sepuv.outputs["X"], value(name + "_u", cu)).outputs[0]
        dv = math_node(nt, "SUBTRACT", sepuv.outputs["Y"], value(name + "_v", cv)).outputs[0]
        sx = math_node(nt, "DIVIDE", lin(ja, jb, du, dv), value(name + "_rx", rx))
        sy = math_node(nt, "DIVIDE", lin(jc, jd, du, dv), value(name + "_ry", ry))
        q = nt.nodes.new("ShaderNodeVectorMath")
        q.operation = "LENGTH"
        cxyz = nt.nodes.new("ShaderNodeCombineXYZ")
        nt.links.new(sx.outputs[0], cxyz.inputs["X"])
        nt.links.new(sy.outputs[0], cxyz.inputs["Y"])
        nt.links.new(cxyz.outputs[0], q.inputs[0])
        mr = nt.nodes.new("ShaderNodeMapRange")              # 1 inside, 0 outside, soft edge
        mr.inputs["From Min"].default_value = 1.0
        mr.inputs["From Max"].default_value = 1.0 - soft
        mr.interpolation_type = "SMOOTHSTEP"
        nt.links.new(q.outputs["Value"], mr.inputs["Value"])
        return mr.outputs["Result"], q.outputs["Value"]

    er = 0.012                                                # placeholder sizes: place_face.py sets them
    eyeL, dL = ellipse("EyeL", CROWN_UV[0] - 0.08, CROWN_UV[1] + 0.02, er, er * 1.4)
    eyeR, dR = ellipse("EyeR", CROWN_UV[0] - 0.08, CROWN_UV[1] - 0.02, er, er * 1.4)
    mouth, dM = ellipse("Mouth", CROWN_UV[0] - 0.11, CROWN_UV[1], er * 0.8, er * 1.1)
    eyes = math_node(nt, "MAXIMUM", eyeL, eyeR)
    face = math_node(nt, "MAXIMUM", eyes.outputs[0], mouth)
    # what fills the holes: dark, with an ember far inside, or a cold glow for FACE == glow
    ek = nt.nodes.new("ShaderNodeValue")
    ek.name = "EyeGlow"
    ek.outputs[0].default_value = 0.0
    dmin = math_node(nt, "MINIMUM", dL, dR)
    core = nt.nodes.new("ShaderNodeMapRange")
    core.inputs["From Min"].default_value = 0.9
    core.inputs["From Max"].default_value = 0.0
    nt.links.new(dmin.outputs[0], core.inputs["Value"])
    estr = math_node(nt, "MULTIPLY", core.outputs["Result"], ek.outputs[0])
    hole = nt.nodes.new("ShaderNodeBsdfPrincipled")
    hole.inputs["Base Color"].default_value = (0.004, 0.004, 0.006, 1)
    hole.inputs["Roughness"].default_value = 1.0
    if FACE == "glow":
        hole.inputs["Emission Color"].default_value = (0.75, 0.95, 1.0, 1)
        estr2 = math_node(nt, "MULTIPLY", estr.outputs[0], 9.0)
    else:
        hole.inputs["Emission Color"].default_value = (1.0, 0.28, 0.05, 1)
        estr2 = math_node(nt, "MULTIPLY", estr.outputs[0], 3.0)
    hole.name, estr2.name = "FaceHole", "FaceHoleGain"
    nt.links.new(estr2.outputs[0], hole.inputs["Emission Strength"])
    faced = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(face.outputs[0], faced.inputs["Fac"])
    nt.links.new(body.outputs[0], faced.inputs[1])
    nt.links.new(hole.outputs[0], faced.inputs[2])
    # the hem thins out
    duc = math_node(nt, "SUBTRACT", sepuv.outputs["X"], CROWN_UV[0])
    dvc = math_node(nt, "SUBTRACT", sepuv.outputs["Y"], CROWN_UV[1])
    cc = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(duc.outputs[0], cc.inputs["X"])
    nt.links.new(dvc.outputs[0], cc.inputs["Y"])
    rl = nt.nodes.new("ShaderNodeVectorMath")
    rl.operation = "LENGTH"
    nt.links.new(cc.outputs[0], rl.inputs[0])
    thin = nt.nodes.new("ShaderNodeMapRange")
    thin.inputs["From Min"].default_value = TRIM_UV - 0.10
    thin.inputs["From Max"].default_value = TRIM_UV + 0.01
    thin.inputs["To Min"].default_value = 0.0
    thin.inputs["To Max"].default_value = 0.7
    thin.interpolation_type = "SMOOTHSTEP"
    nt.links.new(rl.outputs["Value"], thin.inputs["Value"])
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    final = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(thin.outputs["Result"], final.inputs["Fac"])
    nt.links.new(faced.outputs[0], final.inputs[1])
    nt.links.new(tr.outputs[0], final.inputs[2])
    nt.links.new(final.outputs[0], out.inputs["Surface"])
    m.surface_render_method = "DITHERED"
    m.use_transparent_shadow = True
    linear_keys(nt)
    # eyes: nothing until the rise, a flare when they open, then a steady burn
    eon = GH["eyes_on"]
    for f, v in ((1, 0.0), (eon - 4, 0.0), (eon + 3, 2.6), (eon + 20, 1.0), (GH["release"][0], 1.0),
                 (GH["release"][0] + 10, 0.0)):
        ek.outputs[0].default_value = v
        ek.outputs[0].keyframe_insert("default_value", frame=f)
    for f, v in ((1, 0.35), (r0, 0.35), (r1, 1.0), (GH["release"][0], 1.2), (GH["release"][1] + 25, 0.0)):
        gk.outputs[0].default_value = v
        gk.outputs[0].keyframe_insert("default_value", frame=f)
    return m


ghost_material()
ember.data.animation_data_clear()
for f, v in ((1, 6.0), (GH["rise"][0], 6.0), (GH["eyes_on"], 75.0), (GH["release"][0], 90.0), (GH["release"][1] + 12, 0.0)):
    ember.data.energy = v
    ember.data.keyframe_insert("energy", frame=f)
log(f"ghost: material rebuilt (face '{FACE}', placeholder until place_face.py), inner glow keyed")

wind = D.objects.get("FORCE_Wind")
turb = D.objects.get("FORCE_Turbulence")
if wind:
    wind.field.strength = 2.2
    wind.field.noise = 1.8
if turb:
    turb.field.strength = 2.6
    turb.field.size = 1.6
    turb.parent = root                           # the flutter follows the ghost down the hall
    turb.location = (0.0, 0.0, -2.0)


# ============================================================ 9. smoke from the hem
SMOKE = sub("Smoke")
for m in [m for m in cloth.modifiers if m.type == "FLUID"]:
    cloth.modifiers.remove(m)
flow = cloth.modifiers.new("SmokeFlow", "FLUID")
flow.fluid_type = "FLOW"
fs = flow.flow_settings
fs.flow_type = "SMOKE"
fs.flow_behavior = "INFLOW"
fs.flow_source = "MESH"
fs.use_plane_init = True
fs.surface_distance = 0.25
fs.density_vertex_group = "HEM"
fs.use_initial_velocity = True
fs.velocity_factor = 0.35
fs.smoke_color = (0.80, 0.86, 1.0)
fs.temperature = 0.3
fs.subframes = 1
for f, v in ((1, 0.0), (GH["rise"][0] + 20, 0.0), (GH["rise"][1], 0.55), (GH["release"][0] - 5, 0.55),
             (GH["release"][0] + 4, 1.6), (GH["release"][1] + 10, 0.0)):
    fs.density = v
    fs.keyframe_insert("density", frame=f)

bme = bmesh.new()
bmesh.ops.create_icosphere(bme, subdivisions=3, radius=1.0)
burst_me = D.meshes.new("HW_SmokeBurst")
bme.to_mesh(burst_me)
bme.free()
burst = link(D.objects.new("HW_SmokeBurst", burst_me), SMOKE)
burst.location = (-37.4 - 0.3, 0.0, FLOOR_Z + 2.2)
burst.scale = (2.0, 2.0, 1.4)
burst.hide_render = True
burst.display_type = "WIRE"
bf = burst.modifiers.new("Burst", "FLUID")
bf.fluid_type = "FLOW"
bfs = bf.flow_settings
bfs.flow_type = "SMOKE"
bfs.flow_behavior = "INFLOW"
bfs.flow_source = "MESH"
bfs.surface_distance = 0.6
bfs.volume_density = 1.0
bfs.use_initial_velocity = True
bfs.velocity_normal = 2.2
bfs.smoke_color = (0.82, 0.88, 1.0)
bfs.temperature = 0.6
sb0, sb1 = TM["smoke"]["burst"]
for f, v in ((1, 0.0), (sb0 - 1, 0.0), (sb0 + 3, 2.4), (sb1 - 12, 1.0), (sb1, 0.0)):
    bfs.density = v
    bfs.keyframe_insert("density", frame=f)

dom_lo = (-48.0, -11.0, FLOOR_Z)
dom_hi = (5.0, 11.0, FLOOR_Z + 14.0)
dom = link(D.objects.new("HW_SmokeDomain", box_mesh("HW_SmokeDomain", dom_lo, dom_hi)), SMOKE)
dom.display_type = "WIRE"
dm = dom.modifiers.new("SmokeDomain", "FLUID")
dm.fluid_type = "DOMAIN"
ds = dm.domain_settings
ds.domain_type = "GAS"
ds.resolution_max = SMOKE_RES
ds.use_adaptive_domain = True
ds.adapt_margin = 4
ds.adapt_threshold = 0.004
ds.use_dissolve_smoke = True
ds.dissolve_speed = 55
ds.use_dissolve_smoke_log = True
ds.vorticity = 0.18
ds.alpha = -0.08                              # the smoke is heavy: it sinks and pools in the mist
ds.beta = 0.25
ds.use_noise = SMOKE_RES >= 160
ds.noise_scale = 2
ds.noise_strength = 1.1
ds.cache_type = "ALL"
ds.cache_data_format = "OPENVDB"
ds.openvdb_cache_compress_type = "BLOSC"
ds.openvdb_data_depth = "16"
ds.cache_directory = "//blendcache_smoke"
ds.cache_frame_start = TM["smoke"]["start"]
ds.cache_frame_end = FE
smat, snt2, sout2 = new_mat("HW_SmokeVolume")
sattr = snt2.nodes.new("ShaderNodeAttribute")
sattr.attribute_name = "density"
sdens = math_node(snt2, "MULTIPLY", sattr.outputs["Fac"], 2.2)
spv = snt2.nodes.new("ShaderNodeVolumePrincipled")
spv.inputs["Color"].default_value = (0.78, 0.84, 0.96, 1)
spv.inputs["Anisotropy"].default_value = 0.3
semi = math_node(snt2, "MULTIPLY", sattr.outputs["Fac"], 0.12)
spv.inputs["Emission Color"].default_value = (0.45, 0.75, 1.0, 1)
snt2.links.new(sdens.outputs[0], spv.inputs["Density"])
snt2.links.new(semi.outputs[0], spv.inputs["Emission Strength"])
snt2.links.new(spv.outputs["Volume"], sout2.inputs["Volume"])
dom.data.materials.append(smat)
log(f"smoke: hem flow + collapse burst, domain {dom_lo}..{dom_hi} at resolution {SMOKE_RES}")


# ============================================================ 10. cameras and cuts
CAMS = sub("Cameras")
for nm in [o.name for o in D.objects if o.name.startswith(("CAM_A_", "CAM_B_", "CAM_C_"))]:
    D.objects.remove(D.objects[nm], do_unlink=True)
aim = D.objects["CAM_AIM"]
aim.location = (-0.3, 0.0, 1.6)
aim_head = link(D.objects.new("HW_AimHead", None), CAMS)
aim_head.parent = root
aim_head.location = (-0.3, 0.0, 3.9)
aim_end = link(D.objects.new("HW_AimVanish", None), CAMS)
aim_end.location = (-38.0, 0.0, 4.8)
aim_end.keyframe_insert("location", frame=SHOT["SH05_vanish"])
aim_end.location = (-38.0, 0.0, 2.2)
aim_end.keyframe_insert("location", frame=GH["sink"][1])


def build_cam(name, lens, fstop, target, keys, shake, phase, focus=None):
    rig = link(D.objects.new("HW_" + name + "_rig", None), CAMS)
    rig.empty_display_type = "ARROWS"
    con = rig.constraints.new("TRACK_TO")
    con.target = target
    con.track_axis = "TRACK_NEGATIVE_Z"
    con.up_axis = "UP_Y"
    cd = D.cameras.new("HW_" + name)
    cam = link(D.objects.new("HW_" + name, cd), CAMS)
    cam.parent = rig
    cd.sensor_fit = "HORIZONTAL"
    cd.sensor_width = 36.0
    cd.lens = lens
    cd.clip_start = 0.1
    cd.clip_end = 700.0
    cd.dof.use_dof = True
    cd.dof.aperture_fstop = fstop
    cd.dof.aperture_blades = 6
    cd.dof.focus_object = focus or target
    for f, loc in keys:
        rig.location = Vector(loc)
        rig.keyframe_insert("location", frame=f)
    for fc in rig.animation_data.action.fcurves:
        for k in fc.keyframe_points:
            k.interpolation = "BEZIER"
            k.easing = "EASE_IN_OUT"
    cam.rotation_euler = (0, 0, 0)
    cam.animation_data_create()
    cam.animation_data.action = D.actions.new("HW_" + name + "Shake")
    for idx in (0, 1, 2):
        fc = cam.animation_data.action.fcurves.new("rotation_euler", index=idx)
        fc.keyframe_points.insert(1, 0.0)
        add_noise(fc, 60.0 + idx * 15, shake * (0.55 if idx == 2 else 1.0), phase + idx * 4.7)
    return cam


# SH01a: the moon framed in the second window, bats crossing, a slow push toward it
win2 = Vector((WIN_X[1], WALL_Y, 0.0))
moon_aim = link(D.objects.new("HW_AimMoon", None), CAMS)
cam_m0 = Vector((WIN_X[1] - 5.2, 11.8, 3.3))
moon_aim.location = cam_m0 - MOON_D * 30.0
camM = build_cam("CAM_1_moon", 50.0, 5.6, moon_aim, [(SHOT["SH01_moon"], cam_m0), (SHOT["SH01b_reveal"] - 1, cam_m0 + Vector((0.6, 1.4, 0.05)))], 0.0012, 2.0)
for i, b in enumerate(BATS):                   # bats cross the moon, left to right as seen
    side = Vector((MOON_D.y, -MOON_D.x, 0)).normalized()
    centre = cam_m0 - MOON_D * (150.0 + 25 * i)
    f0 = SHOT["SH01_moon"] + 6 + 14 * i
    b.location = centre - side * (40 + 6 * i) + Vector((0, 0, -6 + 5 * i))
    b.keyframe_insert("location", frame=f0)
    b.location = centre + side * (40 + 6 * i) + Vector((0, 0, 4 - 3 * i))
    b.keyframe_insert("location", frame=f0 + 60)
    zt = MOON_D.normalized()
    xt = side.cross(zt).normalized()
    b.rotation_euler = Matrix((xt, side, zt)).transposed().to_euler("XYZ")
    linear_keys(b)
# SH01b: the flash shows the heap on the floor among the lanterns
camR = build_cam("CAM_2_reveal", 32.0, 2.8, aim, [(SHOT["SH01b_reveal"], (15.5, -8.5, 2.4)), (SHOT["SH02_rise"] - 1, (13.0, -7.4, 2.6))], 0.0018, 5.5)
# SH02: the rise, a crane up with it
camA = build_cam("CAM_3_rise", 28.0, 2.8, aim, [(SHOT["SH02_rise"], (12.5, -7.0, 2.2)), (r0, (12.0, -8.0, 3.0)), (r1 + 20, (10.5, -10.5, 8.2)), (SHOT["SH03_drift"] - 1, (9.0, -11.0, 8.8))], 0.0016, 1.3)
# SH03: the drift, tracking alongside with the windows behind it


def root_x(frame):
    return fcurve(root, "location", 0).evaluate(frame)


trk = [(f, (root_x(f) - 4.0, -11.5, 4.6 + 0.4 * math.sin(f / 60))) for f in range(SHOT["SH03_drift"], SHOT["SH04_approach"], 64)]
trk.append((SHOT["SH04_approach"] - 1, (root_x(SHOT["SH04_approach"] - 1) - 4.0, -11.5, 4.8)))
camT = build_cam("CAM_4_drift", 26.0, 2.8, aim, trk, 0.0020, 7.9)
# SH04: low and ahead; it comes at the lens and lunges
camB = build_cam("CAM_5_approach", 30.0, 2.4, aim_head, [(SHOT["SH04_approach"], (-42.5, 2.2, 2.5)), (SHOT["SH05_vanish"] - 1, (-41.0, 1.6, 2.9))], 0.0030, 3.3)
# SH05: wide and high in front of it; the collapse and the lanterns going out
camC = build_cam("CAM_6_vanish", 28.0, 4.0, aim_end, [(SHOT["SH05_vanish"], (-53.0, 13.0, 12.0)), (FE, (-56.0, 15.0, 13.5))], 0.0011, 12.4)

for mk in list(sc.timeline_markers):
    sc.timeline_markers.remove(mk)
for (nm, fr), cam in zip(sorted(SHOT.items(), key=lambda kv: kv[1]), (camM, camR, camA, camT, camB, camC)):
    mk = sc.timeline_markers.new(nm, frame=fr)
    mk.camera = cam
sc.camera = camM
log("cameras: 6 rigs bound to markers " + ", ".join(f"{k}@{v}" for k, v in sorted(SHOT.items(), key=lambda kv: kv[1])))


# ============================================================ 11. cues: flicker, gutter, lanterns out, lightning
def flicker(idb_light, base_w, prop_obs, seed, out_frame=None, dips=()):
    """Flicker a light and the 'flicker' property of its glowing parts with identical noise."""
    ph = 10.0 + seed * 7.3
    targets = [(idb_light.data, "energy", base_w)] + [(o, '["flicker"]', 1.0) for o in prop_obs]
    for idb, path, base in targets:
        pts = [(1, base)]
        for f, depth in dips:                    # a candle gutters as the ghost passes
            pts += [(f - 14, base), (f - 3, base * depth), (f + 9, base * (0.5 + depth / 2)), (f + 24, base)]
        if out_frame:
            pts += [(out_frame - 7, base), (out_frame - 3, base * 1.25), (out_frame, 0.0)]
        for f, v in sorted(pts):
            if path == "energy":
                idb.energy = v
                idb.keyframe_insert("energy", frame=f)
            else:
                idb["flicker"] = v
                idb.keyframe_insert(path, frame=f)
        fc = idb.animation_data.action.fcurves.find(path)
        add_noise(fc, 3.2, 0.28 * base, ph, 1, out_frame or FE + 50, 0)


for i, (nm, (ob, lt)) in enumerate(PUMPKINS.items()):
    of = TM["pumpkins_out"][OUT_ORDER.index(nm)] if nm in OUT_ORDER else None
    if of:
        ob["out_frame"] = of
    flicker(lt, lt.data.energy, [ob], i, out_frame=of)
for i, (nm, (rootc, lt, flames)) in enumerate(CANDLES.items()):
    cx = rootc.location.x
    pass_f = None
    for f in range(r1, GH["release"][0]):
        if abs(root_x(f) - cx) < 1.0:
            pass_f = f
            break
    dips = [(pass_f, 0.3)] if pass_f else []
    flicker(lt, lt.data.energy, flames, 40 + i, dips=dips)

for L in TM["lightning"]:
    f0 = L["frame"]
    for off, ln, k in L["flashes"]:
        for f, v in ((f0 + off - 1, 0.0), (f0 + off, k), (f0 + off + ln, 0.0)):
            lsun.data.energy = v * 14.0
            lsun.data.keyframe_insert("energy", frame=f)
            wflash.outputs[0].default_value = 1.0 + v * 9.0
            wflash.outputs[0].keyframe_insert("default_value", frame=f)
for idb in (lsun.data, wn):
    ad = idb.animation_data
    if ad and ad.action:
        for fc in ad.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
log("cues: lantern and candle flicker, candles gutter as it passes, 5 lanterns go out, 3 lightning strikes")


# ============================================================ 12. compositor
sc.use_nodes = True
sc.render.use_compositing = True
cnt = sc.node_tree
cnt.nodes.clear()
rl = cnt.nodes.new("CompositorNodeRLayers")
glow_n = cnt.nodes.new("CompositorNodeGlare")
glow_n.glare_type = "FOG_GLOW"
glow_n.quality = "HIGH"
glow_n.mix = -0.62
glow_n.threshold = 0.55
glow_n.size = 9
strk = cnt.nodes.new("CompositorNodeGlare")
strk.glare_type = "STREAKS"
strk.quality = "MEDIUM"
strk.mix = -0.93
strk.threshold = 2.5
strk.streaks = 4
strk.angle_offset = math.radians(12)
strk.fade = 0.86
cb = cnt.nodes.new("CompositorNodeColorBalance")
cb.correction_method = "LIFT_GAMMA_GAIN"
cb.lift = (0.985, 1.0, 1.035)                  # teal in the shadows (neutral lift is 1.0)
cb.gamma = (0.99, 1.0, 1.02)
cb.gain = (1.06, 1.0, 0.94)                   # warm highlights
ell = cnt.nodes.new("CompositorNodeEllipseMask")
ell.width, ell.height = 1.25, 1.32
blur = cnt.nodes.new("CompositorNodeBlur")
blur.filter_type = "FAST_GAUSS"
blur.size_x = blur.size_y = 210
vig = cnt.nodes.new("CompositorNodeMixRGB")
vig.blend_type = "MULTIPLY"
vig.inputs["Fac"].default_value = 0.40
ldn = cnt.nodes.new("CompositorNodeLensdist")
ldn.inputs["Distortion"].default_value = 0.006
ldn.inputs["Dispersion"].default_value = 0.006
comp = cnt.nodes.new("CompositorNodeComposite")
view = cnt.nodes.new("CompositorNodeViewer")
L_ = cnt.links.new
L_(rl.outputs["Image"], glow_n.inputs["Image"])
L_(glow_n.outputs["Image"], strk.inputs["Image"])
L_(strk.outputs["Image"], cb.inputs["Image"])
L_(cb.outputs["Image"], vig.inputs[1])
L_(ell.outputs["Mask"], blur.inputs["Image"])
L_(blur.outputs["Image"], vig.inputs[2])
L_(vig.outputs["Image"], ldn.inputs["Image"])
L_(ldn.outputs["Image"], comp.inputs["Image"])
L_(ldn.outputs["Image"], view.inputs["Image"])
for i, n in enumerate(cnt.nodes):
    n.location = (i * 220, 0)
log("compositor: glow on flames, eyes and moon; teal-orange grade; heavier vignette")


# ============================================================ 13. render settings
sc.frame_start = FS
sc.frame_end = FE
sc.render.fps = FPS
sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
sc.render.resolution_percentage = 100
sc.render.use_motion_blur = True
sc.render.motion_blur_shutter = 0.5
sc.view_settings.view_transform = "AgX"
sc.view_settings.look = "AgX - Medium High Contrast"
sc.view_settings.exposure = 0.4
sc.render.image_settings.file_format = "PNG"
sc.render.image_settings.color_mode = "RGB"
sc.render.image_settings.compression = 15
sc.render.filepath = "//renders/frames/frame_"
sc.render.use_overwrite = False
sc.render.use_placeholder = True
ee = sc.eevee
ee.taa_render_samples = 64
ee.use_raytracing = True
ee.ray_tracing_options.resolution_scale = "1"
ee.volumetric_start = 0.3
ee.volumetric_end = 220.0
ee.volumetric_tile_size = "4"
ee.volumetric_samples = 96
ee.use_volumetric_shadows = True
ee.volumetric_shadow_samples = 32
ee.shadow_ray_count = 2
ee.shadow_step_count = 8
cy = sc.cycles
cy.samples = 256
cy.use_adaptive_sampling = True
cy.adaptive_threshold = 0.02
cy.use_denoising = True
cy.denoiser = "OPENIMAGEDENOISE"
cy.denoising_input_passes = "RGB_ALBEDO_NORMAL"
cy.max_bounces = 6
cy.diffuse_bounces = 2
cy.glossy_bounces = 2
cy.transmission_bounces = 4
cy.volume_bounces = 1
cy.transparent_max_bounces = 12
cy.caustics_reflective = False
cy.caustics_refractive = False
cy.volume_step_rate = 1.5
cy.volume_max_steps = 256
cy.use_animated_seed = True
cy.use_light_tree = True
sc.render.engine = "CYCLES" if ENGINE == "CYCLES" else "BLENDER_EEVEE_NEXT"
log(f"render: {sc.render.engine}, frames {FS}-{FE} ({(FE - FS + 1) / FPS:.1f} s) at 1920x1080")


# ============================================================ 14. save
sc.frame_set(FS)
path = OUT or D.filepath
bpy.ops.wm.save_as_mainfile(filepath=path, compress=True)
print(f"halloween.py: saved {path}", flush=True)
