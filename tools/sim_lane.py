"""Occlusion simulator for the lane logic (app/lane.py) on cached detections.

Runs the real ByteTrack (config/bytetrack_long.yaml) + LaneCounter on cached detector boxes with synthetic
occluders and injected events, and scores each scenario:
  * expected anomaly raised? how fast after the event started?   * any unexpected (false) anomaly?
  * count error vs. the same window without the event            * did the count line end up somewhere visible?
Also checks the plain counter against the 96 hand-verified crossings.

Usage: python sim_lane.py [--n 1000] [--workers 6] [--seed 1] [--out results/sim/report.json]
"""
import argparse, json, random, sys, time
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path
from types import SimpleNamespace
import numpy as np, yaml

R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "app"))
from lane import LaneCounter  # noqa: E402

KINDS = ["none", "belt_stop", "cover_exit", "cover_entry", "block_middle", "lane_blocked", "hand", "vanish", "jam"]
EXPECT = {"none": set(), "belt_stop": set(), "cover_exit": {"covered_exit", "lane_blocked"},
          "cover_entry": {"covered_entry", "lane_blocked"}, "block_middle": {"occluded_middle"},
          "lane_blocked": {"lane_blocked"}, "hand": {"handled"}, "vanish": {"vanished"}, "jam": {"jam", "object_on_line"}}
GT = {"20261130112011": [(0, 300, 53)], "20261202080349": [(380, 470, 19), (585, 655, 11), (690, 770, 13)]}
DATA, TRK_CFG = {}, None


def init():
    global TRK_CFG
    TRK_CFG = SimpleNamespace(**yaml.safe_load((R / "config/bytetrack_long.yaml").read_text(encoding="utf-8")))
    for p in sorted((R / "results/sim").glob("cache_*.npz")):
        z = np.load(p); t, off, bx = z["t"], z["off"], z["boxes"]
        DATA[p.stem[6:]] = (t, [bx[off[i]:off[i + 1]] for i in range(len(t))])


def boxes(b):
    from ultralytics.engine.results import Boxes
    d = np.zeros((len(b), 6), np.float32)
    if len(b): d[:, :5] = b
    return Boxes(d, orig_shape=(360, 640))


def occlude(b, O):
    """Drop boxes mostly behind the occluder; keep the visible side of boxes it cuts through."""
    if not len(b): return b
    ox1, oy1, ox2, oy2 = O; out = []
    for x1, y1, x2, y2, c in b:
        ix = max(0, min(x2, ox2) - max(x1, ox1)); iy = max(0, min(y2, oy2) - max(y1, oy1))
        frac = ix * iy / max(1.0, (x2 - x1) * (y2 - y1))
        if frac >= 0.5: continue
        if frac > 0 and iy >= 0.8 * (y2 - y1):
            if ox1 <= x1: x1 = max(x1, ox2)
            else: x2 = min(x2, ox1)
            if x2 - x1 < 8: continue
            c = c * (1 - frac)
        out.append((x1, y1, x2, y2, c))
    return np.array(out, np.float32).reshape(-1, 5)


def injected(spec, dt):
    kind = spec[0]
    if kind == "hand":                     # carried: moves with the belt for 3 s, then lifted up or pulled back
        _, _, x0, y0, back = spec
        x = x0 + 24 * min(dt, 3) - (60 * max(0, dt - 3) if back else 0)
        y = y0 - (0 if back else 45 * max(0, dt - 3))
        return (x - 20, y - 35, x + 20, y + 35, 0.8)
    _, _, x, y = spec                      # jam: stays put
    return (x - 20, y - 35, x + 20, y + 35, 0.85)


