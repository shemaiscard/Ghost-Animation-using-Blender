"""Screenshots of the Blender interface and viewport modes for the README.

Runs with the interface (not -b):
  blender -M --factory-startup Ghost.blend -P scripts/docs/blender_shots.py -- OUT_DIR 760
Then: python3 scripts/docs/assemble_shots.py OUT_DIR
Never saves the .blend. Writes PNGs and frame.json (camera frame rectangle per view shot).
"""
import bpy, json, os, sys
from bpy_extras.view3d_utils import location_3d_to_region_2d

argv = sys.argv[sys.argv.index("--") + 1:]
OUT, FRAME = argv[0], int(argv[1])
os.makedirs(OUT, exist_ok=True)
prefs = bpy.context.preferences
prefs.filepaths.use_auto_save_temporary_files = False
prefs.filepaths.temporary_directory = OUT
prefs.view.show_splash = False
LOG = open(os.path.join(OUT, "log.txt"), "w")
def log(*a):
    print(*a, file=LOG, flush=True)

rects = {}
GHOST = bpy.data.objects["CLOTH"]


def win():
    return bpy.context.window_manager.windows[0]


def area(t):
    return max((a for a in win().screen.areas if a.type == t), key=lambda a: a.width * a.height)


def ov(a):
    r = [r for r in a.regions if r.type == "WINDOW"][0]
    return dict(window=win(), screen=win().screen, area=a, region=r)


def select_ghost():
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    GHOST.select_set(True)
    bpy.context.view_layer.objects.active = GHOST


def compiling():
    try:
        return bpy.app.is_job_running("SHADER_COMPILATION")
    except Exception:
        return False


def shot_window(name):
    with bpy.context.temp_override(**ov(area("VIEW_3D"))):
        bpy.ops.screen.screenshot(filepath=os.path.join(OUT, name + ".png"))
    log("window", name)


def shot_area(name, a):
    with bpy.context.temp_override(**ov(a)):
        bpy.ops.screen.screenshot_area(filepath=os.path.join(OUT, name + ".png"))
    log("area", name, a.width, a.height)


def cam_rect(a):
    """Camera frame corners in area pixels, top-left origin."""
    o = ov(a)
    reg, rv3d = o["region"], a.spaces.active.region_3d
    sc = bpy.context.scene
    cam = sc.camera
    pts = [location_3d_to_region_2d(reg, rv3d, cam.matrix_world @ v) for v in cam.data.view_frame(scene=sc)]
    xs, ys = [p.x for p in pts], [p.y for p in pts]
    rx, ry = reg.x - a.x, reg.y - a.y
    return [rx + min(xs), a.height - (ry + max(ys)), rx + max(xs), a.height - (ry + min(ys))]


# ---- the steps; each returns the seconds to wait before the next one
state = {"i": 0, "wait_compile": False}


def prep_nodes(nt):
    """Show only the connected sockets. In memory only: the .blend is never saved."""
    for n in nt.nodes:
        n.hide = False
        n.select = False
        for sk in list(n.inputs) + list(n.outputs):
            sk.hide = not sk.is_linked


def place_nodes(nt):
    """Columns by longest path to the output, stacked by drawn height."""
    down = {n.name: [] for n in nt.nodes}
    for l in nt.links:
        down[l.from_node.name].append(l.to_node.name)
    depth = {}
    def d(k):
        if k not in depth:
            ds = [d(m) for m in down[k]]
            depth[k] = 1 + max(ds) if ds else 0
        return depth[k]
    cols = {}
    for n in nt.nodes:
        cols.setdefault(d(n.name), []).append(n)
    def size(n):
        w, h = n.dimensions
        return (w or 150.0, h or 30.0 + 22.0 * sum(not sk.hide for sk in list(n.inputs) + list(n.outputs)))
    ymid, x = {}, 0.0
    for c in sorted(cols):
        ns = cols[c]
        if c:
            ns.sort(key=lambda n: -sum(ymid[m] for m in down[n.name]) / max(1, len(down[n.name])))
        wmax = max(size(n)[0] for n in ns)
        x -= wmax + 70.0 if c else 0.0
        H = sum(size(n)[1] for n in ns) + 30.0 * (len(ns) - 1)
        y = H / 2
        for n in ns:
            n.location = (x + wmax - size(n)[0], y)
            ymid[n.name] = y - size(n)[1] / 2
            y -= size(n)[1] + 30.0
    log("nodes laid out", len(nt.nodes), "columns", len(cols), "dims sample", tuple(nt.nodes[0].dimensions))


def s_start():
    prep_nodes(GHOST.active_material.node_tree)
    sc = bpy.context.scene
    sc.frame_set(FRAME)
    win().workspace = bpy.data.workspaces["Layout"]
    return 3.0


def s_layout():
    sc = bpy.context.scene
    a = area("VIEW_3D")
    sp = a.spaces.active
    sp.shading.type = "SOLID"
    sp.shading.color_type = "MATERIAL"
    sp.shading.show_cavity = True
    sp.overlay.show_overlays = True
    rv = sp.region_3d
    rv.view_perspective = "PERSP"
    cam = bpy.data.objects["HW_CAM_4_drift"]
    from mathutils import Vector
    ge = GHOST.evaluated_get(bpy.context.evaluated_depsgraph_get())
    tgt = ge.matrix_world @ (sum((Vector(b) for b in ge.bound_box), Vector()) / 8)
    log("ghost centre", tuple(round(x, 2) for x in tgt))
    from mathutils import Quaternion
    import math
    rv.view_rotation = Quaternion((0, 0, 1), math.radians(-30)) @ cam.matrix_world.to_quaternion()
    rv.view_location = tgt
    rv.view_distance = (cam.matrix_world.translation - tgt).length * 1.3
    sp.lens = 35
    select_ghost()
    p = area("PROPERTIES").spaces.active
    try:
        p.context = "PHYSICS"
    except TypeError:
        pass
    return 4.0


