"""Noise texture graphics: seeded value noise shaded between two colours, deterministic,
validated, editable in the Text / Shape panel and placed through the menu's defaults."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import Graphic, validate_graphic
from graphic_panel import GRAPHIC_KINDS, NOISE_FIELDS, GraphicPanel
from graphics_renderer import noise_values, render_graphic
from project import Clip, Editor, Project, Source


class NoiseTextureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-noise-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_values_are_seeded_smooth_and_full_range(self):
        import numpy as np
        a = noise_values(160, 90, 40.0, 3, 7)
        b = noise_values(160, 90, 40.0, 3, 7)
        c = noise_values(160, 90, 40.0, 3, 8)
        self.assertTrue(np.array_equal(a, b), "Same seed, same texture")
        self.assertFalse(np.array_equal(a, c), "Another seed, another texture")
        self.assertEqual((a.min(), a.max()), (0.0, 1.0))
        self.assertGreater(a.std(), 0.1, "Visible variation")
        self.assertLess(np.abs(np.diff(a, axis=1)).max(), 0.2, "Smooth: no hard steps between neighbours")
        fine = noise_values(160, 90, 8.0, 1, 7)
        self.assertGreater(np.abs(np.diff(fine, axis=1)).mean(), np.abs(np.diff(a, axis=1)).mean(), "Smaller cells vary faster")

    def test_render_validation_panel_and_defaults(self):
        graphic = Graphic(kind="noise", text="", x=0, y=0, width=160, height=90, color="#102040", gradient_color="#e0f0ff",
                          noise_scale=30.0, noise_octaves=3, noise_seed=5)
        validate_graphic(graphic)
        path = render_graphic(graphic, 160, 90, self.root / "noise.png")
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
        reds = [((image.pixel(x, y) >> 16) & 255) for y in range(0, 90, 5) for x in range(0, 160, 5)]
        self.assertGreater(max(reds) - min(reds), 100, "Shaded from dark to light")
        self.assertTrue(all(0x10 <= r <= 0xe0 for r in reds), "Never outside the two colours")
        for broken in (dict(noise_scale=2), dict(noise_octaves=0), dict(noise_octaves=4.0), dict(noise_seed=-1)):
            with self.assertRaises(ValueError):
                validate_graphic(Graphic(kind="noise", text="", **broken))
        self.assertIn("noise", GRAPHIC_KINDS)
        project = Project.new()
        project.width, project.height, project.fps = 160, 90, 10
        project.sources = [Source("s", "", "Noise", "Graphic", 2000, True, False, 160, 90, graphic=graphic)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 2000)]
        editor = Editor(project)
        panel = GraphicPanel()
        try:
            panel.set_context(editor.project, "c")
            self.assertTrue(panel.isVisibleTo(panel))
            for name in NOISE_FIELDS:
                self.assertFalse(panel.spins[name].isHidden(), name)
            self.assertTrue(panel.fill_enabled.isHidden())
            panel.spins["noise_octaves"].setValue(5)
            panel.spins["noise_seed"].setValue(12)
            self.assertEqual((panel.graphic.noise_octaves, panel.graphic.noise_seed), (5, 12))
            self.assertIsInstance(panel.graphic.noise_octaves, int)
            validate_graphic(panel.graphic)
            text_project = Project.new()
            text_project.sources = [Source("t", "", "Title", "Graphic", 2000, True, False, 160, 90,
                                           graphic=Graphic(text="Hi", x=0, y=0, width=100, height=40))]
            text_project.clips = [Clip("tc", "t", "v1", 0, 0, 2000)]
            panel.set_context(Editor(text_project).project, "tc")
            self.assertTrue(panel.spins["noise_scale"].isHidden(), "Noise fields hide for text")
        finally:
            panel.deleteLater()
            self.app.processEvents()
        # The full form (used by the Add menu) keeps the noise kind and its texture settings.
        from effects_panel import GraphicDialog
        dialog = GraphicDialog(graphic, name="Noise background")
        try:
            result = dialog.graphic()
            self.assertEqual(result.kind, "noise")
            self.assertEqual((result.noise_scale, result.noise_octaves, result.noise_seed), (30.0, 3, 5))
        finally:
            dialog.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
