# Changelog

Download the Windows app from the release page: `BagCounter-<version>-windows.zip`. **Extract it first** (right-click → Extract All), then run `BagCounter\BagCounter.exe` from the extracted folder.

## v1.1.2

### Diagonal conveyor display
- The camera stream, camera check and admin diagram now show the same perpendicular counting line. Yellow marks the estimated bag path in view. Dashes show the rest of the reference route.
- The default camera crop starts with a provisional diagonal calibration. The app waits for longer tracks before saving a new full route, so a narrow opening at startup does not become the normal belt.
- Five consistent paths can bring an out-of-view line back into the opening during startup. Manual locks still take priority.

## v1.1.1

### Counting through partial obstructions
- The automatic count line follows the estimated midpoint of the visible belt, even when less than 80 pixels remain visible. Manual line locks still work.
- The counter checks for consistent bag paths before treating short tracks as a blockage. A quiet interval alone no longer clears an active blockage.
- In video tests, the morning count stayed at 522. On the obstructed recording, repeated blockage alerts fell from 96 to 1 and direct line counts rose from 181 to 199. The detector still needs several tracks to confirm a change.

## v1.1.0

### Count line follows the belt
- The count line is now drawn **across the belt, perpendicular to the path the bags travel** (learned from the first bags). It used to be a vertical line. Moving it in the admin page slides it **along the belt**.
- Crossings are measured along the bag path. On the test videos the counts are unchanged: 43 / 186 / 64 bags on the full videos, and the same results on the hand-counted windows.

### Open the dashboard from other computers and phones
- The dashboard now listens on **every network address** of the computer by default (Wi-Fi, Ethernet, VPN), not only `127.0.0.1`. Installs that had this off are switched over once.
- The admin page and the console list every address to open. `--local-only` keeps it on this computer only.
- On Windows, allow BagCounter in the firewall prompt (Private networks) the first time.

### Backup, export and import
- **Daily automatic backup** of both databases; the last 14 are kept in `data/backups`.
- **Backup now**: real and/or test data, optionally with the anomaly pictures/clips. **Download** it (one-time link) to keep a copy on another device.
- **Import** a backup `.zip` or an old `counts.db`:
  - **merge** adds only rows not already there, so importing the same file twice changes nothing;
  - **replace** overwrites the current data.

  A safety backup is taken before every import. **Restore** any saved backup with one click.
- Backups never include settings or passwords.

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
