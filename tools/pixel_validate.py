"""Pixel-level validation: paint an occluder into real video frames and run the full live pipeline
(detector + ByteTrack + LaneCounter + SceneMonitor + Evidence) offline, as fast as the GPU allows.

Each scenario: (name, video key, start s, end s, occluder box in crop px or None, occluder on-time s).
Incidents (with thumbnails + clips) go into --db; frame timestamps are mapped to "now" so they show up
as recent incidents in the dashboard.

Usage: python pixel_validate.py [--db results/pixel/validation.db] [--only name,...]
"""
import argparse, json, shutil, sys, time
from pathlib import Path
import cv2, numpy as np, yaml

R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "app"))
from countdb import connect, log_count, log_event  # noqa: E402
from evidence import Evidence  # noqa: E402
from lane import LaneCounter  # noqa: E402
from scene import SceneMonitor  # noqa: E402
from ultralytics import YOLO  # noqa: E402
import threading  # noqa: E402

V = {k: next((R / "data/videos").glob(f"*_S{k}_*.mp4")) for k in ("20261130112011", "20261202080349", "20261202115842")}
SCEN = [  # name, video, start, end, occluder (x1,y1,x2,y2) in crop px, seconds after start when it appears
    ("clean_v1", "20261130112011", 0, 300, None, 0),
    ("cover_exit_v1", "20261130112011", 20, 200, (300, 0, 640, 360), 60),
    ("cover_exit_night", "20261202080349", 360, 520, (280, 0, 640, 360), 50),
    ("cover_entry_v2", "20261202080349", 680, 860, (0, 0, 210, 360), 50),
    ("block_middle_v1", "20261130112011", 120, 300, (250, 100, 330, 270), 40),
    ("on_line_v3", "20261202115842", 100, 300, (290, 120, 345, 260), 40),
    ("lane_blocked_v2", "20261202080349", 560, 700, "both", 40),
    ("belt_hidden_v3", "20261202115842", 40, 260, (0, 90, 640, 300), 120),
    ("camera_blocked_v1", "20261130112011", 60, 140, "black", 20),
    ("clean_v2_stops", "20261202080349", 100, 400, None, 0),
    ("clean_v2_full", "20261202080349", 0, 1083, None, 0),
    ("clean_v3_full", "20261202115842", 0, 358, None, 0),
]


def paint(crop, occ, rng):
    if occ is None: return crop
    if occ == "black": return np.zeros_like(crop)
    boxes = [(0, 0, 190, 360), (250, 0, 640, 360)] if occ == "both" else [occ]
    for x1, y1, x2, y2 in boxes:                       # grey textured board (something standing in front of the belt)
        h, w = int(y2 - y1), int(x2 - x1)
        tex = (110 + rng.normal(0, 12, (h, w, 1))).clip(0, 255).astype(np.uint8).repeat(3, axis=2)
        crop[int(y1):int(y2), int(x1):int(x2)] = tex
    return crop


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--db", default="results/pixel/validation.db"); ap.add_argument("--only")
    a = ap.parse_args()
    cfg = yaml.safe_load((R / "config/camera.yaml").read_text(encoding="utf-8")); x1, y1, x2, y2 = cfg["roi"]
    dbp = R / a.db; dbp.parent.mkdir(parents=True, exist_ok=True)
    db = connect(dbp); lock = threading.Lock(); ev = Evidence(R, db, lock)
    if not a.db.startswith("data/"):   # keep validation evidence next to its DB, not in data/evidence
        ev.dir = dbp.parent / "evidence"; ev.dir.mkdir(exist_ok=True)
    lanes = {k: json.loads((R / f"results/sim/lane_{k}.json").read_text(encoding="utf-8")) for k in V if (R / f"results/sim/lane_{k}.json").exists()}
    report = []
    for name, key, s0, s1, occ, t_on in SCEN:
        if a.only and name not in a.only.split(","): continue
        model = YOLO(str(R / cfg["model"])); lc = LaneCounter(gate_x=cfg["gate_x"], baseline=lanes.get(key)); sm = SceneMonitor()
        cap = cv2.VideoCapture(str(V[key])); cap.set(cv2.CAP_PROP_POS_MSEC, s0 * 1000)
        rng = np.random.default_rng(0); shift = time.time() - s1 - 60          # map video time -> recent wall time
        counts, anoms, lines, t0w, ev.open = 0, [], [], time.time(), {}
        ev.buf.clear(); ev._last_push = 0.0; ev.pending = []
        while True:
            tv = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000; ok, f = cap.read()
            if not ok or tv > s1: break
            t = tv + shift
            crop = paint(f[y1:y2, x1:x2].copy(), occ if tv - s0 >= t_on else None, rng)
            r = model.track(crop, imgsz=cfg["imgsz"], conf=cfg["conf"], persist=True, tracker=str(R / cfg["tracker"]), device=cfg["device"], verbose=False)[0]
            ids = r.boxes.id.int().tolist() if r.boxes.id is not None else []
            tracks = [(*b, i) for b, i in zip(r.boxes.xyxy.tolist()[:len(ids)], ids)]
            evs = lc.step(t, tracks)
            night = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[..., 1].mean() < 12
            for e in sm.step(t, crop, night, lc.state == "RUNNING", bool(tracks), lc.line / 640, (110, 260)):
                evs.append(("anomaly", t, e[1], "critical", e[2]) if e[0] == "anomaly" else ("anomaly_end", t, e[1]))
            view = crop.copy(); cv2.line(view, (int(lc.line), 140), (int(lc.line), 255), (217, 158, 34), 3)
            for bx1, by1, bx2, by2, i in tracks:
                cv2.rectangle(view, (int(bx1), int(by1)), (int(bx2), int(by2)), (255, 255, 255), 2)
            jpg = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()
            ev.push(t, jpg)
            for e in evs:
                if e[0] == "count": counts += 1; log_count(db, e[1], e[2], f"validation:{name}")
                elif e[0] == "anomaly": anoms.append((round(tv - s0, 1), e[2])); ev.incident(e[1], e[2], e[3], e[4], jpg)
                elif e[0] == "anomaly_end": ev.end(e[1], e[2])
                elif e[0] == "line": lines.append((round(tv - s0, 1), round(e[2]), round(e[3]), e[4])); log_event(db, e[1], "line_move", None, json.dumps({"from": round(e[2]), "to": round(e[3]), "why": e[4]}))
                elif e[0] == "state": log_event(db, e[1], "belt_state", None, e[2])
        t_end = t
        for k in range(40):                                  # let pending clips (due within 4 s) get written
            ev.push(t_end + 0.2 * (k + 1), ev.buf[-1][1] if ev.buf else b""); time.sleep(0.05)
        time.sleep(2)
        row = dict(name=name, occluder=occ, on_at=t_on, counts=counts, anomalies=anoms, lines=lines, line_end=round(lc.line),
                   secs=round(time.time() - t0w))
        report.append(row); print(json.dumps(row), flush=True)
    time.sleep(3)
    json.dump(report, open(dbp.parent / "report.json", "w"), indent=1)
    print("incidents:", db.execute("SELECT kind, COUNT(*), SUM(clip IS NOT NULL), SUM(thumb IS NOT NULL) FROM incidents GROUP BY kind").fetchall())


if __name__ == "__main__":
    main()
