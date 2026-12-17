"""
bake_smoke.py - bake the smoke that pours off the ghost's hem and bursts out when it falls.

    blender -b Ghost.blend --factory-startup -P scripts/bake_smoke.py -- [--res N] [--noise | --no-noise]

Run it after scripts/bake_cloth.py: the smoke is emitted from the baked cloth (the HEM vertex
group), so the cloth cache has to exist first.

Unlike the cloth's point cache (see bake_cloth.py), Mantaflow's bake operator does work in
background mode: called from Python it runs synchronously instead of starting a UI job. It
needs the domain as the active object, which the context override provides. The cache is
OpenVDB, half-float, Blosc-compressed, in //blendcache_smoke, and is gitignored like the
cloth cache.

Do not call bpy.ops.fluid.free_all() first. Unlike bake_all, it starts a job in another
thread, which is still freeing grids when bake_all begins, and Mantaflow then crashes at the
first frame ("can't clean grid cache, some grids are still in use", or a segfault). The old
cache folder is deleted directly instead.
"""
import bpy, sys, os, time, shutil

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
sc = bpy.context.scene
dom = bpy.data.objects["HW_SmokeDomain"]
dm = next(m for m in dom.modifiers if m.type == "FLUID")
ds = dm.domain_settings
if "--res" in argv:
    ds.resolution_max = int(argv[argv.index("--res") + 1])
if "--noise" in argv:
    ds.use_noise = True
if "--no-noise" in argv:
    ds.use_noise = False
if not dm.show_viewport:
    dm.show_viewport = True
if not dm.show_render:
    dm.show_render = True

cache = bpy.path.abspath(ds.cache_directory)
here = os.path.dirname(bpy.data.filepath)
if os.path.isdir(cache) and os.path.commonpath([here, os.path.abspath(cache)]) == here:
    shutil.rmtree(cache)                 # only ever a cache folder beside the .blend

print(f"baking smoke {ds.cache_frame_start}-{ds.cache_frame_end}  resolution {ds.resolution_max}"
      f"  noise {'x%d' % ds.noise_scale if ds.use_noise else 'off'}  cache {ds.cache_directory}", flush=True)
t0 = time.time()
with bpy.context.temp_override(object=dom, active_object=dom, selected_objects=[dom], scene=sc):
    bpy.ops.fluid.bake_all()
dt = time.time() - t0

size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(cache) for f in fs) if os.path.isdir(cache) else 0
n = ds.cache_frame_end - ds.cache_frame_start + 1
print(f"SMOKE BAKE DONE {dt / 60:.1f} min for {n} frames = {dt / n:.2f}s/frame, cache {size / 2**30:.2f} GB", flush=True)
bpy.ops.wm.save_mainfile()
