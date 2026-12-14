"""Compare belt-crop models on (a) corrected val labels and (b) unseen photos + video frames.

Each model is given as  name:weights:x1,y1,x2,y2:imgsz
Usage: python eval_crop_models.py <project_root> <model spec> [<model spec> ...]
"""
import json, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path
from PIL import Image
from ultralytics import YOLO

R = Path(sys.argv[1])
specs = []
for s in sys.argv[2:]:
    name, w, roi, imgsz = s.split(":")
    specs.append((name, R / w, tuple(map(int, roi.split(","))), int(imgsz)))
ZONE = (500, 390, 1020, 640)
VAL = ["snap_20261209133743434", "snap_20261209134152913",
       "snap_20261209134336211", "IPC1849414207_S20261130112011_t160s"]
V2 = R / "data" / "annotations_v2"
tmp = Path(tempfile.mkdtemp(prefix="evalcrop_"))


def in_zone(b):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return ZONE[0] <= cx <= ZONE[2] and ZONE[1] <= cy <= ZONE[3]


# unseen images: unlabelled snapshots + one frame every 5 s of every video
unseen = []
labelled = set(json.loads((V2 / "status.json").read_text(encoding="utf-8")))
for p in sorted((R / "data" / "photos").glob("*.jpg")):
    if p.stem.replace("36#5$", "snap_") not in labelled:
        unseen.append(p)
for v in sorted((R / "data" / "videos").glob("*.mp4")):
    d = tmp / "frames" / v.stem[-34:]; d.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(v), "-vf", "fps=1/5", "-q:v", "2",
                    str(d / "%04d.jpg")], check=True)
    unseen += sorted(d.glob("*.jpg"))

rows = []
for name, w, roi, imgsz in specs:
    m = YOLO(w)
    # (a) corrected val labels, cropped to this model's ROI, no background images
    vd = tmp / f"val_{name}"
    for sub in ("images/val", "labels/val"):
        (vd / sub).mkdir(parents=True)
    cw, ch = roi[2] - roi[0], roi[3] - roi[1]
    for s in VAL:
        Image.open(V2 / "images" / f"{s}.jpg").convert("RGB").crop(roi).save(vd / "images/val" / f"{s}.jpg", quality=95)
        out = []
        for l in (V2 / "labels" / f"{s}.txt").read_text(encoding="utf-8").split("\n"):
            if l.strip():
                c, x, y, bw, bh = l.split(); x, y, bw, bh = float(x)*1920, float(y)*1080, float(bw)*1920, float(bh)*1080
                out.append(f"{c} {(x-roi[0])/cw:.6f} {(y-roi[1])/ch:.6f} {bw/cw:.6f} {bh/ch:.6f}\n")
        (vd / "labels/val" / f"{s}.txt").write_text("".join(out), encoding="utf-8")
    (vd / "data.yaml").write_text(f"path: {vd}\ntrain: images/val\nval: images/val\nnc: 1\nnames:\n  0: kise\n", encoding="utf-8")
    met = m.val(data=str(vd / "data.yaml"), imgsz=imgsz, device="mps", batch=4, verbose=False, plots=False,
                project=str(tmp / "runs"), name=name)
    # (b) unseen images
    confs, uncertain, off, t0 = [], 0, 0, time.perf_counter()
    for p in unseen:
        r = m.predict(Image.open(p).convert("RGB").crop(roi), imgsz=imgsz, conf=0.25, device="mps", verbose=False)[0]
        for b, c in zip(r.boxes.xyxy.tolist(), r.boxes.conf.tolist()):
            fb = [b[0] + roi[0], b[1] + roi[1], b[2] + roi[0], b[3] + roi[1]]
            confs.append(c); uncertain += c < 0.55; off += not in_zone(fb)
    ms = (time.perf_counter() - t0) / len(unseen) * 1000
    rows.append((name, met.box.p.mean(), met.box.r.mean(), met.box.map50, met.box.map, len(confs),
                 uncertain, 100 * uncertain / max(1, len(confs)), statistics.median(confs) if confs else 0, off, ms))

print(f"\nunseen images: {len(unseen)}  (val = 4 images with your corrected labels)")
print(f"{'model':10s} {'P':>6s} {'R':>6s} {'mAP50':>6s} {'mAP50-95':>8s} | {'dets':>5s} {'0.25-0.55':>9s} {'%unsure':>7s} {'medconf':>7s} {'offbelt':>7s} {'ms/img':>6s}")
for r in rows:
    print(f"{r[0]:10s} {r[1]:6.3f} {r[2]:6.3f} {r[3]:6.3f} {r[4]:8.3f} | {r[5]:5d} {r[6]:9d} {r[7]:6.1f}% {r[8]:7.3f} {r[9]:7d} {r[10]:6.0f}")
shutil.rmtree(tmp, ignore_errors=True)
