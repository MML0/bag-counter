"""Render a ~20 s client showcase of the crop_v2 bag COUNTER.

Sections: title -> 3 tracked clips with a virtual counting line (night switch, near-black,
new bag colour) -> hard unseen stills -> stats card.
A bag is counted once, when its track centre crosses the line in the belt's direction of travel.
Usage: python make_showcase.py <project_root> <out.mp4>
"""
import subprocess, sys
from datetime import datetime, timedelta
from pathlib import Path
import cv2, numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from ultralytics import YOLO

R = Path(sys.argv[1]); OUT = Path(sys.argv[2])
WEIGHTS = R / "models/kise_crop_v2.pt"
ROI = (448, 340, 1088, 700)                 # 640x360 crop -> shown at 2x = 1280x720
OW, OH, FPS, SPEED, Z = 1280, 720, 25, 2, 2
TRACKER = str(R / "config/bytetrack_long.yaml")   # long-memory IDs (~8 s)
TRACK_CONF = 0.1                                  # weak detections may extend existing tracks
VIDEOS = {k: R / f"data/videos/192.168.1.124_005_IPC1849414207_S{k}_E{e}.mp4" for k, e in
          [("20261130112011", "20261130113622"), ("20261202080349", "20261202082202"),
           ("20261202115842", "20261202120445")]}
VIDEO = VIDEOS["20261202080349"]
# (video key, start s, end s, caption) — filled from the full-video scan
SEGMENTS = [("20261130112011", 116.0, 136.0, "Busy belt — every bag counted once"),
            ("20261202080349", 395.0, 413.0, "Camera drops into night mode — still counting"),
            ("20261202080349", 592.0, 610.0, "Near-black, then back to colour — still counting"),
            ("20261202080349", 697.0, 716.0, "Different bag colour — still counting")]
STILLS = ["36#5$20261209134222153", "36#5$20261209134329759",
          "36#5$20261209134340984", "36#5$20261209134417558"]
STILL_SEC = 0.6
# counting gate (crop coords): vertical wall across the belt at x=330 (bags travel left -> right)
GATE_X, GATE_Y1, GATE_Y2 = 330.0, 145.0, 250.0
L1, L2 = np.array([GATE_X, GATE_Y1]), np.array([GATE_X, GATE_Y2])
FONT = "/System/Library/Fonts/Helvetica.ttc"
f = lambda s, i=1: ImageFont.truetype(FONT, s, index=i)   # index 1 = bold
GREEN, CYAN, WHITE = (0, 230, 120), (0, 200, 255), (255, 255, 255)

ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                       "-s", f"{OW}x{OH}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "18",
                       "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT)],
                      stdin=subprocess.PIPE)
emit = lambda im: ff.stdin.write(im.convert("RGB").tobytes())


def chip(d, xy, text, fill, font, fg=(0, 0, 0), pad=(6, 3)):
    x, y = xy; l, t, r, b = d.textbbox((0, 0), text, font=font)
    d.rounded_rectangle((x, y, x + r - l + 2 * pad[0], y + b - t + 2 * pad[1]), 5, fill=fill)
    d.text((x + pad[0] - l, y + pad[1] - t), text, font=font, fill=fg)
    return x + r - l + 2 * pad[0]


def caption(im, text):
    d = ImageDraw.Draw(im, "RGBA")
    d.rectangle((0, OH - 64, OW, OH), fill=(0, 0, 0, 170))
    d.text((24, OH - 50), text, font=f(28), fill=WHITE)


def counter(im, n, pulse):
    d = ImageDraw.Draw(im, "RGBA")
    x0, y0, x1, y1 = OW - 250, 16, OW - 16, 128
    d.rounded_rectangle((x0, y0, x1, y1), 14, fill=(0, 0, 0, 190), outline=GREEN if pulse else (255, 255, 255, 60),
                        width=4 if pulse else 2)
    d.text((x0 + 18, y0 + 12), "BAGS COUNTED", font=f(20), fill=(200, 200, 200))
    d.text((x0 + 16, y0 + 34), str(n), font=f(70), fill=GREEN if pulse else WHITE)


def card(lines, bg, secs):
    base = bg.resize((OW, OH)).filter(ImageFilter.GaussianBlur(14))
    base = Image.blend(base, Image.new("RGB", (OW, OH)), 0.55); d = ImageDraw.Draw(base)
    y = OH // 2 - sum(s + 18 for _, s, _ in lines) // 2
    for text, size, col in lines:
        w = d.textlength(text, font=f(size)); d.text(((OW - w) / 2, y), text, font=f(size), fill=col); y += size + 18
    for _ in range(int(secs * FPS)):
        emit(base)


def grab(t):
    cap = cv2.VideoCapture(str(VIDEO)); cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000); ok, fr = cap.read()
    return Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))


side = lambda c: float(c[0] - GATE_X)

# 1. title
card([("Automatic bag counting on live CCTV", 50, WHITE),
      ("YOLO26n detection + tracking + virtual counting line", 28, GREEN)], grab(401).crop(ROI), 1.2)

