"""Persian live dashboard server: live belt view + counts + reports + admin source switch.

  .venv/bin/python app/server.py            # this computer only:   http://127.0.0.1:8780
  .venv/bin/python app/server.py --lan      # phones / tablets on the same network can open it too

One engine thread does capture + detection + counting; every viewer shares the same JPEG frames, so
more viewers never slow counting down. Settings (source mode, test video, RTSP URL, admin password)
are kept in data/settings.json (readable only by you; contains the camera password).
"""
import argparse, hmac, json, os, random, secrets, socket, sys, threading, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

for _s in (sys.stdout, sys.stderr):                 # Windows consoles default to a legacy code page
    try: _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402
paths.first_run()
R = paths.HOME                                   # writable data root (data/, config/)
import yaml  # noqa: E402
from countdb import connect, hour_floor  # noqa: E402
from engine import Engine, mask_url, probe  # noqa: E402
from stats import summary  # noqa: E402
import backup, evidence, storage  # noqa: E402
from version import __version__  # noqa: E402

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--version", action="version", version=f"BagCounter {__version__}")
ap.add_argument("--port", type=int, help="override the port saved in data/settings.json (default 8780)")
ap.add_argument("--lan", action="store_true", help="serve on every network address (the default) — overrides settings")
ap.add_argument("--local-only", action="store_true", help="serve on this computer only (127.0.0.1) — overrides settings")
ap.add_argument("--selftest", action="store_true", help="start, process frames, check the API, exit (used by the build)")
ap.add_argument("--no-browser", action="store_true", help="don't open the dashboard in the browser at start")
args = ap.parse_args()

CFG = yaml.safe_load((R / "config/camera.yaml").read_text(encoding="utf-8"))
WEB = paths.RES / "app/web"
SETTINGS = R / "data/settings.json"
MAX_VIEWERS = 24
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".woff2": "font/woff2", ".svg": "image/svg+xml", ".txt": "text/plain; charset=utf-8"}


def load_settings():
    s = json.loads(SETTINGS.read_text(encoding="utf-8")) if SETTINGS.exists() else {}
    s.setdefault("mode", "test")
    s.setdefault("video", "data/videos/192.168.1.124_005_IPC1849414207_S20261202080349_E20261202082202.mp4")
    s.setdefault("rtsp", "")
    s.setdefault("admin_password", f"{secrets.randbelow(10**6):06d}")
    s.setdefault("port", 8780)
    s.setdefault("lan", True)                      # True = all network addresses (other PCs, phones), False = this PC only
    if s.get("rev", 1) < 2:                         # v1.1: serve on every address by default (old installs had it off)
        s["lan"], s["rev"] = True, 2
    s.setdefault("evidence_days", 30)               # anomaly thumbnails/clips older than this are deleted
    s.setdefault("evidence_max_gb", 2)              # cap for the evidence folder
    s.setdefault("min_free_gb", 2)                  # keep this much free on the disk (oldest evidence goes first)
    if not (R / s["video"]).exists():                 # packaged app / other machine: use any video in data/videos
        vids = sorted((R / "data/videos").glob("*.mp4"))
        if vids: s["video"] = str(vids[0].relative_to(R))
    return s


def save_settings(s):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
    SETTINGS.chmod(0o600)


def backfill_demo(db_path):
    """Test mode only: extend the simulated history up to now, so the charts have no fake gap."""
    db = connect(db_path)
    if (db.execute("SELECT value FROM meta WHERE key='demo'").fetchone() or [None])[0] != "1":
        return
    last = db.execute("SELECT MAX(ts) FROM counts").fetchone()[0]
    now = time.time()
    if not last or now - last < 120:
        return
    rate = 53 / 5 / 60

    def frac(t):
        d = datetime.fromtimestamp(t); h = d.hour + d.minute / 60
        if h < 7 or h >= 23: return 0
        if h < 7.25 or h >= 22.75: return .5
        if 12 <= h < 12.67: return .12
        if 15 <= h < 15.25: return .35
        return 1
    rows, hourly, t = [], {}, max(last, now - 3 * 86400)
    while t < now:
        lam = rate * frac(t)
        if lam:
            t += random.expovariate(lam)
            if t < now:
                rows.append((t, None, "demo")); k = hour_floor(t); hourly[k] = hourly.get(k, 0) + 1
        else:
            t += 60
    db.executemany("INSERT INTO counts VALUES (?,?,?)", rows)
    for k, n in hourly.items():
        db.execute("INSERT INTO hourly VALUES (?,?) ON CONFLICT(hour_ts) DO UPDATE SET n = n + ?", (k, n, n))
    db.commit()
    print(f"[demo] backfilled {len(rows)} simulated bags up to now")