def run(key, a, b, scen, baseline):
    """Feed [a-60, b] (warm-up), report counts/anomalies inside [a, b]."""
    from ultralytics.trackers.byte_tracker import BYTETracker
    t, dets = DATA[key]; trk = BYTETracker(TRK_CFG); lc = LaneCounter(baseline=baseline)
    i0, i1 = int(np.searchsorted(t, a - 60)), int(np.searchsorted(t, b))
    counts, anoms, lines, states = [], [], [], []
    fz = scen.get("freeze"); drop_t0 = {}; base_speed = (baseline or {}).get("speed", 22.0)
    for k in range(i0, i1):
        tt = float(t[k]); d = dets[k]
        if fz and tt >= fz[0]:                                    # belt stops, then resumes where it paused
            src = fz[0] if tt < fz[1] else tt - (fz[1] - fz[0])
            d = dets[min(len(t) - 1, int(np.searchsorted(t, src)))]
        for O, t_on in scen.get("occ", []):
            if tt >= t_on: d = occlude(d, O)
        for j, (ta, _, x0) in enumerate(scen.get("drop", [])):     # one bag taken off mid-belt (gone for good)
            if tt < ta or not len(d): continue
            cx = (d[:, 0] + d[:, 2]) / 2
            if j not in drop_t0:                                   # start when a bag is actually at x0
                if np.any(np.abs(cx - x0) < 8): drop_t0[j] = tt
                else: continue
            if tt - drop_t0[j] <= 25:
                d = d[~(np.abs(cx - (x0 + base_speed * (tt - drop_t0[j]))) < 26)]
        for spec in scen.get("inject", []):
            ta, dur = spec[1]
            if ta <= tt <= ta + dur:
                box = np.array([injected(spec, tt - ta)], np.float32); d = np.vstack([d, box]) if len(d) else box
        for e in lc.step(tt, [(r[0], r[1], r[2], r[3], r[4]) for r in trk.update(boxes(d))]):
            if e[0] == "count" and a <= e[1] <= b: counts.append(e[1])
            elif e[0] == "anomaly" and e[1] >= a: anoms.append((round(e[1], 1), e[2]))
            elif e[0] == "line": lines.append((round(e[1], 1), round(e[2]), round(e[3]), e[4]))
            elif e[0] == "state": states.append((round(e[1], 1), e[2]))
    for e in lc.flush(float(t[i1 - 1])):
        if e[0] == "count" and a <= e[1] <= b: counts.append(e[1])
    return dict(n=len(counts), counts=counts, anoms=anoms, lines=lines, states=states, line=lc.line, snap=lc.snapshot())


def make(kind, a, b, rnd):
    t_on = rnd.uniform(a + 15, a + 45); s = {"kind": kind, "t_on": t_on}
    if kind == "cover_exit":
        x0 = rnd.uniform(200, 360); s["occ"] = [((x0, 0, 640, 360), t_on)]; s["visible"] = (0, x0)
    elif kind == "cover_entry":
        x1 = rnd.uniform(150, 250); s["occ"] = [((0, 0, x1, 360), t_on)]; s["visible"] = (x1, 640)
    elif kind == "block_middle":
        w = rnd.uniform(40, 100); xc = rnd.uniform(200, 340)
        s["occ"] = [((xc - w / 2, 100, xc + w / 2, 270), t_on)]; s["blocked"] = (xc - w / 2, xc + w / 2)
    elif kind == "lane_blocked":
        x1 = rnd.uniform(170, 210); x0 = x1 + rnd.uniform(20, 60)
        s["occ"] = [((0, 0, x1, 360), t_on), ((x0, 0, 640, 360), t_on)]
    elif kind == "hand":
        s["inject"] = [("hand", (t_on, 7), rnd.uniform(180, 260), rnd.uniform(160, 200), rnd.random() < 0.5)]
    elif kind == "vanish":
        t2 = min(b - 15, t_on + rnd.uniform(25, 60))
        s["drop"] = [(t_on, t_on, rnd.uniform(200, 260)), (t2, t2, rnd.uniform(200, 260))]
    elif kind == "jam":
        x = rnd.uniform(200, 300); s["inject"] = [("jam", (t_on, 35), x, 0.33 * x + 95)]
    elif kind == "belt_stop":
        s["freeze"] = (t_on, t_on + rnd.uniform(60, 120))
    return s


def job(arg):
    key, a, b, scen, base = arg
    fz = scen.get("freeze")
    ref = run(key, a, b - (fz[1] - fz[0]) if fz else b, {"kind": "none"}, base)
    res = run(key, a, b, scen, base)
    exp = EXPECT[scen["kind"]]; got = {k for _, k in res["anoms"]}
    first = min((tt for tt, k in res["anoms"] if k in exp), default=None)
    line_ok = True
    if "visible" in scen: line_ok = scen["visible"][0] + 10 <= res["line"] <= scen["visible"][1] - 10
    if "blocked" in scen: line_ok = not (scen["blocked"][0] - 5 <= res["line"] <= scen["blocked"][1] + 5)
    return dict(kind=scen["kind"], key=key, a=round(a, 1), b=round(b, 1), t_on=round(scen["t_on"], 1),
                occ=[[round(v) for v in O] for O, _ in scen.get("occ", [])], ref=ref["n"], n=res["n"],
                err=res["n"] - ref["n"], expected=sorted(exp), got=sorted(got), hit=bool(exp & got) if exp else None,
                false=sorted(got - exp), latency=round(first - scen["t_on"], 1) if first else None,
                line=round(res["line"]), line_ok=line_ok, lines=res["lines"], ref_false=sorted({k for _, k in ref["anoms"]}))


def learn(key):
    """Learned lane from the whole unoccluded video (what the engine would have saved)."""
    t, _ = DATA[key]
    res = run(key, float(t[0]) + 60, float(t[-1]), {"kind": "none"}, None)
    s = res["snap"]; lc_base = dict(entry=s["entry"], exit=s["exit"], seg=s["seg"], speed=s["speed"], learned=True,
                                    break_zones=s.get("break_zones", []), yfit=s.get("yfit"), ystd=s.get("ystd") or 12.0, line=s.get("base_line"))
    return lc_base, res


