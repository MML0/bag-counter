"""Count check of app/lane.py against the 96 hand-verified crossings (cached detections)."""
import sys, json
from pathlib import Path
R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "tools")); sys.path.insert(0, str(R / "app"))
import numpy as np, sim_lane as S
from ultralytics.trackers.byte_tracker import BYTETracker
from lane import LaneCounter
S.init(); bases = {k: S.learn(k)[0] for k in S.DATA}
for mode in ("locked@330", "floating"):
    tot = 0; rows = []
    for key, a, b, truth in [('20261130112011', 0, 300, 53), ('20261202080349', 380, 470, 19), ('20261202080349', 585, 655, 11), ('20261202080349', 690, 770, 13)]:
        t, dets = S.DATA[key]; trk = BYTETracker(S.TRK_CFG); lc = LaneCounter(baseline=bases[key])
        if mode.startswith("locked"): lc.line, lc.locked = 330.0, True
        n, how, an = 0, {}, set()
        i0, i1 = np.searchsorted(t, a - (0 if mode.startswith("locked") else 0)), np.searchsorted(t, b)
        for k in range(i0, i1):
            for e in lc.step(float(t[k]), [(r[0], r[1], r[2], r[3], r[4]) for r in trk.update(S.boxes(dets[k]))]):
                if e[0] == "count" and a <= e[1] <= b: n += 1; how[e[3]] = how.get(e[3], 0) + 1
                if e[0] == "anomaly": an.add(e[2])
        for e in lc.flush(float(t[i1 - 1])):
            if e[0] == "count" and a <= e[1] <= b: n += 1; how[e[3]] = how.get(e[3], 0) + 1
        tot += n; rows.append(f"{a}-{b}: {n}/{truth} {how} line={lc.line:.0f} anomalies={sorted(an)}")
    print(mode, "TOTAL", tot, "/ 96"); [print("   ", r) for r in rows]