def apply_retention(s):
    evidence.RETAIN_DAYS = float(s["evidence_days"]); evidence.MAX_BYTES = float(s["evidence_max_gb"]) * 1024 ** 3
    evidence.MIN_FREE_BYTES = float(s["min_free_gb"]) * 1024 ** 3


S = load_settings(); save_settings(S); apply_retention(S)
if not (R / "data/counts_demo.db").exists():          # first run: create the simulated demo history
    import demo
    demo.build(R / "data/counts_demo.db")
if S["mode"] == "test":
    backfill_demo(R / "data/counts_demo.db")
engine = Engine(R, CFG, S["mode"], S["video"] if S["mode"] == "test" else S["rtsp"])
engine.start()
_cache = {"t": 0, "db": None, "data": None}; _cache_lock = threading.Lock()


def today_total(db_path):
    try:
        db = connect(db_path)
        t0 = time.mktime(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timetuple())
        return db.execute("SELECT COALESCE(SUM(n),0) FROM hourly WHERE hour_ts >= ?", (t0,)).fetchone()[0]
    except Exception:
        return None


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a): pass

    def send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=86400" if ctype == "font/woff2" else "no-cache")
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)

    def authed(self):
        return hmac.compare_digest(self.headers.get("X-Admin-Password", ""), S["admin_password"])

    def body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    # ---------- GET
    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            v = str(int(max(f.stat().st_mtime for f in WEB.glob("*.*"))))      # cache-busting version stamp
            return self.send(200, (WEB / "index.html").read_text(encoding="utf-8").replace("{{v}}", v).encode(), TYPES[".html"])
        if p.startswith("/static/"):
            f = (WEB / p[len("/static/"):]).resolve()
            if WEB in f.parents and f.is_file() and f.suffix in TYPES:
                return self.send(200, f.read_bytes(), TYPES[f.suffix])
            return self.send(404, {"error": "not found"})
        if p == "/stream.mjpg":
            return self.stream()
        if p == "/api/live":
            st = dict(engine.state); st["today"] = today_total(engine.db_path()); st["now"] = time.time()
            st["viewers"] = engine.viewers; st["version"] = __version__; st["temp_home"] = paths.in_temp()
            return self.send(200, st)
        if p == "/api/summary":
            with _cache_lock:
                dbp = engine.db_path()
                if time.time() - _cache["t"] > 5 or _cache["db"] != dbp:
                    try:
                        _cache["data"] = summary(dbp, R) if dbp.exists() else {"error": "no_db"}
                    except Exception as e:
                        _cache["data"] = {"error": f"{type(e).__name__}: {e}"}
                    _cache.update(t=time.time(), db=dbp)
                return self.send(200, _cache["data"])
        if p == "/api/admin/source":
            vids = sorted(str(v.relative_to(R)) for v in (R / "data/videos").glob("*.mp4"))
            return self.send(200, {"mode": S["mode"], "video": S["video"], "videos": vids,
                                   "rtsp_masked": mask_url(S["rtsp"]) if S["rtsp"] else "", "has_rtsp": bool(S["rtsp"]),
                                   "state": engine.state})
        if p.startswith("/evidence/"):
            return self.evidence_file(p[len("/evidence/"):])
        if p == "/api/lane":
            lc = getattr(engine, "lc", None)
            moves = []
            try:
                db = connect(engine.db_path())
                moves = [dict(ts=r[0], **json.loads(r[1])) for r in db.execute(
                    "SELECT ts, detail FROM events WHERE kind='line_move' ORDER BY ts DESC LIMIT 20").fetchall()]
            except Exception:
                pass
            return self.send(200, {"lane": lc.snapshot() if lc else None, "moves": moves})
        if p == "/api/admin/server":
            return self.send(200, {"port": SERVER["port"], "lan": SERVER["lan"], "urls": urls()})
        if p == "/api/admin/storage":
            if not self.authed(): time.sleep(0.5); return self.send(401, {"error": "unauthorized"})
            u = storage.usage(R, S["video"] if S["mode"] == "test" else None)
            u["retention"] = {k: S[k] for k in ("evidence_days", "evidence_max_gb", "min_free_gb")}; u["mode"] = S["mode"]
            return self.send(200, u)
        if p == "/api/admin/backups":
            if not self.authed(): time.sleep(0.5); return self.send(401, {"error": "unauthorized"})
            return self.send(200, {"backups": backup.listing(R), "folder": str(backup.folder(R))})
        if p.startswith("/download/"):                  # one-time token from POST /api/admin/backups {action: token}
            name = p[len("/download/"):]; q = dict(x.split("=", 1) for x in (self.path.split("?", 1) + [""])[1].split("&") if "=" in x)
            tok = TOKENS.pop(q.get("t", ""), None); f = backup.path_of(R, name)
            if not tok or tok[0] != name or time.time() > tok[1] or not f:
                return self.send(403, {"error": "expired"})
            self.send_response(200); self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{f.name}"'); self.send_header("Content-Length", str(f.stat().st_size))
            self.end_headers()
            with open(f, "rb") as fh:
                while chunk := fh.read(1 << 20): self.wfile.write(chunk)
            return
        if p == "/api/admin/snapshot":
            jpg = engine.snapshot()
            return self.send(200, jpg, "image/jpeg") if jpg else self.send(503, {"error": "no_frame"})
        self.send(404, {"error": "not found"})

    # ---------- POST (admin)
    def do_POST(self):
        p = self.path.split("?")[0]
        if p == "/api/admin/login":
            ok = hmac.compare_digest(str(self.body().get("password", "")), S["admin_password"])
            if not ok: time.sleep(0.8)                   # slow down guessing
            return self.send(200 if ok else 401, {"ok": ok})
        if not self.authed():
            time.sleep(0.5); return self.send(401, {"error": "unauthorized"})
        if p == "/api/admin/import":                   # raw file body (a backup .zip or a .db), streamed to disk
            return self.import_upload()
        b = self.body()
        if p == "/api/admin/test":
            url = (b.get("url") or "").strip() or S["rtsp"]
            if not url.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
                return self.send(400, {"ok": False, "message": "bad_url"})
            ok, msg, size = probe(url)
            return self.send(200, {"ok": ok, "message": msg, "size": size})
        if p == "/api/admin/server":
            try:
                port = int(b.get("port", SERVER["port"]))
            except (TypeError, ValueError):
                return self.send(400, {"ok": False, "message": "bad_port"})
            lan = bool(b.get("lan", SERVER["lan"]))
            if not 1024 <= port <= 65535:
                return self.send(400, {"ok": False, "message": "bad_port"})
            if port != SERVER["port"] and not port_free(port, lan):
                return self.send(409, {"ok": False, "message": "port_in_use"})
            S.update(port=port, lan=lan); save_settings(S)
            self.send(200, {"ok": True, "port": port, "lan": lan})
            threading.Timer(0.8, rebind, args=(port, lan)).start()   # move the web server; counting keeps running
            return
        if p == "/api/admin/storage":
            act = b.get("action")
            try:
                if act == "retention":
                    vals = {"evidence_days": float(b["evidence_days"]), "evidence_max_gb": float(b["evidence_max_gb"]),
                            "min_free_gb": float(b["min_free_gb"])}
                    if not (1 <= vals["evidence_days"] <= 3650 and 0.1 <= vals["evidence_max_gb"] <= 10000 and 0 <= vals["min_free_gb"] <= 10000):
                        raise ValueError
                    S.update(vals); save_settings(S); apply_retention(S)
                    threading.Thread(target=engine_cleanup, daemon=True).start()
                    return self.send(200, {"ok": True})
                if act in ("evidence", "incidents"):
                    days = float(b.get("days"))
                    if not 0 <= days <= 3650: raise ValueError
                    r = storage.delete_old_evidence(R, days) if act == "evidence" else storage.delete_old_incidents(R, days)
                    forget_open(); bust(); return self.send(200, {"ok": True, **r})
                if act == "video":
                    f = (R / str(b.get("path", ""))).resolve()
                    if (R / "data/videos").resolve() not in f.parents or f.suffix.lower() != ".mp4" or not f.is_file():
                        return self.send(400, {"ok": False, "message": "bad_video"})
                    if S["mode"] == "test" and (R / S["video"]).resolve() == f:
                        return self.send(409, {"ok": False, "message": "in_use"})
                    size = f.stat().st_size; f.unlink(); return self.send(200, {"ok": True, "bytes": size})
            except (KeyError, TypeError, ValueError):
                return self.send(400, {"ok": False, "message": "bad_value"})
            return self.send(400, {"ok": False, "message": "bad_action"})
        if p == "/api/admin/backups":
            act = b.get("action")
            if act == "create":
                kinds = tuple(k for k in (b.get("kinds") or ["live", "test"]) if k in backup.NAMES)
                if not kinds: return self.send(400, {"ok": False, "message": "bad_kinds"})
                f = backup.create(R, kinds, evidence=bool(b.get("evidence")), version=__version__)
                return self.send(200, {"ok": True, "name": f.name, "bytes": f.stat().st_size})
            f = backup.path_of(R, b.get("name"))
            if not f: return self.send(404, {"ok": False, "message": "not_found"})
            if act == "delete":
                f.unlink(); return self.send(200, {"ok": True})
            if act == "token":
                tok = secrets.token_urlsafe(18); TOKENS[tok] = (f.name, time.time() + 120)
                return self.send(200, {"ok": True, "url": f"/download/{f.name}?t={tok}"})
            if act == "restore":
                mode = b.get("mode", "replace")
                if mode not in ("merge", "replace"): return self.send(400, {"ok": False, "message": "bad_mode"})
                r = backup.import_file(R, f, mode, version=__version__); forget_open(); bust()
                return self.send(200 if r["ok"] else 400, r)
            return self.send(400, {"ok": False, "message": "bad_action"})
        if p == "/api/admin/reset":
            kind = b.get("target")
            if kind not in storage.DBS or b.get("confirm") != "RESET":
                return self.send(400, {"ok": False, "message": "bad_confirm"})
            r = storage.reset(R, kind); forget_open()
            if engine.state.get("mode") == kind: engine.state.update(session_count=0, last_count=None)
            bust(); return self.send(200, {"ok": True, **r})
        if p == "/api/admin/lane":
            act = b.get("action")
            if act not in ("lock", "unlock", "set", "relearn"):
                return self.send(400, {"ok": False, "message": "bad_action"})
            x = b.get("x")
            if act == "set" and not (isinstance(x, (int, float)) and 20 <= x <= 620):
                return self.send(400, {"ok": False, "message": "bad_x"})
            engine.lane_command(act, x); return self.send(200, {"ok": True})
        if p == "/api/admin/source":
            mode = b.get("mode")
            if mode == "test":
                v = b.get("video") or S["video"]
                if not (R / v).resolve().is_file() or (R / "data/videos") not in (R / v).resolve().parents:
                    return self.send(400, {"ok": False, "message": "bad_video"})
                S.update(mode="test", video=v); backfill_demo(R / "data/counts_demo.db")
                engine.set_source("test", v)
            elif mode == "live":
                url = (b.get("rtsp") or "").strip() or S["rtsp"]
                if not url.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
                    return self.send(400, {"ok": False, "message": "bad_url"})
                S.update(mode="live", rtsp=url); engine.set_source("live", url)
            else:
                return self.send(400, {"ok": False, "message": "bad_mode"})
            save_settings(S)
            with _cache_lock: _cache["t"] = 0
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})

    def import_upload(self):
        q = dict(x.split("=", 1) for x in (self.path.split("?", 1) + [""])[1].split("&") if "=" in x)
        mode, target = q.get("mode", "merge"), q.get("target")
        n = int(self.headers.get("Content-Length", 0) or 0)
        if mode not in ("merge", "replace") or not 0 < n <= MAX_IMPORT:
            return self.send(400, {"ok": False, "message": "bad_request"})
        import tempfile
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".upload", dir=backup.folder(R))
        try:
            left = n
            with tmp:
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk: break
                    tmp.write(chunk); left -= len(chunk)
            if left: return self.send(400, {"ok": False, "message": "incomplete"})
            r = backup.import_file(R, tmp.name, mode, target, version=__version__)
            forget_open(); bust()
            return self.send(200 if r["ok"] else 400, r)
        except Exception as e:
            return self.send(400, {"ok": False, "message": f"{type(e).__name__}: {e}"})
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    # ---------- evidence files (thumbnails + clips), with Range support for iPhone video playback
    def evidence_file(self, rel):
        base = (R / "data/evidence").resolve(); f = (base / rel).resolve()
        if base not in f.parents or not f.is_file() or f.suffix not in (".jpg", ".mp4"):
            return self.send(404, {"error": "not found"})
        size = f.stat().st_size; ctype = "image/jpeg" if f.suffix == ".jpg" else "video/mp4"
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, z = rng[6:].partition("-"); a = int(a or 0); z = min(int(z) if z else size - 1, size - 1)
            with open(f, "rb") as fh:
                fh.seek(a); data = fh.read(z - a + 1)
            self.send_response(206); self.send_header("Content-Type", ctype); self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {a}-{z}/{size}"); self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400"); self.end_headers(); self.wfile.write(data); return
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size)); self.send_header("Cache-Control", "max-age=86400"); self.end_headers()
        self.wfile.write(f.read_bytes())

    # ---------- shared MJPEG stream
    def stream(self):
        if engine.viewers >= MAX_VIEWERS:
            return self.send(503, {"error": "too_many_viewers"})
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store"); self.send_header("Connection", "close")
        self.end_headers()
        engine.viewers += 1; seen = -1
        try:
            while True:
                with engine.new_frame:
                    if engine.frame_id == seen:
                        engine.new_frame.wait(timeout=5)
                    jpg, seen = engine.jpeg, engine.frame_id
                if jpg is None:
                    continue
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                 str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            pass
        finally:
            engine.viewers -= 1
            self.close_connection = True


