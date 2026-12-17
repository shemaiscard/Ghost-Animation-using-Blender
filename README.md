# Ghost Animation Using Cloth Physics in Blender

A cloth-simulation ghost haunts a moonlit stone hall on Halloween night. One minute, five
shots, 1920x1080 at 24 fps, built in Blender 4.2. It began as a Computer Animation & Modeling
project at Kyungdong University; this version rebuilds the set, the lighting, the smoke and the
sound from headless Python scripts.

![The ghost drifting through the moonbeams](docs/images/hero.jpg)

The whole piece is still driven by a single cloth simulation. There is no character model and
no rigged figure: a hidden sphere and cylinder push a 6,491-vertex sheet around, and everything
the viewer reads as a ghost, the hood, the shoulders, the ragged hem, is the fabric solving
against those colliders. The smoke is a Mantaflow simulation emitted from that same fabric.

## The film

`renders/ghost.mp4`

![Contact sheet of the full film](docs/images/contact-sheet.jpg)

Five shots, cut with cameras bound to timeline markers. Picture and sound take their timing
from one file, `scripts/timing.json`, so a lightning flash and its thunder cannot drift apart.

### 1. Lightning (0:00 to 0:08)

![Shot 1](docs/images/shot01-lightning.jpg)

The film opens on the moon through an arched window, with bare branches and a bat crossing it.
A lightning flash then shows the hall: jack-o'-lanterns, candles, mist on the floor, and the
sheet slumped in the middle of it. The thunder arrives 0.9 s after the flash.

### 2. The rise (0:08 to 0:22)

![Shot 2](docs/images/shot02-rise.jpg)

The sheet stirs, holds as if it has noticed the camera, then lifts into a hover. Its eyes light
up as it rises, and the hem starts to smoke.

### 3. The drift (0:22 to 0:38)

![Shot 3](docs/images/shot03-drift.jpg)

The camera tracks beside the ghost as it turns and drifts down the hall through the moonbeams,
smoke trailing off the hem. Candles gutter as it passes. A second, distant flash.

### 4. The approach (0:38 to 0:50)

![Shot 4](docs/images/shot04-approach.jpg)

It comes at the lens while a heartbeat speeds up. The sound drops out for half a second, then a
close lightning strike turns the ghost into a silhouette.

### 5. The vanish (0:50 to 1:00)

![Shot 5](docs/images/shot05-vanish.jpg)

It hesitates, then lets go. The sheet falls in a burst of smoke, the jack-o'-lanterns go out
one by one, and the empty sheet lies in the mist.

![The ending](docs/images/ending.jpg)

## How the scene is built

`scripts/halloween.py` opens the earlier version's scene and adds everything new to a `HALLOWEEN` collection,
which it deletes and rebuilds on every run. Settings it changes are set to absolute values, so
running it twice gives the same file.

**The ghost.** As in the earlier version, a hidden UV sphere (the head) and a cylinder (the shoulders) are
colliders that push the sheet. The earlier sheet was a 17-unit square over a head 0.9 units wide:
its corners hung 12 units from the crown and dragged on the floor at any hover height. The
script cuts it to a round hem with a ragged edge, about 7.6 units from the crown along the
cloth, and the ghost now hovers with the hem 2.4 to 3 units clear of the floor.

The face is drawn in the sheet's UV space, so it moves with the folds. Where the front of the
head lands in UV space depends on the drape, so `scripts/place_face.py` measures it on the
baked cloth: it finds the fabric in front of the head at eye and mouth height, and fits the
local mapping from UV offsets to scene units so the eyes keep their shape. The sheet thins out
toward the hem through a UV-distance ramp into a transparent shader, and a `HEM` vertex group
over the same band is where the smoke comes from.

**Letting go.** The earlier ending keyed `pin_stiffness` from 1.0 to 0.0. That has no effect on
vertices pinned at full weight: Blender locks them to the object, so the crown would have
followed the root down through the floor. A Vertex Weight Mix modifier ahead of the Cloth
modifier now fades the whole `PIN` group to zero over the release, and the cloth reads vertex
weights every frame. The head and shoulder colliders then drop 14 units in 8 frames, faster
than the sheet can fall, and the sheet settles onto the floor by itself.

