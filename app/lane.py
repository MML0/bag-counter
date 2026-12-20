"""Lane logic shared by the live engine and the simulator: belt state, learned lane, floating count line,
counting and track-based anomalies. Pure Python/numpy — feed it tracked boxes frame by frame.

Coordinates are belt-crop pixels (x grows in the direction of travel). Times are seconds.

    lc = LaneCounter(cfg)
    for t, tracks in frames:              # tracks: iterable of (x1, y1, x2, y2, track_id)
        for ev in lc.step(t, tracks): ...  # ('count', t, id, how) / ('state', t, state)
                                           # ('line', t, old, new, reason) / ('anomaly', t, kind, severity, meta)
                                           # ('anomaly_end', t, kind)

Rules (see docs/anomaly_design.md):
  * belt state RUNNING / STOPPED / EMPTY — a stopped belt is never an anomaly
  * lane learned from MOVING bags only: entry x, exit x, speed, path (y vs x)
  * count line floats to the middle of the stretch where bags are reliably visible
  * backup count for bags that clearly travelled the lane but never touched the line
"""
from collections import deque
import numpy as np

P = dict(
    move_win=1.0, move_px=6.0,            # a track is moving if it advanced >= 6 px within 1 s
    run_hold=4.0, stop_after=10.0, empty_after=30.0,
    final_gap=9.0,                        # track finished when unseen for 9 s (ByteTrack keeps ~8 s)
    lane_min_travel=40.0,                 # completed track counts as a lane (moving) track
    base_n=20, recent_n=10, recent_min=8, recent_max_age=1200.0,
    shift_px=60.0, recover_px=30.0,       # exit / entry shift thresholds
    line_move_px=40.0, line_confirm=2, min_seg=80.0,
    backup_frac=0.6, backup_min=60.0,
    still_px=4.0, jam_s=20.0, on_line_s=15.0,
    hand_back_px=40.0, hand_off_k=4.0, hand_off_min=30.0, hand_jump_px=40.0,
    vanish_wait=3, vanish_n=2, vanish_win=600.0,
    gap_reset=0.5,                        # frame gap > 0.5 s (dropped frames / recording skip): reset motion
)
SEV = dict(occluded_middle="serious", covered_exit="serious", covered_entry="serious", lane_blocked="critical", object_on_line="serious",
           handled="warning", vanished="warning", jam="serious")


class Track:
    __slots__ = ("id", "t0", "x0", "y0", "t", "x", "y", "hist", "counted", "maxx", "flags", "box", "still_t", "still_x", "child",
                 "own_x0", "parent")

    def __init__(self, i, t, x, y, box):
        self.id, self.t0, self.x0, self.y0, self.t, self.x, self.y = i, t, x, y, t, x, y
        self.hist = deque(maxlen=400); self.hist.append((t, x, y))
        self.counted, self.maxx, self.flags, self.box = False, x, set(), box
        self.still_t, self.still_x = t, x
        self.child = None
        self.own_x0, self.parent = x, None


