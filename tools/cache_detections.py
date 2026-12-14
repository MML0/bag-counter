"""Run the detector once over whole videos (belt crop) and cache every frame's boxes for fast simulation.

Usage: python cache_detections.py <project_root> [--videos <glob>]
Writes results/sim/cache_<video-start>.npz with: t (seconds), off (row offsets), boxes (N x 5: x1 y1 x2 y2 conf)
"""
import argparse, sys, time
from pathlib import Path
import cv2, numpy as np, yaml
from ultralytics import YOLO

ap = argparse.ArgumentParser(); ap.add_argument("root", type=Path); ap.add_argument("--videos", default="data/videos/*.mp4")
a = ap.parse_args(); R = a.root
cfg = yaml.safe_load((R / "config/camera.yaml").read_text(encoding="utf-8"))
model = YOLO(str(R / cfg["model"])); x1, y1, x2, y2 = cfg["roi"]
out = R / "results/sim"; out.mkdir(parents=True, exist_ok=True)
for v in sorted(R.glob(a.videos)):
    key = v.stem.split("_S")[1][:14]; dst = out / f"cache_{key}.npz"
    if dst.exists():
        print("exists", dst.name); continue
    cap = cv2.VideoCapture(str(v)); ts, off, rows = [], [0], []; t0 = time.time()
    while True:
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000; ok, f = cap.read()
        if not ok: break
        r = model.predict(f[y1:y2, x1:x2], imgsz=cfg["imgsz"], conf=0.1, device=cfg["device"], verbose=False)[0]
        b = np.hstack([r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy()[:, None]]) if len(r.boxes) else np.zeros((0, 5))
        rows.append(b.astype(np.float32)); ts.append(t); off.append(off[-1] + len(b))
        if len(ts) % 2000 == 0: print(f"  {v.name[-40:]}: {len(ts)} frames, {t:.0f}s", flush=True)
    np.savez_compressed(dst, t=np.array(ts), off=np.array(off), boxes=np.vstack(rows) if rows else np.zeros((0, 5)))
    print(f"{dst.name}: {len(ts)} frames in {time.time() - t0:.0f}s", flush=True)
