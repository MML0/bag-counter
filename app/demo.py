"""Simulated 12-month count history for demoing the dashboard (flagged demo=1, shown as test data).
Calibrated to the real belt rate (53 bags / 5 min measured on the 30 Nov recording)."""
import math, time
from pathlib import Path
import numpy as np
from countdb import connect, hour_floor


def running_fraction(minute_of_day):
    h = minute_of_day / 60
    if h < 7 or h >= 23: return 0.0
    if 7 <= h < 7.25: return 0.5
    if 12 <= h < 12.67: return 0.12
    if 15 <= h < 15.25: return 0.35
    if 22.75 <= h: return 0.5
    return 1.0


def build(out, months=12, seed=7):
    out = Path(out)
    rng = np.random.default_rng(seed)
    RATE = 53 / 5                                     # bags per minute while running (measured)
    out.unlink(missing_ok=True)
    for ext in ("-wal", "-shm"):
        Path(str(out) + ext).unlink(missing_ok=True)
    db = connect(out)
    db.execute("INSERT INTO meta VALUES ('demo','1')")
    db.execute("INSERT INTO meta VALUES ('note', ?)", (f"Simulated history, rate calibrated to {RATE:.1f} bags/min measured on the 30 Nov recording",))




    now = time.time()
    end_day = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    start = time.mktime((time.localtime(now).tm_year, time.localtime(now).tm_mon - months, 1, 0, 0, 0, 0, 0, -1))
    days = int(round((end_day - start) / 86400)) + 1
    detail_from = end_day - 34 * 86400                # per-bag rows for the last 35 days (stoppage detection)

    hourly, counts, events = {}, [], []
    for d in range(days):
        day0 = time.mktime(time.localtime(start + d * 86400 + 3600)[:3] + (0, 0, 0, 0, 0, -1))
        if day0 > now: break
        lt = time.localtime(day0)
        season = 1 + 0.08 * math.sin(2 * math.pi * (lt.tm_yday - 60) / 365)
        day_factor = season * rng.normal(1, 0.05)
        if rng.random() < 0.04: day_factor *= 0.05    # planned maintenance day
        speed = np.array([running_fraction(m) for m in range(1440)]) * day_factor
        # stoppages: ~4/week, 6-45 min, inside working hours
        for _ in range(rng.poisson(0.6)):
            s = int(rng.integers(8 * 60, 22 * 60)); ln = int(rng.integers(6, 46)); speed[s:s + ln] = 0
        # a slow afternoon now and then (e.g. supply shortage)
        if rng.random() < 0.05:
            s = int(rng.integers(13 * 60, 17 * 60)); speed[s:s + int(rng.integers(90, 240))] *= 0.45
        # camera outages: ~2/month, logged as events, no counts while down
        if rng.random() < 0.07:
            s = int(rng.integers(7 * 60, 22 * 60)); ln = int(rng.integers(2, 25)); speed[s:s + ln] = 0
            events.append((day0 + s * 60, "stream_offline", ln * 60.0, "camera stream lost and reconnected"))
        # jams: ~3/week
        for _ in range(rng.poisson(0.45)):
            s = int(rng.integers(7 * 60, 23 * 60))
            if speed[s] > 0:
                events.append((day0 + s * 60 + float(rng.uniform(0, 60)), "jam", float(rng.uniform(20, 120)),
                               "bag stopped before the count line"))
        lam = RATE * speed                            # expected bags per minute
        for m in np.nonzero(lam)[0]:
            t0 = day0 + m * 60
            if t0 > now: break
            n = rng.poisson(lam[m])
            if not n: continue
            hk = hour_floor(t0); hourly[hk] = hourly.get(hk, 0) + n
            if day0 >= detail_from:
                for ts in np.sort(t0 + rng.uniform(0, 60, n)):
                    if ts <= now: counts.append((float(ts), None, "demo"))

    db.executemany("INSERT INTO hourly VALUES (?,?)", sorted(hourly.items()))
    db.executemany("INSERT INTO counts VALUES (?,?,?)", counts)
    db.executemany("INSERT INTO events VALUES (?,?,?,?)", [e for e in events if e[0] <= now])
    db.commit()
    return sum(hourly.values()), len(counts), len(events)
