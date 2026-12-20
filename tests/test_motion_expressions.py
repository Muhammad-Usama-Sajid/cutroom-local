"""Keyframe generators standing in for After Effects expressions (motion_expressions.py):
wiggle is smooth, bounded and deterministic; bounce drops, rebounds with damping and rests;
repeat loops a span (with ping-pong) without duplicate boundary keys."""

import unittest

from motion_expressions import bounce_keys, repeat_keys, wiggle_keys


class WiggleTests(unittest.TestCase):
    def test_wiggle_is_smooth_bounded_and_deterministic(self):
        keys = wiggle_keys("transform", "x", 100.0, start_ms=0, duration_ms=2000, fps=30, amplitude=40, frequency=2, seed=7)
        self.assertEqual(keys[0][0], 0)
        self.assertEqual(keys[-1][0], 2000)
        self.assertEqual(len(keys), 61)
        values = [value for _time, value in keys]
        self.assertTrue(all(40 <= value <= 160 for value in values), (min(values), max(values)))
        self.assertGreater(max(values) - min(values), 15, "It actually moves")
        steps = [abs(b - a) for a, b in zip(values, values[1:])]
        self.assertLess(max(steps), 25, "Smooth between neighbouring frames")
        again = wiggle_keys("transform", "x", 100.0, start_ms=0, duration_ms=2000, fps=30, amplitude=40, frequency=2, seed=7)
        self.assertEqual(keys, again)
        other = wiggle_keys("transform", "x", 100.0, start_ms=0, duration_ms=2000, fps=30, amplitude=40, frequency=2, seed=8)
        self.assertNotEqual(keys, other)
        opacity = wiggle_keys("transform", "opacity", 0.9, start_ms=500, duration_ms=1000, fps=10, amplitude=0.5, frequency=1)
        self.assertTrue(all(0 <= value <= 1 for _t, value in opacity), "Clamped to the parameter range")
        self.assertEqual(opacity[0][0], 500)
        with self.assertRaises(ValueError):
            wiggle_keys("transform", "x", 0, start_ms=0, duration_ms=100, fps=30, amplitude=1, frequency=0)


class BounceTests(unittest.TestCase):
    def test_bounce_drops_rebounds_and_rests(self):
        keys = bounce_keys("transform", "y", 0.0, start_ms=0, duration_ms=1500, fps=30, drop=-300, bounces=3, damping=0.5)
        values = [value for _time, value in keys]
        self.assertEqual(keys[0], (0, -300.0))
        self.assertEqual(keys[-1], (1500, 0.0))
        self.assertTrue(all(-300 <= value <= 0 for value in values), (min(values), max(values)))
        # After the first fall (about 365 ms) it rebounds to roughly half the drop, never higher.
        rebound = min(values[12:24])
        self.assertLess(rebound, -100, rebound)
        self.assertGreater(rebound, -300 * 0.5 - 1, "Rebound height is damped")
        peaks = []
        for index in range(1, len(values) - 1):
            if values[index] < values[index - 1] and values[index] <= values[index + 1] and values[index] < -2:
                peaks.append(values[index])
        self.assertGreaterEqual(len(peaks), 3, peaks)
        self.assertTrue(all(later > earlier for earlier, later in zip(peaks, peaks[1:])), peaks)
        with self.assertRaises(ValueError):
            bounce_keys("transform", "y", 0.0, start_ms=0, duration_ms=0, fps=30, drop=-10)


class RepeatTests(unittest.TestCase):
    def test_repeat_and_pingpong(self):
        keys = [(0, 0.0), (500, 10.0), (1000, 0.0)]
        looped = repeat_keys(keys, times=2)
        self.assertEqual(looped, [(0, 0.0), (500, 10.0), (1000, 0.0), (1500, 10.0), (2000, 0.0), (2500, 10.0), (3000, 0.0)])
        ramp = [(0, 0.0), (1000, 10.0)]
        back_and_forth = repeat_keys(ramp, times=3, pingpong=True)
        self.assertEqual(back_and_forth, [(0, 0.0), (1000, 10.0), (2000, 0.0), (3000, 10.0), (4000, 0.0)])
        with self.assertRaises(ValueError):
            repeat_keys([(0, 1.0)], times=2)
        with self.assertRaises(ValueError):
            repeat_keys(ramp, times=0)


if __name__ == "__main__":
    unittest.main()
