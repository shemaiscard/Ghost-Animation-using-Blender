# Render verification report

Generated 2026-12-17 11:16:41 EST by `scripts/verify_delivery.sh`.

## Video

| Check | Result | Detail |
|---|---|---|
| mp4 exists | PASS | renders/ghost.mp4 |
| mp4 size within 45 MB | PASS | 43MB |
| frame count = 1440 | PASS | got 1440 |
| frame rate = 24 | PASS | got 24/1 |
| resolution 1080p | PASS | got 1920x1080 |
| audio track present | PASS | codec aac |
| duration ~60.0 s | PASS | 60.000000s |
| PNG sequence complete | PASS | 1440/1440 files |
| no zero-byte frames | PASS | 0 empty |
| no black frames in sample | PASS | 0 of 12 samples near-black |
| lightning flash at frame 121 | PASS | luma 50.3775 vs 38.6883 at frame 141 |
| lightning flash at frame 793 | PASS | luma 46.0186 vs 34.2494 at frame 813 |
| lightning flash at frame 1141 | PASS | luma 40.1019 vs 24.5586 at frame 1161 |

## Audio

| Check | Result | Detail |
|---|---|---|
| loudness -16 LUFS +/-1 | PASS | -16.0 LUFS |
| true peak <= -1 dBTP | PASS | -2.3 dBTP |
| audio covers the film | PASS | 60.000000s |

## Repository

| Check | Result | Detail |
|---|---|---|
| Ghost.blend | PASS | 1.9M |
| README.md | PASS | 13K |
| ASSETS.md | PASS | 2.6K |
| .gitignore | PASS | 710 |
| .gitattributes | PASS | 1.4K |
| scripts/halloween.py | PASS | 69K |
| scripts/timing.json | PASS | 1.4K |
| scripts/bake_cloth.py | PASS | 3.2K |
| scripts/place_face.py | PASS | 4.6K |
| scripts/bake_smoke.py | PASS | 2.5K |
| scripts/make_audio.py | PASS | 26K |
| scripts/render.sh | PASS | 6.2K |
| scripts/verify_delivery.sh | PASS | 5.6K |
| assets/audio/ghost_bed.flac | PASS | 3.4M |
| docs/images/hero.jpg | PASS | 52K |
| renders/ghost.mp4 | PASS | 41M |
| blend has no missing files | PASS | 0 missing |

## Summary

All checks passed.

Nothing in this repository has been committed or pushed. The working tree holds all
new work; run `git status` to review before committing.
