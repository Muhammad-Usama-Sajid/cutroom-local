"""Urdu / Arabic text keeps the alignment the owner chose when it has an outline (the outlined path lays text out in a
QTextDocument, whose right-to-left paragraphs mirrored "right" to the left - found by the Phase C A/B harness on
Urdu captions), and a vertical video's default caption stays out of the Shorts button area."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import Graphic
from graphics_renderer import render_graphic
from motion_templates import default_caption
from project import Project


def ink_centre(path) -> float:
    """The mean x of the drawn pixels, as a fraction of the width."""
    image = QImage(str(path))
    xs = [x for y in range(0, image.height(), 2) for x in range(0, image.width(), 2) if image.pixelColor(x, y).alpha() > 40]
    return sum(xs) / len(xs) / image.width() if xs else -1.0


class RightToLeftAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_outlined_urdu_keeps_its_side(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-rtl-") as folder:
            for outline in (0.0, 3.0):
                for alignment, side in (("right", "right"), ("left", "left")):
                    graphic = Graphic(text="سلام دنیا", x=0, y=0, width=600, height=120, font_size=40,
                                      alignment=alignment, stroke_width=outline, stroke_color="#000000")
                    path = render_graphic(graphic, 600, 120, Path(folder) / f"{alignment}-{outline}.png")
                    centre = ink_centre(path)
                    self.assertGreater(centre, 0, "Something was drawn")
                    if side == "right":
                        self.assertGreater(centre, 0.6, (alignment, outline, centre))
                    else:
                        self.assertLess(centre, 0.4, (alignment, outline, centre))

    def test_a_vertical_default_caption_is_above_the_button_area(self):
        vertical = Project.new()
        vertical.width, vertical.height = 1080, 1920
        graphic = default_caption(vertical)["graphic"]
        self.assertLessEqual(graphic["y"] + graphic["height"], 1920 * 0.80, "The bottom fifth is the button area")
        landscape = Project.new()
        landscape.width, landscape.height = 1920, 1080
        self.assertAlmostEqual(default_caption(landscape)["graphic"]["y"], 1080 * 0.74, "Landscape unchanged")


if __name__ == "__main__":
    unittest.main()
