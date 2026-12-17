"""Colour palette per shot from the final frames, for the README.
    python3 scripts/docs/palette.py . docs/images/palette.jpg
"""
import sys
from PIL import Image, ImageDraw, ImageFont
repo, out = sys.argv[1], sys.argv[2]
SHOTS = [("1  Lightning", "0:00-0:08", 49, 240), ("2  The rise", "0:08-0:22", 241, 576),
         ("3  The drift", "0:22-0:38", 577, 960), ("4  The approach", "0:38-0:50", 961, 1248),
         ("5  The vanish", "0:50-1:00", 1249, 1488)]
N, SAMPLES = 6, 12
def F(size, bold=False):
    for name in (("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()
W, LBL, SW, SH, GAP, ROW = 1280, 230, 162, 70, 8, 112
img = Image.new("RGB", (W, 24 + ROW * len(SHOTS)), (14, 15, 18))
d = ImageDraw.Draw(img)
for r, (name, span, a, b) in enumerate(SHOTS):
    frames = [round(a + (b - a) * (i + 0.5) / SAMPLES) for i in range(SAMPLES)]
    tiles = [Image.open(f"{repo}/renders/frames/frame_{f:04d}.png").convert("RGB").resize((160, 90)) for f in frames]
    strip = Image.new("RGB", (160 * len(tiles), 90))
    for i, t in enumerate(tiles):
        strip.paste(t, (160 * i, 0))
    q = strip.quantize(colors=48, method=Image.Quantize.FASTOCTREE)
    pal = q.getpalette()
    total = strip.width * strip.height
    cand = [(n, tuple(pal[3 * i:3 * i + 3])) for n, i in q.getcolors() if n >= 0.002 * total]
    dist = lambda c, e: sum(((c[k] - e[k]) * w) ** 2 for k, w in enumerate((0.9, 1.2, 0.8))) ** 0.5
    cols = [max(cand)[1]]                       # the most common colour, then the most distinct ones
    while len(cols) < N:
        cols.append(max(cand, key=lambda t: min(dist(t[1], e) for e in cols) * t[0] ** 0.25)[1])
    cols.sort(key=lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2])
    y = 24 + r * ROW
    d.text((24, y + 14), name, font=F(22, True), fill=(225, 225, 225))
    d.text((24, y + 46), span, font=F(17), fill=(150, 150, 155))
    for i, c in enumerate(cols):
        x = LBL + i * (SW + GAP)
        d.rectangle((x, y, x + SW, y + SH), fill=c)
        d.text((x, y + SH + 6), "#%02X%02X%02X" % c, font=F(16), fill=(170, 170, 175))
img.save(out, quality=88)
print(img.size)
