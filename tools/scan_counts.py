"""Track bags over a video window and count crossings of the belt gate (x=330 in the crop).
Usage: python scan_counts.py <video> <start_s> <end_s> <tracker.yaml> <conf> [--out events.json]"""
import json, sys, cv2
from ultralytics import YOLO
v, a, b, trk, conf = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), sys.argv[4], float(sys.argv[5])
out = sys.argv[7] if len(sys.argv) > 7 else None
m = YOLO("models/kise_crop_v2.pt")
cap = cv2.VideoCapture(v); cap.set(cv2.CAP_PROP_POS_MSEC, a * 1000)
prev, counted, events, ids_seen, first = {}, set(), [], set(), {}
while True:
    t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000; ok, f = cap.read()
    if not ok or t > b: break
    r = m.track(f[340:700, 448:1088], imgsz=640, conf=conf, persist=True, tracker=trk, device="mps", verbose=False)[0]
    if r.boxes.id is None: continue
    for bx, i in zip(r.boxes.xyxy.tolist(), r.boxes.id.int().tolist()):
        x = (bx[0] + bx[2]) / 2; ids_seen.add(i); first.setdefault(i, t)
        if i in prev and prev[i] < 330 <= x and i not in counted:
            counted.add(i); events.append([round(t, 2), i, round(t - first[i], 1)])
        prev[i] = x
print(f"{trk.split('/')[-1]:22s} conf={conf} window {a}-{b}: crossings={len(events)} unique_ids={len(ids_seen)} "
      f"avg track age at count={sum(e[2] for e in events)/max(1,len(events)):.1f}s")
if out: json.dump(events, open(out, "w"))
