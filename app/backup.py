"""Backups, export and import of the count databases.

A backup is one .zip in data/backups/:
  manifest.json          app version, time, what is inside
  counts.db              real camera data          (optional)
  counts_demo.db         test video data           (optional)
  evidence/...           anomaly thumbnails + clips (optional, can be large)
Database copies use SQLite's online backup, so they are consistent while the counter keeps writing.
No settings are included (they hold the admin password and the camera's RTSP password).

Import takes such a .zip (or a bare .db file) and either MERGES it into the current data (rows already present are
skipped, so importing the same file twice changes nothing) or REPLACES the current data (a safety backup is made first).
"""
import json, re, shutil, sqlite3, tempfile, time, zipfile
from datetime import datetime
from pathlib import Path

from countdb import connect, hour_floor

NAMES = {"live": "counts.db", "test": "counts_demo.db"}
KEEP_AUTO = 14                       # daily automatic backups kept
SAFE = re.compile(r"^[A-Za-z0-9._-]+\.zip$")


def folder(R):
    d = Path(R) / "data/backups"; d.mkdir(parents=True, exist_ok=True); return d


def _copy_db(src, dst):
    s = sqlite3.connect(str(src), timeout=30); d = sqlite3.connect(str(dst))
    try:
        s.backup(d)
    finally:
        d.close(); s.close()


def create(R, kinds=("live", "test"), evidence=False, label="manual", version=""):
    R = Path(R); stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out, i = folder(R) / f"bagcounter-{label}-{stamp}.zip", 2
    while out.exists():                                   # two backups in the same second
        out = folder(R) / f"bagcounter-{label}-{stamp}-{i}.zip"; i += 1
    inside = []
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for k in kinds:
            src = R / "data" / NAMES[k]
            if src.exists():
                cp = Path(tmp) / NAMES[k]; _copy_db(src, cp); z.write(cp, NAMES[k]); inside.append(NAMES[k])
        if evidence:
            ev = R / "data/evidence"
            for f in sorted(ev.rglob("*")) if ev.exists() else []:
                if f.is_file() and f.suffix in (".jpg", ".mp4"):
                    z.write(f, "evidence/" + f.relative_to(ev).as_posix(), compress_type=zipfile.ZIP_STORED)
            inside.append("evidence")
        z.writestr("manifest.json", json.dumps({"app": "BagCounter", "version": version, "created": time.time(),
                                                "label": label, "contents": inside}, ensure_ascii=False, indent=1))
    return out


def listing(R):
    out = []
    for f in sorted(folder(R).glob("*.zip"), key=lambda f: f.stat().st_mtime, reverse=True):
        man = {}
        try:
            with zipfile.ZipFile(f) as z: man = json.loads(z.read("manifest.json"))
        except Exception:
            pass
        out.append({"name": f.name, "bytes": f.stat().st_size, "created": man.get("created", f.stat().st_mtime),
                    "label": man.get("label", ""), "contents": man.get("contents", []), "version": man.get("version", "")})
    return out


def path_of(R, name):
    if not SAFE.match(name or ""): return None
    f = folder(R) / name
    return f if f.is_file() else None


def auto(R, version=""):
    """Once a day: a backup of both databases (no evidence); keep the last KEEP_AUTO."""
    today = datetime.now().strftime("%Y%m%d")
    if any(folder(R).glob(f"bagcounter-auto-{today}-*.zip")): return None
    if not any((Path(R) / "data" / n).exists() for n in NAMES.values()): return None
    f = create(R, label="auto", version=version)
    for old in sorted(folder(R).glob("bagcounter-auto-*.zip"))[:-KEEP_AUTO]:
        old.unlink(missing_ok=True)
    return f


# ---------------------------------------------------------------- import
def _valid_db(p):
    try:
        db = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        ok = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='counts'").fetchone())
        db.close(); return ok
    except sqlite3.DatabaseError:
        return False


