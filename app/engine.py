"""Counting engine for the web dashboard: one background thread does capture -> detect -> track -> count,
and publishes ONE annotated JPEG per frame that every viewer shares (viewers never slow the engine).

Sources
  test : a video file played in a loop at real speed (a stand-in for the camera)
  live : the camera's RTSP URL (background reader keeps only the newest frame; auto-reconnect)

Counts go to data/counts_demo.db in test mode (next to the simulated history) and to data/counts.db
in live mode, so test runs never mix with real production numbers.
"""
import os, threading, time
from pathlib import Path

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
import cv2

import json
import paths
from countdb import connect, log_count, log_event
from evidence import Evidence
from lane import LaneCounter
from scene import SceneMonitor

GREEN, CYAN, WHITE, BLACK = (112, 157, 46), (217, 158, 34), (255, 255, 255), (38, 50, 56)  # BGR: ok / sky-500 / white / ink
PUBLISH_FPS, OUT_W = 12, 960            # shared stream: at most 12 fps, 960 px wide
JPEG_QUALITY = 72


def camera_counter(cfg, base=None):
    # Morning calibration for the shipped 640x360 crop. Other camera
    # layouts can provide their own initial_path or disable it with null.
    default = (0.33018, 87.22) if list(cfg["roi"]) == [448, 340, 1088, 700] else None
    fit = cfg.get("initial_path", default)
    if base:
        slope = (base.get("yfit") or (0, 0))[0]
        flat = fit and abs(slope) < .02 and abs(fit[0]) > .1
        partial = fit and base.get("exit", 395) - base.get("entry", 115) < 140
        if not base.get("yfit") or flat or partial:
            base = None  # relearn legacy, flat or obstructed startup calibration
    return LaneCounter(gate_x=cfg["gate_x"], baseline=base, initial_fit=fit)


def draw_lane(view, lc):
    """Same crop coordinates for stream, admin camera check and replay."""
    sx, sy = view.shape[1] / 640, view.shape[0] / 360

    def point(x, y):
        return round(x * sx), round(y * sy)

    fit = lc.base.get("yfit") or lc.initial_fit
    if fit:
        a, c = fit
        lo, hi = lc.recent_seg or lc.base["seg"]
        start, end = lc.base["seg"]
        for x in range(round(start), round(end), 14):
            z = min(x + 7, end)
            cv2.line(view, point(x, a*x+c), point(z, a*z+c), (210, 210, 210), 2, cv2.LINE_AA)
        left, right = point(lo, a*lo+c), point(hi, a*hi+c)
        cv2.line(view, left, right, (40, 235, 255), 3, cv2.LINE_AA)
        for pos in (left, right):
            cv2.circle(view, pos, 4, (40, 235, 255), -1, cv2.LINE_AA)
    p1, p2 = lc.line_segment()
    col = (40, 120, 230) if lc.active else CYAN
    cv2.line(view, point(*p1), point(*p2), col, 4, cv2.LINE_AA)


def mask_url(url):
    if "://" in url and "@" in url:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://***@{rest.split('@', 1)[1]}"
    return url


def probe(url, timeout_ms=6000):
    """Try to open a stream and read one frame. Returns (ok, message, (w, h))."""
    cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms,
                                                 cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms])
    try:
        if not cap.isOpened():
            return False, "open_failed", None
        ok, fr = cap.read()
        if not ok or fr is None:
            return False, "no_frames", None
        return True, "ok", (fr.shape[1], fr.shape[0])
    finally:
        cap.release()