**The hall.** One wall is rebuilt with twelve pointed-arch windows cut by a boolean, with iron
mullions and stone sills, and a ceiling and end walls close the space. Outside are a moon, bare
trees and bats. Inside are thirteen carved jack-o'-lanterns and eight candle clusters, all
modelled by the script: the pumpkin faces are boolean cuts through a ribbed, solidified shell,
with a point light inside each one.

**Light.** The ten even corridor lamps of the earlier version are gone. Cold moonlight from a Sun lamp comes
through the windows and cuts beams through the haze. The jack-o'-lanterns and candles make warm
pools with dark gaps between them, and a cold point light inside the sheet glows when the eyes
light up. Each flame flickers through a Noise F-modifier on a custom property that both the
light's energy and the flame's emission read, so a flame and its light always move together.
The three lightning flashes are keyed on a second Sun lamp and on the sky's brightness.

**Atmosphere.** A haze volume fills the hall, its density broken up by world-space noise, and a
separate ground-mist volume rolls along the floor up to about 2.5 units. Neither is simulated.

**Smoke.** Mantaflow gas, emitted from the `HEM` vertex group of the cloth itself, plus a burst
emitter keyed at the collapse. Resolution 160 with 2x noise upres, an adaptive domain covering
the ghost's path, and an OpenVDB cache.

**Compositing.** Glare (fog glow on the flames and eyes, faint streaks), lift, gamma and gain
for teal shadows and warm highlights, a vignette and a slight lens distortion. Light film grain
is added at encode time, where it also hides banding in the dark fog.

**Sound.** `scripts/make_audio.py` synthesises the soundtrack with numpy inside Blender's own
Python and normalises it with ffmpeg to -16 LUFS. The layers are wind, a low rumble, thunder
delayed behind each flash by the sound's travel time, an original music-box tune at the start
and the end, a theremin line during the drift, a formant-filtered moan, a heartbeat, cloth
rustle, a swell under the rise, a whoosh, the collapse hit and smoke rush, and a puff as each
pumpkin goes out. The script reads the cameras from the scene, so the moan pans and grows with
the ghost's place on screen. A synthetic stone-hall reverb sits over the whole mix.

## Inside Blender

The scene file open in Blender 4.2, all at frame 760, the moment in the Shot 3 still.

