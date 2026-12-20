"""Sync by timecode: NDF/DF conversion maths, probing camera timecode, placement, refusals,
window action."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog

import media_engine as engine
from project import Clip, Editor, Project
from timecode_sync import source_timecode, sync_start_by_timecode, timecode_to_ms


def make(path, timecode=None, rate="30"):
    extra = ["-timecode", timecode] if timecode else []
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s=32x18:r={rate}:d=4",
                    *extra, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
                   check=True, capture_output=True, timeout=60, **engine._process_options())


class TimecodeMathTests(unittest.TestCase):
    def test_conversion(self):
        self.assertEqual(timecode_to_ms("00:00:01:15", 30), 1500)
        self.assertEqual(timecode_to_ms("01:00:00:00", 25), 3_600_000)
        # 29.97 drop-frame: 00:01:00;02 is frame 1800 -> 1800 * 1001 / 30 ms.
        self.assertEqual(timecode_to_ms("00:01:00;02", "30000/1001"), round(1800 * 1001 / 30))
        # One hour of drop-frame is (almost exactly) one real hour; non-drop at 29.97 runs 3.6 s long.
        self.assertLessEqual(abs(timecode_to_ms("01:00:00;00", "30000/1001") - 3_600_000), 4)
        self.assertEqual(timecode_to_ms("01:00:00:00", "30000/1001"), round(108_000 * 1001 / 30))
        for bad in ("1:2:3", "00:61:00:00", "00:00:00:30"):
            with self.assertRaises(ValueError):
                timecode_to_ms(bad, 30)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class TimecodeSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-timecode-")
        cls.root = Path(cls.directory.name)
        make(cls.root / "a.mp4", "10:00:00:00")
        make(cls.root / "b.mp4", "10:00:01:15")
        make(cls.root / "none.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, target="b.mp4"):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / "a.mp4"), engine.probe_media(self.root / target)]
        project.clips = [Clip("A", project.sources[0].id, "v1", 0, 0, 4000),
                         Clip("B", project.sources[1].id, "v2", 9000, 0, 4000)]
        return Editor(project)

    def test_probe_and_place(self):
        self.assertEqual(source_timecode(self.root / "a.mp4"), "10:00:00:00")
        self.assertIsNone(source_timecode(self.root / "none.mp4"))
        editor = self.editor()
        self.assertEqual(sync_start_by_timecode(editor.project, "A", "B"), 1500, "B started 1.5 s later")
        editor.project.clip("A").in_ms, editor.project.clip("A").start_ms = 500, 2000
        editor.project.clip("A").duration_ms = 3500
        self.assertEqual(sync_start_by_timecode(editor.project, "A", "B"), 3000)
        with self.assertRaisesRegex(ValueError, "no timecode"):
            sync_start_by_timecode(self.editor("none.mp4").project, "A", "B")
        with self.assertRaises(ValueError):
            sync_start_by_timecode(editor.project, "A", "A")

    def test_window_action(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QInputDialog)["getItem"]  # As stored: put back unchanged
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("B")
            QInputDialog.getItem = staticmethod(lambda _p, _t, _l, names, *a, **k: (names[0], True))
            window.sync_by_timecode_dialog()
            self.assertEqual(window.editor.project.clip("B").start_ms, 1500)
        finally:
            QInputDialog.getItem = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