class Source:
    def __init__(self, kind, value):
        self.kind, self.value = kind, value
        self.frame, self.stamp, self.stop, self.status = None, 0.0, False, "connecting"
        self.offline_since, self.outages = None, []
        self.cap = None
        if kind == "test":
            if not Path(value).exists():
                raise FileNotFoundError(value)
            self.cap = cv2.VideoCapture(value)
            self.status = "running"
            self.t0 = None
        else:
            self._open()
            threading.Thread(target=self._reader, daemon=True).start()

    def _open(self):
        if self.cap is not None:
            self.cap.release()
        self.cap = cv2.VideoCapture(self.value, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000,
                                                                 cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000])
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    def _reader(self):
        backoff = 1
        while not self.stop:
            ok, fr = self.cap.read() if self.cap.isOpened() else (False, None)
            if ok:
                if self.offline_since is not None:
                    self.outages.append((self.offline_since, time.time() - self.offline_since))
                    self.offline_since = None
                self.frame, self.stamp, self.status, backoff = fr, time.time(), "running", 1
            else:
                if self.offline_since is None:
                    self.offline_since = time.time()
                self.status = "reconnecting"
                time.sleep(backoff); backoff = min(backoff * 2, 15)
                self._open()
        self.cap.release()

    def read(self):
        """Newest frame. Test videos are paced to real time and loop forever."""
        if self.kind != "test":
            return (self.frame, self.stamp) if self.frame is not None else (None, None)
        pos = self.cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        ok, fr = self.cap.read()
        if not ok:                                   # loop the video
            self.cap.set(cv2.CAP_PROP_POS_MSEC, 0); self.t0 = None
            return None, None
        if self.t0 is None:
            self.t0 = time.perf_counter() - pos
        wait = (self.t0 + pos) - time.perf_counter()
        if wait > 0:
            time.sleep(min(wait, 0.2))
        # video clock (not wall clock): if processing falls behind, speeds and timings stay true to the video
        if not hasattr(self, "clock0"): self.clock0 = time.time() - pos
        if pos + self.clock0 < getattr(self, "last_clock", 0): self.clock0 = self.last_clock + 0.04 - pos   # looped
        self.last_clock = pos + self.clock0
        return fr, self.last_clock

    def close(self):
        self.stop = True
        if self.kind == "test" and self.cap is not None:
            self.cap.release()