def s_layout_shot():
    shot_window("ui_layout")
    return 0.5


def s_shading():
    win().workspace = bpy.data.workspaces["Shading"]
    return 2.0


def s_shading_setup():
    for a in win().screen.areas:
        if a.type == "FILE_BROWSER":          # would show local folders
            a.type = "OUTLINER"
    select_ghost()
    place_nodes(GHOST.active_material.node_tree)
    a = area("VIEW_3D")
    sp = a.spaces.active
    sp.shading.type = "MATERIAL"
    sp.overlay.show_extras = False            # the active camera's marker sat in front of the ghost
    rv = sp.region_3d
    rv.view_perspective = "PERSP"
    cam = bpy.data.objects["HW_CAM_4_drift"]
    with bpy.context.temp_override(**ov(a)):
        bpy.ops.view3d.view_selected()
    rv.view_rotation = cam.matrix_world.to_quaternion()
    with bpy.context.temp_override(**ov(a)):
        bpy.ops.view3d.view_selected()
    n = area("NODE_EDITOR")
    with bpy.context.temp_override(**ov(n)):
        bpy.ops.node.view_all()
    state["wait_compile"] = True
    return 5.0


def s_shading_shot():
    with bpy.context.temp_override(**ov(area("NODE_EDITOR"))):
        bpy.ops.node.view_all()
    shot_window("ui_shading")
    return 0.5


def s_nodes_full():
    n = area("NODE_EDITOR")
    with bpy.context.temp_override(**ov(n)):
        bpy.ops.screen.screen_full_area(use_hide_panels=True)
    return 2.0


def s_nodes_shot():
    n = area("NODE_EDITOR")
    with bpy.context.temp_override(**ov(n)):
        bpy.ops.node.view_all()
    return 1.5


def s_nodes_shot2():
    shot_area("nodes", area("NODE_EDITOR"))
    for z in range(1, 5):
        with bpy.context.temp_override(**ov(area("NODE_EDITOR"))):
            bpy.ops.view2d.zoom_in()
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)
        shot_area("nodes_z%d" % z, area("NODE_EDITOR"))
    with bpy.context.temp_override(**ov(area("NODE_EDITOR"))):
        bpy.ops.screen.back_to_previous()
    return 2.0


def s_cam_setup():
    win().workspace = bpy.data.workspaces["Layout"]
    return 2.0


def s_cam_full():
    a = area("VIEW_3D")
    with bpy.context.temp_override(**ov(a)):
        bpy.ops.screen.screen_full_area(use_hide_panels=True)
    return 2.0


def s_cam_view():
    a = area("VIEW_3D")
    sp = a.spaces.active
    sp.overlay.show_overlays = False
    sp.region_3d.view_perspective = "CAMERA"
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    with bpy.context.temp_override(**ov(a)):
        bpy.ops.view3d.view_center_camera()
    return 2.0


def mode(name, stype, color="MATERIAL", wire=False, wait=2.5):
    def setup():
        sp = area("VIEW_3D").spaces.active
        sp.shading.type = stype
        if stype == "SOLID":
            sp.shading.color_type = color
            sp.shading.light = "STUDIO"
            sp.shading.show_cavity = True
            sp.shading.show_shadows = False
        if stype == "WIREFRAME":
            sp.shading.wireframe_color_type = color
        sp.overlay.show_overlays = wire
        if wire:
            for k in ("show_floor", "show_axis_x", "show_axis_y", "show_extras", "show_relationship_lines",
                      "show_outline_selected", "show_object_origins", "show_cursor", "show_text", "show_stats"):
                if hasattr(sp.overlay, k):
                    setattr(sp.overlay, k, False)
        if stype in ("MATERIAL", "RENDERED"):
            state["wait_compile"] = True
        return wait

    def shoot():
        a = area("VIEW_3D")
        shot_area("vp_" + name, a)
        rects["vp_" + name] = cam_rect(a)
        return 0.5
    return [setup, shoot]


def s_done():
    json.dump(rects, open(os.path.join(OUT, "frame.json"), "w"), indent=1)
    log("done")
    LOG.close()
    bpy.ops.wm.quit_blender()
    return None


STEPS = [s_start, s_layout, s_layout_shot, s_shading, s_shading_setup, s_shading_shot,
         s_nodes_full, s_nodes_shot, s_nodes_shot2, s_cam_setup, s_cam_full, s_cam_view]
STEPS += mode("solid", "SOLID", "MATERIAL")
STEPS += mode("random", "SOLID", "RANDOM")
STEPS += mode("wire", "WIREFRAME", "OBJECT")
STEPS += mode("material", "MATERIAL", wait=8.0)
STEPS += [s_done]


def tick():
    if state["wait_compile"]:
        if compiling():
            return 1.0
        state["wait_compile"] = False
        return 6.0                      # let the viewport samples settle after compiling
    i = state["i"]
    state["i"] += 1
    try:
        return STEPS[i]()
    except Exception as e:
        log("ERROR in", STEPS[i].__name__, repr(e))
        return 0.5


bpy.app.timers.register(tick, first_interval=4.0)
