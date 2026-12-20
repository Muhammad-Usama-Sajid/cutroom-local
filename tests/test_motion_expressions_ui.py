"""Generate Motion in Picture and Motion: wiggle / bounce / repeat write ordinary keyframes
on the shown property through the editor (one undo each)."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from main_window import MainWindow


class GenerateMotionUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_motion_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=2",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_motion_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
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
        self.clip_id = self.window.editor.add_clip(source_id, "v1", start_ms=1000, in_ms=0, duration_ms=2000)
        self.window.editor.reset(self.window.editor.project)
        self.window._refresh()
        self.window.timeline.set_selected(self.clip_id)
        self.window._edit(lambda: self.window.editor.add_effect(self.clip_id, "transform"))
        self.panel = self.window.effects_panel
        self.panel.stack.setCurrentRow(0)
        self.app.processEvents()
        self.effect_id = self.window.editor.project.clip(self.clip_id).effects[0].id

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def keys(self, name):
        return self.window.editor.project.clip(self.clip_id).effects[0].keyframes.get(name, [])

    def generate(self, setup):
        def accept(dialog):
            setup(self.panel._motion_dialog)
            return QDialog.DialogCode.Accepted
        with patch.object(QDialog, "exec", new=accept):
            self.panel.generate_motion()
        self.app.processEvents()

    def test_wiggle_bounce_and_repeat_write_keys_with_one_undo_each(self):
        self.panel.key_param.setCurrentIndex(self.panel.key_param.findData("x"))
        history = self.window.editor.history()[1]

        def wiggle(widgets):
            widgets["kind"].setCurrentIndex(0)
            widgets["amplitude"].setValue(30)
            widgets["frequency"].setValue(3)
        self.generate(wiggle)
        keys = self.keys("x")
        self.assertEqual(len(keys), 21, "A key per frame over the 2 s clip, inclusive")
        self.assertEqual((keys[0].time_ms, keys[-1].time_ms), (0, 2000))
        self.assertTrue(all(-30.5 <= key.value <= 30.5 for key in keys))
        self.assertGreater(max(key.value for key in keys) - min(key.value for key in keys), 10)
        self.assertEqual(self.window.editor.history()[1], history + 1)
        # Bounce on y from the playhead: keys start at the playhead's clip time.
        self.panel.key_param.setCurrentIndex(self.panel.key_param.findData("y"))
        self.window._seek_timeline(1500)
        self.app.processEvents()

        def bounce(widgets):
            widgets["kind"].setCurrentIndex(1)
            widgets["span"].setCurrentIndex(1)
            widgets["drop"].setValue(-100)
            widgets["bounces"].setValue(2)
        self.generate(bounce)
        keys = self.keys("y")
        self.assertEqual((keys[0].time_ms, keys[0].value), (500, -100.0))
        self.assertEqual((keys[-1].time_ms, keys[-1].value), (2000, 0.0))
        self.assertEqual(self.window.editor.history()[1], history + 2)
        # Repeat the x wiggle twice more (ping-pong): the span triples.
        self.panel.key_param.setCurrentIndex(self.panel.key_param.findData("x"))

        def repeat(widgets):
            widgets["kind"].setCurrentIndex(2)
            widgets["times"].setValue(2)
            widgets["pingpong"].setChecked(True)
        self.generate(repeat)
        keys = self.keys("x")
        self.assertEqual(keys[-1].time_ms, 6000)
        self.assertEqual(len(keys), 61)
        self.assertEqual(self.window.editor.history()[1], history + 3)
        self.window.editor.undo()
        self.window._refresh()
        self.assertEqual(self.keys("x")[-1].time_ms, 2000)
        self.assertEqual(self.panel.feedback_label.text(), "")
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