def lane_fit(key):
    from ultralytics.trackers.byte_tracker import BYTETracker
    t, dets = DATA[key]; trk = BYTETracker(TRK_CFG); lc = LaneCounter()
    for k in range(len(t)):
        lc.step(float(t[k]), [(r[0], r[1], r[2], r[3], r[4]) for r in trk.update(boxes(dets[k]))])
        if lc.base["learned"]: return lc.base["yfit"], lc.base["ystd"]
    return None, 12.0


def quiet_window(t, events, length, rnd):
    for _ in range(500):
        a = rnd.uniform(float(t[0]) + 60, float(t[-1]) - length - 5); b = a + length
        if all(abs(x - a) >= 5 and abs(x - b) >= 5 for x in events): return a, b
    return a, b


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=1000); ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1); ap.add_argument("--length", type=float, default=150)
    ap.add_argument("--out", default="results/sim/report.json")
    args = ap.parse_args(); init(); rnd = random.Random(args.seed); T0 = time.time()
    bases, gt_rows, ev_times = {}, [], {}
    for key in DATA:
        base, full = learn(key); bases[key] = base
        ev_times[key] = full["counts"]
        print(f"lane {key}: entry {base['entry']:.0f} exit {base['exit']:.0f} seg {base['seg'][0]:.0f}-{base['seg'][1]:.0f} "
              f"speed {base['speed']:.1f}px/s  unoccluded run: {full['n']} counts, anomalies {Counter(k for _, k in full['anoms'])}", flush=True)
        for a, b, truth in GT.get(key, []):                  # hand-verified windows
            r = run(key, a, b, {"kind": "none"}, base)
            gt_rows.append(dict(key=key, a=a, b=b, truth=truth, counted=r["n"], anomalies=sorted({k for _, k in r["anoms"]})))
    print("hand-verified windows:", gt_rows, flush=True)
    jobs = []
    for i in range(args.n):
        key = rnd.choice(list(DATA)); t, _ = DATA[key]
        a, b = quiet_window(t, ev_times[key], args.length, rnd)
        jobs.append((key, a, b, make(KINDS[i % len(KINDS)], a, b, rnd), bases[key]))
    with Pool(args.workers, initializer=init) as pool:
        rows = []
        for k, r in enumerate(pool.imap_unordered(job, jobs, chunksize=4)):
            rows.append(r)
            if (k + 1) % 100 == 0: print(f"  {k + 1}/{len(jobs)} scenarios  ({time.time() - T0:.0f}s)", flush=True)
    summ = {}
    for kind in KINDS:
        rs = [r for r in rows if r["kind"] == kind]
        if not rs: continue
        exp = EXPECT[kind]; lat = [r["latency"] for r in rs if r["latency"] is not None]
        summ[kind] = dict(n=len(rs),
                          detected=(sum(r["hit"] for r in rs) / len(rs)) if exp else None,
                          false_alarm=sum(bool(r["false"]) for r in rs) / len(rs),
                          false_kinds=dict(Counter(k for r in rs for k in r["false"])),
                          latency_med=float(np.median(lat)) if lat else None,
                          count_exact=sum(r["err"] == 0 for r in rs) / len(rs),
                          count_within1=sum(abs(r["err"]) <= 1 for r in rs) / len(rs),
                          mean_abs_err=float(np.mean([abs(r["err"]) for r in rs])),
                          mean_ref=float(np.mean([r["ref"] for r in rs])),
                          line_ok=sum(r["line_ok"] for r in rs) / len(rs))
    out = R / args.out; out.parent.mkdir(parents=True, exist_ok=True)
    json.dump(dict(bases=bases, hand_verified=gt_rows, summary=summ, rows=rows), open(out, "w"), indent=1, default=str)
    print(f"\n{'scenario':13s} {'n':>4s} {'detect':>7s} {'false':>6s} {'lat s':>6s} {'cnt=':>6s} {'cnt±1':>6s} {'|err|':>6s} {'line ok':>7s}")
    for k, s in summ.items():
        d = f"{100 * s['detected']:.0f}%" if s["detected"] is not None else "-"
        print(f"{k:13s} {s['n']:4d} {d:>7s} {100 * s['false_alarm']:5.0f}% {s['latency_med'] or 0:6.1f} {100 * s['count_exact']:5.0f}% "
              f"{100 * s['count_within1']:5.0f}% {s['mean_abs_err']:6.2f} {100 * s['line_ok']:6.0f}%   false: {s['false_kinds']}")
    print(f"done in {time.time() - T0:.0f}s -> {out}")
