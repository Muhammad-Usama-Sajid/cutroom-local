"""Blend modes: correct pixels, alpha respected, preview = export, normal unchanged."""

import json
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
from project import Clip, Editor, Project, Track


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class BlendModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-blend-")
        cls.root = Path(cls.directory.name)
        for name, color in (("red", "red"), ("gray", "0x808080")):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=64x36:r=30:d=2",
                            "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / f"{name}.mp4")],
                           check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "red.mp4"), engine.probe_media(self.root / "gray.mp4")]
        lower = next(t.id for t in project.tracks if t.kind == "Video")
        project.tracks.insert(1, Track("v-top", "V2", "Video"))
        project.clips = [Clip("below", project.sources[0].id, lower, 0, 0, 2000),
                         Clip("top", project.sources[1].id, "v-top", 0, 0, 2000)]
        return Editor(project)

    def pixel(self, project, x=32, y=18):
        image = QImage(str(engine.render_frame(project, 500, self.root / f"p{os.urandom(3).hex()}.png")))
        color = image.pixelColor(x, y)
        return color.red(), color.green(), color.blue()

    def test_modes_pixels_alpha_and_export_agreement(self):
        editor = self.editor()
        _inputs, normal_graph = engine._build_graph(editor.project, 64, 36)
        self.assertNotIn("alphamerge", normal_graph)
        normal = self.pixel(editor.project)
        self.assertTrue(all(abs(c - 128) <= 2 for c in normal), normal)      # Opaque grey covers red.
        editor.set_clip_blend_mode("top", "multiply")
        r, g, b = self.pixel(editor.project)
        self.assertLessEqual(abs(r - 128), 3)
        self.assertLessEqual(max(g, b), 3)
        editor.set_clip_blend_mode("top", "screen")
        r, g, b = self.pixel(editor.project)
        self.assertGreaterEqual(r, 252)
        self.assertLessEqual(abs(g - 128), 3)
        mask = editor.add_effect("top", "mask")
        editor.update_effect("top", mask, {"shape": "ellipse", "x": .4, "y": .4, "w": .2, "h": .2})
        blended_corner = self.pixel(editor.project, 2, 2)
        editor.set_clip_blend_mode("top", "normal")
        normal_corner = self.pixel(editor.project, 2, 2)
        editor.undo()
        self.assertEqual(blended_corner, normal_corner, "Outside the layer, the render equals Normal exactly")
        self.assertGreaterEqual(blended_corner[0], 250)
        self.assertLessEqual(max(blended_corner[1:]), 2)
        output = engine.render_project(editor.project, self.root / "screen.mp4")
        still = self.root / "export.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1", str(still)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still)).pixelColor(32, 18)
        paused = self.pixel(editor.project)
        self.assertLessEqual(abs(exported.red() - paused[0]) + abs(exported.green() - paused[1]), 10)
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual(reopened.clip("top").blend_mode, "screen")
        editor.undo()  # mask params
        editor.undo()  # mask added
        editor.undo()  # screen
        editor.undo()  # multiply
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], normal_graph)
        with self.assertRaises(ValueError):
            editor.set_clip_blend_mode("top", "dodge-everything")


if __name__ == "__main__":
    unittest.main()
