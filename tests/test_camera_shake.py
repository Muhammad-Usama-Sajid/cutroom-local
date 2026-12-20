"""Camera Shake: motion follows the reference formula on the clip clock, deterministic per frame,
split-safe, zoom hides edges / transparent shows the layer below, paused = export, 0 = no filter."""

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
class CameraShakeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-shake-")
        cls.root = Path(cls.directory.name)
        # Grey frame with a white 8x8 square centred at (64, 36).
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=0x404040:s=128x72:r=30:d=3", "-vf", "drawbox=x=60:y=32:w=8:h=8:color=white:t=fill",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "square.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, **params):
        project = Project.new()
        project.width, project.height, project.fps = 128, 72, 30
        project.sources = [engine.probe_media(self.root / "square.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 3000)]
        editor = Editor(project)
        self.shake = editor.add_effect("c", "shake")
        editor.update_effect("c", self.shake, {"edges": "transparent", **params})
        return editor

    def image(self, project, at):
        return QImage(str(engine.render_frame(project, at, self.root / f"s{os.urandom(4).hex()}.png")))

    def centroid(self, image):
        points = [(x, y) for y in range(image.height()) for x in range(image.width())
                  if image.pixelColor(x, y).red() > 150]
        return sum(p[0] for p in points) / len(points) + .5, sum(p[1] for p in points) / len(points) + .5

    def test_square_moves_by_the_reference_offsets(self):
        editor = self.editor(amount=10.0, frequency=2.0)
        values = {**EFFECT_SPECS["shake"]["defaults"], **editor.project.clips[0].effects[0].params}
        seen = set()
        for frame in (0, 7, 15, 22, 40):
            dx, dy, _angle = engine.shake_offsets(values, frame / 30)
            x, y = self.centroid(self.image(editor.project, round(frame * 1000 / 30)))
            self.assertLessEqual(abs(x - (64 + dx)), 0.6, (frame, x, dx))
            self.assertLessEqual(abs(y - (36 + dy)), 0.6, (frame, y, dy))
            seen.add((round(x), round(y)))
        self.assertGreater(len(seen), 3, "It actually moves")
        again = self.centroid(self.image(editor.project, round(22 * 1000 / 30)))
        before_split = again
        editor.split_clip("c", 500)
        self.assertEqual(self.centroid(self.image(editor.project, round(22 * 1000 / 30))), before_split,
                         "Split keeps the shake clock")
        output = engine.render_project(editor.project, self.root / "shake.mp4", quality="High")
        still = self.root / "shake.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", str(22 / 30), "-i", str(output),
                        "-frames:v", "1", str(still)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())
        exported = self.centroid(QImage(str(still)))
        self.assertLessEqual(max(abs(a - b) for a, b in zip(exported, before_split)), 0.8)

    def test_edges_zoom_vs_transparent_and_neutral(self):
        editor = self.editor(amount=20.0, frequency=1.0, tilt=3.0)
        frames = [self.image(editor.project, at) for at in (100, 400, 900)]
        corners = [(0, 0), (127, 0), (0, 71), (127, 71)]
        self.assertTrue(any(f.pixelColor(x, y).green() < 20 for f in frames for x, y in corners),
                        "Transparent edges reveal the black base somewhere")
        editor.update_effect("c", self.shake, {"edges": "zoom"})
        for frame in (self.image(editor.project, at) for at in (100, 400, 900)):
            for x, y in corners:
                self.assertGreater(frame.pixelColor(x, y).green(), 50, "Zoom hides the moving edges")
        plain = self.editor()
        plain_graph = engine._build_graph(plain.project, 128, 72)[1]
        plain.update_effect("c", self.shake, {"amount": 0.0, "tilt": 0.0})
        self.assertNotIn("geq", engine._build_graph(plain.project, 128, 72)[1])
        self.assertIn("geq", plain_graph, "Default shake is visible")
        with self.assertRaises(ValueError):
            plain.update_effect("c", self.shake, {"tilt": 40.0})


if __name__ == "__main__":
    unittest.main()