class LaneCounter:
    def __init__(self, gate_x=330.0, segment=(115.0, 395.0), params=None, baseline=None, initial_fit=None):
        self.initial_fit = initial_fit
        self.p = dict(P, **(params or {}))
        e, x = segment
        self.base = dict(entry=e, exit=x, seg=(e, x), speed=24.0, yfit=None, ystd=12.0, learned=False)
        if baseline:                      # previously learned lane (saved by the engine / given by the simulator)
            self.base.update(baseline); self.base["seg"] = tuple(self.base["seg"])
            if self.base.get("yfit") is not None: self.base["yfit"] = tuple(self.base["yfit"])
        self.line = (self.base.get("line") or (self.base["seg"][0] + self.base["seg"][1]) / 2) if (gate_x is None or baseline) else float(gate_x)
        self.breaks = deque(maxlen=12)    # (t, x_from, x_to) of stitched gaps -> hidden-middle detection
        self.base.setdefault("break_zones", [])   # where bags normally disappear briefly (e.g. behind a pipe)
        self.learn_zones = not baseline           # only while learning a lane from scratch
        self.base_line = self.line if baseline else None
        self.starts = deque(maxlen=60)    # recently created tracks (continuation check before a backup count)
        self.locked = False
        self.tracks, self.done = {}, deque(maxlen=400)
        self.state, self.state_t, self.last_motion, self.last_seen = "EMPTY", None, -1e9, -1e9
        self.active = {}                 # ongoing anomaly kind -> start t
        self.recent_seg = None
        self.pending_line, self.pending_n = None, 0
        self.vanish_cand, self.vanish_hits = [], deque()
        self.prev_t = None
        self.frags, self._last_frag_eval = deque(), None
        self.out = []

    # ---------------- public
    def step(self, t, tracks):
        self.out = []
        gap = self.prev_t is not None and t - self.prev_t > self.p["gap_reset"]
        self.prev_t = t
        seen = set()
        for x1, y1, x2, y2, i in tracks:
            i = int(i); cy = (y1 + y2) / 2; cx = self.along((x1 + x2) / 2, cy); seen.add(i)
            tr = self.tracks.get(i)
            if tr is None:
                tr = self.tracks[i] = Track(i, t, cx, cy, (x1, y1, x2, y2))
                self.starts.append(tr)        # linking to an earlier piece happens when that piece truly ends (_finalize)
            else:
                if gap:
                    tr.hist.clear(); tr.still_t, tr.still_x = t, cx
                px = tr.x
                if t - tr.t >= 0.8 and cx - px >= 25 and not gap:        # reappeared further on after being hidden
                    self.breaks.append((t, px, cx))
                    if self.learn_zones and len(self.done) < 2 * self.p["base_n"]:
                        self.base["break_zones"].append((round(px), round(cx)))
                tr.t, tr.x, tr.y, tr.box = t, cx, cy, (x1, y1, x2, y2); tr.hist.append((t, cx, cy))
                if not tr.counted and px < self.line <= cx:
                    tr.counted = True; self.out.append(("count", t, i, "line"))
                tr.maxx = max(tr.maxx, cx)
                if abs(cx - tr.still_x) > self.p["still_px"]:
                    tr.still_t, tr.still_x = t, cx
        if seen:
            self.last_seen = t
        self._belt_state(t, seen)
        if self.state != "RUNNING":
            for i in seen:
                tr = self.tracks[i]; tr.still_t, tr.still_x = t, tr.x
        if not gap:
            jumps = {i: j for i in seen if (j := self._jump(t, self.tracks[i])) is not None}
            lone = next(iter(jumps)) if len(jumps) == 1 else None    # several bags jumping together = frame drop / belt jerk
            for i in seen:
                self._per_track_checks(t, self.tracks[i], seen, jumped=(i == lone))
        self._fragments_check(t)
        for i in [i for i, tr in self.tracks.items() if t - tr.t > self.p["final_gap"]]:
            self._finalize(self.tracks.pop(i), t)
        return self.out

    def _stitch(self, t, tr):
        """ByteTrack sometimes swaps a bag's ID mid-belt. A new track that starts where another just ended
        (within 3 s and ~50 px) continues it: same entry point, same counted state — one bag, one path."""
        best, spd = None, self.base["speed"]
        if tr.x > self.base["exit"] + 10:          # beyond the end of the belt (pile / floor): not a lane bag
            return
        for o in self.tracks.values():
            dt = t - o.t
            if o is tr or o.child is not None or dt <= 0 or dt > 6.0 or o.parent is not None and False: continue
            dx, dy = tr.x - o.x, tr.y - o.y
            pred = spd * dt                                   # where the hidden bag should be by now
            if abs(dx - pred) < 30 + 6 * dt and abs(dy) < 30 + 5 * dt:
                d = abs(dx - pred) + abs(dy)
                if best is None or d < best[0]: best = (d, o)
        if best:
            o = best[1]; o.child = tr.id; tr.parent = o.id
            if tr.x - o.x >= 25:
                self.breaks.append((t, o.x, tr.x))
                if self.learn_zones and len(self.done) < 2 * self.p["base_n"]:
                    self.base["break_zones"].append((round(o.x), round(tr.x)))
            if not o.counted and o.x < self.line <= tr.x:   # crossed the line while hidden
                o.counted = True; self.out.append(("count", t, tr.id, "line"))
            tr.x0, tr.y0, tr.t0, tr.counted, tr.maxx = o.x0, o.y0, o.t0, o.counted, max(o.maxx, tr.x)
            tr.hist.extendleft(reversed(list(o.hist)[-20:]))
            tr.flags |= o.flags & {"handled", "jam", "on_line"}

    def flush(self, t):
        """End of stream: finalize every open track (backup counts)."""
        self.out = []
        for i in list(self.tracks):
            self._finalize(self.tracks.pop(i), t)
        return self.out

    def set_line(self, x, locked=None, reason="admin"):
        old = self.line; self.line = float(x)
        if locked is not None: self.locked = bool(locked)
        self.out.append(("line", self.prev_t or 0, old, self.line, reason))

    def along(self, x, y):
        """Position along the belt, in x pixels: the foot of the perpendicular from (x, y) onto the learned path
        y = a*x + c. The count line is perpendicular to that path, so 'crossed the line' = 'along' passed self.line.
        Use the camera estimate until learned, or plain x without an estimate."""
        yf = self.base.get("yfit") or self.initial_fit
        if yf is None: return x
        a, c = yf
        return (x + a * (y - c)) / (1 + a * a)

    def line_segment(self, half=58.0, x=None):
        """End points (crop pixels) of the count line drawn across the belt, perpendicular to the bag path."""
        L = self.line if x is None else x
        yf = self.base.get("yfit") or self.initial_fit
        if yf is None: return (L, 140.0), (L, 255.0)
        a, c = yf; n = (a * a + 1) ** 0.5; cy = a * L + c
        return (L + half * a / n, cy - half / n), (L - half * a / n, cy + half / n)

    def snapshot(self):
        b = self.base
        return dict(gate=self.line_segment(), recent_seg=self.recent_seg, line=self.line, locked=self.locked, state=self.state, seg=b["seg"], learned=b["learned"],
                    break_zones=b.get("break_zones", [])[:20], yfit=b.get("yfit") or self.initial_fit, ystd=b.get("ystd"), base_line=self.base_line,
                    entry=b["entry"], exit=b["exit"], speed=b["speed"], active=dict(self.active))

    # ---------------- belt state
    def _moving(self, tr):
        h = tr.hist
        if len(h) < 2: return False
        t_end, x_end = h[-1][0], h[-1][1]
        for tt, xx, _ in reversed(h):
            if t_end - tt >= self.p["move_win"]:
                return x_end - xx >= self.p["move_px"]
        return False

    def _belt_state(self, t, seen):
        if any(self._moving(self.tracks[i]) for i in seen):
            self.last_motion = t
        if t - self.last_motion < self.p["run_hold"]: s = "RUNNING"
        elif t - self.last_seen > self.p["empty_after"]: s = "EMPTY"
        elif t - self.last_motion >= self.p["stop_after"]: s = "STOPPED" if seen or t - self.last_seen < 2 else self.state
        else: s = self.state
        if s != self.state:
            self.state, self.state_t = s, t; self.out.append(("state", t, s))

    # ---------------- per-frame track checks (jam, object on line, handled)
    def _anomaly(self, t, kind, meta, ongoing=False):
        if ongoing:
            if kind in self.active: return
            self.active[kind] = t
        self.out.append(("anomaly", t, kind, SEV[kind], meta))

    def _end(self, t, kind):
        if self.active.pop(kind, None) is not None:
            self.out.append(("anomaly_end", t, kind))

    def _in_lane(self, tr):
        b = self.base
        if b["yfit"] is None: return True
        a, c = b["yfit"]
        return abs(tr.y - (a * tr.x + c)) <= max(self.p["hand_off_min"], self.p["hand_off_k"] * b["ystd"])

    def _jump(self, t, tr):
        h = tr.hist
        if len(h) >= 2 and h[-1][0] - h[-2][0] > 0.6:     # reappeared after being hidden: not a hand movement
            return None
        for tt, xx, _ in reversed(tr.hist):
            if t - tt >= 0.5:
                d = abs(tr.x - xx)
                return d if d > max(self.p["hand_jump_px"], 3 * self.base["speed"] * (t - tt)) else None
        return None

    def _fragments_check(self, t):
        """Lane blocked: bags only show up as short moving pieces and none makes it along the belt."""
        if not self.base["learned"] or (self._last_frag_eval and t - self._last_frag_eval < 5): return
        self._last_frag_eval = t
        while self.frags and t - self.frags[0][0] > 60: self.frags.popleft()
        lane_recent = [d for d in self.done if t - d["t"] <= 60]
        # Completed paths own recovery. A quiet five-second period is not
        # evidence that a persistent obstruction has disappeared.
        if len(self.frags) >= 5 and not lane_recent:
            self._anomaly(t, "lane_blocked", {"fragments": len(self.frags)}, ongoing=True)
            window = self._window([(a, z) for _, a, z in self.frags])
            if window:
                self._center(t, *window)

    @staticmethod
    def _window(paths):
        """Require a majority of paired tracks spanning the same midpoint.
        Independent percentiles can invert the bounds on split tracks."""
        a, z = np.median(paths, axis=0)
        mid = (a + z) / 2
        support = [(x, y) for x, y in paths if x < mid < y]
        if len(support) * 2 <= len(paths):
            return None
        a, z = np.median(support, axis=0)
        return float(a), float(z)

    def _center(self, t, a, z):
        if z <= a:
            return
        self.recent_seg = (round(a, 1), round(z, 1))
        target = (a + z) / 2
        # Scale the deadband with the visible span, even below min_seg.
        if not self.locked and abs(target - self.line) > min(4., .04 * (z - a)):
            old, self.line = self.line, round(target, 1)
            self.out.append(("line", t, old, self.line, "coverage"))
        self.pending_line, self.pending_n = None, 0

    def _per_track_checks(self, t, tr, seen, jumped=False):
        p, b = self.p, self.base
        still = t - tr.still_t
        others_moving = self.state == "RUNNING" and any(self._moving(self.tracks[j]) for j in seen if j != tr.id)
        # object standing on the count line while the belt runs
        if others_moving and still >= p["on_line_s"] and tr.box[0] <= self.line <= tr.box[2] and "on_line" not in tr.flags:
            tr.flags.add("on_line")
            self._anomaly(t, "object_on_line", {"id": tr.id, "x1": round(tr.box[0]), "x2": round(tr.box[2])})
            if not self.locked:
                self._move_line_clear_of(t, tr.box)
        # real jam: one bag stuck on the belt while others move (not at the normal waiting spot by the exit)
        if (others_moving and still >= p["jam_s"] and "jam" not in tr.flags and "on_line" not in tr.flags
                and tr.box[2] < self.line - 5 and tr.x > b["entry"] + 20 and self._in_lane(tr)):
            tr.flags.add("jam"); self._anomaly(t, "jam", {"id": tr.id, "sec": round(still), "x": round(tr.x)})
        # bag moved by hand / off the belt (once per track, only while the belt runs)
        # (not at the end of the belt, where bags normally drop onto the pile)
        if self.state == "RUNNING" and "handled" not in tr.flags and len(tr.hist) >= 5 and tr.x < b["exit"] - 30:
            why = None
            if tr.maxx - tr.x > 60: why = "backward"
            elif b["yfit"] is not None and tr.x0 > b["entry"] - 40:
                lim = max(40.0, 5 * b["ystd"])
                dev = lambda x, y: abs(y - (b["yfit"][0] * x + b["yfit"][1]))
                held = [dev(x, y) for tt, x, y in tr.hist if t - tt <= 1.0]
                was_on = sum(1 for tt, x, y in tr.hist if t - tt > 1.0 and dev(x, y) < 0.5 * lim)   # first ON the belt path
                if len(held) >= 8 and min(held) > lim and was_on >= 8: why = "off_lane"
            if why:
                tr.flags.add("handled"); self._anomaly(t, "handled", {"id": tr.id, "why": why, "x": round(tr.x)})

    def _move_line_clear_of(self, t, box):
        a, z = self.base["seg"]
        cands = [x for x in np.arange(a + 30, z - 29, 5) if not (box[0] - 15 <= x <= box[2] + 15)]
        if cands:
            mid = (a + z) / 2; new = float(min(cands, key=lambda x: abs(x - mid)))
            old = self.line; self.line = new; self.out.append(("line", t, old, new, "object_on_line"))

    # ---------------- completed tracks: backup count, lane statistics, coverage
    def _finalize(self, tr, t):
        p = self.p
        travel = tr.x - tr.x0
        if tr.child is not None:          # continued under a new ID: the continuation carries the stats
            return
        cont = self._continuation(tr)
        if cont is not None:              # same bag picked up again further on (often while this one was still shown)
            tr.child, cont.parent = cont.id, tr.id
            if tr.x0 < cont.x0: cont.x0, cont.y0, cont.t0 = tr.x0, tr.y0, tr.t0
            cont.counted = cont.counted or tr.counted
            if cont.own_x0 - tr.x >= 25:
                self.breaks.append((cont.t0 if cont.t0 > tr.t else tr.t, tr.x, cont.own_x0))
                if self.learn_zones and len(self.done) < 2 * p["base_n"]:
                    self.base["break_zones"].append((round(tr.x), round(cont.own_x0)))
            if not cont.counted and tr.x < self.line <= cont.x:     # crossed the line in between
                cont.counted = True; self.out.append(("count", tr.t, cont.id, "line"))
            return
        if travel < p["lane_min_travel"] and tr.t - tr.t0 >= 1.0 and tr.maxx - tr.x0 >= 10 and "handled" not in tr.flags:
            self.frags.append((tr.t, tr.x0, tr.x))       # moved a little, then disappeared
        if travel >= p["lane_min_travel"] and "handled" not in tr.flags:
            self.done.append(dict(t=tr.t, entry=tr.x0, exit=tr.x, travel=travel,
                                  speed=travel / max(0.5, tr.t - tr.t0), pts=self._fit_points(tr)))
            seg_len = self._recent_seg_len()
            if not tr.counted:
                how = None
                if travel >= max(p["backup_min"], p["backup_frac"] * seg_len) and not self._continued(tr):
                    how = "backup"
                elif (tr.x < self.line and self._moving_at_end(tr) and tr.x < self.base["exit"] - 40
                      and not self._continued(tr) and not self._near_break_zone(tr.x)):
                    how = "hidden"                     # vanished while moving towards the line: passes it unseen
                elif (tr.x0 > self.line and tr.x0 < self.base["exit"] - 40 and self._moving_at_start(tr)
                      and not self._preceded(tr)):
                    how = "late"                       # first seen already past the line
                if how and travel >= p["backup_min"]:
                    tr.counted = True; self.out.append(("count", tr.t, tr.id, how))
            self._learn(); self._evaluate(t, tr)

    def _continued(self, tr):
        """A track that started just after this one ended, a little further along, and got counted:
        the same bag under a new ID (missed by stitching). Counting this one too would double-count."""
        spd = self.base["speed"]
        for o in self.starts:
            dt = o.t0 - tr.t
            if o is tr or dt <= 0 or dt > 6: continue
            if o.counted and -40 <= o.x0 - tr.x <= 40 + 1.6 * spd * dt and abs(o.y0 - tr.y) < 50: return True
        return False

    def _best_line(self, tracks, lo, hi):
        """The x crossed by the most bags (centre of the best plateau): bags first picked up late or lost
        early (occlusion) lower the coverage of those stretches automatically."""
        if len(tracks) < 5 or hi - lo < 40: return None
        xs = np.arange(lo + 15, hi - 14, 5.0)
        ent = np.array([d["entry"] for d in tracks]); ex = np.array([d["exit"] for d in tracks])
        cov = np.array([np.mean((ent < x) & (ex > x)) for x in xs])
        if cov.max() < 0.5: return None
        good = xs[cov >= cov.max() - 0.03]                  # centre of the best stretch (ends already excluded)
        return float(np.median(good))

    def _continuation(self, tr):
        """A track that started from 2.5 s before to 6 s after this one ended, downstream across a gap up to
        ~130 px (an occluder), on the same path, not already claimed: the same bag under a new ID."""
        spd, best = self.base["speed"], None
        for o in self.starts:
            dt = o.t0 - tr.t
            if o is tr or o.parent is not None or o.child is not None or dt < -2.5 or dt > 6: continue
            if o.own_x0 > self.base["exit"] - 20: continue
            gap = o.own_x0 - tr.x
            if dt > 0:      # appeared after this piece ended: where a bag moving at belt speed would be by now
                ok = abs(gap - spd * dt) <= 40 + 6 * dt
            else:           # appeared while this piece was still shown: only across a real gap (an occluder)
                ok = 25 <= gap <= 170
            if ok and abs(o.y0 - tr.y) < 50 + 5 * abs(dt):
                d = abs(gap - spd * max(dt, 0))
                if best is None or d < best[0]: best = (d, o)
        return best[1] if best else None

    def _moving_at_end(self, tr):
        h = list(tr.hist)
        for tt, xx, _ in reversed(h):
            if h[-1][0] - tt >= 1.0: return h[-1][1] - xx >= 0.4 * self.base["speed"]
        return False

    def _moving_at_start(self, tr):
        h = list(tr.hist)
        for tt, xx, _ in h:
            if tt - h[0][0] >= 1.0: return xx - h[0][1] >= 0.4 * self.base["speed"]
        return False

    def _near_break_zone(self, x):
        return any(abs(z[0] - x) < 40 for z in self.base["break_zones"])

    def _preceded(self, tr):
        """A counted track that ended just before this one started, a little upstream: same bag, new ID."""
        spd = self.base["speed"]
        for o in list(self.starts) + []:
            dt = tr.t0 - o.t
            if o is tr or dt < -0.5 or dt > 6: continue
            if o.counted and -40 <= tr.x0 - o.x <= 40 + 1.6 * spd * max(dt, 0) and abs(tr.y0 - o.y) < 50: return True
        return False

    def _recent(self):
        now = self.prev_t or 0
        r = [d for d in self.done if now - d["t"] <= self.p["recent_max_age"]]
        return r[-self.p["recent_n"]:]

    def _recent_seg_len(self):
        r = self._recent()
        if len(r) < self.p["recent_min"]:
            return self.base["seg"][1] - self.base["seg"][0]
        return max(1.0, np.percentile([d["exit"] for d in r], 25) - np.percentile([d["entry"] for d in r], 75))

    def _fit_points(self, tr):
        # Undo provisional projection for calibration. Fitting projected
        # coordinates directly would bias the new slope toward the seed.
        pts = list(tr.hist)[::4]
        if self.initial_fit and not self.base["learned"]:
            a, c = self.initial_fit
            return [(t, x * (1 + a*a) - a * (y - c), y) for t, x, y in pts]
        return pts

    def _learn(self):
        b = self.base
        if b["learned"] or len(self.done) < self.p["base_n"]: return
        d = list(self.done)[-self.p["base_n"]:]
        # Starting behind stacked bags should not overwrite the camera
        # direction or teach a small visible gap as the full normal belt.
        if self.initial_fit and np.median([row["travel"] for row in d]) < (b["exit"] - b["entry"]) / 2:
            return
        ent, ex = [x["entry"] for x in d], [x["exit"] for x in d]
        pts = np.array([(x, y) for dd in d for _, x, y in dd["pts"]])
        a, c = np.polyfit(pts[:, 0], pts[:, 1], 1); res = pts[:, 1] - (a * pts[:, 0] + c)
        self.base_line = None                 # recentre once on the learned lane
        b.update(entry=float(np.median(ent)), exit=float(np.median(ex)),
                 seg=(float(np.percentile(ent, 75)), float(np.percentile(ex, 25))),
                 speed=float(np.median([x["speed"] for x in d])), yfit=(float(a), float(c)),
                 ystd=float(max(4.0, np.std(res))), learned=True)

    def _evaluate(self, t, last):
        p, b = self.p, self.base
        r = self._recent()
        # isolated early disappearance -> vanished (decided once the next few bags show the belt is otherwise fine)
        near_break = any(abs(bx[1] - last.x) < 50 for bx in self.breaks if last.t - bx[0] < 300) or \
            any(abs(z[0] - last.x) < 40 for z in b["break_zones"])
        if b["learned"] and last.x < b["exit"] - p["shift_px"] and not near_break and not (self.active.keys() & {"covered_exit", "occluded_middle"}):
            self.vanish_cand.append((last.t, last.id, round(last.x), len(self.done)))
        still_c = []
        for ct, cid, cx, n_at in self.vanish_cand:
            later = list(self.done)[n_at:]
            if len(later) < p["vanish_wait"]:
                still_c.append((ct, cid, cx, n_at)); continue
            if np.median([d["exit"] for d in later[: p["vanish_wait"]]]) >= b["exit"] - p["recover_px"]:
                self.vanish_hits.append(ct)
                while self.vanish_hits and ct - self.vanish_hits[0] > p["vanish_win"]: self.vanish_hits.popleft()
                if len(self.vanish_hits) >= p["vanish_n"]:
                    self._anomaly(ct, "vanished", {"id": cid, "x": cx, "n": len(self.vanish_hits)}); self.vanish_hits.clear()
        self.vanish_cand = still_c
        # On restart, move early only if all paths agree on both edges.
        # Keep the normal sample requirement for alarms and mixed tracks.
        if len(r) < p["recent_min"]:
            if self.initial_fit and len(r) >= 5:
                window = self._window([(d["entry"], d["exit"]) for d in r])
                if window:
                    lo, hi = window
                    consistent = all(abs(d["entry"] - lo) < 25 and abs(d["exit"] - hi) < 25 for d in r)
                    if consistent and (not b["learned"] or not lo < self.line < hi):
                        self._center(t, lo, hi)
            return
        window = self._window([(d["entry"], d["exit"]) for d in r])
        if not window:
            return
        a, z = window
        for kind, key, edge, sign in (("covered_exit", "exit", z, -1),
                                      ("covered_entry", "entry", a, 1)):
            shifts = [sign * (d[key] - b[key]) for d in r]
            if sum(v > p["shift_px"] for v in shifts) >= .7 * len(r):
                self._anomaly(t, kind, {key + "_was": round(b[key]), key + "_now": round(edge)}, ongoing=True)
            elif sum(v < p["recover_px"] for v in shifts) >= .7 * len(r):
                self._end(t, kind)
        # hidden middle: recent bags keep vanishing and reappearing over the same stretch
        hid = None
        brk = [b_ for b_ in self.breaks if t - b_[0] <= p["recent_max_age"] and b_[1] < b["exit"] - 40
               and not any(abs(z[0] - b_[1]) < 40 and b_[2] - b_[1] < (z[1] - z[0]) + 40 for z in b["break_zones"])]
        if len(brk) >= 4:
            lo, hi = float(np.median([b_[1] for b_ in brk])), float(np.median([b_[2] for b_ in brk]))
            near = sum(1 for b_ in brk if abs(b_[1] - lo) < 35 and abs(b_[2] - hi) < 35)
            n_recent = sum(1 for d in r if d["t"] >= brk[0][0])
            if near >= 4 and near >= 0.5 * max(1, n_recent):
                hid = (lo, hi)
        if hid:
            self._anomaly(t, "occluded_middle", {"from": round(hid[0]), "to": round(hid[1])}, ongoing=True)
            # keep the line in the bigger visible part
            left, right = (a, hid[0]), (hid[1], z)
            a, z = max(left, right, key=lambda s_: s_[1] - s_[0])
        elif "occluded_middle" in self.active and len(brk) < 2:
            self._end(t, "occluded_middle")
        if z <= a:
            return
        self.recent_seg = (round(a, 1), round(z, 1))
        # A cluster of truncated paths mixed with full passages can mimic a
        # tiny window. Require corroboration before moving the line there.
        covered = self.active.keys() & {"covered_exit", "covered_entry", "occluded_middle"}
        narrow = sum(d["exit"] - d["entry"] < p["min_seg"] for d in r)
        if z - a < p["min_seg"] and (covered or narrow >= .7 * len(r)):
            self._anomaly(t, "lane_blocked", {"visible_from": round(a), "visible_to": round(z)}, ongoing=True)
        elif z - a >= 1.15 * p["min_seg"]:
            self._end(t, "lane_blocked")
        if self.locked: return
        if self.base_line is None and b["learned"]:
            normal = list(self.done)[-60:]
            self.base_line = self._best_line(normal, b["entry"] + 30, b["exit"] - 60) or (b["seg"][0] + b["seg"][1]) / 2
        if covered or "lane_blocked" in self.active or (self.initial_fit and not b["learned"]):
            self._center(t, a, z)
            return
        target = self.base_line if self.base_line is not None else self.line
        if abs(target - self.line) > 4:
            self.pending_n = self.pending_n + 1 if self.pending_line is not None and abs(target - self.pending_line) < p["line_move_px"] else 1
            self.pending_line = target
            if self.pending_n >= p["line_confirm"]:
                old = self.line; self.line = round(target, 1); self.pending_line, self.pending_n = None, 0
                self.out.append(("line", t, old, self.line, "lane_center"))
        else:
            self.pending_line, self.pending_n = None, 0
