"""Typewriter (per-character reveal) for text titles: characters appear one by one at the set
speed on the renderer's own layout, across lines; paused = export; split keeps timing; 0 = off."""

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
from effects import Graphic, validate_graphic
from graphics_renderer import reveal_boxes
from project import Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class TypewriterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-typewriter-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 120, 30
        self.editor = Editor(project)
        self.graphic = Graphic(text="ABCD\nEF", x=10, y=5, width=300, height=110, font_size=30, bold=True,
                               reveal_cps=10)
        self.clip = self.editor.add_graphic(self.graphic, "v1", 0, 2000, "Typed")
        self.boxes = reveal_boxes(self.graphic)

    def ink(self, image, box):
        """Opaque pixels in the middle 60 % of a character box (full height), so a neighbour's
        edge never counts; works for real glyphs and offscreen glyph boxes alike."""
        left, top, right, bottom = box
        margin = (right - left) * 0.2
        return sum(1 for x in range(round(left + margin), round(right - margin))
                   for y in range(round(top), round(bottom)) if image.pixelColor(x, y).alpha() > 128)

    def frame(self, at):
        return QImage(str(engine.render_frame(self.editor.project, at, self.root / f"t{os.urandom(4).hex()}.png",
                                              transparent=True)))

    def test_characters_appear_one_by_one(self):
        self.assertEqual(len(self.boxes), 6)
        full = QImage(str(engine.render_frame(self.editor.project, 1900, self.root / "full.png", transparent=True)))
        self.assertTrue(all(self.ink(full, box) > 0 for box in self.boxes), "All characters drawn at the end")
        for at, shown in ((0, 0), (133, 1), (367, 3), (533, 5)):
            image = self.frame(at)
            visible = [self.ink(image, box) > 0 for box in self.boxes]
            self.assertEqual(visible, [i < shown for i in range(6)], (at, visible))
        right = self.editor.split_clip(self.clip, 300)
        image = self.frame(367)
        self.assertEqual([self.ink(image, box) > 0 for box in self.boxes], [True] * 3 + [False] * 3,
                         "Split keeps the reveal clock")
        self.assertTrue(right)

    def test_export_matches_and_off_means_static(self):
        output = engine.render_project(self.editor.project, self.root / "typed.mov", video_codec="prores4444")
        still = self.root / "typed.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.34", "-i", str(output), "-frames:v", "1",
                        "-pix_fmt", "rgba", str(still)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())
        exported = QImage(str(still))
        self.assertEqual([self.ink(exported, box) > 0 for box in self.boxes], [True] * 3 + [False] * 3)
        source = self.editor.project.source(self.editor.project.clip(self.clip).source_id)
        static = source.graphic
        static.reveal_cps = 0.0
        self.editor.update_graphic(self.clip, static)
        self.assertNotIn("reveal", engine._build_graph(self.editor.project, 320, 120)[1])
        bad = Graphic(text="x", reveal_cps=500)
        with self.assertRaises(ValueError):
            validate_graphic(bad)


if __name__ == "__main__":
    unittest.main()
