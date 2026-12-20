"""Live playback in the real MainWindow (owner report, 5 Nov 2026).

After an edit, Play must stream the sequence at once with the edit visible:
no "preparing preview" job, no prepared file. Adding media or a title puts
the monitor in timeline mode immediately. Pause returns to the exact paused
frame at the position reached; Space toggles; edits while playing continue
from the current position."""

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
from PySide6.QtWidgets import QApplication, QMessageBox

from effects import Graphic
from main_window import MainWindow


class LivePlaybackUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_live_play_media_")
        cls.fixture = Path(cls.fixtures.name) / "moving-pattern.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10:duration=3",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
             "-c:v", "libx264", "-threads", "1", "-crf", "12", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.fixture)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_live_play_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "pattern.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.window._error = Mock()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            self.pump(lambda: self.window.job is None, 30)
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def pump(self, condition, timeout=30):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.004)
        self.app.processEvents()
        return condition()

    def wait_live(self):
        preview = self.window.live_preview
        self.assertTrue(self.pump(lambda: not (preview.job or preview.pending is not None or preview.timer.isActive())),
                        "The paused-frame worker did not finish.")

    def add_clip(self):
        self.window.import_files([self.media])
        self.pump(lambda: self.window.job is None)
        self.window._error.assert_not_called()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        return self.window.editor.project.clips[0].id

    def test_adding_media_and_titles_shows_the_sequence_without_preparing(self):
        self.assertEqual(self.window._mode, "source")
        clip_id = self.add_clip()
        self.assertEqual(self.window._mode, "timeline", "Adding a clip puts the monitor on the sequence")
        self.wait_live()
        self.assertFalse(self.window.preview.canvas.image.isNull())
        self.assertIsNone(self.window.job, "No playback was prepared")
        with patch("main_window.prepare_range", side_effect=RuntimeError("prepared a file")) as prepared:
            self.window._edit(lambda: self.window.editor.add_graphic(
                Graphic(text="HELLO", x=10, y=10, width=140, height=60, font_size=40), "v2", 0, 2000))
            self.wait_live()
            prepared.assert_not_called()
            self.assertIn("Paused frame", self.window.statusBar().currentMessage())
        self.assertEqual(len(self.window.editor.project.clips), 2)
        self.assertEqual(self.window.editor.project.clip(clip_id).start_ms, 0)

    def test_play_streams_live_after_an_edit_and_pause_returns_the_paused_frame(self):
        clip_id = self.add_clip()
        self.wait_live()
        self.window.timeline.set_selected(clip_id)
        self.assertTrue(self.window._edit(lambda: self.window.editor.add_effect(clip_id, "color")))
        effect_id = self.window.editor.project.clip(clip_id).effects[-1].id
        self.window._edit(lambda: self.window.editor.update_effect(clip_id, effect_id, {"saturation": 2.0}))
        self.wait_live()
        positions = []
        self.window.live_playback.frameReady.connect(lambda _image, position: positions.append(position))
        with patch("main_window.prepare_range", side_effect=RuntimeError("prepared a file")) as prepared:
            QTest.mouseClick(self.window.preview.play_button, Qt.MouseButton.LeftButton)
            self.assertTrue(self.window.live_playback.playing)
            self.assertEqual(self.window.preview.play_button.text(), "Pause")
            self.assertEqual(self.window.timeline_button.text(), "Pause Timeline")
            self.assertIsNone(self.window.job)
            self.assertTrue(self.pump(lambda: len(positions) >= 3), "No live pictures arrived")
            prepared.assert_not_called()
            self.assertIn("Live", self.window.preview.canvas._badge[0])
            self.assertEqual(self.window._playhead_ms, positions[-1], "The playhead follows playback")
            self.assertEqual(self.window.timeline._playhead, positions[-1])
            # An edit while playing continues from here with the change applied.
            count = len(positions)
            self.window._edit(lambda: self.window.editor.update_effect(clip_id, effect_id, {"saturation": 0.0}))
            self.assertTrue(self.window.live_playback.playing)
            self.assertTrue(self.pump(lambda: len(positions) >= count + 3))
            self.assertGreaterEqual(positions[count], positions[count - 1], "Playback continues, never jumps back")
            QTest.mouseClick(self.window.preview.play_button, Qt.MouseButton.LeftButton)
            self.assertFalse(self.window.live_playback.playing)
            self.assertEqual(self.window.preview.play_button.text(), "Play")
            self.assertEqual(self.window._playhead_ms, positions[-1], "Paused where the picture stopped")
            self.wait_live()
            self.assertIn("Paused frame", self.window.preview.canvas._badge[0])
            prepared.assert_not_called()
        self.assertGreater(self.window._playhead_ms, 0)

    def test_space_and_play_timeline_toggle_live_playback_to_the_end(self):
        self.add_clip()
        self.wait_live()
        self.window._seek_timeline(2500)
        self.wait_live()
        self.window.timeline.setFocus()
        QTest.keyClick(self.window.timeline, Qt.Key.Key_Space)
        self.assertTrue(self.window.live_playback.playing, "Space plays")
        QTest.keyClick(self.window.timeline, Qt.Key.Key_Space)
        self.assertFalse(self.window.live_playback.playing, "Space pauses")
        self.wait_live()
        QTest.mouseClick(self.window.timeline_button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.window.live_playback.playing)
        self.assertTrue(self.pump(lambda: not self.window.live_playback.playing, 40), "Playback did not run out")
        self.assertEqual(self.window._playhead_ms, self.window.editor.project.duration_ms)
        self.assertIn("end", self.window.statusBar().currentMessage().lower())
        self.wait_live()
        # Play again from the end: starts over from the beginning.
        QTest.mouseClick(self.window.timeline_button, Qt.MouseButton.LeftButton)
        self.assertTrue(self.window.live_playback.playing)
        self.assertEqual(self.window.live_playback.position_ms, 0)
        self.window.live_playback.pause()


if __name__ == "__main__":
    unittest.main()
