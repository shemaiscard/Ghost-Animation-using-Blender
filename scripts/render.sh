#!/usr/bin/env bash
# render.sh - render the PNG sequence and encode it with the generated audio.
#
#   ./scripts/render.sh                       full 1440-frame film at 1080p
#   ./scripts/render.sh 49 120                a frame range only (encodes once all frames exist)
#   SCALE=50 SAMPLES=16 ./scripts/render.sh   half-resolution preview, kept apart from the final
#   ENGINE=CYCLES ./scripts/render.sh         Cycles on the GPU (OptiX, then CUDA, then CPU)
#   BLENDER=/path/to/blender ./scripts/render.sh
#
# Frames go to renders/frames/ (renders/frames_s50/ for SCALE=50) as PNGs rather than
# straight to mp4. The original project rendered directly to video, which means a crash at
# frame 120 of 135 loses everything; with a sequence you just rerun and Blender skips what
# exists. The render holds a sleep/idle inhibitor lock, so an idle laptop does not suspend
# halfway through a night render.
#
# The encode takes the fades from scripts/timing.json, adds light luma grain (it hides
# banding in the dark fog) and, for the full-size film, runs two passes at a bitrate that
# keeps the mp4 under MAX_MB (45 MB by default: the repo stores it without LFS).
set -euo pipefail
cd "$(dirname "$0")/.."

BLEND="${BLEND:-Ghost.blend}"
BIN="${BLENDER:-$HOME/.local/opt/blender/blender}"
SCALE="${SCALE:-100}"
SAMPLES="${SAMPLES:-0}"      # 0 = leave whatever the .blend says
ENGINE="${ENGINE:-}"         # EEVEE or CYCLES; empty = leave whatever the .blend says
GRAIN="${GRAIN:-3}"          # luma grain strength for the encode, 0 = none
MAX_MB="${MAX_MB:-45}"
START="${1:-}"
END="${2:-}"

if [[ "$SCALE" == 100 ]]; then OUT=renders/frames; MP4=renders/ghost.mp4
else OUT=renders/frames_s$SCALE; MP4=renders/ghost_s$SCALE.mp4; fi
mkdir -p "$OUT"
# A frame that was being written when a run died can be left empty; since existing files
# are skipped, it would never be rendered again.
find "$OUT" -name 'frame_*.png' -size 0 -delete

ARGS=(-b "$BLEND" --factory-startup)
[[ -n "$START" ]] && ARGS+=(-s "$START")
[[ -n "$END" ]]   && ARGS+=(-e "$END")

PY=$(mktemp /tmp/ghost_render_XXXX.py)
cat > "$PY" <<EOF
import bpy
sc = bpy.context.scene
sc.render.resolution_percentage = $SCALE
sc.render.filepath = "$PWD/$OUT/frame_"
sc.render.use_overwrite = False
sc.render.use_placeholder = False
eng = "$ENGINE".upper()
if eng:
    sc.render.engine = "CYCLES" if eng == "CYCLES" else "BLENDER_EEVEE_NEXT"
if sc.render.engine == "CYCLES":
    # --factory-startup resets the preferences, so the GPU has to be picked on every run.
    cp = bpy.context.preferences.addons["cycles"].preferences
    picked = "CPU"
    for kind in ("OPTIX", "CUDA"):
        try:
            cp.compute_device_type = kind
        except TypeError:
            continue
        getattr(cp, "refresh_devices", cp.get_devices)()
        gpus = [d for d in cp.devices if d.type == kind]
        if gpus:
            for d in cp.devices:
                d.use = d.type == kind
            picked = kind + ": " + ", ".join(d.name for d in gpus)
            break
    if picked == "CPU":
        cp.compute_device_type = "NONE"
    sc.cycles.device = "CPU" if picked == "CPU" else "GPU"
    print("cycles device", picked)
if $SAMPLES:
    if sc.render.engine == "CYCLES":
        sc.cycles.samples = $SAMPLES
    else:
        sc.eevee.taa_render_samples = $SAMPLES
