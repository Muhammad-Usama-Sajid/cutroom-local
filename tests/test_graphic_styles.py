"""Graphic strokes, gradient fills and shadows: pixel evidence, validation, old-project
compatibility, dialog round-trip and the full render path."""

from dataclasses import asdict
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from effects import Graphic, graphic_from_dict, validate_graphic
from effects_panel import GraphicDialog
from graphics_renderer import render_graphic
from project import Clip, Editor, Project


class GraphicStyleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-graphic-styles-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def draw(self, graphic, size=(100, 60)):
        path = render_graphic(graphic, *size, self.root / f"g{os.urandom(4).hex()}.png")
        return QImage(str(path)).convertToFormat(QImage.Format.Format_ARGB32)

    def rgba(self, image, x, y):
        return image.pixelColor(x, y).getRgb()

    def test_rectangle_gradient_runs_end_to_end_along_the_angle(self):
        vertical = self.draw(Graphic(kind="rectangle", text="", x=0, y=0, width=100, height=60,
                                     color="#ff0000", gradient_color="#0000ff", gradient_angle=90))
        top, middle, bottom = (self.rgba(vertical, 50, y) for y in (0, 30, 59))
        self.assertGreater(top[0], 245)
        self.assertLess(top[2], 10)
        self.assertGreater(bottom[2], 245)
        self.assertLess(bottom[0], 10)
        self.assertLessEqual(abs(middle[0] - 128), 8, middle)
        self.assertLessEqual(abs(middle[2] - 128), 8, middle)
        self.assertEqual(self.rgba(vertical, 0, 30), self.rgba(vertical, 99, 30), "Horizontal rows are uniform at 90°")
        horizontal = self.draw(Graphic(kind="ellipse", text="", x=0, y=0, width=100, height=60,
                                       color="#ff0000", gradient_color="#0000ff", gradient_angle=0))
        left, right = self.rgba(horizontal, 4, 30), self.rgba(horizontal, 95, 30)
        self.assertGreater(left[0], 200)
        self.assertGreater(right[2], 200)
        solid = self.draw(Graphic(kind="rectangle", text="", x=0, y=0, width=100, height=60, color="#ff0000"))
        self.assertEqual(self.rgba(solid, 50, 0), self.rgba(solid, 50, 59), "No gradient colour = solid fill")

    def test_text_gradient_and_outline_reach_the_pixels(self):
        text = Graphic(text="IIIIIIII", x=0, y=0, width=200, height=80, font_size=70, bold=True,
                       color="#ff0000", gradient_color="#0000ff", gradient_angle=0)
        # Font-independent: offscreen Qt may draw real glyphs (when a test registered Segoe UI) or
        # glyph boxes. Every solid fill pixel must follow the box-wide gradient formula.
        for stroke in (0.0, 3.0):
            text.stroke_width, text.stroke_color = stroke, "#00ff00"
            image = self.draw(text, (200, 80))
            solid = [(x, self.rgba(image, x, y)) for x in range(200) for y in range(80)
                     if self.rgba(image, x, y)[3] == 255]
            fill = [(x, c) for x, c in solid if c[1] < 20]
            self.assertGreater(len(fill), 50, "Text pixels drawn")
            for x, c in fill:
                fraction = (x + .5) / 200
                self.assertLessEqual(abs(c[0] - 255 * (1 - fraction)), 14, (stroke, x, c))
                self.assertLessEqual(abs(c[2] - 255 * fraction), 14, (stroke, x, c))
            span = [x for x, _c in fill]
            self.assertGreater(max(span) - min(span), 60, "Gradient seen across several glyphs")
            greens = [c for _x, c in solid if c[1] > 200 and c[0] < 60 and c[2] < 60]
            if stroke:
                self.assertGreater(len(greens), 20, "Outline drawn in the stroke colour")
            else:
                self.assertEqual(greens, [], "No outline without a stroke width")

    def test_shape_stroke_is_drawn_on_the_edge_only(self):
        image = self.draw(Graphic(kind="rectangle", text="", x=20, y=10, width=60, height=40, color="#0000ff",
                                  stroke_width=6, stroke_color="#00ff00"))
        self.assertEqual(self.rgba(image, 20, 30)[:3], (0, 255, 0), "Stroke centred on the edge")
        self.assertEqual(self.rgba(image, 50, 30)[:3], (0, 0, 255), "Fill inside")
        self.assertEqual(self.rgba(image, 10, 30)[3], 0, "Transparent outside")
        outline = self.draw(Graphic(kind="ellipse", text="", x=20, y=10, width=60, height=40, color="#0000ff",
                                    stroke_width=4, stroke_color="#00ff00", fill_enabled=False))
        self.assertEqual(self.rgba(outline, 50, 30)[3], 0, "Outline-only shape is hollow")
        self.assertEqual(self.rgba(outline, 50, 10)[:3], (0, 255, 0))

    def test_validation_old_projects_and_dialog_round_trip(self):
        old = asdict(Graphic(kind="rectangle", text=""))
        del old["gradient_color"], old["gradient_angle"]
        loaded = graphic_from_dict(old)
        self.assertEqual((loaded.gradient_color, loaded.gradient_angle), ("", 90.0), "Older projects load unchanged")
        for bad in ({"gradient_color": "blue"}, {"gradient_color": "#12345"}, {"gradient_angle": 720.0},
                    {"gradient_angle": float("nan")}):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    validate_graphic(Graphic(kind="rectangle", text="", **bad))
        dialog = GraphicDialog(Graphic(kind="rectangle", text="", gradient_color="#112233", gradient_angle=45))
        self.assertEqual(dialog.graphic().gradient_color, "#112233")
        dialog.gradient_color.setText(" #445566 ")
        dialog.numbers["gradient_angle"].setValue(-30)
        made = dialog.graphic()
        self.assertEqual((made.gradient_color, made.gradient_angle), ("#445566", -30.0))
        validate_graphic(made)
        project = Project.new()
        editor = Editor(project)
        clip_id = editor.add_graphic(made, "v1", duration_ms=1000, name="Gradient")
        reopened = Project.from_dict(editor.project.to_dict())
        self.assertEqual(reopened.source(reopened.clip(clip_id).source_id).graphic.gradient_color, "#445566")
        dialog.close()

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
    def test_graphic_shadow_and_gradient_in_paused_frame_and_export(self):
        plate = self.root / "white.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=white:s=64x36:r=30:d=1", "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0",
                        str(plate)], check=True, capture_output=True, timeout=60, **engine._process_options())
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(plate)]
        project.clips = [Clip("plate", project.sources[0].id, "v1", 0, 0, 1000)]
        editor = Editor(project)
        clip_id = editor.add_graphic(Graphic(kind="rectangle", text="", x=10, y=8, width=20, height=12,
                                             color="#ff0000", gradient_color="#0000ff", gradient_angle=0),
                                     "v2", duration_ms=1000, name="Box")
        shadow = editor.add_effect(clip_id, "drop_shadow")
        editor.update_effect(clip_id, shadow, {"distance": 6.0, "angle": 45.0, "blur": 0.0, "opacity": 0.6})
        frame = QImage(str(engine.render_frame(editor.project, 500, self.root / "shadow.png")))
        rgb = lambda image, x, y: image.pixelColor(x, y).getRgb()[:3]
        self.assertGreater(rgb(frame, 11, 12)[0], 200, "Gradient starts red on the left")
        self.assertGreater(rgb(frame, 28, 12)[2], 200, "and ends blue on the right")
        for channel in rgb(frame, 33, 22):  # below-right of the box, inside the offset shadow
            self.assertLessEqual(abs(channel - 102), 4)
        self.assertEqual(rgb(frame, 6, 4), (255, 255, 255), "No shadow on the opposite side")
        output = engine.render_project(editor.project, self.root / "shadow.mp4", quality="High")
        still = self.root / "shadow-export.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still))
        for x, y in ((11, 12), (28, 12), (33, 22), (6, 4)):
            got, want = rgb(exported, x, y), rgb(frame, x, y)
            self.assertLessEqual(sum(abs(a - b) for a, b in zip(got, want)), 30, (x, y, got, want))


if __name__ == "__main__":
    unittest.main()
