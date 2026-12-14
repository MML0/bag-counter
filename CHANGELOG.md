# Changelog

Download the Windows app from the release page: `BagCounter-<version>-windows.zip`. **Extract it first** (right-click → Extract All), then run `BagCounter\BagCounter.exe` from the extracted folder.

## v1.0.1

### Fixes
- **Persian text on Windows:** the sidebar and page title showed garbled characters. Every file is now read and written as UTF-8, whatever the Windows language setting.
- **No test video:** a fresh install has no test video (client footage is never shipped). Instead of a `FileNotFoundError`, the dashboard now says to put an `.mp4` in `data/videos` or switch to the live camera.
- **Running from inside the zip/rar:** the dashboard and console now warn that nothing will be saved, and say to extract the folder first.

### New in the admin page
- **Disk space and cleanup:** how full the disk is, how much the app uses, and the test videos (delete the ones not playing). Delete anomaly pictures/clips older than N days, or old warnings together with their files.
- **Automatic cleanup settings:** how many days to keep pictures/clips (30), a size cap (2 GB), and free space to always keep on the disk (2 GB). When the disk gets tight, the oldest files go first, and new clips pause.
- **Start from zero:** after testing, empty the real or the test data (counts, hourly and daily totals, warnings and their files). You must type `RESET` to confirm. Settings, password and the learned count line are kept.

## v1.0.0 — first release

**Download:** `BagCounter-1.0.0-windows.zip` → unzip → run `BagCounter\BagCounter.exe`. The dashboard opens at http://127.0.0.1:8780 (the admin password is printed in the console window).

### What's in it
- **Counting:** YOLO26n belt model (`kise_crop_v2`), ByteTrack with long track memory, and a count line that places itself where bags really cross. Matched 96 of 96 hand counts on the test footage.
- **Anomalies with evidence:** covered entry/exit, a blocked lane, an object on the line, a bag moved by hand, a jam, a vanished bag, the camera moved or blocked, the belt hidden, the stream offline. Each comes with a thumbnail and a short clip, kept for 30 days. A stopped belt is never counted as an anomaly.
- **Persian dashboard** (tablet, PC, phone): live view, daily/monthly/hourly counts, anomaly list, and an admin panel to switch between the test video and the RTSP camera.
- **Server settings** in the admin panel and in `data/settings.json`: port, and LAN access for phones and tablets.
- **Desktop app:** a self-contained Windows build (CPU). It keeps its data in a `data/` folder next to the exe. `BagCounter.exe --version`, `--port`, `--lan`, `--no-browser`.

### Versioning
[Semantic versioning](https://semver.org). The version lives in `app/version.py`; release tags are `vMAJOR.MINOR.PATCH`, and CI refuses a tag that doesn't match.
