"""Incident evidence: a thumbnail + a short clip per anomaly, with bounded storage.

* The engine pushes annotated frames (already JPEG-encoded) at ~6 fps into a ring buffer (last 10 s).
* On an incident we save a thumbnail now and, 4 s later, an MP4 clip of [-8 s, +4 s] (H.264, small).
* Repeats of the same kind within MERGE_S are merged into the open incident (count += 1, no new files).
* Files live in data/evidence/YYYY-MM/; anything older than RETAIN_DAYS is deleted, and if the folder
  grows past MAX_BYTES the oldest files go first.
"""
import json, shutil, subprocess, threading, time
from collections import deque
from datetime import datetime
from pathlib import Path

PRE_S, POST_S, BUF_S, CLIP_FPS = 8.0, 4.0, 10.0, 6
MERGE_S, RETAIN_DAYS, MAX_BYTES = 600, 30, 2 * 1024 ** 3     # retention + cap: overridden from data/settings.json
MIN_FREE_BYTES = 2 * 1024 ** 3                                 # keep this much free on the disk: oldest evidence goes first
FFMPEG = shutil.which("ffmpeg")
if not FFMPEG:                                  # packaged app: use the ffmpeg shipped with imageio-ffmpeg
    try:
        import imageio_ffmpeg
        FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        FFMPEG = None


def disk_free(p):
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return float("inf")


class Evidence:
    def __init__(self, root, db, lock):
        self.dir = Path(root) / "data/evidence"; self.dir.mkdir(parents=True, exist_ok=True)
        self.db, self.dblock = db, lock
        self.buf = deque()                     # (t, jpeg bytes)
        self.pending = []                      # (due_t, incident_id, path, t_event)
        self.open = {}                         # kind -> (incident_id, last_t)
        self._last_push, self._last_clean = 0.0, 0.0
        with self.dblock:
            self.db.executescript("""CREATE TABLE IF NOT EXISTS incidents (
                id INTEGER PRIMARY KEY, ts REAL, end_ts REAL, kind TEXT, severity TEXT, n INTEGER,
                meta TEXT, thumb TEXT, clip TEXT);
                CREATE INDEX IF NOT EXISTS incidents_ts ON incidents(ts);"""); self.db.commit()

    def push(self, t, jpeg):
        if t - self._last_push < 1 / CLIP_FPS: return
        self._last_push = t; self.buf.append((t, jpeg))
        while self.buf and t - self.buf[0][0] > BUF_S + POST_S: self.buf.popleft()
        for item in [p for p in self.pending if t >= p[0]]:
            self.pending.remove(item); self._write_clip(*item[1:])
        if t - self._last_clean > 3600: self._last_clean = t; threading.Thread(target=self.cleanup, daemon=True).start()

    def incident(self, t, kind, severity, meta, thumb_jpeg=None):
        """Record (or merge) an incident. Returns the incident id."""
        with self.dblock:
            o = self.open.get(kind)
            if o and t - o[1] < MERGE_S:
                self.db.execute("UPDATE incidents SET n = n + 1, end_ts = ? WHERE id = ?", (t, o[0])); self.db.commit()
                self.open[kind] = (o[0], t); return o[0]
            month = self.dir / datetime.fromtimestamp(t).strftime("%Y-%m"); month.mkdir(exist_ok=True)
            stem = f"{datetime.fromtimestamp(t).strftime('%Y%m%d-%H%M%S')}_{kind}"
            jpg = thumb_jpeg or (self.buf[-1][1] if self.buf else None)
            thumb = None
            if jpg:
                (month / f"{stem}.jpg").write_bytes(jpg); thumb = f"{month.name}/{stem}.jpg"
            cur = self.db.execute("INSERT INTO incidents (ts, end_ts, kind, severity, n, meta, thumb, clip) VALUES (?,?,?,?,1,?,?,NULL)",
                                  (t, t, kind, severity, json.dumps(meta, ensure_ascii=False), thumb))
            self.db.commit(); iid = cur.lastrowid
        self.open[kind] = (iid, t)
        if FFMPEG and disk_free(self.dir) > MIN_FREE_BYTES / 4:     # nearly full disk: keep the record + thumbnail only
            self.pending.append((t + POST_S, iid, month / f"{stem}.mp4", t))
        return iid

    def end(self, t, kind):
        o = self.open.get(kind)
        if o:
            with self.dblock:
                self.db.execute("UPDATE incidents SET end_ts = ? WHERE id = ?", (t, o[0])); self.db.commit()

    def _write_clip(self, iid, path, t_event):
        frames = [j for (tt, j) in self.buf if t_event - PRE_S <= tt <= t_event + POST_S]
        if len(frames) < 3: return
        def work():
            try:
                p = subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(CLIP_FPS), "-i", "-",
                                    "-vf", "scale=640:-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
                                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
                                   input=b"".join(frames), capture_output=True, timeout=180)
                if p.returncode == 0 and path.exists():
                    with self.dblock:
                        self.db.execute("UPDATE incidents SET clip = ? WHERE id = ?", (f"{path.parent.name}/{path.name}", iid)); self.db.commit()
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def cleanup(self):
        cutoff = time.time() - RETAIN_DAYS * 86400
        files = sorted((f for f in self.dir.rglob("*") if f.is_file()), key=lambda f: f.stat().st_mtime)
        for f in files:
            if f.stat().st_mtime < cutoff: f.unlink(missing_ok=True)
        files = [f for f in files if f.exists()]
        total = sum(f.stat().st_size for f in files)
        while files and total > MAX_BYTES:
            f = files.pop(0); total -= f.stat().st_size; f.unlink(missing_ok=True)
        while files and disk_free(self.dir) < MIN_FREE_BYTES:      # the disk is filling up (videos, other programs)
            f = files.pop(0); f.unlink(missing_ok=True)
        for d in self.dir.iterdir():
            if d.is_dir() and not any(d.iterdir()): d.rmdir()
        with self.dblock:                       # forget files that are gone; keep the incident rows themselves
            for iid, th, cl in self.db.execute("SELECT id, thumb, clip FROM incidents WHERE thumb IS NOT NULL OR clip IS NOT NULL").fetchall():
                upd = {}
                if th and not (self.dir / th).exists(): upd["thumb"] = None
                if cl and not (self.dir / cl).exists(): upd["clip"] = None
                if upd:
                    self.db.execute(f"UPDATE incidents SET {', '.join(k + ' = ?' for k in upd)} WHERE id = ?", (*upd.values(), iid))
            self.db.commit()