sc.render.threads_mode = "AUTO"
smp = sc.cycles.samples if sc.render.engine == "CYCLES" else sc.eevee.taa_render_samples
print(f"rendering {sc.frame_start}-{sc.frame_end} at "
      f"{sc.render.resolution_x*sc.render.resolution_percentage//100}x"
      f"{sc.render.resolution_y*sc.render.resolution_percentage//100} "
      f"samples={smp} engine={sc.render.engine}")
EOF

INHIBIT=()
if command -v systemd-inhibit >/dev/null &&
   systemd-inhibit --what=sleep:idle --who=ghost-render --why=check true 2>/dev/null; then
  INHIBIT=(systemd-inhibit --what=sleep:idle --who=ghost-render --why="rendering frames" --mode=block)
fi
time "${INHIBIT[@]}" "$BIN" "${ARGS[@]}" -P "$PY" -a
rm -f "$PY"

echo "--- assembling ---"
read -r FPS FS FE FIN FOUT < <(python3 -c '
import json; t = json.load(open("scripts/timing.json"))
print(t["fps"], *t["film"], t["fade_in_s"], t["fade_out_s"])')
NEED=$((FE - FS + 1))
HAVE=$(find "$OUT" -name 'frame_*.png' -size +0 | wc -l)
if (( HAVE < NEED )); then
  echo "$HAVE of $NEED frames in $OUT; encode skipped until the rest are rendered"
  exit 0
fi
DUR=$(awk -v n="$NEED" -v f="$FPS" 'BEGIN{printf "%.4f", n/f}')
FOST=$(awk -v d="$DUR" -v f="$FOUT" 'BEGIN{printf "%.4f", d-f}')

VF="scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
(( GRAIN > 0 )) && VF="$VF,noise=c0s=$GRAIN:c0f=t"
VF="$VF,fade=t=in:st=0:d=$FIN,fade=t=out:st=$FOST:d=$FOUT"
VF="$VF,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
IN=(-framerate "$FPS" -start_number "$FS" -i "$OUT/frame_%04d.png")
X264=(-c:v libx264 -preset slow -tune film -profile:v high -x264-params aq-mode=3
      -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv)
AUD=(-c:a aac -b:a 160k)

if [[ "$SCALE" == 100 ]]; then
  # two passes at a fixed size budget: 93% of MAX_MB, minus the audio
  VK=$(awk -v mb="$MAX_MB" -v d="$DUR" 'BEGIN{printf "%d", mb*0.93*8000/d - 160}')
  echo "video bitrate ${VK}k for ${DUR}s (limit ${MAX_MB} MB)"
  PASSLOG=$(mktemp -u /tmp/ghost_x264_XXXX)
  ffmpeg -y -v error "${IN[@]}" -vf "$VF" "${X264[@]}" -b:v "${VK}k" \
         -pass 1 -passlogfile "$PASSLOG" -an -f null /dev/null
  ffmpeg -y -v error "${IN[@]}" -i assets/audio/ghost_bed.flac -map 0:v -map 1:a -shortest \
         -vf "$VF" "${X264[@]}" -b:v "${VK}k" -maxrate "$((VK * 2))k" -bufsize "$((VK * 4))k" \
         -pass 2 -passlogfile "$PASSLOG" "${AUD[@]}" -movflags +faststart "$MP4"
  rm -f "$PASSLOG"*
else
  ffmpeg -y -v error "${IN[@]}" -i assets/audio/ghost_bed.flac -map 0:v -map 1:a -shortest \
         -vf "$VF" "${X264[@]}" -crf 20 "${AUD[@]}" -movflags +faststart "$MP4"
fi

SZ=$(stat -c %s "$MP4")
echo "wrote $MP4 ($(numfmt --to=si "$SZ")B)"
[[ "$SCALE" == 100 ]] && (( SZ > MAX_MB * 1000000 )) &&
  echo "WARNING: over ${MAX_MB} MB; rerun with a lower MAX_MB"
ffprobe -v error -show_entries stream=codec_name,width,height,r_frame_rate,nb_frames \
        -show_entries format=duration -of default=nw=1 "$MP4"
