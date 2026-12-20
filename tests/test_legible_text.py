"""Light words read on light clothes (the first proof run, 1 Dec 2026: the review removed a thin white serif keyword
and a white "BUT" that melted into his white turban and kurta). Every light text of a motion overlay gets a soft dark
shade under it (motion_overlay.legible)."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import motion_overlay
import overlay_renderer


def setUpModule():
    global APP
    APP = QApplication.instance() or QApplication([])


def darkest_on_cream(plan: dict, at_ms: int = 1500) -> float:
    """The darkest brightness (0..1) of the overlay drawn over a cream wall (his background)."""
    frame = np.asarray(overlay_renderer.render_frame(plan, at_ms), dtype=np.float32) / 255.0
    cream = np.array([0.93, 0.91, 0.86], dtype=np.float32)
    alpha = frame[..., 3:4]
    mixed = frame[..., :3] * alpha + cream * (1 - alpha)
    return float(mixed.mean(axis=2).min())


class LegibleTextTests(unittest.TestCase):
    def test_light_words_get_a_dark_shade_under_them(self):
        plan = motion_overlay.build_plan("serif_keyword", 540, 960, 30, 2500, text="high quality personal brand")
        ids = [layer["id"] for layer in plan["layers"]]
        self.assertIn("key-shade", ids)
        self.assertLess(ids.index("key-shade"), ids.index("key"), "drawn under the words")
        shade = plan["layers"][ids.index("key-shade")]
        self.assertEqual(shade["fill"], "#000000")
        self.assertGreater(shade["blur"], 0)
        self.assertNotIn("key-soft-shade", ids, "a soft glow copy gets no shade of its own")

    def test_the_words_have_dark_pixels_on_a_cream_wall(self):
        for preset in ("serif_keyword", "word_wall"):
            plan = motion_overlay.build_plan(preset, 540, 960, 30, 2500, text="high quality personal brand",
                                             **({"items": ["one", "two"]} if preset == "word_wall" else {}))
            bare = {**plan, "layers": [layer for layer in plan["layers"] if not layer["id"].endswith("-shade")]}
            self.assertLess(darkest_on_cream(plan), darkest_on_cream(bare) - 0.15, preset)
            self.assertLess(darkest_on_cream(plan), 0.6, f"{preset}: the shade carries the white words")

    def test_dark_words_and_a_second_pass_add_nothing(self):
        plan = {"width": 100, "height": 100, "fps": 30, "duration_ms": 1000, "layers": [
            {"kind": "text", "id": "ink", "text": "x", "fill": "#1c2230", "font_size": 20},
            {"kind": "text", "id": "white", "text": "y", "fill": "#ffffff", "font_size": 20,
             "transform": {"opacity": [{"t": 0, "v": 0.0}, {"t": 200, "v": 1.0}]}}]}
        once = motion_overlay.legible(plan)
        self.assertEqual([layer["id"] for layer in once["layers"]], ["ink", "white-shade", "white"])
        self.assertEqual(once["layers"][1]["transform"]["opacity"][1]["v"], motion_overlay.SHADE_OPACITY,
                         "the shade fades in with the words")
        self.assertEqual(motion_overlay.legible(once), once)


if __name__ == "__main__":
    unittest.main()
