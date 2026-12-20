"""Freeze frame: exact frame extracted, inserted as a hold, ripples, one undo."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Clip, Editor, Project
from three_point import extract_frame, frame_source_time


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class FreezeFrameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-freeze-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "red-blue.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2",
                        "-f", "lavfi", "-i", "color=c=blue:s=64x36:r=30:d=2", "-filter_complex",
                        "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(cls.source)], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.source)]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("c", project.sources[0].id, track, 0, 0, 4000)]
        return Editor(project)

    def color(self, project, position):
        pixel = QImage(str(engine.render_frame(project, position, self.root / f"f{time.time_ns()}.png"))).pixelColor(32, 18)
        return "blue" if pixel.blue() > 200 and pixel.red() < 60 else "red" if pixel.red() > 200 else str(pixel.getRgb())

    def test_freeze_inserts_exact_frame_hold_and_undo(self):
        editor = self.editor()
        clip = editor.project.clip("c")
        self.assertEqual(frame_source_time(clip, 3000), 3000)
        still = extract_frame(self.source, frame_source_time(clip, 3000), self.root / "frames" / "f.png")
        with self.assertRaises(ValueError):
            extract_frame(self.source, 3000, still)  # Never overwrites.
        image = engine.probe_media(still, "Image")
        before = editor.project.to_dict()
        depth = len(editor._undo)
        hold = editor.freeze_frame("c", 3000, image, 2000)
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertEqual(editor.project.duration_ms, 6000)
        self.assertEqual(editor.project.clip(hold).start_ms, 3000)
        self.assertEqual(self.color(editor.project, 3500), "blue")        # The hold.
        self.assertEqual(self.color(editor.project, 1000), "red")         # Before.
        moved = next(c for c in editor.project.clips if c.start_ms == 5000)
        self.assertEqual(moved.in_ms, 3000, "Material after the playhead continues after the hold")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before, "Undo removes the hold and the still source")

    def test_speed_aware_source_time_and_validation(self):
        editor = self.editor()
        editor.set_clip_speed("c", 2.0)
        self.assertEqual(frame_source_time(editor.project.clip("c"), 500), 1000)
        image = engine.probe_media(extract_frame(self.source, 1000, self.root / "frames" / "g.png"), "Image")
        with self.assertRaises(ValueError):
            editor.freeze_frame("c", 9000, image, 2000)  # Playhead outside the clip.


if __name__ == "__main__":
    unittest.main()
