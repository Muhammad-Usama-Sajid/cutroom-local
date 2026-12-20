"""The small safe expression language (expressions.py): its own parser, never eval / exec."""

from fractions import Fraction
import unittest

from expressions import ExpressionError, bake, control_name, evaluate, frame_times, parse


def value(text, **names):
    return evaluate(parse(text, names), names)


class ParserTests(unittest.TestCase):
    def test_precedence_and_brackets(self):
        cases = {"2 + 3 * 4": 14, "(2 + 3) * 4": 20, "-2 * 3": -6, "10 - 4 - 3": 3, "8 / 2 / 2": 2,
                 "7 % 4": 3, "-(1 + 2)": -3, "2 * -3": -6, "+4": 4, "1.5e1 + .5": 15.5, "2 - -2": 4}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(value(text), expected)

    def test_functions(self):
        cases = {"min(3, 1, 2)": 1, "max(3, 1, 2)": 3, "clamp(5, 0, 1)": 1, "clamp(-5, 0, 1)": 0,
                 "sin(0)": 0, "cos(0)": 1, "abs(-2.5)": 2.5, "floor(2.7)": 2, "floor(-0.5)": -1,
                 "max(min(4, 9), 2) * 2": 8}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertAlmostEqual(value(text), expected)

    def test_names_t_f_v_and_controls(self):
        self.assertAlmostEqual(evaluate(parse("t * 2 + f + v"), {"t": 1.5, "f": 3, "v": 0.25}), 6.25)
        node = parse("strength / 100", {control_name("Strength")})
        self.assertAlmostEqual(evaluate(node, {"strength": 50}), 0.5)
        self.assertEqual(control_name("Glow Strength"), "glow_strength")

    def test_names_attributes_and_calls_outside_the_list_are_refused(self):
        hostile = ["x + 1", "os.system('dir')", "__import__('os')", "eval(1)", "open(1)", "a[0]", "'text'",
                   "2 ** 3", "lambda: 1", "t.real", "(1).real", "1 +", "min(1)", "sin(1, 2)", "3 4", "", "   ",
                   "min", "1 if t else 2", "t; 1", "t = 1", "2(3)", "__class__", "f\n1", "1 + )", "((1)"]
        for text in hostile:
            with self.subTest(text=text):
                with self.assertRaises(ExpressionError):
                    parse(text)

    def test_limits(self):
        with self.assertRaises(ExpressionError):
            parse("1 + " * 200 + "1")
        with self.assertRaises(ExpressionError):
            parse("(" * 60 + "1" + ")" * 60)
        with self.assertRaises(ExpressionError):
            value("1 / 0")
        with self.assertRaises(ExpressionError):
            value("5 % 0")
        with self.assertRaises(ExpressionError):
            value("1e308 * 10")


class BakeTests(unittest.TestCase):
    def test_the_29_97_grid_does_not_drift(self):
        rate = Fraction(30000, 1001)
        times = frame_times(0, 1000, rate)
        self.assertEqual(len(times), 30)
        self.assertEqual(times[:4], [0, 33, 67, 100])
        long = frame_times(0, 100_000, rate)
        self.assertEqual(len(long), 2998)
        self.assertEqual(long[-1], 100_000, "Frame 2997 lands exactly on 100 s")
        self.assertEqual(frame_times(500, 100, 30), [500, 533, 567, 600])

    def test_bake_writes_one_key_per_frame_clamped_to_the_range(self):
        keys = bake("f * 0.5", start_ms=1000, duration_ms=100, fps=30, low=0.0, high=1.0)
        self.assertEqual(keys, [(1000, 0.0), (1033, 0.5), (1067, 1.0), (1100, 1.0)])
        linked = bake("v * 2", start_ms=0, duration_ms=67, fps=30, low=-10, high=10, linked=lambda ms: ms / 100)
        self.assertEqual([round(v, 4) for _, v in linked], [0.0, 0.66, 1.34])
        with self.assertRaises(ExpressionError) as caught:
            bake("1 / (t - 0.1)", start_ms=0, duration_ms=200, fps=10, low=0, high=1)
        self.assertIn("0.10 s", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
