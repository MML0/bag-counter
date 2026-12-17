# YOLO_ard — bag (kise) counter for the conveyor-belt CCTV

YOLO26n detects bags on the belt, ByteTrack gives each bag an ID, and a virtual count line
counts every bag once as it crosses (left → right). Works on NVR video files and on the live
camera's RTSP stream.

## How the model was built (model-assisted labelling)

1. **Initial annotation — [PixLab Annotate](https://annotate.pixlab.io/).** The first 23 frames were
   hand-labelled in PixLab Annotate (browser-based, exports YOLO format) — 96 boxes, one class `kise`.
   Export kept as-is in `data/annotations_v1/`.
2. **Baseline model.** YOLO26n fine-tuned on those labels (`training/runs/kise_yolo26n`, full frame),
   then on a belt crop (`kise_yolo26n_crop`) — this removed false detections on the stacked sacks.
3. **The model helps fix the labels.** `tools/mine_anomalies.py` ran the baseline over every labelled image,
   202 unseen snapshots and every second of the videos, and queued the cases worth a human look:
   labels the model misses, box edges off by 5–12 px, low scores on the belt, half-hidden bags,
   detections off the belt, and disagreements between models. These were reviewed in our own annotator
   (`tools/annotator/`): snap boxes to the model, accept model boxes as labels, mask, delete.
   Result: 43 images / 167 consistent boxes in `data/annotations_v2/`, with the rule "box every bag on
   the belt, including lying or deformed ones".
4. **Fine-tuned model.** Retrained on the corrected labels with a tighter belt crop and 40 % background crops
   → `models/kise_crop_v2.pt`. On 549 unseen frames, uncertain detections (0.25–0.55) dropped from 17 % to 11 %
   and median confidence rose from 0.78 to 0.87, with no detections off the belt.
5. **Repeat** steps 3–4 with the newest model to keep improving (commands under *Improve the model* below).

## Show it to the client

```bash
# recorded video (source set in config/camera.yaml)
.venv/bin/python app/live_count.py

# the real camera — keep the password out of files by passing it in an environment variable
RTSP_URL="rtsp://USER:PASS@192.168.1.124:554/<channel-5 main stream path>" .venv/bin/python app/live_count.py
```

Keys: `space` pause · `+`/`-` speed (files) · `f` zoomed belt / full frame · `r` reset count · `q` quit.
Options: `--start 400` (jump to 6:40 in a file), `--save results/videos/demo.mp4` (record what is shown),
`--headless` (no window, prints counts).

**Switching to the camera:** see the RTSP examples at the top of `config/camera.yaml`
(Hikvision / Dahua / generic NVR formats). Use the **main stream** (1920×1080). Check the URL first with
`ffplay -rtsp_transport tcp "rtsp://..."`. The counter reconnects automatically if the stream drops.
If the camera is ever moved or re-aimed, update `roi` / `gate_x` / `gate_y` in `config/camera.yaml`.

## Persian live dashboard (داشبورد فارسی) — for the client

```bash
.venv/bin/python app/server.py          # this computer:            http://127.0.0.1:8780
.venv/bin/python app/server.py --lan    # also phones / tablets on the same Wi-Fi (address printed at start)
```

RTL Persian UI in the MyGym design language (Vazirmatn font with Persian digits, brown/sky palette,
Lucide icons, Jalali dates and months). Works on phone (bottom tab bar), tablet and desktop (sidebar).
Pages: **نمای کلی** (live belt video with IDs + count line, today / this hour / rate / month, hourly chart,
latest anomalies), **گزارش‌ها** (60-day daily, 12 Jalali months, 5-week hour heatmap), **ناهنجاری‌ها**,
**مدیریت** (admin).

- **Swap the source without restarting:** مدیریت → منبع تصویر → «ویدیوی آزمایشی» or «دوربین زنده (RTSP)»,
  paste the RTSP URL, press «آزمایش اتصال» (test connection), then «اعمال و شروع». The camera-angle card
  shows the full frame with the counting area so you can confirm the camera still points at the belt.
- **Admin password:** printed in the terminal at start and stored in `data/settings.json` (owner-only
  permissions; it also holds the RTSP URL with the camera password — don't share or commit this file).
  Change it by editing that file and restarting.
- **Test vs live data:** the test video loops at real speed like a camera and logs to
  `data/counts_demo.db` (next to the simulated history, shown with a test-data banner). Live RTSP logs to
  `data/counts.db`, so test runs never mix with real production numbers.
- **Why the live view doesn't slow things down:** one engine thread does capture → detect → track → count
  and JPEG-encodes each frame once (max 12 fps, 960 px). Every viewer gets those same bytes; a slow phone
  just skips frames, and the stream pauses when its browser tab is hidden. Counting runs even with no
  viewers. Up to 24 simultaneous viewers.
- Code: `app/server.py` (HTTP + APIs + stream), `app/engine.py` (counting thread, source swap),
  `app/lane.py` (belt state, learned lane, floating line, anomalies), `app/scene.py` (camera checks),
  `app/evidence.py` (thumbnails + clips), `app/stats.py` (figures + Jalali months),
  `app/web/` (UI, Vazirmatn font [OFL], Lucide icons [ISC]).

### Counting line & anomalies (design: `docs/anomaly_design.md`)
- **A stopped or empty belt is not an anomaly.** The belt state (در حال کار / متوقف / خالی) is shown and
  logged instead.
- **Learned lane:** from moving bags only, the system learns where bags appear and disappear, their speed and
  their path (saved in `data/lane_<mode>.json`, so restarts don't re-learn).
- **Floating count line:** placed where the most bags are actually seen crossing (away from the belt ends).
  When part of the belt gets covered it moves into the still-visible part; every move is logged. Admin can lock
  it, place it by hand or re-learn the lane (مدیریت → خط شمارش شناور).
- **Counting never relies on the line alone:** a bag hidden while crossing, one that vanishes while moving
  towards the line, or one first seen past it, is still counted once (ID-switch stitching prevents doubles).
- **Anomalies (only while the belt runs):** belt covered at the exit / entry / middle, path not visible,
  object on the count line, bag moved by hand, bag vanished mid-belt, a real jam (one bag stuck while others
  move), camera moved / blocked / offline.
- **Evidence:** each incident keeps a thumbnail and a ~12 s clip (8 s before, 4 s after); repeats within
  10 min are merged; files in `data/evidence/` are deleted after 30 days and capped at 2 GB.
- **Testing:** `tools/cache_detections.py` (detector once per frame) → `tools/sim_lane.py` (thousands of
  simulated occlusions on the real tracker) → `tools/pixel_validate.py` (boxes painted into the real video,
  full pipeline) → `tools/check_gt.py` (vs. the 96 hand-verified crossings, `tools/gate_timeline.py`).

## Desktop app (Windows .exe / macOS)

- **Windows:** download `BagCounter-<version>-windows.zip` from the [Releases](https://github.com/MML0/bag-counter/releases) page.
  Every push to `main` also builds it on GitHub Actions (`.github/workflows/build-windows.yml`, in the run's *Artifacts*)
  and smoke-tests the exe first (model + tracker + ffmpeg + web API). Unzip, double-click
  `BagCounter.exe`: a console shows the address and admin password, and the dashboard opens in the browser.
  Data (settings, databases, evidence, `data/videos/` for test videos) lives next to the exe.
  **Extract the zip first.** Run from inside the zip/rar, it lives in a temp folder and loses everything (it warns you).
- **Admin → disk space and cleanup:** disk usage, deleting test videos, deleting anomaly pictures/clips or old warnings
  older than N days, and automatic cleanup limits (days to keep, size cap, free space to always keep).
- **Admin → backup, export and import:** a daily automatic backup (last 14 kept, `data/backups/`), backups on demand
  (optionally with the anomaly clips), one-time download links, and import of a backup `.zip` or an old `counts.db` by
  merging (duplicates skipped) or replacing. A safety backup is taken first. Settings and passwords are never in a backup.
- **Network:** the dashboard listens on every address of the computer (open it from other PCs and phones on the same
  network). The console and Admin → Server settings list the addresses. Use `--local-only`, or turn it off in Admin, to keep it on this PC.
- **Count line:** drawn across the belt, perpendicular to the learned bag path; the admin slider moves it along the belt.
- **Admin → start from zero:** after testing, empty the real (`data/counts.db`) or the test data (`data/counts_demo.db`):
  counts, totals, warnings and their files. You must type `RESET` to confirm. Settings and the learned line are kept.
- **macOS / local build:** `pip install pyinstaller` then `pyinstaller --noconfirm packaging/bagcounter.spec`
  → `dist/BagCounter/BagCounter`; data goes to `~/BagCounter` (override with `BAGCOUNTER_HOME`).
- `--selftest` checks a build (used by CI); `--no-browser` skips opening the browser; `--version` prints the version.
- **Versioning:** [semver](https://semver.org). The version lives in `app/version.py`. To release, bump it, add the notes
  to `CHANGELOG.md`, commit, and push a matching tag (`git tag v1.0.1 && git push origin v1.0.1`). CI builds the exe,
  checks that the tag matches the version, and publishes the release.
- Processor: `device: auto` in `config/camera.yaml` uses an NVIDIA GPU if present, Apple GPU on Macs, else CPU.
  The Windows build uses CPU PyTorch (smaller download); for an NVIDIA GPU, build with a CUDA PyTorch.

## Port & network settings
مدیریت → «تنظیمات سرور»: port and «دسترسی از شبکه» (phones/tablets on the same Wi-Fi). Saving moves the web
server to the new port right away (counting keeps running) and stores it in `data/settings.json`
(`"port"`, `"lan"`), which you can also edit by hand. Command-line `--port` / `--lan` override the file.

## Dashboard (English, simple)

```bash
.venv/bin/python app/dashboard.py          # real counts logged by the live counter (data/counts.db)
.venv/bin/python app/dashboard.py --demo   # simulated 12-month history (data/counts_demo.db)
# open http://127.0.0.1:8770
```

Monthly, daily and hourly passes, a 5-week hour-by-day heatmap, key figures (today vs yesterday at the
same time, this hour, rate over the last 15 min, month to date) and an anomaly list. Refreshes every 5 s;
Auto / Light / Dark theme; every chart has a table view.

- **Where the numbers come from:** the live counter logs every bag that crosses the line, plus camera
  drops and jams, to `data/counts.db` (live streams always; video files only with `--log`).
- **Demo mode** uses `data/counts_demo.db`, a *simulated* history from `tools/seed_demo_data.py`,
  calibrated to the real belt rate (53 bags / 5 min measured on the 30 Nov recording). While the dashboard
  runs with `--demo` it keeps adding simulated bags in real time so it looks live. The page shows a
  **DEMO DATA** badge whenever this database is used — don't present those numbers as real production.
- **Anomalies:** belt stoppage (no bag for ≥ 5 min in normal running hours), low throughput (an hour under
  50 % of its typical count), no production (a day under 20 % of typical), camera offline, possible jam
  (a bag still for ≥ 20 s just before the line). "Typical" = median of the previous 28 days, so the
  stoppage and throughput checks need a couple of weeks of real data before they start firing.

## Folder layout

| Folder | What's in it |
|---|---|
| `app/` | `server.py` + `engine.py` + `web/` (Persian live dashboard), `live_count.py` (desktop live window), `dashboard.py` + `.html` (simple English dashboard), `stats.py`, `countdb.py` |
| `config/` | `camera.yaml` (stream URL, crop, count line, model), `bytetrack_long.yaml` (tracker, IDs kept ~8 s) |
| `models/` | `kise_crop_v2.pt`: **production model** (crop x448–1088, y340–700, imgsz 640) |
| `data/videos/` | NVR recordings (lossless MP4 remux) |
| `data/photos/` | NVR snapshots + 20 s frame grabs (mostly unlabelled) |
| `data/annotations_v1/` | first-round labels (PixLab export) + their images |
| `data/annotations_v2/` | **current labels**, edited in the annotator (`history/` keeps every saved version) |
| `data/bg_frames/` | frames used for empty background crops |
| `data/counts.db` | real count log written by the live counter (created on first run) |
| `data/counts_demo.db` | **simulated** history for demos (`tools/seed_demo_data.py`) + test-video counts |
| `data/settings.json` | dashboard source mode, RTSP URL, admin password (private — don't share) |
| `datasets/` | exported training sets: `v1_full`, `v1_crop`, `v2_full`, `v2_crop` (current) |
| `training/` | `runs/` (all training runs + weights), `logs/`, `pretrained/yolo26n.pt` |
| `tools/` | pipeline scripts and the annotator app |
| `results/` | `videos/` (client showcase reels), `images/` (comparisons, previews), `compare/`, `scan/` |
| `backups/` | annotation backups (`.tgz`) |

## Improve the model (pipeline)

```bash
.venv/bin/python -I tools/mine_anomalies.py "$PWD"          # queue images the model is unsure about
.venv/bin/python tools/annotator/server.py data/annotations_v2 8765   # open http://127.0.0.1:8765 and fix labels
.venv/bin/python -I tools/export_v2.py "$PWD"               # -> datasets/v2_full, datasets/v2_crop
.venv/bin/yolo detect train model=training/pretrained/yolo26n.pt data=datasets/v2_crop/data.yaml \
    epochs=100 imgsz=640 batch=4 device=mps workers=0 project=training/runs name=kise_crop_v3
.venv/bin/python -I tools/eval_crop_models.py "$PWD" \
    "v2:models/kise_crop_v2.pt:448,340,1088,700:640" \
    "v3:training/runs/kise_crop_v3/weights/best.pt:448,340,1088,700:640"
```
If the new model is better, copy its `best.pt` to `models/` and point `model:` in `config/camera.yaml` at it.

Labelling rule: box **every** bag on the belt (lying / deformed / partly hidden ≥ ~⅓ visible); use the
mask tool only for inseparable heaps or slivers; stacked sacks on pallets off the belt are not bags.

Other tools: `make_showcase.py` (client reel), `scan_counts.py` (count crossings over a video window),
`compare_models.py`, `build_dataset.py` / `build_crop_dataset.py` (v1 datasets), `preview_crops.py`.

Machine notes (M2, 8 GB): train with `batch` 2–4, `workers=0`, `device=mps`; imgsz 1280 swaps.
