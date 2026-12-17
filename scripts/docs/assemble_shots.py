"""Turn the blender_shots.py screenshots into the README images in docs/images.
    python3 scripts/docs/assemble_shots.py OUT_DIR
"""
import json, sys
from PIL import Image, ImageDraw, ImageFont

S, D = sys.argv[1], "docs/images"


def font(size):
    for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def to_width(im, w=1280):
    return im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)


for src, dst in (("ui_layout", "blender-layout"), ("ui_shading", "blender-shading")):
    to_width(Image.open(f"{S}/{src}.png").convert("RGB")).save(f"{D}/{dst}.jpg", quality=88)

# four viewport modes, each cropped to the camera frame
rect = json.load(open(f"{S}/frame.json"))
tiles = [("vp_solid", "Solid"), ("vp_random", "Solid, random colours"),
         ("vp_wire", "Wireframe"), ("vp_material", "Material Preview")]
TW, TH, G = 636, 358, 8
F = font(22)
grid = Image.new("RGB", (2 * TW + G, 2 * TH + G), (14, 15, 18))
for i, (n, label) in enumerate(tiles):
    x0, y0, x1, y1 = rect[n]
    im = Image.open(f"{S}/{n}.png").convert("RGB")
    im = im.crop((round(x0) + 1, round(y0) + 1, round(x1) - 1, round(y1) - 1)).resize((TW, TH), Image.LANCZOS)
    d = ImageDraw.Draw(im, "RGBA")
    d.rectangle((10, 10, 30 + d.textlength(label, font=F), 46), fill=(0, 0, 0, 170))
    d.text((20, 15), label, font=F, fill=(235, 235, 235))
    grid.paste(im, ((i % 2) * (TW + G), (i // 2) * (TH + G)))
grid.save(f"{D}/viewport-modes.jpg", quality=88)

# node graph: the most zoomed-in shot, cropped to what differs from the editor background
im = Image.open(f"{S}/nodes_z4.png").convert("RGB")
W, H = im.size
px, bg = im.load(), (29, 29, 29)
xs, ys = [], []
for y in range(40, H - 30, 2):
    for x in range(20, W - 30, 2):
        p = px[x, y]
        if abs(p[0] - bg[0]) + abs(p[1] - bg[1]) + abs(p[2] - bg[2]) > 90:
            xs.append(x)
            ys.append(y)
m = 24
to_width(im.crop((min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m))).save(
    f"{D}/ghost-material-nodes.jpg", quality=92)
print("written: blender-layout, blender-shading, viewport-modes, ghost-material-nodes")
