"""Pixel-level scene checks the tracker can't see (things that aren't bags):

  camera_moved    the view no longer lines up with the learned reference (shift > 18 px for 30 s)
  camera_blocked  image nearly flat or black/white for 10 s (lens covered, IR failure)
  belt_hidden     most of the belt looks different from the learned empty-ish belt for 30 s and no bag moves
  object_on_line  the count-line band stays different from the reference for 15 s while the belt runs

The reference is a per-pixel median of crop samples taken every 5 s while the belt runs (moving bags
average out), kept separately for colour and night (grey) mode. Everything runs on a small 160x90
grey image a few times per second, so it costs almost nothing.
"""
from collections import deque
import cv2, numpy as np

W, H = 160, 90


class SceneMonitor:
    def __init__(self):
        self.samples = {False: deque(maxlen=40), True: deque(maxlen=40)}
        self.ref = {False: None, True: None}
        self.t_sample, self.t_check = -1e9, -1e9
        self.since = {}                      # condition -> first time seen
        self.active = set()

    def _cond(self, t, name, on, hold):
        if on:
            self.since.setdefault(name, t)
            return t - self.since[name] >= hold
        self.since.pop(name, None)
        return False

    def step(self, t, crop_bgr, night, belt_running, any_track, line_x_frac, lane_band):
        """Returns list of ('anomaly', kind, meta) / ('anomaly_end', kind)."""
        out = []
        if t - self.t_check < 0.3: return out
        self.t_check = t
        g = cv2.resize(cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY), (W, H), interpolation=cv2.INTER_AREA).astype(np.float32)
        if belt_running and t - self.t_sample >= 5:
            self.t_sample = t; self.samples[night].append(g)
            if len(self.samples[night]) >= 12 and len(self.samples[night]) % 4 == 0:
                self.ref[night] = np.median(np.stack(self.samples[night]), axis=0)
        ref = self.ref[night]
        conds = {}
        conds["camera_blocked"] = self._cond(t, "camera_blocked", g.std() < 6 or g.mean() < 12 or g.mean() > 245, 10)
        if ref is not None:
            try:
                (dx, dy), _ = cv2.phaseCorrelate(ref, g, cv2.createHanningWindow((W, H), cv2.CV_32F))
            except cv2.error:
                dx = dy = 0.0
            shift = float(np.hypot(dx, dy)) * (640 / W)
            conds["camera_moved"] = self._cond(t, "camera_moved", shift > 18, 30)
            diff = np.abs(g - ref) > 35
            y0, y1 = int(lane_band[0] * H / 360), int(lane_band[1] * H / 360)
            belt = diff[y0:y1]
            # structure check too: a board as bright as the belt hides its rails/rollers (pattern no longer matches)
            gb, rb = g[y0:y1], ref[y0:y1]
            ncc = float(np.corrcoef(gb.ravel(), rb.ravel())[0, 1]) if gb.std() > 1 and rb.std() > 1 else 0.0
            conds["belt_hidden"] = self._cond(t, "belt_hidden", (belt.mean() > 0.6 or ncc < 0.3) and not any_track, 30)
            lx = int(line_x_frac * W); band = diff[y0:y1, max(0, lx - 2): lx + 3]
            conds["object_on_line"] = self._cond(t, "object_on_line", belt_running and band.mean() > 0.7, 15)
        for kind, on in conds.items():
            if on and kind not in self.active:
                self.active.add(kind); out.append(("anomaly", kind, {}))
            elif not on and kind in self.active and kind not in self.since:
                self.active.discard(kind); out.append(("anomaly_end", kind))
        return out
