"""Compare full-frame vs belt-crop YOLO26n on the same unseen images.

Usage: python compare_models.py <full_model.pt> <crop_model.pt> <images_dir> <out_dir>
"""
import statistics, sys
from pathlib import Path
from PIL import Image, ImageDraw
from ultralytics import YOLO

ROI = (288, 270, 1248, 810)
ZONE = (500, 390, 1010, 640)      # where real objects appear (padded)
full_m, crop_m = YOLO(sys.argv[1]), YOLO(sys.argv[2])
imgs = sorted(Path(sys.argv[3]).glob("*.jpg"))
out = Path(sys.argv[4]); out.mkdir(parents=True, exist_ok=True)


def in_zone(b):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return ZONE[0] <= cx <= ZONE[2] and ZONE[1] <= cy <= ZONE[3]


stats = {k: {"dets": 0, "outside": 0, "conf": [], "per_img": []} for k in ("full", "crop")}
disagree = []
for p in imgs:
    im = Image.open(p).convert("RGB")
    r_full = full_m.predict(im, imgsz=1024, conf=0.25, device="mps", verbose=False)[0]
    r_crop = crop_m.predict(im.crop(ROI), imgsz=960, conf=0.25, device="mps", verbose=False)[0]
    boxes = {
        "full": [(b.tolist(), float(c)) for b, c in zip(r_full.boxes.xyxy, r_full.boxes.conf)],
        "crop": [([b[0] + ROI[0], b[1] + ROI[1], b[2] + ROI[0], b[3] + ROI[1]], float(c))
                 for b, c in zip(r_crop.boxes.xyxy.tolist(), r_crop.boxes.conf)],
    }
    for k, bs in boxes.items():
        s = stats[k]
        s["dets"] += len(bs); s["per_img"].append(len(bs))
        s["outside"] += sum(not in_zone(b) for b, _ in bs)
        s["conf"] += [c for _, c in bs]
    n_out = {k: sum(not in_zone(b) for b, _ in bs) for k, bs in boxes.items()}
    diff = abs(len(boxes["full"]) - len(boxes["crop"])) + n_out["full"] + n_out["crop"]
    disagree.append((diff, p, boxes))

for k, s in stats.items():
    print(f"{k:5s} images={len(imgs)} dets={s['dets']} outside_belt={s['outside']} "
          f"median_conf={statistics.median(s['conf']):.3f} "
          f"imgs_with_0={sum(1 for n in s['per_img'] if n == 0)}")

# Side-by-side panels for the images where the models disagree most
disagree.sort(key=lambda t: -t[0])
for i, (d, p, boxes) in enumerate(disagree[:6]):
    panels = []
    for k, col in (("full", (0, 90, 255)), ("crop", (0, 200, 60))):
        im = Image.open(p).convert("RGB"); dr = ImageDraw.Draw(im)
        dr.rectangle(ROI, outline=(255, 220, 0), width=3)
        for b, c in boxes[k]:
            dr.rectangle(b, outline=(255, 0, 0) if not in_zone(b) else col, width=4)
            dr.text((b[0], b[1] - 12), f"{c:.2f}", fill=col)
        im = im.crop((200, 200, 1400, 900))
        dr = ImageDraw.Draw(im); dr.rectangle((0, 0, 330, 34), fill=(0, 0, 0))
        dr.text((8, 8), f"{k.upper()}  dets={len(boxes[k])}", fill=(255, 255, 255))
        panels.append(im)
    sheet = Image.new("RGB", (2400, 700)); sheet.paste(panels[0], (0, 0)); sheet.paste(panels[1], (1200, 0))
    sheet.save(out / f"compare_{i}_{p.stem}.jpg", quality=90)
print("disagreement panels:", [p.stem for _, p, _ in disagree[:6]], [d for d, _, _ in disagree[:6]])
