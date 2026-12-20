"""Camera geometry used by the packaged dashboard."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from engine import camera_counter, draw_lane


class CameraAngleTests(unittest.TestCase):
    cfg = dict(roi=[448, 340, 1088, 700], gate_x=330)

    def test_fresh_and_flat_legacy(self):
        for base in (None, dict(learned=True, yfit=[0, 175]), dict(learned=True)):
            c = camera_counter(self.cfg, base)
            self.assertFalse(c.base["learned"])
            p, q = c.snapshot()["gate"]
            self.assertGreater(p[0], q[0])
            for point in (p, q):
                self.assertAlmostEqual(c.along(*point), c.line)

    def test_custom_layout(self):
        c = camera_counter(dict(self.cfg, roi=[0, 0, 640, 360]))
        self.assertIsNone(c.snapshot()["yfit"])
        c = camera_counter(self.cfg, dict(learned=True, yfit=[.29, 90]))
        self.assertEqual(c.snapshot()["yfit"], (.29, 90))

    def test_narrow_start_and_clear_belt(self):
        c = camera_counter(self.cfg)
        for t in range(24):
            c.prev_t = t
            c.done.append(dict(entry=120, exit=190, travel=70, t=t))
            c._learn()
            c._evaluate(t, SimpleNamespace(x=190, t=t, id=t))
        self.assertFalse(c.base["learned"])
        self.assertEqual(c.line, 155)
        view = np.zeros((360, 640, 3), dtype=np.uint8)
        draw_lane(view, c)
        self.assertTrue(view[133, 138].any())
        for i in range(20):
            hist = [(x, c.along(x, .31*x+91), .31*x+91) for x in range(120, 400)]
            c.done.append(dict(entry=120, exit=400, travel=280, speed=22,
                               pts=c._fit_points(SimpleNamespace(hist=hist))))
        c._learn()
        self.assertTrue(c.base["learned"])
        self.assertAlmostEqual(c.base["yfit"][0], .31)