def forget_open():
    """After deleting anomaly rows: new anomalies must not be merged into a deleted record."""
    ev = getattr(engine, "evidence", None)
    if ev is not None: ev.open.clear()


def engine_cleanup():
    ev = getattr(engine, "evidence", None)
    if ev is not None: ev.cleanup()


def bust():
    with _cache_lock: _cache["t"] = 0


def lan_ips():
    """Every IPv4 address of this computer except loopback / link-local: Wi-Fi, Ethernet, VPN, a public IP if the
    machine has one. The server listens on all of them (0.0.0.0) when network access is on."""
    ips = []
    try:
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254.")): ips.append(a.address)
    except Exception:
        pass
    try:                                              # the address used for the default route first
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("10.255.255.255", 1)); ip = s.getsockname()[0]; s.close()
        if not ip.startswith("127."): ips.insert(0, ip)
    except OSError:
        pass
    return list(dict.fromkeys(ips))


def lan_ip():
    ips = lan_ips(); return ips[0] if ips else None


def urls():
    port = SERVER["port"]
    return [f"http://127.0.0.1:{port}"] + ([f"http://{ip}:{port}" for ip in lan_ips()] if SERVER["lan"] else [])


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def handle_error(self, request, client_address):          # a browser tab closing mid-response is normal
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError, TimeoutError)): return
        super().handle_error(request, client_address)


