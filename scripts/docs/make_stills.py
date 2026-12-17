"""README stills and contact sheet from the final PNG frames in renders/frames.
    python3 scripts/docs/make_stills.py .
"""
import sys, os
from PIL import Image, ImageEnhance
repo = sys.argv[1]
fr = lambda n: os.path.join(repo, "renders/frames/frame_%04d.png" % n)
out = os.path.join(repo, "docs/images")
STILLS = {"hero": 700, "shot01-lightning": 121, "shot02-rise": 430, "shot03-drift": 760,
          "shot04-approach": 1142, "shot05-vanish": 1318, "ending": 1420}
for name, n in STILLS.items():
    im = Image.open(fr(n)).convert("RGB").resize((1280, 720), Image.LANCZOS)
    im.save(os.path.join(out, name + ".jpg"), quality=85, optimize=True, progressive=True)
    print(name, n, os.path.getsize(os.path.join(out, name + ".jpg")) // 1024, "KB")
cols, rows, tw, th, gap = 4, 3, 320, 180, 4
sheet = Image.new("RGB", (cols * tw + (cols + 1) * gap, rows * th + (rows + 1) * gap), (10, 10, 12))
first, last = 49, 1488
for i in range(cols * rows):
    n = first + 60 + i * 120          # the middle of every fifth second
    n = min(n, last)
    im = Image.open(fr(n)).convert("RGB").resize((tw, th), Image.LANCZOS)
    sheet.paste(im, (gap + (i % cols) * (tw + gap), gap + (i // cols) * (th + gap)))
sheet.save(os.path.join(out, "contact-sheet.jpg"), quality=85, optimize=True, progressive=True)
print("contact-sheet", sheet.size)
