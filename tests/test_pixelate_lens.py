"""Pixelate (mosaic) and Lens Distortion: block uniformity and averages, censor via adjustment
layer + mask, lens stripe position follows the reference map, edges, neutral = no filter."""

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
from effects import EFFECT_SPECS
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class PixelateLensTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-pixelate-")
        cls.root = Path(cls.directory.name)
        lossless = ("-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0")
        run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *a], check=True,
                                        capture_output=True, timeout=60, **engine._process_options())
        run("-f", "lavfi", "-i", "color=c=black:s=64x32:r=30:d=1", "-vf", "format=gbrp,geq=r='X*4':g='Y*8':b='128'",
            *lossless, str(cls.root / "ramp.mp4"))
        run("-f", "lavfi", "-i", "color=c=0x202020:s=128x72:r=30:d=1", "-vf",
            "drawbox=x=94:y=0:w=4:h=72:color=white:t=fill", *lossless, str(cls.root / "stripe.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, name, size):
        project = Project.new()
        project.width, project.height, project.fps = *size, 30
        project.sources = [engine.probe_media(self.root / f"{name}.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        return Editor(project)

    def image(self, project):
        return QImage(str(engine.render_frame(project, 500, self.root / f"p{os.urandom(4).hex()}.png")))

    def test_pixelate_blocks_are_uniform_averages_and_censor_area(self):
        editor = self.editor("ramp", (64, 32))
        original = self.image(editor.project)
        effect = editor.add_effect("c", "pixelate")
        editor.update_effect("c", effect, {"block": 8.0})
        mosaic = self.image(editor.project)
        for bx, by in ((0, 0), (3, 2), (7, 3)):
            pixels = [mosaic.pixelColor(bx * 8 + dx, by * 8 + dy).getRgb()[:3] for dx in range(8) for dy in range(8)]
            self.assertEqual(len(set(pixels)), 1, "One colour per block")
            average = [sum(original.pixelColor(bx * 8 + dx, by * 8 + dy).getRgb()[c] for dx in range(8)
                           for dy in range(8)) / 64 for c in range(3)]
            for got, want in zip(pixels[0], average):
                self.assertLessEqual(abs(got - want), 3, (bx, by, pixels[0], average))
        editor.update_effect("c", effect, {"block": 0.0})
        self.assertNotIn("neighbor", engine._build_graph(editor.project, 64, 32)[1])
        # Censor: adjustment layer with Pixelate + Mask over the left half only.
        editor.remove_effect("c", effect)
        adjust = editor.add_adjustment_layer(0, 1000)
        editor.update_effect(adjust, editor.add_effect(adjust, "pixelate"), {"block": 8.0})
        editor.update_effect(adjust, editor.add_effect(adjust, "mask"), {"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0})
        censored = self.image(editor.project)
        left = {censored.pixelColor(x, 4).getRgb() for x in range(8, 16)}
        self.assertEqual(len(left), 1, "Masked area is a mosaic")
        self.assertEqual(censored.pixelColor(50, 4).getRgb(), original.pixelColor(50, 4).getRgb(), "Rest untouched")

    def test_lens_stripe_moves_as_the_reference_map_says(self):
        editor = self.editor("stripe", (128, 72))
        effect = editor.add_effect("c", "lens")
        editor.update_effect("c", effect, {"curvature": 0.6, "zoom": 1.0, "edges": "transparent"})
        values = {**EFFECT_SPECS["lens"]["defaults"], **editor.project.clips[0].effects[0].params}
        image = self.image(editor.project)
        bright = [x for x in range(128) if image.pixelColor(x, 36).red() > 128]
        expected = [x for x in range(128) if 94 <= engine.lens_source(values, x + .5, 36.5, 128, 72)[0] < 98]
        self.assertTrue(bright and expected)
        self.assertLessEqual(abs(sum(bright) / len(bright) - sum(expected) / len(expected)), 0.8, (bright, expected))
        self.assertEqual(image.pixelColor(0, 0).getRgb()[:3], (0, 0, 0), "Corner samples outside: transparent")
        editor.update_effect("c", effect, {"edges": "zoom"})
        zoomed = self.image(editor.project)
        self.assertGreater(zoomed.pixelColor(0, 0).red(), 20, "Zoom fills the corners with picture")
        editor.update_effect("c", effect, {"curvature": 0.0, "zoom": 1.0, "edges": "transparent"})
        self.assertNotIn("geq", engine._build_graph(editor.project, 128, 72)[1])


if __name__ == "__main__":
    unittest.main()
