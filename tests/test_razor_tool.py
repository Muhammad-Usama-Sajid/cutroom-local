"""Razor tool (C) / Selection tool (V): clicking a clip in razor mode splits it at the
clicked frame (one undo) without changing the selection; V returns to selecting."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow


class RazorToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_razor_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=3",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_razor_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1300, 860)
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.window.import_files([self.media])
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        source_id = self.window.editor.project.sources[0].id
        self.clip_id = self.window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        self.window.editor.reset(self.window.editor.project)
        self.window._refresh()
        self.window.timeline.set_zoom(100)
        self.timeline = self.window.timeline

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def test_razor_splits_at_the_clicked_frame_and_v_returns_to_selection(self):
        timeline = self.timeline
        self.assertEqual(timeline.tool, "select")
        timeline.setFocus()
        QTest.keyClick(timeline, Qt.Key.Key_C)
        self.app.processEvents()
        self.assertEqual(timeline.tool, "razor")
        self.assertTrue(self.window.razor_button.isChecked())
        timeline.set_selected(None)
        history = self.window.editor.history()[1]
        point = QPoint(round(timeline._x_for_time(1540)), timeline.RULER_HEIGHT + 30)
        QTest.mouseClick(timeline.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        clips = sorted(self.window.editor.project.clips, key=lambda clip: clip.start_ms)
        self.assertEqual([(clip.start_ms, clip.duration_ms) for clip in clips], [(0, 1500), (1500, 1500)],
                         "Split at the nearest frame (1.5 s at 10 fps)")
        self.assertEqual(self.window.editor.history()[1], history + 1)
        self.assertEqual(timeline.selected_ids, [], "The razor does not select")
        # Still razor: a second cut on the right piece.
        point = QPoint(round(timeline._x_for_time(2210)), timeline.RULER_HEIGHT + 30)
        QTest.mouseClick(timeline.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertEqual(len(self.window.editor.project.clips), 3)
        QTest.keyClick(timeline, Qt.Key.Key_V)
        self.app.processEvents()
        self.assertEqual(timeline.tool, "select")
        self.assertTrue(self.window.select_button.isChecked())
        self.window.razor_button.click()
        self.assertEqual(timeline.tool, "razor")
        self.window.select_button.click()
        self.assertEqual(timeline.tool, "select")
        QTest.mouseClick(timeline.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertEqual(len(self.window.editor.project.clips), 3, "Selection tool: a click selects, never cuts")
        self.assertEqual(len(timeline.selected_ids), 1)
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
