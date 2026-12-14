"""Count statistics + anomaly detection over a count database (shared by both dashboards).

summary(db_path, project_root) -> dict with key figures, hourly/daily/monthly series (Gregorian and
Jalali months), a 35-day hour heatmap and a list of anomalies (each with structured `meta` so a UI can
word it in any language).
"""
import sqlite3, statistics, time
from datetime import date, datetime, timedelta
from pathlib import Path

STOP_MIN, LOW_FRAC, NOPROD_FRAC = 5, 0.5, 0.2
SEV_RANK = {"warning": 1, "serious": 2, "critical": 3}
JALALI_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
                 "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]


def to_jalali(gy, gm, gd):
    """Gregorian -> Jalali (y, m, d). Standard arithmetic algorithm."""
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + g_d_m[gm - 1]
    jy = -1595 + 33 * (days // 12053); days %= 12053
    jy += 4 * (days // 1461); days %= 1461
    if days > 365:
        jy += (days - 1) // 365; days = (days - 1) % 365
    jm = 1 + days // 31 if days < 186 else 7 + (days - 186) // 30
    jd = 1 + (days % 31 if days < 186 else (days - 186) % 30)
    return jy, jm, jd


def q(db, sql, *p):
    return db.execute(sql, p).fetchall()


def day_start(d):
    return time.mktime(d.timetuple())


def summary(DB, R):
    DB = Path(DB).resolve()
    DB_NAME = str(DB.relative_to(R)) if DB.is_relative_to(R) else str(DB)
    if not DB.exists():
        return {"error": f"No count database yet at {DB_NAME}. Run the live counter, or start with --demo."}
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    now = time.time(); today = date.today(); t0 = day_start(today)
    meta = dict(q(db, "SELECT key, value FROM meta"))
    hourly = dict(q(db, "SELECT hour_ts, n FROM hourly WHERE hour_ts >= ?", day_start(today - timedelta(days=430))))

    def hour_n(d, h):
        return hourly.get(int(time.mktime(datetime(d.year, d.month, d.day, h).timetuple())), 0)

    def day_total(d):
        return sum(hour_n(d, h) for h in range(24))

    # ---- typical hour / day from the previous 28 days (production days only)
    prev = [today - timedelta(days=i) for i in range(1, 29)]
    totals = {d: day_total(d) for d in prev}
    med_day = statistics.median(totals.values()) if totals else 0
    prod_days = [d for d in prev if totals[d] >= NOPROD_FRAC * med_day] or prev
    typical_h = [statistics.median(hour_n(d, h) for d in prod_days) for h in range(24)]
    running_h = [h for h in range(24) if typical_h[h] >= 0.25 * max(typical_h + [1])]

    # ---- headline numbers
    cnt = lambda a, b: q(db, "SELECT COUNT(*) FROM counts WHERE ts >= ? AND ts < ?", a, b)[0][0]
    today_n = sum(hour_n(today, h) for h in range(24))
    yday_same = cnt(t0 - 86400, now - 86400) or sum(hour_n(today - timedelta(1), h) for h in range(datetime.now().hour))
    hour0 = time.mktime(datetime.now().replace(minute=0, second=0, microsecond=0).timetuple())
    last15 = cnt(now - 900, now + 1)
    last = q(db, "SELECT MAX(ts) FROM counts")[0][0]
    m0 = today.replace(day=1)
    month_n = sum(n for k, n in hourly.items() if k >= day_start(m0))
    pm0 = (m0 - timedelta(days=1)).replace(day=1)
    pm_same = sum(n for k, n in hourly.items()
                  if day_start(pm0) <= k < day_start(pm0) + (now - day_start(m0)))

    # ---- series
    hours_today = [hour_n(today, h) for h in range(24)]
    hours_yday = [hour_n(today - timedelta(1), h) for h in range(24)]
    daily = [{"date": (today - timedelta(days=i)).isoformat(), "n": day_total(today - timedelta(days=i))}
             for i in range(59, -1, -1)]
    monthly = []
    y, m = today.year, today.month
    for _ in range(12):
        a = date(y, m, 1); b = date(y + (m == 12), m % 12 + 1, 1)
        monthly.append({"month": a.strftime("%Y-%m"), "n": sum(n for k, n in hourly.items() if day_start(a) <= k < day_start(b)),
                        "partial": a == m0})
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    monthly.reverse()
    monthly_fa = []
    jy, jm, _ = to_jalali(today.year, today.month, today.day)
    jbuckets = {}
    for k, n in hourly.items():
        d = date.fromtimestamp(k); y_, m_, _ = to_jalali(d.year, d.month, d.day)
        jbuckets[(y_, m_)] = jbuckets.get((y_, m_), 0) + n
    for _ in range(12):
        monthly_fa.append({"y": jy, "m": jm, "name": JALALI_MONTHS[jm - 1], "n": jbuckets.get((jy, jm), 0),
                           "partial": not monthly_fa})
        jy, jm = (jy - 1, 12) if jm == 1 else (jy, jm - 1)
    monthly_fa.reverse()
    heat = [{"date": (today - timedelta(days=i)).isoformat(),
             "h": [hour_n(today - timedelta(days=i), h) for h in range(24)]} for i in range(34, -1, -1)]

    # ---- anomalies (last 30 days): incidents recorded by the engine (with thumbnail + clip),
    # plus camera outages from older logs. A stopped / idle belt is NOT an anomaly.
    import json as _json
    an = []
    since = day_start(today - timedelta(days=29))
    has_inc = q(db, "SELECT name FROM sqlite_master WHERE type='table' AND name='incidents'")
    if has_inc:
        for iid, ts, end_ts, kind, sev, n, imeta, thumb, clip in q(db, "SELECT id, ts, end_ts, kind, severity, n, meta, thumb, clip "
                                                                     "FROM incidents WHERE ts >= ? ORDER BY ts DESC LIMIT 300", since):
            an.append({"id": iid, "ts": ts, "end": end_ts or ts, "kind": kind, "severity": sev, "n": n,
                       "meta": _json.loads(imeta or "{}"), "thumb": thumb, "clip": clip, "title": kind, "detail": ""})
    seen_off = {round(x["ts"]) for x in an if x["kind"] == "stream_offline"}
    for e_ts, dur in q(db, "SELECT ts, duration_s FROM events WHERE kind='stream_offline' AND ts >= ? AND duration_s IS NOT NULL", since):
        if round(e_ts) not in seen_off:
            dur = dur or 0
            an.append({"ts": e_ts, "end": e_ts + dur, "kind": "stream_offline", "severity": "serious" if dur >= 300 else "warning",
                       "n": 1, "meta": {"min": round(dur / 60)}, "thumb": None, "clip": None, "title": "Camera offline", "detail": ""})
    # belt activity today (from logged state changes): minutes running
    run_min, prev = 0.0, None
    for ts_, st_ in q(db, "SELECT ts, detail FROM events WHERE kind='belt_state' AND ts >= ? ORDER BY ts", t0):
        if prev and prev[1] == "RUNNING": run_min += (ts_ - prev[0]) / 60
        prev = (ts_, st_)
    if prev and prev[1] == "RUNNING": run_min += (now - prev[0]) / 60
    belt_state = prev[1] if prev else None
    an.sort(key=lambda x: -x["ts"])
    week = [x for x in an if x["ts"] >= now - 7 * 86400]
    by_sev = {s: sum(1 for x in week if x["severity"] == s) for s in SEV_RANK}
    day_worst = {}
    for x in an:
        k = date.fromtimestamp(x["ts"]).isoformat()
        if SEV_RANK[x["severity"]] > SEV_RANK.get(day_worst.get(k, ""), 0): day_worst[k] = x["severity"]
    hour_marks = {}
    for x in an:
        if x["ts"] >= t0:
            h = datetime.fromtimestamp(x["ts"]).hour
            if SEV_RANK[x["severity"]] > SEV_RANK.get(hour_marks.get(h, ""), 0): hour_marks[h] = x["severity"]

    status = "counting" if last and now - last < 120 else ("idle" if datetime.now().hour not in running_h else "no counts")
    return {
        "now": now, "demo": meta.get("demo") == "1", "note": meta.get("note", ""), "db": DB_NAME,
        "status": status, "last_count": last,
        "today": today_n, "yday_same": yday_same, "this_hour": cnt(hour0, now + 1), "rate15": last15 / 15,
        "month": month_n, "prev_month_same": pm_same, "typical_day": med_day,
        "hours_today": hours_today, "hours_yday": hours_yday, "typical_h": typical_h, "current_hour": datetime.now().hour,
        "hour_marks": hour_marks, "daily": daily, "day_worst": day_worst, "monthly": monthly, "monthly_fa": monthly_fa, "heat": heat,
        "anomalies": an[:120], "anom_week": by_sev, "anom_total_30d": len(an),
        "belt_running_min_today": round(run_min), "belt_state": belt_state,
    }


