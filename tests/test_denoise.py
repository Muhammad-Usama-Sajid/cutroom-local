"""Video Denoise: noise spread drops strongly, average kept, alpha of a layer kept exactly,
0 = no filter, paused = export."""

import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from effects import Graphic
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class DenoiseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-denoise-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=0x808080:s=96x54:r=30:d=1",
                        "-vf", "noise=alls=25:allf=u", "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0",
                        str(cls.root / "noisy.mp4")], check=True, capture_output=True, timeout=60,
                       **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def values(self, image):
        return [image.pixelColor(x, y).green() for y in range(4, 50, 2) for x in range(4, 92, 2)]

    def test_noise_drops_average_kept_and_export(self):
        project = Project.new()
        project.width, project.height, project.fps = 96, 54, 30
        project.sources = [engine.probe_media(self.root / "noisy.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        editor = Editor(project)
        before = self.values(QImage(str(engine.render_frame(editor.project, 500, self.root / "b.png"))))
        effect = editor.add_effect("c", "denoise")
        editor.update_effect("c", effect, {"amount": 6.0})
        paused = QImage(str(engine.render_frame(editor.project, 500, self.root / "a.png")))
        after = self.values(paused)
        self.assertLess(statistics.pstdev(after), statistics.pstdev(before) * 0.5, (statistics.pstdev(before), statistics.pstdev(after)))
        self.assertLessEqual(abs(statistics.mean(after) - statistics.mean(before)), 3)
        output = engine.render_project(editor.project, self.root / "dn.mp4", quality="High")
        still = self.root / "dn.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = self.values(QImage(str(still)))
        self.assertLess(statistics.pstdev(exported), statistics.pstdev(before) * 0.6)
        editor.update_effect("c", effect, {"amount": 0.0})
        self.assertEqual(engine._build_graph(editor.project, 96, 54)[1].count("nlmeans"), 0)

    def test_layer_alpha_is_kept(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        editor = Editor(project)
        box = editor.add_graphic(Graphic(kind="rectangle", text="", x=16, y=8, width=32, height=20, color="#ff0000"),
                                 "v1", 0, 1000, "Box")
        editor.add_effect(box, "denoise")
        image = QImage(str(engine.render_frame(editor.project, 500, self.root / "alpha.png", transparent=True)))
        self.assertEqual(image.pixelColor(2, 2).alpha(), 0, "Transparent area stays transparent")
        self.assertEqual(image.pixelColor(32, 18).alpha(), 255)
        self.assertGreater(image.pixelColor(32, 18).red(), 240)


if __name__ == "__main__":
    unittest.main()
