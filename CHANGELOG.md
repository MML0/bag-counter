# Bag Counter v1.0.0 — first release

**Download:** `BagCounter-1.0.0-windows.zip` → unzip → run `BagCounter\BagCounter.exe`. The dashboard opens at http://127.0.0.1:8780 (the admin password is printed in the console window).

## What's in it
- **Counting:** YOLO26n belt model (`kise_crop_v2`), ByteTrack with long track memory, and a count line that places itself where bags really cross. Matched 96 of 96 hand counts on the test footage.
- **Anomalies with evidence:** covered entry/exit, a blocked lane, an object on the line, a bag moved by hand, a jam, a vanished bag, the camera moved or blocked, the belt hidden, the stream offline. Each comes with a thumbnail and a short clip, kept for 30 days. A stopped belt is never counted as an anomaly.
- **Persian dashboard** (tablet, PC, phone): live view, daily/monthly/hourly counts, anomaly list, and an admin panel to switch between the test video and the RTSP camera.
- **Server settings** in the admin panel and in `data/settings.json`: port, and LAN access for phones and tablets.
- **Desktop app:** a self-contained Windows build (CPU). It keeps its data in a `data/` folder next to the exe. `BagCounter.exe --version`, `--port`, `--lan`, `--no-browser`.

## Versioning
[Semantic versioning](https://semver.org). The version lives in `app/version.py`; release tags are `vMAJOR.MINOR.PATCH`, and CI refuses a tag that doesn't match.
