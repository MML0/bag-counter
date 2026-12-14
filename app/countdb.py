"""Count database shared by the live counter and the dashboard (SQLite, stdlib only).

Tables
  counts(ts, track_id, source)          one row per bag crossing the count line (ts = unix seconds)
  hourly(hour_ts, n)                    roll-up: bags per local clock hour (kept in sync on insert)
  events(ts, kind, duration_s, detail)  logged incidents: stream_offline, jam
  meta(key, value)                      e.g. demo = 1 for the simulated-history database
"""
import sqlite3, time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS counts (ts REAL NOT NULL, track_id INTEGER, source TEXT);
CREATE INDEX IF NOT EXISTS counts_ts ON counts(ts);
CREATE TABLE IF NOT EXISTS hourly (hour_ts INTEGER PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events (ts REAL NOT NULL, kind TEXT NOT NULL, duration_s REAL, detail TEXT);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def hour_floor(ts):
    """Start of the local clock hour containing ts."""
    lt = time.localtime(ts)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, lt.tm_hour, 0, 0, 0, 0, -1)))


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), check_same_thread=False, timeout=10)
    db.executescript(SCHEMA)
    db.execute("PRAGMA journal_mode=WAL")      # dashboard can read while the counter writes
    return db


def log_count(db, ts, track_id, source):
    db.execute("INSERT INTO counts VALUES (?,?,?)", (ts, track_id, source))
    db.execute("INSERT INTO hourly VALUES (?,1) ON CONFLICT(hour_ts) DO UPDATE SET n = n + 1", (hour_floor(ts),))
    db.commit()


def log_event(db, ts, kind, duration_s=None, detail=""):
    db.execute("INSERT INTO events VALUES (?,?,?,?)", (ts, kind, duration_s, detail))
    db.commit()
