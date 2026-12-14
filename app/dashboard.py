"""Bag-count dashboard: monthly / daily / hourly passes and anomalies (stdlib server, binds 127.0.0.1).

  .venv/bin/python app/dashboard.py            # real counts from the live counter (data/counts.db)
  .venv/bin/python app/dashboard.py --demo     # simulated 12-month history (data/counts_demo.db)
  then open http://127.0.0.1:8770

Anomalies
  stoppage         no bag crossed the line for >= 5 min during normal running hours
  low_throughput   an hour below 50 % of its typical count (median of that hour over the previous 28 days)
  no_production    a whole day below 20 % of the typical day
  stream_offline   camera stream lost (logged by the live counter)
  jam              a bag stood still just before the count line for >= 20 s (logged by the live counter)
"""
import argparse, json, sys, threading, time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "app"))
from stats import summary as _summary  # noqa: E402
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("--db", help="count database (default data/counts.db)")
ap.add_argument("--demo", action="store_true", help="use the simulated history in data/counts_demo.db")
ap.add_argument("--port", type=int, default=8770)
args = ap.parse_args()
DB = Path(args.db) if args.db else R / ("data/counts_demo.db" if args.demo else "data/counts.db")
STOP_MIN, LOW_FRAC, NOPROD_FRAC = 5, 0.5, 0.2
SEV_RANK = {"warning": 1, "serious": 2, "critical": 3}
DB = DB.resolve()
DB_NAME = str(DB.relative_to(R)) if DB.is_relative_to(R) else str(DB)

_cache = {"t": 0, "data": None}; _lock = threading.Lock()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body, ctype):
        self.send_response(code); self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store"); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self.send(200, (R / "app/dashboard.html").read_bytes(), "text/html; charset=utf-8")
        if self.path.startswith("/api/summary"):
            with _lock:
                if time.time() - _cache["t"] > 3:
                    try:
                        _cache["data"] = _summary(DB, R)
                    except Exception as e:  # keep the page alive and show the problem
                        _cache["data"] = {"error": f"{type(e).__name__}: {e}"}
                    _cache["t"] = time.time()
                body = json.dumps(_cache["data"]).encode()
            return self.send(200, body, "application/json")
        self.send(404, b"not found", "text/plain")


def demo_feeder():
    """--demo only: keep the simulated history 'live' by adding bags in real time (same shift pattern)."""
    import random, sys
    sys.path.insert(0, str(R / "app"))
    from countdb import connect, log_count
    sys.path.insert(0, str(R / "tools"))
    rate = 53 / 5

    def frac(t):
        h = datetime.fromtimestamp(t); h = h.hour + h.minute / 60
        if h < 7 or h >= 23: return 0
        if h < 7.25 or h >= 22.75: return .5
        if 12 <= h < 12.67: return .12
        if 15 <= h < 15.25: return .35
        return 1
    db = connect(DB)
    last = db.execute("SELECT MAX(ts) FROM counts").fetchone()[0] or time.time()
    t = max(last, time.time() - 2 * 86400)          # backfill the gap since the demo DB was made
    while True:
        now = time.time()
        while t < now:
            step = min(1.0, now - t)
            lam = rate / 60 * frac(t) * step
            for _ in range(sum(random.random() < lam / 4 for _ in range(4))):   # ~Poisson, small lam
                log_count(db, t + random.random() * step, None, "demo")
            t += step
        time.sleep(1)


if __name__ == "__main__":
    if args.demo and not args.db:
        threading.Thread(target=demo_feeder, daemon=True).start()
    print(f"Dashboard on http://127.0.0.1:{args.port}  (data: {DB_NAME})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()
