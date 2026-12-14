"""Build a belt-ROI crop dataset for YOLO.

Positives: every labelled frame cropped to a wide fixed ROI around the belt
(native resolution, labels re-normalised to the crop).
Backgrounds (~30% of each split): label-free crops taken from regions of the
camera view that never contain objects (outside the padded label zone),
sampled from many different frames / times of day.

Usage: python build_crop_dataset.py <project_root>
"""
import random, shutil, sys
from pathlib import Path
from PIL import Image

root = Path(sys.argv[1])
LABELS = root / "data" / "annotations_v1" / "labels"
IMGS = root / "data" / "annotations_v1" / "images"
OUT = root / "datasets" / "v1_crop"
W, H = 1920, 1080
ROI = (288, 270, 1248, 810)            # x1, y1, x2, y2  (960x540, wide margin)
ZONE = (500, 390, 1010, 640)           # padded area where objects can appear
BG_RATIO = 0.30                        # backgrounds as fraction of each split
VAL = {"36#5$20261209133743434", "36#5$20261209134152913",
       "36#5$20261209134336211", "IPC1849414207_S20261130112011_t160s"}
random.seed(0)


def safe(stem):
    return stem.replace("36#5$", "snap_")


def write(split, name, img, lines):
    (OUT / "images" / split).mkdir(parents=True, exist_ok=True)
    (OUT / "labels" / split).mkdir(parents=True, exist_ok=True)
    img.save(OUT / "images" / split / f"{name}.jpg", quality=95)
    (OUT / "labels" / split / f"{name}.txt").write_text("".join(lines), encoding="utf-8")


if OUT.exists():
    shutil.rmtree(OUT)

rx1, ry1, rx2, ry2 = ROI
cw, ch = rx2 - rx1, ry2 - ry1
count = {"train": 0, "val": 0}
for lbl in sorted(LABELS.glob("*.txt")):
    img_p = IMGS / f"{lbl.stem}.jpg"
    if not img_p.exists():
        continue
    split = "val" if lbl.stem in VAL else "train"
    out = []
    for line in lbl.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        c, xc, yc, bw, bh = line.split()
        xc, yc, bw, bh = float(xc) * W, float(yc) * H, float(bw) * W, float(bh) * H
        x1, y1 = max(xc - bw / 2, rx1), max(yc - bh / 2, ry1)
        x2, y2 = min(xc + bw / 2, rx2), min(yc + bh / 2, ry2)
        if x2 - x1 < 2 or y2 - y1 < 2:
            raise SystemExit(f"box outside ROI in {lbl.name}")
        out.append(f"{c} {((x1+x2)/2-rx1)/cw:.6f} {((y1+y2)/2-ry1)/ch:.6f} "
                   f"{(x2-x1)/cw:.6f} {(y2-y1)/ch:.6f}\n")
    write(split, safe(lbl.stem), Image.open(img_p).convert("RGB").crop(ROI), out)
    count[split] += 1

# Background pool: unlabelled snapshots + frames sampled from all three videos.
pool = [p for p in (root / "data" / "photos").glob("*.jpg")]
pool += sorted((root / "data" / "bg_frames").glob("*.jpg"))
random.shuffle(pool)
zx1, zy1, zx2, zy2 = ZONE


def bg_crop(img):
    for _ in range(1000):
        w = random.randint(400, 760)
        h = random.randint(300, 540)
        x = random.randint(0, W - w)
        y = random.randint(0, H - h)
        if x + w <= zx1 or x >= zx2 or y + h <= zy1 or y >= zy2:
            return img.crop((x, y, x + w, y + h))
    raise RuntimeError("no valid background crop")


bg = {}
i = 0
for split in ("train", "val"):
    n = round(count[split] * BG_RATIO / (1 - BG_RATIO))
    bg[split] = n
    for k in range(n):
        src = pool[i % len(pool)]; i += 1
        write(split, f"bg_{split}_{k:02d}_{src.stem.replace('36#5$', 'snap_')}",
              bg_crop(Image.open(src).convert("RGB")), [])

(OUT / "data.yaml").write_text(
    f"path: {OUT}\ntrain: images/train\nval: images/val\nnc: 1\nnames:\n  0: kise\n"
    f"# ROI x1,y1,x2,y2 = {ROI} (crop frames to this before inference)\n", encoding="utf-8")
print("positives", count, "backgrounds", bg)
