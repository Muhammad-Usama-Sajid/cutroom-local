"""Auto Captions: one step from a talking clip to word-highlighted caption clips - transcribes
(word-timed) when the media has no transcript, reuses an existing transcript otherwise."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import media_engine as engine
import transcription

WORDS = [[100, 400, "Hello"], [400, 700, "world."], [900, 1200, "This"], [1200, 1500, "is"], [1500, 1900, "fine"]]


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class AutoCaptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_autocap_media_")
        cls.fixture = Path(cls.fixtures.name) / "talk.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                        "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(cls.fixture)], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_autocap_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "talk.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.model = self.root / "ggml-fake.bin"
        self.model.write_bytes(b"0" * 2_000_000)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=320, height=180, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.env = patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": str(self.model)})
        self.env.start()
        self.window.import_files([self.media])
        self.wait_idle()
        source_id = self.window.editor.project.sources[0].id
        self.clip_id = self.window.editor.add_clip(source_id, "v1", start_ms=1000, in_ms=0, duration_ms=3000)
        self.window.editor.reset(self.window.editor.project)
        self.window._refresh()
        self.window.timeline.set_selected(self.clip_id)

    def tearDown(self):
        self.env.stop()
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self, timeout=60):
        deadline = time.monotonic() + timeout
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def captions(self):
        project = self.window.editor.project
        clips = [c for c in project.clips if c.id != self.clip_id]
        return [(c, project.source(c.source_id).graphic) for c in sorted(clips, key=lambda c: c.start_ms)]

    def test_transcribes_then_makes_highlighted_captions_then_reuses_the_transcript(self):
        calls = []

        def fake_transcribe(path, model, *, language="auto", cancel_event=None, progress=None, **options):
            calls.append(options)
            return [list(word) for word in WORDS]

        def accept(dialog):
            _dialog, model_combo, language_combo, colour_combo = self.window._auto_captions_dialog
            self.assertGreater(model_combo.count(), 0)
            colour_combo.setCurrentIndex(colour_combo.findData("#7ef29a"))
            return QDialog.DialogCode.Accepted
        history = self.window.editor.history()[1]
        with patch.object(transcription, "has_whisper_filter", return_value=True), \
                patch.object(transcription, "transcribe", side_effect=fake_transcribe), \
                patch.object(QDialog, "exec", new=accept):
            self.window.auto_captions_dialog()
            self.assertIsNotNone(self.window.job, "Transcription runs as a job")
            self.wait_idle()
        self.assertEqual(calls, [{"max_len": 1}])
        captions = self.captions()
        self.assertEqual([g.text for _c, g in captions], ["Hello world.", "This is fine"])
        self.assertEqual([c.start_ms for c, _g in captions], [1100, 1900])
        self.assertEqual(captions[0][1].highlight_color, "#7ef29a")
        self.assertEqual(captions[0][1].highlight_animation, "pop", "Pop is the default word animation")
        self.assertEqual(self.window._auto_captions_animation.currentData(), "pop")
        self.assertEqual(captions[0][1].word_times, [[0, 300], [300, 600]])
        self.assertEqual(captions[1][1].word_times, [[0, 300], [300, 600], [600, 1000]])
        self.assertEqual(self.window.editor.history()[1], history + 2, "Transcript + captions: one undo each")
        self.assertIn("light up", self.window.statusBar().currentMessage())
        # Second run: the transcript exists, so no transcription; a different colour, no highlight.
        self.window.editor.undo()
        self.window._refresh()
        self.window.timeline.set_selected(self.clip_id)

        def accept_again(dialog):
            _dialog, model_combo, _language_combo, colour_combo = self.window._auto_captions_dialog
            self.assertEqual(model_combo.count(), 0, "No model chooser when the transcript exists")
            colour_combo.setCurrentIndex(colour_combo.findData(""))
            return QDialog.DialogCode.Accepted
        with patch.object(transcription, "transcribe", side_effect=AssertionError("must not transcribe again")), \
                patch.object(QDialog, "exec", new=accept_again):
            self.window.auto_captions_dialog()
        self.assertIsNone(self.window.job)
        captions = self.captions()
        self.assertEqual(len(captions), 2)
        self.assertEqual(captions[0][1].highlight_color, "")
        self.assertEqual(captions[0][1].highlight_animation, "", "No colour: no animation either")
        self.assertEqual(captions[0][1].word_times, [[0, 300], [300, 600]], "Word timings still travel")
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