SERVER = {"srv": None, "port": None, "lan": None}
TOKENS = {}                                          # one-time download tokens: token -> (backup name, expiry)
MAX_IMPORT = 20 * 1024 ** 3


def auto_backups():
    while True:
        try:
            f = backup.auto(R, __version__)
            if f: print(f"[backup] daily backup: {f.name}", flush=True)
        except Exception as e:
            print("[backup] failed:", e, flush=True)
        time.sleep(3600)


def port_free(port, lan):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as t:
        try:
            t.bind(("0.0.0.0" if lan else "127.0.0.1", port)); return True
        except OSError:
            return False


def announce():
    port, lan = SERVER["port"], SERVER["lan"]
    print(f"Dashboard: http://127.0.0.1:{port}", flush=True)
    if lan:
        for u in urls()[1:]:
            print(f"On the network (other PCs, phones): {u}", flush=True)
        if sys.platform == "win32":
            print("If other devices can't open it: allow BagCounter in the Windows Firewall prompt (Private networks).", flush=True)
    else:
        print("This computer only. Turn on network access in Admin -> Server settings to open it from other devices.", flush=True)


def rebind(port, lan):
    """Start the web server on (port, lan); stop the old one. The counting engine is not touched."""
    old = SERVER["srv"]
    srv = Server(("0.0.0.0" if lan else "127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SERVER.update(srv=srv, port=port, lan=lan)
    if old is not None:
        old.shutdown(); old.server_close()
    announce()


def selftest():
    """Build check: engine processes frames and the HTTP API answers. Exit code 0 = OK."""
    import urllib.request
    import numpy as np
    from ultralytics import YOLO
    m = YOLO(str(paths.resolve(CFG["model"]))); dev = paths.device(CFG.get("device", "auto"))
    r = m.track(np.zeros((360, 640, 3), np.uint8), imgsz=CFG["imgsz"], persist=True,
                tracker=str(paths.resolve(CFG["tracker"])), device=dev, verbose=False)
    print(f"selftest: model + tracker ran on {dev} ({len(r[0].boxes)} boxes on a blank frame)", flush=True)
    from evidence import FFMPEG
    print("selftest: ffmpeg for clips:", FFMPEG, flush=True)
    if not FFMPEG: print("SELFTEST FAILED (no ffmpeg)", flush=True); os._exit(1)
    ok = False
    for _ in range(90):
        time.sleep(1)
        try:
            st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{SERVER['port']}/api/live", timeout=5).read())
            html = urllib.request.urlopen(f"http://127.0.0.1:{SERVER['port']}/", timeout=5).read()
            print("selftest:", st.get("status"), st.get("fps"), "fps", len(html), "bytes html", flush=True)
            if st.get("status") in ("running", "error") and b"app.js" in html and (st.get("fps") or st.get("error")):
                ok = True; break
        except Exception as e:
            print("selftest waiting:", e, flush=True)
    print("SELFTEST", "OK" if ok else "FAILED", flush=True)
    os._exit(0 if ok else 1)


if __name__ == "__main__":
    import os
    port = args.port or int(S.get("port", 8780)); lan = (args.lan or bool(S.get("lan", True))) and not args.local_only
    print(f"BagCounter {__version__}", flush=True)
    rebind(port, lan)
    print(f"Admin password: {S['admin_password']}   (stored in {SETTINGS})", flush=True)
    print(f"Source: {S['mode']} — {Path(S['video']).name if S['mode'] == 'test' else mask_url(S['rtsp'])}", flush=True)
    print(f"Data folder: {R}", flush=True)
    if paths.in_temp():
        print("WARNING: running from a temporary folder (inside a zip/rar?). Extract the BagCounter folder first, "
              "or counts and settings will be lost.", flush=True)
    if args.selftest:
        selftest()
    threading.Thread(target=auto_backups, daemon=True).start()
    if paths.FROZEN and not args.no_browser:          # double-clicked app: open the dashboard
        import webbrowser
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{SERVER['port']}")).start()
    while True:
        time.sleep(3600)
