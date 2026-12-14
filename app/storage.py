"""Disk usage, cleanup and "start from zero" for the dashboard's admin page.

Everything works on the two count databases (data/counts.db = real camera, data/counts_demo.db = test video)
and the shared evidence folder (data/evidence: thumbnails + clips of anomalies).
"""
import shutil, sqlite3, time
from pathlib import Path

from countdb import connect

DBS = {"live": "data/counts.db", "test": "data/counts_demo.db"}


def _size(p):
    p = Path(p)
    if p.is_file(): return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def _has(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def usage(R, current_video=None):
    R = Path(R); du = shutil.disk_usage(R)
    ev = R / "data/evidence"; files = [f for f in ev.rglob("*") if f.is_file()] if ev.exists() else []
    vids = sorted((R / "data/videos").glob("*.mp4"))
    out = {"disk": {"total": du.total, "used": du.used, "free": du.free, "path": str(R.anchor or R)},
           "evidence": {"bytes": sum(f.stat().st_size for f in files), "files": len(files),
                        "oldest": min((f.stat().st_mtime for f in files), default=None)},
           "videos": [{"path": str(v.relative_to(R)), "name": v.name, "bytes": v.stat().st_size, "mtime": v.stat().st_mtime,
                       "in_use": current_video is not None and Path(current_video).name == v.name} for v in vids],
           "dbs": {}}
    for k, rel in DBS.items():
        p = R / rel
        if not p.exists():
            out["dbs"][k] = None; continue
        db = sqlite3.connect(str(p), timeout=10)
        try:
            n = db.execute("SELECT COUNT(*), MIN(ts) FROM counts").fetchone()
            inc = db.execute("SELECT COUNT(*), MIN(ts) FROM incidents").fetchone() if _has(db, "incidents") else (0, None)
            ev_n = db.execute("SELECT COUNT(*) FROM events WHERE kind != 'line_move'").fetchone()[0]
        finally:
            db.close()
        out["dbs"][k] = {"bytes": sum(_size(Path(str(p) + s)) for s in ("", "-wal", "-shm")),
                         "counts": n[0], "first": n[1], "incidents": inc[0] + ev_n, "incidents_first": inc[1]}
    out["total_bytes"] = _size(R / "data")
    return out


def _drop_files(R, rows):
    ev = Path(R) / "data/evidence"; n = 0
    for rel in rows:
        if rel and (ev / rel).is_file():
            (ev / rel).unlink(missing_ok=True); n += 1
    return n


def delete_old_incidents(R, days):
    """Delete anomaly records (and their thumbnails/clips) older than `days`, in both databases."""
    cutoff = time.time() - days * 86400; rows = files = 0
    for rel in DBS.values():
        p = Path(R) / rel
        if not p.exists(): continue
        db = connect(p)
        if _has(db, "incidents"):
            old = db.execute("SELECT thumb, clip FROM incidents WHERE ts < ?", (cutoff,)).fetchall()
            files += _drop_files(R, [x for r in old for x in r])
            rows += db.execute("DELETE FROM incidents WHERE ts < ?", (cutoff,)).rowcount
        rows += db.execute("DELETE FROM events WHERE ts < ? AND kind != 'line_move'", (cutoff,)).rowcount
        db.commit(); db.close()
    return {"rows": rows, "files": files}


def delete_old_evidence(R, days):
    """Delete thumbnail/clip files older than `days`; the anomaly records stay (shown without a picture)."""
    cutoff = time.time() - days * 86400; ev = Path(R) / "data/evidence"; n = freed = 0
    for f in (list(ev.rglob("*")) if ev.exists() else []):
        if f.is_file() and f.stat().st_mtime < cutoff:
            freed += f.stat().st_size; f.unlink(missing_ok=True); n += 1
    for d in (list(ev.iterdir()) if ev.exists() else []):
        if d.is_dir() and not any(d.iterdir()): d.rmdir()
    forget_missing(R)
    return {"files": n, "bytes": freed}


def forget_missing(R):
    ev = Path(R) / "data/evidence"
    for rel in DBS.values():
        p = Path(R) / rel
        if not p.exists(): continue
        db = connect(p)
        if _has(db, "incidents"):
            for iid, th, cl in db.execute("SELECT id, thumb, clip FROM incidents WHERE thumb IS NOT NULL OR clip IS NOT NULL").fetchall():
                if th and not (ev / th).exists(): db.execute("UPDATE incidents SET thumb = NULL WHERE id = ?", (iid,))
                if cl and not (ev / cl).exists(): db.execute("UPDATE incidents SET clip = NULL WHERE id = ?", (iid,))
            db.commit()
        db.close()


def reset(R, kind):
    """Start from zero: empty one database (counts, hourly totals, anomalies, events) and delete its evidence files.
    The learned belt lane and all settings are kept."""
    p = Path(R) / DBS[kind]
    if not p.exists(): return {"counts": 0, "incidents": 0, "files": 0}
    db = connect(p)
    files = 0; inc = 0
    if _has(db, "incidents"):
        files = _drop_files(R, [x for r in db.execute("SELECT thumb, clip FROM incidents").fetchall() for x in r])
        inc = db.execute("DELETE FROM incidents").rowcount
    counts = db.execute("DELETE FROM counts").rowcount
    db.execute("DELETE FROM hourly"); inc += db.execute("DELETE FROM events").rowcount
    db.execute("DELETE FROM meta WHERE key = 'demo'")      # no more simulated history is added to it
    db.commit()
    try: db.execute("VACUUM")
    except sqlite3.OperationalError: pass          # the engine is busy writing: space is reused later anyway
    db.close()
    return {"counts": counts, "incidents": inc, "files": files}
