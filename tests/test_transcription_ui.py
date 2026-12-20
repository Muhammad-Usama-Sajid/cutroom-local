"""Transcribe Media Offline in the real window: the dialog lists models and languages,
runs whisper as a background job and attaches the cues to the source (one undo), so
transcript search finds the words. Runs only when a model file is available."""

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
from main_window import MainWindow
import transcription

ROOT = Path(__file__).resolve().parent.parent


def local_model():
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    folder = ROOT / "test_media" / "models"
    candidates = sorted(folder.glob("ggml-*.bin")) if folder.is_dir() else []
    candidates = [path for path in candidates if "silero" not in path.name]  # Not the voice-activity model.
    return candidates[0] if candidates else None


@unittest.skipUnless(shutil.which("ffmpeg") and local_model(), "FFmpeg with the whisper filter and a model file needed")
class TranscriptionUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not transcription.has_whisper_filter():
            raise unittest.SkipTest("This FFmpeg has no whisper filter.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_whisper_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "speech.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "flite=text='Hello world. This is a test of the local editor.':voice=slt",
                        "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.fixture)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_whisper_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "speech.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.env = patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": str(local_model())})
        self.env.start()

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

    def wait_idle(self, timeout=180):
        deadline = time.monotonic() + timeout
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(self.window.job, "The transcription job did not finish.")

    def test_dialog_transcribes_the_selected_media_and_search_finds_the_words(self):
        self.window.import_files([self.media])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        source = self.window.editor.project.sources[0]
        self.assertEqual(source.transcript, [])
        seen = {}

        def accept(dialog):
            _dialog, model_combo, language_combo, download_combo, _button = self.window._transcribe_dialog
            seen["models"] = [model_combo.itemText(i) for i in range(model_combo.count())]
            seen["languages"] = [language_combo.itemData(i) for i in range(language_combo.count())]
            seen["downloads"] = [download_combo.itemData(i) for i in range(download_combo.count())]
            language_combo.setCurrentIndex(language_combo.findData("en"))
            return QDialog.DialogCode.Accepted
        history = self.window.editor.history()[1]
        with patch.object(QDialog, "exec", new=accept):
            self.window.transcribe_dialog()
        self.assertTrue(any("ggml" in name for name in seen["models"]), seen)
        self.assertIn("ur", seen["languages"])
        self.assertEqual(seen["downloads"], list(transcription.MODELS))
        self.assertIsNotNone(self.window.job, "Transcription runs as a background job")
        self.wait_idle()
        source = self.window.editor.project.sources[0]
        text = " ".join(line for _start, _end, line in source.transcript).lower()
        self.assertIn("hello", text)
        self.assertEqual(self.window.editor.history()[1], history + 1, "One undo attaches the transcript")
        self.assertIn("Transcribed 1 file", self.window.statusBar().currentMessage())
        matches = self.window.transcript_matches("hello")
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0][0], source.id)
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
