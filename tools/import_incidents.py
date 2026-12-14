"""Copy incidents (and their thumbnail / clip files) from a validation run into the demo database,
so the dashboard's anomaly list shows real evidence. Only for the demo DB — never the real counts.db.

Usage: python import_incidents.py [--src results/pixel/validation.db] [--dst data/counts_demo.db]
"""
import argparse, shutil, sqlite3, sys
from pathlib import Path

R = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("--src", default="results/pixel/validation.db"); ap.add_argument("--dst", default="data/counts_demo.db")
a = ap.parse_args()
if Path(a.dst).name == "counts.db":
    sys.exit("refusing to write validation incidents into the real counts.db")
src, dst = sqlite3.connect(R / a.src), sqlite3.connect(R / a.dst)
dst.executescript("""CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, ts REAL, end_ts REAL, kind TEXT, severity TEXT,
                     n INTEGER, meta TEXT, thumb TEXT, clip TEXT);""")
src_ev, dst_ev = (R / a.src).parent / "evidence", R / "data/evidence"
n = 0
for ts, end_ts, kind, sev, cnt, meta, thumb, clip in src.execute("SELECT ts, end_ts, kind, severity, n, meta, thumb, clip FROM incidents"):
    if dst.execute("SELECT 1 FROM incidents WHERE ts = ? AND kind = ?", (ts, kind)).fetchone(): continue
    for f in (thumb, clip):
        if f and (src_ev / f).exists():
            (dst_ev / f).parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src_ev / f, dst_ev / f)
    dst.execute("INSERT INTO incidents (ts, end_ts, kind, severity, n, meta, thumb, clip) VALUES (?,?,?,?,?,?,?,?)",
                (ts, end_ts, kind, sev, cnt, meta, thumb, clip)); n += 1
dst.commit(); print(f"imported {n} incidents into {a.dst}")
