"""Live bag counter — works on a video file, the camera's RTSP stream, or a webcam.

Shows detection boxes with track IDs, the virtual count line and a running BAGS COUNTED total.
Settings live in config/camera.yaml (stream URL, crop, count line, model).

Run:
  .venv/bin/python app/live_count.py                                  # source from config/camera.yaml
  .venv/bin/python app/live_count.py --source "rtsp://user:pass@192.168.1.124:554/..."
  RTSP_URL="rtsp://..." .venv/bin/python app/live_count.py             # keeps the password out of files
  .venv/bin/python app/live_count.py --start 400                       # video files: jump to 6:40
  .venv/bin/python app/live_count.py --save results/videos/demo.mp4    # also record what is shown
  .venv/bin/python app/live_count.py --log                             # files: also log counts to the dashboard DB

Logging: live streams always log counts, stream drops and jams to the database in config/camera.yaml
(`db:`), which app/dashboard.py reads. Video files log only with --log (so replays don't double-count).

Keys (click the window first):  q/Esc quit · space pause · +/- speed (files) · f zoom/full frame · r reset count
"""
import argparse, os, threading, time
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")  # RTSP over TCP: no smeared frames
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")   # hide decoder chatter when joining a stream mid-GOP
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
import cv2, yaml
from ultralytics import YOLO
from countdb import connect, log_count, log_event

R = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--config", default=str(R / "config/camera.yaml"))
ap.add_argument("--source", help="video file, rtsp:// URL or webcam index (overrides config and RTSP_URL)")
ap.add_argument("--start", type=float, default=0, help="video files only: start at this second")
ap.add_argument("--save", help="also write the displayed view to this .mp4")
ap.add_argument("--headless", action="store_true", help="no window (servers / tests); prints counts")
ap.add_argument("--frames", type=int, default=0, help="stop after N processed frames (0 = no limit)")
ap.add_argument("--db", help="count database (default: db in config/camera.yaml)")
ap.add_argument("--log", action="store_true", help="video files: log counts to the database too")
ap.add_argument("--no-log", action="store_true", help="never write to the database")
args = ap.parse_args()
cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
source = args.source or os.environ.get("RTSP_URL") or str(cfg["source"])
rel = lambda p: str(p if Path(p).is_absolute() else R / p)

GREEN, CYAN, WHITE, BLACK = (120, 230, 0), (255, 200, 0), (255, 255, 255), (0, 0, 0)   # BGR
WIN = "Bag counter  (q quit, space pause, +/- speed, f full frame, r reset)"
JAM_SECONDS, JAM_ZONE_PX, JAM_MOVE_PX = 20, 120, 4   # bag stuck just before the line for 20 s -> jam event


class Source:
    """Frame reader. Files: read in order with their own timestamps. Live (RTSP/webcam): a background
    thread keeps only the newest frame so the display never lags, and reconnects if the stream drops."""

    def __init__(self, src):
        self.live = src.isdigit() or "://" in src
        self.src = int(src) if src.isdigit() else (src if self.live else rel(src))
        if not self.live and not Path(self.src).exists():
            raise SystemExit(f"Video not found: {self.src}")
        self.cap, self.frame, self.stamp, self.ok, self.stop = None, None, 0.0, True, False
        self.status = "connecting"; self.offline_since = None; self.outages = []   # (start, seconds)
        self._open()
        if self.live:
            threading.Thread(target=self._reader, daemon=True).start()
        else:
            self.cap.set(cv2.CAP_PROP_POS_MSEC, args.start * 1000)
            fps = self.cap.get(cv2.CAP_PROP_FPS) or 25
            self.duration = self.cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps

    def _open(self):
        if self.cap is not None:
            self.cap.release()
        if isinstance(self.src, str):   # 5 s open/read timeouts so a dead stream triggers a reconnect
            self.cap = cv2.VideoCapture(self.src, cv2.CAP_FFMPEG,
                                        [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000])
        else:
            self.cap = cv2.VideoCapture(self.src)
        if self.live:
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.status = "live" if self.cap.isOpened() else "reconnecting"

    def _reader(self):
        backoff = 1
        while not self.stop:
            ok, fr = self.cap.read() if self.cap.isOpened() else (False, None)
            if ok:
                if self.offline_since is not None:
                    self.outages.append((self.offline_since, time.time() - self.offline_since)); self.offline_since = None
                self.frame, self.stamp, self.status, backoff = fr, time.time(), "live", 1
            else:
                if self.offline_since is None:
                    self.offline_since = time.time()
                self.status = "reconnecting"
                print(f"[stream] no frames — reconnecting in {backoff}s …", flush=True)
                time.sleep(backoff); backoff = min(backoff * 2, 15)
                self._open()

    def read(self):
        """Returns (frame, seconds) — seconds = position in file, or wall-clock time for live."""
        if self.live:
            while self.frame is None and not self.stop:   # wait for first frame
                time.sleep(0.05)
            return self.frame, self.stamp
        t = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        ok, fr = self.cap.read()
        return (fr if ok else None), t