![Blender's Layout workspace with the scene open](docs/images/blender-layout.jpg)

The Layout workspace. The sheet (`CLOTH`) is selected and outlined in orange, its cloth
settings are in the Properties editor on the right, and the shot markers sit on the timeline.

![The shot 3 camera in four viewport modes](docs/images/viewport-modes.jpg)

The same camera view before rendering. Solid shows the shapes in plain grey. Random colours
gives every object its own colour, which shows how the set is split into objects. Wireframe
shows the mesh: the sheet is the dense part. The baked smoke shows as a grey cloud in these
three. Material Preview lights the real materials with a studio HDRI instead of the scene's
lights, so the brick, the pumpkins and the sheet show their colours without the moonlight, the
fog and the grading of the final frame.

![The Shading workspace](docs/images/blender-shading.jpg)

The Shading workspace, with the sheet in Material Preview above and its material below.

![The sheet's material as a node graph](docs/images/ghost-material-nodes.jpg)

The sheet's material, 80 nodes. The UV map on the left feeds the face: the columns of Math
nodes turn a UV offset into scene units around each eye and the mouth, using the mapping that
`place_face.py` measured. Further right, a Layer Weight and a noise texture make the cold rim
glow, and the last columns mix the translucent and Principled shaders with the glow, the eyes
and the transparent hem before the output. The script leaves the nodes stacked on one spot in
the file, since rendering does not need their positions; for this picture they were laid out
in columns by their distance from the output, with unused sockets hidden.

### Colour

![Six colours from each shot](docs/images/palette.jpg)

Six colours from each shot, taken from 12 frames of it and picked to be both common and
different from each other. Near-black and a cold blue-grey carry the whole film. The
brown-orange is the jack-o'-lanterns, and the near-whites are the moon in shot 1 and the sheet
in shot 3. In the approach the pumpkins fill too little of the frame to make the list.

## Rendering it yourself

The scene has no external dependencies. The sky is procedural, the props are modelled by
script, the audio is generated, and nothing needs to be downloaded or relinked.

```bash
git clone https://github.com/shemaiscard/Ghost-Animation-using-Blender.git
cd Ghost-Animation-using-Blender

# Ghost.blend already holds the built scene. Rerun this only after changing the script,
# and re-bake afterwards: it resets the cloth and smoke settings.
blender -b Ghost.blend --factory-startup -P scripts/halloween.py

# bake the cloth (14 minutes; the cloth solver is CPU-only)
blender -b Ghost.blend --factory-startup -P scripts/bake_cloth.py

# fit the face to the baked sheet (a few seconds)
blender -b Ghost.blend --factory-startup -P scripts/place_face.py

# bake the smoke (37 minutes; about 10 GB of cache)
blender -b Ghost.blend --factory-startup -P scripts/bake_smoke.py -- --res 160 --noise

# generate the soundtrack (20 seconds)
blender -b Ghost.blend --factory-startup -P scripts/make_audio.py

# render the PNG sequence and encode the mp4 (about 13 hours at 32 s per frame)
BLENDER=$(command -v blender) ./scripts/render.sh

# optional: check the result
./scripts/verify_delivery.sh
```

All times are for a laptop with an Intel Core i5-1240P and Intel Iris Xe graphics.

## Scripts

| Script | What it does |
|---|---|
| `scripts/halloween.py` | Builds the Halloween scene into the earlier scene file: set, props, lights, volumes, ghost, smoke setup, cameras, cues, compositor and render settings. |
| `scripts/timing.json` | Shot starts, lightning, ghost and sound cues, shared by picture and sound. |
| `scripts/bake_cloth.py` | Bakes the cloth cache to disk and marks it baked. Documents the headless-Blender traps below. |
| `scripts/place_face.py` | Fits the face to the baked cloth. |
| `scripts/bake_smoke.py` | Bakes the Mantaflow smoke. |
| `scripts/make_audio.py` | Synthesises the soundtrack. |
| `scripts/render.sh` | Renders the PNG sequence and encodes it with the audio, two-pass, under 45 MB. |
| `scripts/verify_delivery.sh` | Checks the finished render, the audio and the repository. |
| `scripts/archive/build_scene.py` | The script that assembled the earlier scene. Kept for reference; it is not part of the render pipeline. |

Four things here are worth knowing if you bake Blender scenes headlessly:

- `bpy.ops.ptcache.bake()` silently does nothing in background mode, and a cache flagged
  `is_baked` is served even when it holds no data, so every frame comes back identical until
  you free it. `bake_cloth.py` steps the frames itself instead.
- A cloth cache that is not marked baked is reset, and its files deleted, as soon as any
  Blender process that opens the file switches a physics modifier off or on, even one that
  never saves. `bake_cloth.py` marks the cache baked with `bpy.ops.ptcache.bake_from_cache()`
  when it finishes.
- `bpy.ops.fluid.free_all()` starts a job in another thread. Calling `bake_all()` right after
  it crashes Mantaflow at the first frame, so `bake_smoke.py` deletes the old cache folder
  instead.
- `bake_all()` itself, called from Python with the domain as the active object, runs
  synchronously in background mode.

## Repository layout

```
Ghost.blend         the scene, 2 MB, nothing external to relink
renders/ghost.mp4   the finished film
assets/audio/       generated soundtrack
scripts/            build, bake, face, smoke, audio, render, verify
docs/images/        stills, Blender screenshots and the palette used in this README
```

The PNG sequence and the cloth and smoke caches are all regenerable and gitignored: together
they run to about 13 GB (frames 2.6 GB, smoke 10 GB, cloth 0.3 GB). Git LFS was considered and deliberately not used; the reasoning is
written into `.gitattributes`.

## Requirements

- Blender 4.2 LTS (developed against 4.2.23)
- ffmpeg with libx264, for the loudness pass and the encode
- python3, which `render.sh` and `verify_delivery.sh` use to read `timing.json`
- Any machine that can run EEVEE. The cloth and smoke solvers are CPU-only regardless of engine.
- About 15 GB of free disk space for the caches and frames

## Licensing

Scripts are MIT. The scene file and the render are CC BY 4.0. There are no third-party art
assets: the environment is procedural, the props are modelled by script, and the audio is
synthesised. See [ASSETS.md](ASSETS.md).

## Credits

Shema Nkindi Giscard, Kyungdong University.
Computer Animation & Modeling.
