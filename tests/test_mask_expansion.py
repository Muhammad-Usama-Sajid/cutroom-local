"""Mask expansion: grow/shrink a rectangle or ellipse mask edge in project pixels, static and
animated; 0 leaves the graph unchanged; scales with preview size; export = paused."""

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
class MaskExpansionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-mask-expand-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "red.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "red.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 2000)]
        editor = Editor(project)
        self.mask = editor.add_effect("c", "mask")
        editor.update_effect("c", self.mask, {"x": 0.25, "y": 0.0, "w": 0.5, "h": 1.0})  # Columns 16..48 (both edges included, existing mask rule).
        return editor

    def visible(self, project, at=500):
        image = QImage(str(engine.render_frame(project, at, self.root / f"x{os.urandom(4).hex()}.png")))
        return [x for x in range(64) if image.pixelColor(x, 18).red() > 128]

    def test_static_grow_shrink_and_unchanged_graph_at_zero(self):
        editor = self.editor()
        plain = engine._build_graph(editor.project, 64, 36)[1]
        self.assertEqual((min(self.visible(editor.project)), max(self.visible(editor.project))), (16, 48))
        editor.update_effect("c", self.mask, {"expand": 4.0})
        self.assertEqual((min(self.visible(editor.project)), max(self.visible(editor.project))), (12, 52))
        editor.update_effect("c", self.mask, {"expand": -4.0})
        self.assertEqual((min(self.visible(editor.project)), max(self.visible(editor.project))), (20, 44))
        half = engine._build_graph(editor.project, 32, 18)[1]
        self.assertIn("-2", half, "Expansion is in project pixels, scaled for a half-size preview")
        output = engine.render_project(editor.project, self.root / "shrunk.mp4", quality="High")
        still = self.root / "shrunk.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still))
        for x, inside in ((18, False), (22, True), (42, True), (46, False)):
            self.assertEqual(exported.pixelColor(x, 18).red() > 128, inside, x)
        editor.update_effect("c", self.mask, {"expand": 0.0})
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain)
        with self.assertRaises(ValueError):
            editor.update_effect("c", self.mask, {"expand": 900.0})

    def test_animated_expansion_and_ellipse(self):
        editor = self.editor()
        editor.set_keyframe("c", self.mask, "expand", 0, 0.0)
        editor.set_keyframe("c", self.mask, "expand", 1000, 8.0)
        self.assertEqual(min(self.visible(editor.project, 0)), 16)
        self.assertEqual(min(self.visible(editor.project, 500)), 12, "Halfway: grown by 4 px")
        self.assertEqual(min(self.visible(editor.project, 1000)), 8)
        ellipse = self.editor()
        ellipse.update_effect("c", self.mask, {"shape": "ellipse"})
        narrow = self.visible(ellipse.project)
        ellipse.update_effect("c", self.mask, {"expand": 3.0})
        wide = self.visible(ellipse.project)
        self.assertEqual(min(narrow) - min(wide), 3)
        self.assertEqual(max(wide) - max(narrow), 3)


if __name__ == "__main__":
    unittest.main()
