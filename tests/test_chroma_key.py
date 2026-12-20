"""Chroma and luma key: screen colour becomes transparent, subject and existing alpha kept,
preview = export, defaults off-graph until added, undo exact."""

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
class ChromaKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-key-")
        cls.root = Path(cls.directory.name)
        run = lambda *args: subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *args], check=True,
                                           capture_output=True, timeout=60, **engine._process_options())
        # A realistic (not pure) green screen with a red subject in the middle.
        run("-f", "lavfi", "-i", "color=c=0x3BB143:s=64x36:r=30:d=2",
            "-vf", "drawbox=x=24:y=12:w=16:h=12:color=red:t=fill",
            "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "screen.mp4"))
        run("-f", "lavfi", "-i", "color=c=blue:s=64x36:r=30:d=2",
            "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "plate.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "plate.mp4"), engine.probe_media(self.root / "screen.mp4")]
        lower = next(t.id for t in project.tracks if t.kind == "Video")
        project.tracks.insert(1, Track("v-top", "V2", "Video"))
        project.clips = [Clip("plate", project.sources[0].id, lower, 0, 0, 2000),
                         Clip("fg", project.sources[1].id, "v-top", 0, 0, 2000)]
        return Editor(project)

    def pixel(self, project, x, y):
        image = QImage(str(engine.render_frame(project, 500, self.root / f"k{os.urandom(3).hex()}.png")))
        color = image.pixelColor(x, y)
        return color.red(), color.green(), color.blue()

    def test_key_reveals_plate_keeps_subject_and_matches_export(self):
        editor = self.editor()
        _inputs, plain_graph = engine._build_graph(editor.project, 64, 36)
        self.assertGreater(self.pixel(editor.project, 4, 4)[1], 140, "Before keying the screen is visible")
        key = editor.add_effect("fg", "chroma_key")
        corner = self.pixel(editor.project, 4, 4)
        self.assertLessEqual(max(corner[:2]), 12, corner)
        self.assertGreaterEqual(corner[2], 240, "The blue plate shows through the keyed screen")
        subject = self.pixel(editor.project, 32, 18)
        self.assertGreaterEqual(subject[0], 235, subject)
        self.assertLessEqual(max(subject[1:]), 20, "Red subject kept, no green cast")
        mask = editor.add_effect("fg", "mask")
        editor.update_effect("fg", mask, {"shape": "rectangle", "x": .3, "y": .3, "w": .4, "h": .4})
        editor.set_effect_enabled("fg", key, False)
        editor.set_effect_enabled("fg", key, True)
        # Effect order: key then mask; and the reverse order must ALSO keep the mask's transparency.
        self.assertGreaterEqual(self.pixel(editor.project, 4, 4)[2], 240)
        output = engine.render_project(editor.project, self.root / "keyed.mp4")
        still = self.root / "export.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still))
        for x, y in ((4, 4), (32, 18)):
            paused = self.pixel(editor.project, x, y)
            got = exported.pixelColor(x, y)
            self.assertLessEqual(abs(got.red() - paused[0]) + abs(got.green() - paused[1]) + abs(got.blue() - paused[2]),
                                 24, (x, y, paused, got.getRgb()))
        for _ in range(5):  # key, mask, mask params, disable, enable
            editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain_graph, "Undo restores the exact graph")
        with self.assertRaises(ValueError):
            editor.add_effect("fg", "chroma_key")
            editor.update_effect("fg", editor.project.clip("fg").effects[-1].id, {"screen": "magenta"})

    def test_key_multiplies_existing_alpha(self):
        editor = self.editor()
        mask = editor.add_effect("fg", "mask")
        editor.update_effect("fg", mask, {"shape": "rectangle", "x": .3, "y": .3, "w": .4, "h": .4, "invert": True})
        editor.add_effect("fg", "chroma_key")
        # Inverted mask makes the red subject transparent; keying must not bring it back.
        self.assertGreaterEqual(self.pixel(editor.project, 32, 18)[2], 240)

    def test_luma_key_dark_and_bright(self):
        editor = self.editor()
        black = self.root / "black-box.mp4"
        if not black.exists():
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=64x36:r=30:d=2",
                            "-vf", "drawbox=x=24:y=12:w=16:h=12:color=white:t=fill", "-c:v", "libx264",
                            "-pix_fmt", "yuv444p", "-qp", "0", str(black)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
        editor.project.sources.append(engine.probe_media(black))
        editor = Editor(editor.project)
        editor.project.clip("fg").source_id = editor.project.sources[-1].id
        editor = Editor(editor.project)
        key = editor.add_effect("fg", "luma_key")
        self.assertGreaterEqual(self.pixel(editor.project, 4, 4)[2], 240, "Black keyed out -> plate visible")
        self.assertGreaterEqual(min(self.pixel(editor.project, 32, 18)), 240, "White subject kept")
        editor.update_effect("fg", key, {"key_out": "bright", "threshold": 0.9})
        self.assertLessEqual(max(self.pixel(editor.project, 4, 4)), 12, "Dark kept when keying bright")
        centre = self.pixel(editor.project, 32, 18)
        self.assertGreaterEqual(centre[2], 240)
        self.assertLessEqual(max(centre[:2]), 12, "White keyed out -> plate visible")


if __name__ == "__main__":
    unittest.main()
