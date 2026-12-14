import sys
from pathlib import Path
from PIL import Image, ImageDraw
d = Path(sys.argv[1]); out = sys.argv[2]
imgs = sorted((d / "images" / "train").glob("snap_*.jpg"))[::5][:4] + sorted((d / "images" / "val").glob("*.jpg"))[:1] \
     + sorted((d / "images" / "train").glob("bg_*.jpg"))[:4] + sorted((d / "images" / "val").glob("bg_*.jpg"))[:1]
tiles = []
for p in imgs:
    im = Image.open(p).convert("RGB"); dr = ImageDraw.Draw(im); w, h = im.size
    lp = d / "labels" / p.parent.name / (p.stem + ".txt")
    for l in lp.read_text(encoding="utf-8").split("\n"):
        if l.strip():
            _, x, y, bw, bh = map(float, l.split())
            dr.rectangle([(x-bw/2)*w, (y-bh/2)*h, (x+bw/2)*w, (y+bh/2)*h], outline=(255, 0, 0), width=3)
    im.thumbnail((480, 270)); t = Image.new("RGB", (480, 270), (40, 40, 40)); t.paste(im); tiles.append(t)
sheet = Image.new("RGB", (480 * 5, 270 * 2))
for i, t in enumerate(tiles): sheet.paste(t, ((i % 5) * 480, (i // 5) * 270))
sheet.save(out)
