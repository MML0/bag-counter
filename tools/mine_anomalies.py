"""Find images worth re-checking and put them in the annotator's review queue.

Runs the full-frame and belt-crop YOLO26n models over:
  * every labelled image (data/annotations_v2/labels)  -> missed / extra / offset boxes
  * unlabelled snapshots (data/photos)              -> low-conf / off-belt / disagreement
  * every N seconds of every video in data/videos    -> same as above

Writes into data/annotations_v2/:
  images/<stem>.jpg   labels/<stem>.txt (YOLO, pre-labelled from the model if new)
  preds/<stem>.json   model boxes (full-frame px) for the annotator overlay
  queue.json          ranked review queue        status.json  per-image status

Usage: python mine_anomalies.py <project_root> [--per-cat 10] [--video-step 1]
"""
import argparse, json, shutil, subprocess, sys, tempfile
from pathlib import Path
from PIL import Image
from ultralytics import YOLO

ap = argparse.ArgumentParser()
ap.add_argument("root", type=Path)
ap.add_argument("--per-cat", type=int, default=10)
ap.add_argument("--video-step", type=float, default=1.0, help="seconds between video frames")
ap.add_argument("--full-model", default="training/runs/kise_yolo26n/weights/best.pt")
ap.add_argument("--crop-model", default="training/runs/kise_yolo26n_crop/weights/best.pt")
args = ap.parse_args()

R = args.root
V2 = R / "data" / "annotations_v2"
ROI = (288, 270, 1248, 810)
ZONE = (500, 390, 1010, 640)
W, H = 1920, 1080
PRELABEL_CONF = 0.35


def safe(stem):
    return stem.replace("36#5$", "snap_")


# ---------- 1. initialise data/annotations_v2 from the original annotations (once) ----------
for d in ("images", "labels", "masks", "preds"):
    (V2 / d).mkdir(parents=True, exist_ok=True)
status_p = V2 / "status.json"
status = json.loads(status_p.read_text(encoding="utf-8")) if status_p.exists() else {}
for lbl in sorted((R / "data" / "annotations_v1" / "labels").glob("*.txt")):
    s = safe(lbl.stem)
    if s in status:
        continue
    shutil.copy2(R / "data" / "annotations_v1" / "images" / f"{lbl.stem}.jpg", V2 / "images" / f"{s}.jpg")
    shutil.copy2(lbl, V2 / "labels" / f"{s}.txt")
    status[s] = {"source": "original", "reviewed": False, "prelabel": False}

full_m, crop_m = YOLO(R / args.full_model), YOLO(R / args.crop_model)


def predict(im):
    rf = full_m.predict(im, imgsz=1024, conf=0.10, device="mps", verbose=False)[0]
    rc = crop_m.predict(im.crop(ROI), imgsz=960, conf=0.10, device="mps", verbose=False)[0]
    full = [[*map(float, b), float(c)] for b, c in zip(rf.boxes.xyxy.tolist(), rf.boxes.conf.tolist())]
    crop = [[b[0] + ROI[0], b[1] + ROI[1], b[2] + ROI[0], b[3] + ROI[1], float(c)]
            for b, c in zip(rc.boxes.xyxy.tolist(), rc.boxes.conf.tolist())]
    return {"full": full, "crop": crop}