def _has(db, schema, table):
    return bool(db.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


INC = "CREATE TABLE IF NOT EXISTS incidents (id INTEGER PRIMARY KEY, ts REAL, end_ts REAL, kind TEXT, severity TEXT, n INTEGER, meta TEXT, thumb TEXT, clip TEXT)"


def _merge(dst_path, src_path):
    """Add the rows of src that dst does not have yet. Hourly totals grow by the bags added; hours that src only
    knows as totals (no per-bag rows, e.g. an old summary-only history) are added when dst has nothing there."""
    db = connect(dst_path); db.execute(INC)
    db.execute("ATTACH DATABASE ? AS imp", (str(src_path),))
    try:
        db.execute("CREATE TEMP TABLE newc AS SELECT ts, track_id, source FROM imp.counts c WHERE NOT EXISTS "
                   "(SELECT 1 FROM main.counts m WHERE m.ts = c.ts AND m.track_id IS c.track_id AND m.source IS c.source)")
        added = db.execute("SELECT COUNT(*) FROM newc").fetchone()[0]
        db.execute("INSERT INTO main.counts SELECT * FROM newc")
        per_hour = {}
        for (ts,) in db.execute("SELECT ts FROM newc"):
            k = hour_floor(ts); per_hour[k] = per_hour.get(k, 0) + 1
        for k, n in per_hour.items():
            db.execute("INSERT INTO main.hourly VALUES (?,?) ON CONFLICT(hour_ts) DO UPDATE SET n = n + ?", (k, n, n))
        hours_only = 0
        if _has(db, "imp", "hourly"):
            with_rows = {hour_floor(ts) for (ts,) in db.execute("SELECT ts FROM imp.counts")}
            for k, n in db.execute("SELECT hour_ts, n FROM imp.hourly").fetchall():
                if k not in with_rows and not db.execute("SELECT 1 FROM main.hourly WHERE hour_ts = ?", (k,)).fetchone():
                    db.execute("INSERT INTO main.hourly VALUES (?,?)", (k, n)); hours_only += n
        ev = 0
        if _has(db, "imp", "events"):
            ev = db.execute("INSERT INTO main.events SELECT * FROM imp.events e WHERE NOT EXISTS "
                            "(SELECT 1 FROM main.events m WHERE m.ts = e.ts AND m.kind = e.kind)").rowcount
        inc = 0
        if _has(db, "imp", "incidents"):
            inc = db.execute("INSERT INTO main.incidents (ts, end_ts, kind, severity, n, meta, thumb, clip) "
                             "SELECT ts, end_ts, kind, severity, n, meta, thumb, clip FROM imp.incidents i WHERE NOT EXISTS "
                             "(SELECT 1 FROM main.incidents m WHERE m.ts = i.ts AND m.kind = i.kind)").rowcount
        db.commit()
        return {"counts": added + hours_only, "events": ev + inc}
    finally:
        db.execute("DROP TABLE IF EXISTS newc"); db.commit(); db.execute("DETACH DATABASE imp"); db.close()


def _replace(dst_path, src_path):
    s = sqlite3.connect(str(src_path)); d = connect(dst_path)
    try:
        s.backup(d)                      # page-level copy into the open database (the engine keeps its connection)
        n = d.execute("SELECT COUNT(*) FROM counts").fetchone()[0]
    finally:
        d.close(); s.close()
    return {"counts": n, "events": None}


def import_file(R, upload, mode="merge", target=None, version=""):
    """upload: path of a .zip backup or a bare .db. target: 'live'/'test' for a bare .db.
    Returns {"ok": True, "result": {...}, "safety": name} or {"ok": False, "message": code}."""
    R = Path(R); assert mode in ("merge", "replace")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp); dbs, ev_files = {}, []
        if zipfile.is_zipfile(upload):
            with zipfile.ZipFile(upload) as z:
                names = z.namelist()
                for k, n in NAMES.items():
                    if n in names:
                        z.extract(n, tmp); dbs[k] = tmp / n
                for n in names:                       # evidence files, only plain relative paths
                    if n.startswith("evidence/") and not n.endswith("/") and ".." not in n and Path(n).suffix in (".jpg", ".mp4"):
                        ev_files.append(n)
                if ev_files:
                    for n in ev_files:
                        dst = R / "data" / n
                        if not dst.exists():
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            with z.open(n) as fsrc, open(dst, "wb") as fdst: shutil.copyfileobj(fsrc, fdst)
        else:
            if target not in NAMES: return {"ok": False, "message": "need_target"}
            dbs[target] = Path(upload)
        if not dbs: return {"ok": False, "message": "no_db"}
        for k, p in dbs.items():
            if not _valid_db(p): return {"ok": False, "message": "bad_db"}
        safety = create(R, kinds=tuple(dbs), label="before-import", version=version).name
        res = {k: (_merge if mode == "merge" else _replace)(R / "data" / NAMES[k], p) for k, p in dbs.items()}
        return {"ok": True, "result": res, "evidence_files": len(ev_files), "safety": safety}
