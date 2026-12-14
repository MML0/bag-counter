# Anomaly detection & floating count line — design (for approval)

## Principle
A stopped or idle belt is **normal**. Anomalies are things that are wrong *given what the belt is doing*.
So everything starts from a belt state, and from a learned picture of where bags normally travel.

## 1. Belt state (not an anomaly)
`RUNNING` / `STOPPED` / `EMPTY`, from tracked-bag motion plus pixel motion on the belt:
- RUNNING: tracked bags move forward at ≈ belt speed (learned median, px/s) — or belt texture moves.
- STOPPED: bags visible but none moving for ≥ 10 s.
- EMPTY: no bags for ≥ 30 s.
Stored as a timeline ("belt activity") in reports. **Stoppage / low throughput / no production stop being anomalies.**
The current "possible jam" alerts (26 of them) are just the belt stopping — they go away under this rule.

## 2. The learned lane (what "normal" looks like)
From every completed track while RUNNING, keep a rolling window (last ~200 tracks):
- **entry x** (where a bag first appears), **exit x** (where it disappears), its path, its speed.
- **moving-lane map**: where *moving* bags are seen. Bags lying still on the floor never enter it.
- **visible segment** = the stretch of lane that ≥ 90 % of tracks are seen across (today ≈ x 115 → 395 in the crop).

## 3. Floating count line
- The line sits at the **middle of the current visible segment**, across the moving-lane map.
- Re-evaluated every ~25 tracks; it moves only if the segment changed by > 40 px for ≥ 2 windows (hysteresis),
  and every move is logged (when, from where, to where, why) and shown in the admin panel.
- **Backup count:** a track that travelled ≥ 60 % of the visible segment forward is counted even if it never
  touched the line (line hidden behind something). Each track ID still counts once.
- Admin can **lock** the line (no auto-moves) or reset it.

## 4. Anomalies (each one stored as an incident with thumbnail + clip)
| Anomaly | Rule (only while the belt is RUNNING unless noted) | Automatic action |
|---|---|---|
| **Belt partly covered — exit side** | median exit x of recent tracks moves upstream > 60 px vs. the learned lane | move the line into the still-visible part |
| **Belt partly covered — entry side** | median entry x moves downstream > 60 px | move the line |
| **Belt not visible** | belt region differs from its learned empty-belt look over > 60 % of the area for ≥ 30 s, and no tracks (any state) | report "counting not possible" |
| **Object on the count line** | something stays on the line band ≥ 15 s while bags keep flowing around it | move the line |
| **Bag moved by hand / off the belt** | a track leaves the moving-lane map, goes backwards, or jumps faster than 2× belt speed | report |
| **Bag vanished mid-belt** | a track ends inside the visible segment, away from the exit (fell through / removed) — reported when it repeats | report |
| **Real jam** | belt RUNNING (other bags move) but one bag is still for ≥ 20 s, or bags pile up near the exit | report |
| **Camera moved / blocked / offline** | reference image no longer aligns, image goes flat/black, or stream drops (any state) | report |

## 5. Evidence (thumbnail + short clip), bounded storage
- The engine keeps the last 8 s of annotated frames in memory (640×360, 6 fps, ~3 MB).
- On an incident: save a JPEG thumbnail + an MP4 clip (8 s before + 4 s after, ~0.3–0.6 MB).
- One incident per type per 10 min (repeats are merged into the same incident with a count).
- Stored in `data/evidence/YYYY-MM/`; **deleted after 30 days**; hard cap (e.g. 2 GB) deletes oldest first.

## 6. How we test it (thousands of runs)
- Ground truth: 96 hand-checked line crossings with timestamps (`results/accuracy/`).
- Run the detector **once** per frame and cache the boxes; then simulate occluders (random box size/position/time,
  covering part of the belt or sitting on the line) at the detection level — boxes inside the occluder vanish or get cut.
  Tracking + line + anomaly logic then run in milliseconds, so thousands of random scenarios are cheap.
- Each scenario checks: anomaly raised within N s, line moved into the visible part, count error vs. ground truth.
- A smaller set (~20) is replayed at pixel level (box painted onto the video) to confirm the simulation matches reality.