def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / ((a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - inter + 1e-9)


def in_zone(b):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return ZONE[0] <= cx <= ZONE[2] and ZONE[1] <= cy <= ZONE[3]


def read_labels(p):
    out = []
    for line in p.read_text(encoding="utf-8").split("\n"):
        if line.strip():
            _, x, y, w, h = map(float, line.split()[:5])
            out.append([(x-w/2)*W, (y-h/2)*H, (x+w/2)*W, (y+h/2)*H])
    return out


cands = {k: [] for k in ("missed", "extra", "offset", "low_conf", "partial", "off_belt", "disagree")}

# ---------- 2. labelled images: compare annotation vs model (crop model = main) ----------
print("checking labelled images ...", flush=True)
preds_cache = {}
for s in sorted(k for k, v in status.items() if (V2 / "labels" / f"{k}.txt").exists() and not v.get("prelabel")):
    im = Image.open(V2 / "images" / f"{s}.jpg").convert("RGB")
    P = predict(im); preds_cache[s] = P
    labels = read_labels(V2 / "labels" / f"{s}.txt")
    preds = [p for p in P["crop"] if p[4] >= 0.25]
    worst_off, missed, extra = 0.0, 0, 0
    for L in labels:
        best = max(preds, key=lambda p: iou(L, p), default=None)
        if best is None or iou(L, best) < 0.3:
            missed += 1; continue
        worst_off = max(worst_off, *(abs(L[i] - best[i]) for i in range(4)))
    for p in preds:
        if p[4] >= 0.4 and all(iou(L, p) < 0.3 for L in labels):
            extra += 1
    if missed:
        cands["missed"].append((missed, s, f"{missed} labelled box(es) the model does not find"))
    if extra:
        cands["extra"].append((extra, s, f"{extra} confident model box(es) with no label (missing label?)"))
    if worst_off >= 3:
        cands["offset"].append((worst_off, s, f"label edge off from model box by {worst_off:.0f}px"))


# ---------- 3. unlabelled photos + video frames ----------
def score_unlabelled(s, P):
    crop = P["crop"]; full = [p for p in P["full"] if p[4] >= 0.25]
    on_belt = [p for p in crop if in_zone(p)]
    weak = [p for p in on_belt if 0.25 <= p[4] < 0.5]
    if weak:
        m = min(p[4] for p in weak)
        cands["low_conf"].append((1 - m, s, f"object on belt with unusually low score {m:.2f}"))
    faint = [p for p in on_belt if 0.10 <= p[4] < 0.25]
    if faint:
        m = max(p[4] for p in faint)
        cands["partial"].append((m, s, f"faint detection {m:.2f} on belt (half / hidden bag? mask it)"))
    off = [p for p in full if not in_zone(p)] + [p for p in crop if p[4] >= 0.25 and not in_zone(p)]
    if off:
        cands["off_belt"].append((max(p[4] for p in off), s, f"{len(off)} detection(s) off the belt (false positive?)"))
    cs = [p for p in crop if p[4] >= 0.25]
    unmatched = sum(1 for a in cs if all(iou(a, b) < 0.5 for b in full)) + \
                sum(1 for b in full if in_zone(b) and all(iou(a, b) < 0.5 for a in cs))
    shift = 0.0
    for a in cs:
        b = max(full, key=lambda q: iou(a, q), default=None)
        if b is not None and iou(a, b) >= 0.5:
            shift = max(shift, *(abs(a[i] - b[i]) for i in range(4)))
    if unmatched or shift >= 8:
        cands["disagree"].append((unmatched * 20 + shift, s,
                                  f"models disagree: {unmatched} unmatched box(es), max shift {shift:.0f}px"))


sources = {}   # stem -> PIL-loadable path
labelled = {s for s in status}
photos = [p for p in sorted((R / "data" / "photos").glob("*.jpg")) if safe(p.stem) not in labelled]
print(f"checking {len(photos)} unlabelled photos ...", flush=True)
for p in photos:
    s = safe(p.stem); sources[s] = p
    P = predict(Image.open(p).convert("RGB")); preds_cache[s] = P
    score_unlabelled(s, P)

tmp = Path(tempfile.mkdtemp(prefix="yolo_ard_frames_"))
try:
    for v in sorted((R / "data" / "videos").glob("*.mp4")):
        vid = v.stem.split("_S")[-1].split("_E")[0]
        d = tmp / vid; d.mkdir()
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(v), "-vf", f"fps=1/{args.video_step}",
                        "-q:v", "2", str(d / "%05d.jpg")], check=True)
        frames = sorted(d.glob("*.jpg"))
        print(f"checking {len(frames)} frames of video S{vid} ...", flush=True)
        for f in frames:
            t = round((int(f.stem) - 1) * args.video_step)
            s = f"vid_S{vid}_t{t:04d}s"
            sources[s] = f
            P = predict(Image.open(f).convert("RGB")); preds_cache[s] = P
            score_unlabelled(s, P)

    # ---------- 4. pick top N per category, de-duplicating near-identical video frames ----------
    def vid_key(s):
        if s.startswith("vid_"):
            a, t = s.rsplit("_t", 1); return a, int(t[:-1])
        return None

    queue, taken = [], set()
    for cat, lst in cands.items():
        lst.sort(key=lambda t: -t[0]); picked = []
        for score, s, reason in lst:
            if len(picked) >= args.per_cat:
                break
            k = vid_key(s)
            if k and any((vk := vid_key(o)) and vk[0] == k[0] and abs(vk[1] - k[1]) < 15 for o in picked):
                continue
            picked.append(s)
            queue.append({"stem": s, "category": cat, "score": round(score, 3), "reason": reason})
        print(f"{cat:9s}: {len(lst)} candidates, {len(picked)} queued")

    # ---------- 5. materialise queued images, pre-labels and prediction overlays ----------
    for q in queue:
        s = q["stem"]
        if s not in status:
            shutil.copy2(sources[s], V2 / "images" / f"{s}.jpg")
            pre = [p for p in preds_cache[s]["crop"] if p[4] >= PRELABEL_CONF]
            (V2 / "labels" / f"{s}.txt").write_text("".join(
                f"0 {(p[0]+p[2])/2/W:.6f} {(p[1]+p[3])/2/H:.6f} {(p[2]-p[0])/W:.6f} {(p[3]-p[1])/H:.6f}\n"
                for p in pre), encoding="utf-8")
            status[s] = {"source": "mined", "reviewed": False, "prelabel": True}
    for s, P in preds_cache.items():
        if s in status:
            (V2 / "preds" / f"{s}.json").write_text(json.dumps(P), encoding="utf-8")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

(V2 / "queue.json").write_text(json.dumps(queue, indent=1), encoding="utf-8")
# Merge with whatever the annotator saved while we were running: the user's edits always win.
latest = json.loads(status_p.read_text(encoding="utf-8")) if status_p.exists() else {}
for s, e in latest.items():
    if e.get("reviewed") or e.get("prelabel") is False or s not in status:
        status[s] = {**status.get(s, {}), **e}
status_p.write_text(json.dumps(status, indent=1), encoding="utf-8")
print(f"queue: {len(queue)} items -> {V2/'queue.json'}")
