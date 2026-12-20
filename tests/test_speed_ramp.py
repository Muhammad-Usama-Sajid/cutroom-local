"""Stepped speed ramp: equal source parts, speeds stepping start->end, packed end to end; the
paused render shows the right source moment; one undo; refusals; window dialog."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class SpeedRampTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-ramp-")
        cls.root = Path(cls.directory.name)
        # Red level = 80 x source seconds (0..240 over 3 s), so a frame tells its source time.
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=32x18:r=30:d=3",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                        "-vf", "format=gbrp,geq=r='clip(80*T,0,255)':g='0':b='0'", "-c:v", "libx264",
                        "-pix_fmt", "yuv444p", "-qp", "0", "-c:a", "aac", "-shortest", str(cls.root / "clock.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / "clock.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 3000)]
        return Editor(project)

    def red(self, project, at):
        image = QImage(str(engine.render_frame(project, at, self.root / f"r{os.urandom(4).hex()}.png")))
        return image.pixelColor(16, 9).red()

    def test_ramp_pieces_timing_and_rendered_source_time(self):
        editor = self.editor()
        before = editor.project.to_dict()
        depth = len(editor._undo)
        pieces = editor.speed_ramp("c", 1.0, 3.0, 3)
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        clips = [editor.project.clip(p) for p in pieces]
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms, c.speed) for c in clips],
                         [(0, 0, 1000, 1.0), (1000, 1000, 500, 2.0), (1500, 2000, 333, 3.0)])
        for at, source_ms in ((500, 500), (1250, 1500), (1600, 2300)):
            self.assertLessEqual(abs(self.red(editor.project, at) - 80 * source_ms / 1000), 9, (at, source_ms))
        output = engine.render_project(editor.project, self.root / "ramp.mp4", quality="High")
        duration = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                         "csv=p=0", str(output)], check=True, capture_output=True, text=True,
                                        timeout=60, **engine._process_options()).stdout)
        self.assertAlmostEqual(duration, 1.833, delta=0.06, msg="Timeline shortened by the faster parts")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_refusals_leave_the_project_unchanged(self):
        editor = self.editor()
        editor.project.clips[0].duration_ms = 2000
        editor.project.clips.append(Clip("next", editor.project.sources[0].id, "v1", 2000, 0, 500))
        before = editor.project.to_dict()
        with self.assertRaises(ValueError):
            editor.speed_ramp("c", 1.0, 0.5, 4)  # Longer: would overlap the next clip.
        for bad in ((1.0, 5.0, 3), (1.0, 2.0, 1), (1.0, 2.0, 30)):
            with self.assertRaises(ValueError):
                editor.speed_ramp("c", *bad)
        self.assertEqual(editor.project.to_dict(), before)

    def test_window_dialog_defaults(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = QDialog.exec
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("c")
            QDialog.exec = lambda dialog: QDialog.DialogCode.Accepted
            window.speed_ramp_dialog()
            speeds = sorted({c.speed for c in window.editor.project.clips})
            self.assertEqual(len(window.editor.project.clips), 6)
            self.assertEqual((speeds[0], speeds[-1]), (1.0, 3.0))
        finally:
            QDialog.exec = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
