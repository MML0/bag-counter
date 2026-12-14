"""Gate timeline ("slit-scan") for checking count accuracy by hand.

Takes the pixel strip that lies exactly on the count line in every frame and lays the strips side by side
over time: every bag that crosses the line becomes one blob. Counter events (from scan_counts.py) are drawn
as red ticks under the strip so each blob can be matched to a count.

Usage: python gate_timeline.py <video> <start_s> <end_s> <events.json> <out.png> [--secs-per-row 60]
"""
import argparse, json
import cv2, numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("video"); ap.add_argument("start", type=float); ap.add_argument("end", type=float)
ap.add_argument("events"); ap.add_argument("out")
ap.add_argument("--secs-per-row", type=float, default=60)
ap.add_argument("--cols-per-sec", type=float, default=8)
a = ap.parse_args()
GX, Y1, Y2 = 448 + 330, 340 + 135, 340 + 260          # count line in full-frame pixels (a bit taller than the gate)

cap = cv2.VideoCapture(a.video); cap.set(cv2.CAP_PROP_POS_MSEC, a.start * 1000)
cols, times = [], []
while True:
    t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000; ok, f = cap.read()
    if not ok or t > a.end: break
    cols.append(f[Y1:Y2, GX - 1:GX + 2].mean(axis=1).astype(np.uint8)); times.append(t)
times = np.array(times)
ev = [e[0] for e in json.load(open(a.events)) if a.start <= e[0] <= a.end]

W = int(a.secs_per_row * a.cols_per_sec); H = (Y2 - Y1) * 2
rows = []
n_rows = int(np.ceil((a.end - a.start) / a.secs_per_row))
for r in range(n_rows):
    t0 = a.start + r * a.secs_per_row
    img = np.full((H + 46, W, 3), 255, np.uint8)
    for x in range(W):
        t = t0 + x / a.cols_per_sec
        i = int(np.searchsorted(times, t))
        if i >= len(times): break
        img[:H, x] = cv2.resize(cols[i][None, :, :], (1, H), interpolation=cv2.INTER_NEAREST)[0][:, None].reshape(H, 3) if False else np.repeat(cols[i], 2, axis=0)
    for s in range(0, int(a.secs_per_row) + 1, 5):                        # time axis every 5 s
        x = int(s * a.cols_per_sec); cv2.line(img, (x, H), (x, H + 6), (90, 90, 90), 1)
        if s % 10 == 0:
            cv2.putText(img, f"{int(t0 + s)}s", (x + 2, H + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.38, (60, 60, 60), 1, cv2.LINE_AA)
    k = 0
    for e in ev:
        if t0 <= e < t0 + a.secs_per_row:
            x = int((e - t0) * a.cols_per_sec); k += 1
            cv2.line(img, (x, H + 22), (x, H + 40), (0, 0, 230), 2)
    cv2.putText(img, f"row {r + 1}: {int(t0)}-{int(t0 + a.secs_per_row)}s  counter ticks: {k}", (W - 330, H + 38),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 200), 1, cv2.LINE_AA)
    rows.append(img); rows.append(np.full((8, W, 3), 200, np.uint8))
cv2.imwrite(a.out, np.vstack(rows))
print(f"{len(cols)} frames, {len(ev)} counter events, {n_rows} rows -> {a.out}")