def scaled_geometry(frame):
    """Config geometry is in 1920x1080 pixels; scale it to the actual stream size."""
    h, w = frame.shape[:2]; sx, sy = w / 1920, h / 1080
    x1, y1, x2, y2 = cfg["roi"]
    roi = (int(x1 * sx), int(y1 * sy), int(x2 * sx), int(y2 * sy))
    gate = (cfg["gate_x"] * sx, cfg["gate_y"][0] * sy, cfg["gate_y"][1] * sy)
    if w < 1920:
        print(f"[warn] stream is {w}x{h}; the model was trained on 1920x1080 — use the main stream for best results")
    return roi, gate


def put(img, text, org, scale=0.7, color=WHITE, thick=2, bg=BLACK):
    (w, h), b = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
    x, y = org
    cv2.rectangle(img, (x - 6, y - h - 8), (x + w + 6, y + b + 4), bg, -1)
    cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def file_start_time(path):
    """NVR file names carry the start time: ..._S20261202080349_E...  -> real clock on screen."""
    try:
        return datetime.strptime(Path(path).stem.split("_S")[1][:14], "%Y%m%d%H%M%S")
    except (IndexError, ValueError):
        return None


def main():
    src = Source(source)
    shown = source if "@" not in source else source.split("://")[0] + "://***@" + source.split("@", 1)[1]
    print(f"Source: {shown}  ({'live stream' if src.live else 'video file'})")
    model = YOLO(rel(cfg["model"]))
    tracker = rel(cfg["tracker"])
    vstart = None if src.live else file_start_time(src.src)
    logging = not args.no_log and (src.live or args.log)
    db = connect(rel(args.db or cfg.get("db", "data/counts.db"))) if logging else None
    src_name = "camera" if src.live else Path(str(src.src)).name
    if logging:
        print(f"Logging counts to {args.db or cfg.get('db', 'data/counts.db')}")
    abs_ts = lambda t: t if src.live else ((vstart.timestamp() + t) if vstart else time.time())
    still = {}          # id -> (anchor_x, anchor_t) for jam detection
    jammed = set()
    OW, OH = cfg.get("window_size", [1280, 720])
    if not args.headless:
        cv2.namedWindow(WIN, cv2.WINDOW_NORMAL); cv2.resizeWindow(WIN, OW, OH)
    n_done = 0
    writer = None
    roi = gate = None
    prev_x, counted, flash = {}, set(), 0
    speed, paused, zoom = 1.0, False, bool(cfg.get("start_zoomed", True))
    wall0 = vid0 = None; last_stamp = None; fps_t, fps_n, fps = time.time(), 0, 0.0
    t = 0.0

    while True:
        if paused:
            k = cv2.waitKey(50) & 0xFF
            if k == ord(" "): paused, wall0 = False, None
            elif k in (ord("q"), 27): break
            continue
        frame, t = src.read()
        if frame is None:
            break                                     # end of file
        if src.live and t == last_stamp:              # no new frame yet
            if args.headless: time.sleep(0.005)
            elif (cv2.waitKey(5) & 0xFF) in (ord("q"), 27): break
            continue
        last_stamp = t
        if roi is None:
            roi, gate = scaled_geometry(frame)
        gx, gy1, gy2 = gate
        crop = frame[roi[1]:roi[3], roi[0]:roi[2]]

        t0 = time.perf_counter()
        r = model.track(crop, imgsz=cfg["imgsz"], conf=cfg["conf"], persist=True, tracker=tracker,
                        device=cfg["device"], verbose=False)[0]
        ms = (time.perf_counter() - t0) * 1000
        ids = r.boxes.id.int().tolist() if r.boxes.id is not None else []
        boxes = r.boxes.xyxy.int().tolist()[:len(ids)]
        for (x1, y1, x2, y2), i in zip(boxes, ids):
            cx = (x1 + x2) / 2
            if i in prev_x and prev_x[i] < gx <= cx and i not in counted:   # crossed left -> right
                counted.add(i); flash = 8
                if db: log_count(db, abs_ts(t), i, src_name)
                if args.headless: print(f"[count] {len(counted)}  id #{i}", flush=True)
            prev_x[i] = cx
            # jam: a bag sitting just before the line without moving
            if gx - JAM_ZONE_PX <= cx < gx and i not in jammed:
                ax, at = still.get(i, (cx, t))
                if abs(cx - ax) > JAM_MOVE_PX:
                    still[i] = (cx, t)
                elif t - at >= JAM_SECONDS:
                    jammed.add(i)
                    if db: log_event(db, abs_ts(at), "jam", t - at, f"bag #{i} stopped before the count line")
                    print(f"[jam] bag #{i} stationary {t - at:.0f}s before the line", flush=True)
                else:
                    still.setdefault(i, (cx, t))
        while src.live and src.outages:
            o_ts, o_s = src.outages.pop(0)
            if db: log_event(db, o_ts, "stream_offline", o_s, "camera stream lost and reconnected")

        # ---- draw
        view = crop.copy(); lc = GREEN if flash else CYAN
        cv2.line(view, (int(gx), int(gy1)), (int(gx), int(gy2)), lc, 3, cv2.LINE_AA)
        for (x1, y1, x2, y2), i in zip(boxes, ids):
            col = GREEN if i in counted else WHITE
            cv2.rectangle(view, (x1, y1), (x2, y2), col, 2)
            put(view, f"#{i}", (x1 + 2, y1 - 4), 0.45, BLACK, 1, col)
        if zoom:
            out = cv2.resize(view, (OW, OH), interpolation=cv2.INTER_CUBIC)
        else:
            out = frame.copy(); out[roi[1]:roi[3], roi[0]:roi[2]] = view
            cv2.rectangle(out, roi[:2], roi[2:], CYAN, 2); out = cv2.resize(out, (OW, OH))
        night = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[..., 1].mean() < 12
        if src.live:
            clock = datetime.fromtimestamp(t).strftime("%H:%M:%S"); mode = f"LIVE ({src.status})"
        else:
            clock = (vstart + timedelta(seconds=t)).strftime("%H:%M:%S") if vstart else f"{t:7.1f}s"
            mode = f"{speed:g}x"
        fps_n += 1
        if time.time() - fps_t >= 1:
            fps, fps_n, fps_t = fps_n / (time.time() - fps_t), 0, time.time()
        put(out, f"{'NIGHT' if night else 'DAY'}  {clock}  {mode}  {ms:.0f} ms  {fps:.0f} fps", (20, 40))
        bx = OW - 280
        cv2.rectangle(out, (bx, 15), (OW - 15, 125), GREEN if flash else (60, 60, 60), -1 if flash else 2)
        cv2.putText(out, "BAGS COUNTED", (bx + 15, 45), cv2.FONT_HERSHEY_SIMPLEX, 0.7, WHITE, 2, cv2.LINE_AA)
        cv2.putText(out, str(len(counted)), (bx + 15, 110), cv2.FONT_HERSHEY_SIMPLEX, 2.2, WHITE, 4, cv2.LINE_AA)
        if not src.live:
            put(out, f"{t / 60:4.1f} / {src.duration / 60:.1f} min", (20, OH - 20), 0.6)
        flash = max(0, flash - 1)
        n_done += 1
        if args.frames and n_done >= args.frames: break
        if args.headless and not args.save: continue
        if not args.headless: cv2.imshow(WIN, out)
        if args.save:
            if writer is None:
                Path(args.save).parent.mkdir(parents=True, exist_ok=True)
                writer = cv2.VideoWriter(args.save, cv2.VideoWriter_fourcc(*"mp4v"), 25, (OW, OH))
            writer.write(out)

        if args.headless: continue
        # ---- pacing: files play at real speed x `speed`; live streams just show the newest frame
        delay = 1
        if not src.live:
            if wall0 is None:
                wall0, vid0 = time.perf_counter(), t
            delay = max(1, int(((t - vid0) / speed - (time.perf_counter() - wall0)) * 1000))
        k = cv2.waitKey(delay) & 0xFF
        if k in (ord("q"), 27): break
        elif k == ord(" "): paused = True
        elif k in (ord("+"), ord("=")) and not src.live: speed = min(16, speed * 2); wall0 = None
        elif k == ord("-") and not src.live: speed = max(0.25, speed / 2); wall0 = None
        elif k == ord("f"): zoom = not zoom
        elif k == ord("r"): counted.clear(); prev_x.clear()

    src.stop = True
    if writer is not None:
        writer.release(); print(f"Saved {args.save}")
    where = "" if src.live else f" up to {t / 60:.1f} min"
    print(f"Counted {len(counted)} bags{where}")
    if not args.headless: cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
