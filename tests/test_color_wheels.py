"""Color wheels (lift/gamma/gain), Curves and HSL secondary: exact per-channel maths, neutral = no filter,
preview = export, alpha untouched, undo exact."""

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
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ColorWheelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-wheels-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=0x404040:s=64x36:r=30:d=2",
                        "-vf", "drawbox=x=32:y=0:w=32:h=36:color=0xC0C0C0:t=fill",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "steps.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "steps.mp4")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("c", project.sources[0].id, video, 0, 0, 2000)]
        return Editor(project)

    def pixels(self, project):
        image = QImage(str(engine.render_frame(project, 500, self.root / f"w{os.urandom(3).hex()}.png")))
        return [image.pixelColor(x, 18).getRgb()[:3] for x in (8, 48)]

    def test_lift_gamma_gain_maths_and_export(self):
        editor = self.editor()
        plain_graph = engine._build_graph(editor.project, 64, 36)[1]
        (dark, bright) = self.pixels(editor.project)
        wheels = editor.add_effect("c", "color_wheels")
        self.assertNotIn("lutrgb", engine._build_graph(editor.project, 64, 36)[1], "Neutral wheels add no filter")
        self.assertEqual(self.pixels(editor.project), [dark, bright])
        editor.update_effect("c", wheels, {"gain_r": 1.5, "lift_b": 0.2, "gamma_g": 2.0})
        graded = self.pixels(editor.project)
        for (before, after) in zip((dark, bright), graded):
            r, g, b = (v / 255 for v in before)
            expected = (min(1, r * 1.5), g ** 0.5, b + 0.2 * (1 - b))
            for got, want in zip(after, expected):
                self.assertLessEqual(abs(got - round(want * 255)), 3, (before, after, expected))
        output = engine.render_project(editor.project, self.root / "graded.mp4")
        still = self.root / "graded.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still))
        for x, paused in zip((8, 48), graded):
            got = exported.pixelColor(x, 18).getRgb()[:3]
            self.assertLessEqual(sum(abs(a - b) for a, b in zip(got, paused)), 12, (x, got, paused))
        editor.undo()
        editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain_graph)
        with self.assertRaises(ValueError):
            editor.update_effect("c", editor.add_effect("c", "color_wheels"), {"gamma_r": 0.0})

    def test_curves_points_looks_alpha_and_export(self):
        editor = self.editor()
        plain_graph = engine._build_graph(editor.project, 64, 36)[1]
        (dark, bright) = self.pixels(editor.project)
        curves = editor.add_effect("c", "curves")
        self.assertNotIn("curves=", engine._build_graph(editor.project, 64, 36)[1], "Neutral curves add no filter")
        editor.update_effect("c", curves, {"shadows": 0.35, "highlights": 0.65})
        graded = self.pixels(editor.project)
        # The curve passes exactly through its points (input 0.25 -> 0.35, 0.75 -> 0.65).
        for before, after, (x_in, y_out) in zip((dark, bright), graded, ((0.25, 0.35), (0.75, 0.65))):
            self.assertLessEqual(abs(before[0] - round(x_in * 255)), 2, before)
            for value in after:
                self.assertLessEqual(abs(value - round(y_out * 255)), 3, (before, after))
        output = engine.render_project(editor.project, self.root / "curves.mp4")
        still = self.root / "curves.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still))
        for x, paused in zip((8, 48), graded):
            got = exported.pixelColor(x, 18).getRgb()[:3]
            self.assertLessEqual(sum(abs(a - b) for a, b in zip(got, paused)), 12, (x, got, paused))
        editor.update_effect("c", curves, {"shadows": 0.25, "highlights": 0.75, "look": "negative"})
        inverted = self.pixels(editor.project)
        self.assertLessEqual(abs(inverted[0][0] - (255 - dark[0])), 3, (dark, inverted))
        mask = editor.add_effect("c", "mask")
        editor.update_effect("c", mask, {"shape": "rectangle", "x": .6, "y": .2, "w": .3, "h": .6})
        self.assertEqual(self.pixels(editor.project)[0], (0, 0, 0), "Masked-out area stays transparent (black)")
        for _ in range(5):
            editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain_graph)
        with self.assertRaises(ValueError):
            editor.update_effect("c", editor.add_effect("c", "curves"), {"look": "rainbow"})

    def test_hsl_secondary_changes_only_the_chosen_range(self):
        patches = self.root / "patches.mp4"
        if not patches.exists():
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2",
                            "-vf", "drawbox=x=32:y=0:w=32:h=36:color=0x0000FF:t=fill",
                            "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(patches)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
        editor = self.editor()
        editor.project.sources.append(engine.probe_media(patches))
        editor.project.clip("c").source_id = editor.project.sources[-1].id
        editor = Editor(editor.project)
        plain = engine._build_graph(editor.project, 64, 36)[1]
        red, blue = self.pixels(editor.project)
        hsl = editor.add_effect("c", "hsl_secondary")
        self.assertNotIn("huesaturation", engine._build_graph(editor.project, 64, 36)[1], "Neutral adds no filter")
        editor.update_effect("c", hsl, {"colors": "reds", "sat_shift": -1.0})
        desaturated, blue_after = self.pixels(editor.project)
        self.assertLessEqual(max(desaturated) - min(desaturated), 12, ("Reds become grey", desaturated))
        self.assertEqual(blue_after, blue, "Blues are untouched")
        editor.update_effect("c", hsl, {"colors": "reds", "sat_shift": 0.0, "hue_shift": 120.0})
        shifted, _ = self.pixels(editor.project)
        self.assertGreater(shifted[1], shifted[0] + 100, ("Red hue rotated towards green", shifted))
        output = engine.render_project(editor.project, self.root / "hsl.mp4")
        still = self.root / "hsl.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        got = QImage(str(still)).pixelColor(8, 18).getRgb()[:3]
        self.assertLessEqual(sum(abs(a - b) for a, b in zip(got, shifted)), 15, (got, shifted))
        for _ in range(3):
            editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain)


if __name__ == "__main__":
    unittest.main()