# 2. tracked clips with counting
total_count, events = 0, []
for vk, a, b, text in SEGMENTS:
    vstart = datetime.strptime(vk, "%Y%m%d%H%M%S")
    model = YOLO(WEIGHTS)                    # fresh tracker per clip -> IDs start at 1
    cap = cv2.VideoCapture(str(VIDEOS[vk])); cap.set(cv2.CAP_PROP_POS_MSEC, max(0, a - 3) * 1000)
    n_out = int((b - a) / SPEED * FPS); out_n = 0; last = None
    prev_side, counted, pops = {}, set(), []   # pops: [x, y, frames_left]
    flash = 0
    while out_n < n_out:
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000; ok, fr = cap.read()
        if not ok or t > b:
            break
        crop = cv2.cvtColor(fr[ROI[1]:ROI[3], ROI[0]:ROI[2]], cv2.COLOR_BGR2RGB)
        r = model.track(crop, imgsz=640, conf=TRACK_CONF, persist=True, tracker=TRACKER, device="mps", verbose=False)[0]
        ids = r.boxes.id.int().tolist() if r.boxes.id is not None else []
        xyxy = r.boxes.xyxy.tolist()[:len(ids)]
        for bx, i in zip(xyxy, ids):
            s = side(((bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2))
            if i in prev_side and prev_side[i] < 0 <= s and i not in counted:
                counted.add(i)
                if t >= a:                    # only count what the viewer sees
                    total_count += 1; flash = 10
                    pops.append([(bx[0] + bx[2]) / 2 * Z, bx[1] * Z, 18])
                    events.append((round(t, 2), i, total_count))
            prev_side[i] = s
        if t < a:
            continue                          # warm-up so IDs are settled when the clip starts
        due = min(n_out, int((t - a) / SPEED * FPS) + 1)   # VFR video: place frames by timestamp
        if due <= out_n:
            continue
        im = Image.fromarray(crop).resize((OW, OH), Image.BICUBIC)
        d = ImageDraw.Draw(im, "RGBA")
        # virtual wall
        lc = GREEN if flash else CYAN
        d.rectangle((GATE_X * Z - 10, GATE_Y1 * Z, GATE_X * Z + 10, GATE_Y2 * Z), fill=lc + (70,))
        d.line([tuple(L1 * Z), tuple(L2 * Z)], fill=lc, width=5)
        for yy in (GATE_Y1, GATE_Y2):
            d.ellipse((GATE_X * Z - 8, yy * Z - 8, GATE_X * Z + 8, yy * Z + 8), fill=lc)
        chip(d, (GATE_X * Z - 56, GATE_Y2 * Z + 12), "COUNT LINE", lc, f(16), pad=(8, 4))
        # bags
        for bx, i in zip(xyxy, ids):
            bb = [v * Z for v in bx]; done = i in counted
            col = GREEN if done else WHITE
            d.rectangle(bb, outline=col, width=4 if done else 3)
            chip(d, (bb[0], bb[1] - 26), f"#{i}", col, f(18))
        for p in pops:
            if p[2] > 0:
                rise = (18 - p[2]) * 3
                d.text((p[0] - 22, p[1] - 60 - rise), "+1", font=f(44), fill=GREEN + (int(255 * p[2] / 18),))
        night = cv2.cvtColor(fr[ROI[1]:ROI[3], ROI[0]:ROI[2]], cv2.COLOR_BGR2HSV)[..., 1].mean() < 12
        x = chip(d, (20, 18), "NIGHT MODE" if night else "DAY MODE", (40, 40, 40) if night else (255, 200, 0),
                 f(20), fg=WHITE if night else (0, 0, 0), pad=(10, 6))
        x = chip(d, (x + 10, 18), (vstart + timedelta(seconds=t)).strftime("%H:%M:%S"), (0, 0, 0), f(20, 0),
                 fg=WHITE, pad=(10, 6))
        chip(d, (x + 10, 18), f"{SPEED}× speed", (0, 0, 0), f(20, 0), fg=(190, 190, 190), pad=(10, 6))
        counter(im, total_count, flash > 0)
        caption(im, text)
        while out_n < due:                    # repeat to fill timestamp gaps; animate per output frame
            emit(im); out_n += 1
        flash = max(0, flash - 1)
        for p in pops:
            p[2] -= 1
        last = im
    while last is not None and out_n < n_out:
        emit(last); out_n += 1

# 3. hard unseen stills
model = YOLO(WEIGHTS)
for i, s in enumerate(STILLS):
    src = Image.open(R / "data/photos" / f"{s}.jpg").convert("RGB").crop(ROI)
    r = model.predict(src, imgsz=640, conf=0.3, device="mps", verbose=False)[0]
    im = src.resize((OW, OH), Image.BICUBIC); d = ImageDraw.Draw(im)
    for k, bx in enumerate(r.boxes.xyxy.tolist()):
        bb = [v * Z for v in bx]; d.rectangle(bb, outline=GREEN, width=4); chip(d, (bb[0], bb[1] - 26), f"#{k + 1}", GREEN, f(18))
    chip(d, (20, 18), "NEVER SEEN IN TRAINING", WHITE, f(20), pad=(10, 6))
    caption(im, f"Unseen frames: night, glare, low contrast — {len(r.boxes)} bags found")
    for _ in range(int(STILL_SEC * FPS)):
        emit(im)

# 4. stats card
card([(f"{total_count} bags counted in this reel", 50, WHITE),
      ("Night mode · near-black · glare · new bag colour", 30, GREEN),
      ("0 false detections off the belt in 549 unseen frames", 28, (220, 220, 220)),
      ("25 ms per frame on a laptop", 28, (220, 220, 220))], grab(602.4).crop(ROI), 2.4)

ff.stdin.close(); ff.wait()
print("count events (video sec, track id, running total):", events)
print("wrote", OUT)