class Engine(threading.Thread):
    def __init__(self, root, cfg, kind, value):
        super().__init__(daemon=True)
        self.R, self.cfg = Path(root), cfg
        self.lock, self.new_frame = threading.Lock(), threading.Condition()
        self.jpeg, self.raw, self.frame_id = None, None, 0
        self.pending = (kind, value)
        self.state = {"status": "starting", "mode": kind, "source": "", "fps": 0.0, "infer_ms": 0.0,
                      "session_count": 0, "last_count": None, "since": time.time(), "error": None, "viewers": 0}
        self.viewers = 0

    # -- control
    def set_source(self, kind, value):
        self.pending = (kind, value)

    def db_path(self, kind=None):
        kind = kind or self.state["mode"]
        return self.R / ("data/counts_demo.db" if kind == "test" else "data/counts.db")

    # -- loop
    def lane_file(self, kind=None):
        return self.R / f"data/lane_{kind or self.state['mode']}.json"

    def _start_source(self):
        kind, value = self.pending; self.pending = None
        from ultralytics import YOLO
        if getattr(self, "src", None):
            self.src.close()
        path = str(self.R / value) if kind == "test" and not Path(value).is_absolute() else value
        name = Path(value).name if kind == "test" else mask_url(value)
        if kind == "test" and not Path(path).is_file():    # e.g. a fresh install: client footage is never shipped
            self.src = None
            self.state.update(status="error", error_code="no_video", mode=kind, source=name,
                              error="no test video: put an .mp4 in data/videos or switch to the live camera")
            return
        try:
            self.src = Source(kind, path)
        except Exception as e:  # bad file / URL: report it, keep running so the admin can fix it
            self.src = None
            self.state.update(status="error", error=f"{type(e).__name__}: {e}", error_code=None, mode=kind, source=name)
            return
        self.model = YOLO(str(paths.resolve(self.cfg["model"])))    # fresh model = fresh tracker IDs
        self.device = paths.device(self.cfg.get("device", "auto")); self.state["device"] = str(self.device)
        self.db = connect(self.db_path(kind)); self.dblock = threading.Lock()
        self.evidence = Evidence(self.R, self.db, self.dblock)
        lf = self.lane_file(kind)
        base = json.loads(lf.read_text(encoding="utf-8")) if lf.exists() else None
        self.lc = camera_counter(self.cfg, base)
        self.scene = SceneMonitor(); self._lane_saved = self.lc.base["learned"]; self._lane_save_t = time.time()
        self.roi = None; self.counted = set()
        self.state.update(mode=kind, source=Path(value).name if kind == "test" else mask_url(value),
                          status="connecting", session_count=0, error=None, error_code=None, since=time.time(), lane=self.lc.snapshot())

    def lane_command(self, action, x=None):
        """Admin: lock / unlock / set / relearn the count line (applied on the engine thread)."""
        self.lane_cmd = (action, x)

    def _apply_lane_cmd(self, t):
        action, x = self.lane_cmd; self.lane_cmd = None
        if action == "relearn":
            self.lane_file().unlink(missing_ok=True)
            self.lc = camera_counter(self.cfg); self._lane_saved = False
            self._log(t, "line", f"relearn lane, line reset to {self.lc.line:.0f}")
        elif action in ("lock", "unlock"):
            self.lc.locked = action == "lock"
        elif action == "set" and x is not None:
            self.lc.set_line(float(x), locked=True, reason="admin"); self._handle(t, self.lc.out); self.lc.out = []

    def _log(self, t, kind, detail):
        with self.dblock:
            log_event(self.db, t, kind, None, detail)

    def _handle(self, t, events, thumb=None):
        for e in events:
            if e[0] == "count":
                self.state["session_count"] += 1; self.state["last_count"] = e[1]; self.counted.add(e[2])
                with self.dblock:
                    log_count(self.db, e[1], e[2], ("camera" if self.src.kind != "test" else "test-video") + (":backup" if e[3] == "backup" else ""))
            elif e[0] == "line":
                self._log(e[1], "line_move", json.dumps({"from": round(e[2]), "to": round(e[3]), "why": e[4]}))
            elif e[0] == "state":
                self._log(e[1], "belt_state", e[2])
            elif e[0] == "anomaly":
                self.evidence.incident(e[1], e[2], e[3], e[4], thumb)
            elif e[0] == "anomaly_end":
                self.evidence.end(e[1], e[2])

    def _draw(self, crop, tracks):
        view = crop.copy()
        for x1, y1, x2, y2, i in tracks:
            x1, y1, x2, y2, i = int(x1), int(y1), int(x2), int(y2), int(i)
            c = GREEN if i in self.counted else WHITE
            cv2.rectangle(view, (x1, y1), (x2, y2), c, 2, cv2.LINE_AA)
            label = f"{i}"; (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
            cv2.rectangle(view, (x1, y1 - th - 6), (x1 + tw + 8, y1), c, -1)
            cv2.putText(view, label, (x1 + 4, y1 - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, BLACK, 1, cv2.LINE_AA)
        draw_lane(view, self.lc)
        return view

    def run(self):
        """Keep counting no matter what: a failure in one frame is reported in the dashboard, then retried."""
        while True:
            try:
                self._loop()
            except Exception as e:
                import traceback; traceback.print_exc()
                self.state.update(status="error", error=f"{type(e).__name__}: {e}")
                time.sleep(2)

    def _loop(self):
        last_pub, last_ev, fps_t, fps_n = 0.0, 0.0, time.time(), 0
        if not hasattr(self, "src"): self.src = None
        self.lane_cmd = None
        while True:
            if self.pending:
                self._start_source()
            if self.src is None:
                time.sleep(0.2); continue
            frame, t = self.src.read()
            self.state["status"] = self.src.status
            while self.src.outages:
                o_ts, o_s = self.src.outages.pop(0)
                self._log(o_ts, "stream_offline", f"{o_s:.0f}")
                self.evidence.incident(o_ts, "stream_offline", "serious" if o_s >= 300 else "warning", {"min": round(o_s / 60)})
            if frame is None or (self.src.kind != "test" and t == getattr(self, "_last_t", None)):
                time.sleep(0.01); continue
            self._last_t = t
            if self.roi is None:
                h, w = frame.shape[:2]; sx, sy = w / 1920, h / 1080
                self.roi = tuple(int(v * s) for v, s in zip(self.cfg["roi"], (sx, sy, sx, sy)))
            x1r, y1r, x2r, y2r = self.roi
            crop = frame[y1r:y2r, x1r:x2r]
            if crop.shape[1] != 640:                                   # lane logic works in 640x360 crop pixels
                crop = cv2.resize(crop, (640, 360))
            if self.lane_cmd: self._apply_lane_cmd(t)
            t0 = time.perf_counter()
            r = self.model.track(crop, imgsz=self.cfg["imgsz"], conf=self.cfg["conf"], persist=True,
                                 tracker=str(paths.resolve(self.cfg["tracker"])), device=self.device, verbose=False)[0]
            self.state["infer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            ids = r.boxes.id.int().tolist() if r.boxes.id is not None else []
            tracks = [(*b, i) for b, i in zip(r.boxes.xyxy.tolist()[:len(ids)], ids)]
            events = self.lc.step(t, tracks)
            night = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)[..., 1].mean() < 12
            for e in self.scene.step(t, crop, night, self.lc.state == "RUNNING", bool(tracks), self.lc.line / 640, (110, 260)):
                events.append(("anomaly", t, e[1], "critical" if e[1] != "object_on_line" else "serious", e[2]) if e[0] == "anomaly" else ("anomaly_end", t, e[1]))
            # evidence frames (always, ~6 fps) and the shared live stream (only when watched, <= 12 fps)
            need_ev = time.time() - last_ev >= 1 / 6
            need_pub = self.viewers and time.time() - last_pub >= 1 / PUBLISH_FPS
            thumb = None
            if need_ev or need_pub or any(e[0] == "anomaly" for e in events):
                view = self._draw(crop, tracks)
                ok, small = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    thumb = small.tobytes()
                    if need_ev: last_ev = time.time(); self.evidence.push(t, thumb)
                if need_pub:
                    last_pub = time.time()
                    big = cv2.resize(view, (OUT_W, int(view.shape[0] * OUT_W / view.shape[1])), interpolation=cv2.INTER_LINEAR)
                    ok, buf = cv2.imencode(".jpg", big, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
                    if ok:
                        with self.new_frame:
                            self.jpeg = buf.tobytes(); self.frame_id += 1; self.new_frame.notify_all()
            self._handle(t, events, thumb)
            fps_n += 1
            if time.time() - fps_t >= 1:
                self.state["fps"] = round(fps_n / (time.time() - fps_t), 1); fps_n, fps_t = 0, time.time()
                self.state["lane"] = self.lc.snapshot()
                self.state["anomalies_open"] = sorted(set(self.lc.active) | self.scene.active)
            self.raw = frame
            # remember the learned lane (so a restart doesn't have to re-learn)
            if self.lc.base["learned"] and (not self._lane_saved or time.time() - self._lane_save_t > 600):
                b = self.lc.base; d = {k: b.get(k) for k in ("entry", "exit", "seg", "speed", "yfit", "ystd", "learned", "break_zones")}
                d["line"] = self.lc.base_line
                self.lane_file().write_text(json.dumps(d), encoding="utf-8")
                self._lane_saved, self._lane_save_t = True, time.time()

    def snapshot(self):
        """Full camera frame with the crop area drawn (admin: check the camera still points at the belt)."""
        if self.raw is None or self.roi is None:
            return None
        f = self.raw.copy(); x1, y1, x2, y2 = self.roi
        cv2.rectangle(f, (x1, y1), (x2, y2), CYAN, 3)
        draw_lane(f[y1:y2, x1:x2], self.lc)
        f = cv2.resize(f, (960, int(f.shape[0] * 960 / f.shape[1])))
        ok, buf = cv2.imencode(".jpg", f, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return buf.tobytes() if ok else None
