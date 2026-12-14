"""Export data/annotations_v2 into training datasets (masks applied).

Includes: original images (edited or not) + any image you marked "reviewed".
Skips:    images marked "excluded" and unreviewed model pre-labels.
Masks:    filled with YOLO grey (114,114,114); labels mostly under a mask are dropped.

Writes  dataset_v2/       full-frame dataset
        dataset_v2_crop/  belt-ROI crops + empty background crops (--bg-ratio of each split)
Validation = the same 4 held-out originals as before, so metrics stay comparable.

Usage: python export_v2.py <project_root> [--roi x1 y1 x2 y2] [--bg-ratio 0.4]
"""
import argparse, json, random, shutil
from pathlib import Path
from PIL import Image, ImageDraw

ap = argparse.ArgumentParser()
ap.add_argument("root", type=Path)
ap.add_argument("--roi", type=int, nargs=4, default=[448, 340, 1088, 700])
ap.add_argument("--zone", type=int, nargs=4, default=[500, 390, 1020, 640],
                help="padded area where bags appear; background crops never touch it")
ap.add_argument("--bg-ratio", type=float, default=0.40)
a = ap.parse_args()
R = a.root; V2 = R / "data" / "annotations_v2"
W, H = 1920, 1080
ROI = tuple(a.roi); ZONE = tuple(a.zone); BG_RATIO = a.bg_ratio
RW, RH = ROI[2] - ROI[0], ROI[3] - ROI[1]
VAL = {"snap_20261209133743434", "snap_20261209134152913",
       "snap_20261209134336211", "IPC1849414207_S20261130112011_t160s"}
random.seed(0)
status = json.loads((V2 / "status.json").read_text(encoding="utf-8"))


def boxes(s):
    out = []
    for line in (V2 / "labels" / f"{s}.txt").read_text(encoding="utf-8").split("\n"):
        if line.strip():
            c, x, y, w, h = line.split()[:5]; x, y, w, h = map(float, (x, y, w, h))
            out.append((int(c), (x-w/2)*W, (y-h/2)*H, (x+w/2)*W, (y+h/2)*H))
    return out


def overlap(b, m):
    ix = max(0, min(b[2], m[2]) - max(b[0], m[0])); iy = max(0, min(b[3], m[3]) - max(b[1], m[1]))
    return ix * iy / max(1e-9, (b[2]-b[0]) * (b[3]-b[1]))


def yolo(c, b, ox, oy, cw, ch):
    x1, y1 = max(b[0], ox), max(b[1], oy); x2, y2 = min(b[2], ox + cw), min(b[3], oy + ch)
    if x2 - x1 < 2 or y2 - y1 < 2:
        return None
    return f"{c} {((x1+x2)/2-ox)/cw:.6f} {((y1+y2)/2-oy)/ch:.6f} {(x2-x1)/cw:.6f} {(y2-y1)/ch:.6f}\n"


for d in ("datasets/v2_full", "datasets/v2_crop"):
    shutil.rmtree(R / d, ignore_errors=True)


def write(ds, split, name, im, lines):
    for sub in ("images", "labels"):
        (R / ds / sub / split).mkdir(parents=True, exist_ok=True)
    im.save(R / ds / "images" / split / f"{name}.jpg", quality=95)
    (R / ds / "labels" / split / f"{name}.txt").write_text("".join(lines), encoding="utf-8")


n = {"train": 0, "val": 0}; skipped = {"excluded": 0, "unreviewed_prelabel": 0}; masked = 0
for s, st in sorted(status.items()):
    if st.get("excluded"):
        skipped["excluded"] += 1; continue
    # mined frames count once you've marked them reviewed OR saved any edit (prelabel cleared)
    if st.get("source") != "original" and not st.get("reviewed") and st.get("prelabel", True):
        skipped["unreviewed_prelabel"] += 1; continue
    im = Image.open(V2 / "images" / f"{s}.jpg").convert("RGB")
    mp = V2 / "masks" / f"{s}.json"
    masks = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else []
    if masks:
        dr = ImageDraw.Draw(im); masked += 1
        for m in masks:
            dr.rectangle(m, fill=(114, 114, 114))
    bx = [b for b in boxes(s) if all(overlap(b[1:], m) < 0.5 for m in masks)]
    split = "val" if s in VAL else "train"; n[split] += 1
    write("datasets/v2_full", split, s, im, [l for c, *b in bx if (l := yolo(c, b, 0, 0, W, H))])
    write("datasets/v2_crop", split, s, im.crop(ROI),
          [l for c, *b in bx if (l := yolo(c, b, ROI[0], ROI[1], ROI[2]-ROI[0], ROI[3]-ROI[1]))])

# empty background crops for the crop dataset (outside where objects ever appear)
pool = sorted((R / "data" / "photos").glob("*.jpg")) + sorted((R / "data" / "bg_frames").glob("*.jpg"))
random.shuffle(pool); zx1, zy1, zx2, zy2 = ZONE; k = 0
for split in ("train", "val"):
    for j in range(round(n[split] * BG_RATIO / (1 - BG_RATIO))):
        im = Image.open(pool[k % len(pool)]).convert("RGB"); k += 1
        while True:
            s = random.uniform(0.7, 1.3)          # roughly crop-sized, at native scale
            w, h = int(RW * s), int(RH * s)
            x, y = random.randint(0, W - w), random.randint(0, H - h)
            if x + w <= zx1 or x >= zx2 or y + h <= zy1 or y >= zy2:
                break
        write("datasets/v2_crop", split, f"bg_{split}_{j:02d}", im.crop((x, y, x + w, y + h)), [])

for ds in ("datasets/v2_full", "datasets/v2_crop"):
    (R / ds / "data.yaml").write_text(f"path: {R/ds}\ntrain: images/train\nval: images/val\nnc: 1\nnames:\n  0: kise\n"
                                      f"# ROI x1,y1,x2,y2 = {list(ROI)} (crop frames to this before inference)\n", encoding="utf-8")
print(f"exported {n}  masked images: {masked}  skipped: {skipped}  ROI {ROI} ({RW}x{RH})  bg_ratio {BG_RATIO}")
