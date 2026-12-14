"""Build a YOLO dataset (train/val split) from data/annotations_v1/labels + train/ images."""
import shutil, sys
from pathlib import Path

root = Path(sys.argv[1])
labels = root / "data" / "annotations_v1" / "labels"
imgs = root / "data" / "annotations_v1" / "images"
out = root / "datasets" / "v1_full"
# Held-out validation images: spread across different times / sources
VAL = {"36#5$20261209133743434", "36#5$20261209134152913",
       "36#5$20261209134336211", "IPC1849414207_S20261130112011_t160s"}

if out.exists():
    shutil.rmtree(out)
n = {"train": 0, "val": 0}
for lbl in sorted(labels.glob("*.txt")):
    img = imgs / (lbl.stem + ".jpg")
    if not img.exists():
        print("missing image for", lbl.name); continue
    split = "val" if lbl.stem in VAL else "train"
    safe = lbl.stem.replace("36#5$", "snap_")
    (out / "images" / split).mkdir(parents=True, exist_ok=True)
    (out / "labels" / split).mkdir(parents=True, exist_ok=True)
    shutil.copy2(img, out / "images" / split / f"{safe}.jpg")
    shutil.copy2(lbl, out / "labels" / split / f"{safe}.txt")
    n[split] += 1
(out / "data.yaml").write_text(
    f"path: {out}\ntrain: images/train\nval: images/val\nnc: 1\nnames:\n  0: kise\n", encoding="utf-8")
print(n)
