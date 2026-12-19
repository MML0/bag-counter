"""Regression cases for automatic line placement and blockage recovery."""
import unittest
from types import SimpleNamespace

from app.lane import LaneCounter


class LaneWindowTests(unittest.TestCase):
    def setUp(self):
        self.counter = LaneCounter(baseline=dict(learned=True, entry=120, exit=400,
                                                 line=247, seg=(120, 400)))
        self.events = []

    def feed(self, start, end, n=10):
        c = self.counter
        for _ in range(n):
            t = (c.prev_t or 0) + 6
            c.prev_t = t
            c.out = []
            c.done.append(dict(t=t, entry=start, exit=end, travel=end-start))
            c._evaluate(t, SimpleNamespace(x=end, t=t, id=len(c.done)))
            c._fragments_check(t)
            self.events.extend(c.out)

    def test_persistent_narrow_window_and_recovery(self):
        c = self.counter
        self.feed(120, 400)
        self.feed(126, 193, 24)
        self.assertAlmostEqual(c.line, 159.5)
        self.feed(118, 200)
        self.assertIn("lane_blocked", c.active)
        self.feed(120, 400, 16)
        self.assertEqual(c.line, 247)
        self.assertFalse(c.active)
        self.assertEqual([e[0] for e in self.events if e[2] == "lane_blocked"],
                         ["anomaly", "anomaly_end"])

    def test_narrow_entry_and_lock(self):
        self.feed(345, 397)
        self.assertAlmostEqual(self.counter.line, 371)
        self.counter.set_line(355, locked=True)
        self.feed(310, 390)
        self.assertEqual(self.counter.line, 355)

    def test_mixed_short_and_complete_tracks(self):
        self.feed(120, 400)
        self.feed(120, 170, 6)
        self.assertNotIn("lane_blocked", self.counter.active)
        self.assertEqual(self.counter.line, 247)

    def test_fragment_only(self):
        c = self.counter
        c.frags.extend((i, 125, 149) for i in range(5))
        c._fragments_check(6)
        self.assertEqual(c.line, 137)
        self.assertIn("lane_blocked", c.active)

    def test_no_invented_gap(self):
        self.assertIsNone(LaneCounter._window([(110, 170), (290, 390)] * 5))
        self.assertEqual(LaneCounter._window([(120, 190)] * 7 + [(290, 390)] * 3),
                         (120, 190))


if __name__ == "__main__":
    unittest.main()
