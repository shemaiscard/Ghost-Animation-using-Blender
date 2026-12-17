"""
place_face.py - put the ghost's face where its head actually is.

    blender -b Ghost.blend --factory-startup -P scripts/place_face.py -- [--frame 480]

scripts/halloween.py draws the face (two eyes and an O of a mouth) in the sheet's UV space.
Where the front of the head lands in that UV space depends on how the cloth drapes, so this
script measures it on the baked cloth. At a hovering frame it finds the fabric in front of
the head at eye and mouth height, reads the UV coordinates there, and fits the local mapping
from UV offsets to scene units, so the eyes keep their shape however the UV map stretches.
The numbers go into the ghost material's Value nodes.

Run it after scripts/bake_cloth.py. Running scripts/halloween.py again resets the face, and
needs a new cloth bake anyway.
"""
import bpy, sys, math
import numpy as np
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
FRAME = int(argv[argv.index("--frame") + 1]) if "--frame" in argv else 480

# azimuth (degrees, + is the ghost's left), elevation (degrees), half-width, half-height (units)
FEATURES = {
    "EyeL": (24.0, 6.0, 0.085, 0.12),
    "EyeR": (-24.0, 6.0, 0.085, 0.12),
    "Mouth": (0.0, -30.0, 0.06, 0.085),
}

sc = bpy.context.scene
D = bpy.data
cloth, head, root = D.objects["CLOTH"], D.objects["Sphere"], D.objects["GHOST_ROOT"]
nodes = D.materials["Material"].node_tree.nodes
for n in ("FaceJ_a", "EyeL_u", "Mouth_ry"):
    assert n in nodes, f"ghost material has no {n}: run scripts/halloween.py first"

# the smoke domain is not needed here and must not run unbaked
domains = [m for o in D.objects for m in o.modifiers
           if m.type == "FLUID" and m.fluid_type == "DOMAIN" and m.show_viewport]
for m in domains:
    m.show_viewport = False

sc.frame_set(FRAME)
dg = bpy.context.evaluated_depsgraph_get()
ev = cloth.evaluated_get(dg)
me = ev.to_mesh()
mw = ev.matrix_world
P = np.array([tuple(mw @ v.co) for v in me.vertices])
ev.to_mesh_clear()
UV = np.zeros((len(cloth.data.vertices), 2))         # UVs do not move with the simulation
uvl = cloth.data.uv_layers.active.data
for poly in cloth.data.polygons:
    for li, vi in zip(poly.loop_indices, poly.vertices):
        UV[vi] = uvl[li].uv

H = np.array(head.matrix_world.translation)
r = max(head.dimensions) / 2
F = np.array(root.matrix_world.to_3x3() @ Vector((-1.0, 0.0, 0.0)))
F[2] = 0.0
F /= np.linalg.norm(F)
Z = np.array((0.0, 0.0, 1.0))
LEFT = np.cross(Z, F)
rel = P - H
dist = np.linalg.norm(rel, axis=1)
dirs = rel / dist[:, None]
near = (dist > 0.7 * r) & (dist < r + 0.9)
if near.sum() < 50:
    sys.exit(f"place_face: only {near.sum()} cloth vertices near the head at frame {FRAME}; is the cloth baked?")


def locate(az, el):
    a, e = math.radians(az), math.radians(el)
    d = math.cos(e) * math.cos(a) * F + math.cos(e) * math.sin(a) * LEFT + math.sin(e) * Z
    score = np.where(near, dirs @ d, -2.0)
    best = np.argsort(score)[-4:]
    w = np.exp((score[best] - score[best].max()) * 400.0)
    uv = (UV[best] * w[:, None]).sum(0) / w.sum()
    pos = (P[best] * w[:, None]).sum(0) / w.sum()
    return uv, pos, float(score[best].max())


found = {name: locate(az, el) for name, (az, el, _, _) in FEATURES.items()}
for name, (uv, pos, s) in found.items():
    if s < 0.97:
        print(f"  warning: {name} direction matched only to {s:.3f}; the face may be off", flush=True)

# local fit: UV offset = J @ (left, up) offset, from the front-facing cloth round the eyes
centre = (found["EyeL"][1] + found["EyeR"][1]) / 2
uv_c = (found["EyeL"][0] + found["EyeR"][0]) / 2
sel = near & (np.linalg.norm(P - centre, axis=1) < 0.6) & (dirs @ F > 0.3)
dP = P[sel] - centre
X = np.stack([dP @ LEFT, dP @ Z], axis=1)
dUV = UV[sel] - uv_c
J = np.linalg.lstsq(X, dUV, rcond=None)[0].T
Jinv = np.linalg.inv(J)
for k, v in zip("abcd", Jinv.flatten()):
    nodes["FaceJ_" + k].outputs[0].default_value = float(v)
for name, (az, el, rx, ry) in FEATURES.items():
    uv = found[name][0]
    nodes[name + "_u"].outputs[0].default_value = float(uv[0])
    nodes[name + "_v"].outputs[0].default_value = float(uv[1])
    nodes[name + "_rx"].outputs[0].default_value = rx
    nodes[name + "_ry"].outputs[0].default_value = ry
    print(f"  {name}: uv ({uv[0]:.4f}, {uv[1]:.4f}) match {found[name][2]:.3f}", flush=True)
print(f"  fit on {int(sel.sum())} vertices; UV units per scene unit about {np.sqrt(abs(np.linalg.det(J))):.4f}", flush=True)

for m in domains:
    m.show_viewport = True
sc.frame_set(sc.frame_start)
bpy.ops.wm.save_mainfile()
print(f"place_face.py: face placed from frame {FRAME}", flush=True)
