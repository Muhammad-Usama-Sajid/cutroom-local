"""The Transcribe dialog's Draft / Accurate choice (owner's decision R04) and the speech finder button.

Choosing a quality picks its pinned model: one already on this PC is selected; one that is not is chosen in "Get a
model" with a sentence saying it must be downloaded - nothing downloads by itself. Someone who has a speech model
from before the speech finder (the voice-activity model) existed sees a button that fetches it; with the finder
beside the model the button is hidden. No whisper run is needed: the dialog is inspected and cancelled.
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from main_window import MainWindow
import transcription

FAKE_SIZE = 2_000_000  # A stand-in model file: the pinned size is patched to this, as in tests/test_model_pins.


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class TranscribeModeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not transcription.has_whisper_filter():
            raise unittest.SkipTest("This FFmpeg has no whisper filter, so the dialog does not open.")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_transcribe_modes_",
                                                     ignore_cleanup_errors=True)  # A held tone.wav at the end
        root = Path(self.temporary.name)
        media = root / "tone.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1",
                        str(media)], check=True, capture_output=True, timeout=60, **engine._process_options())
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        os.environ.pop("CUTROOM_WHISPER_MODEL", None)
        os.environ.pop("CUTROOM_WHISPER_VAD", None)
        self.window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.window.import_files([media])
        self._wait_idle()
        self.models = transcription.model_dir(self.window.data_dir)
        self.models.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            self._wait_idle()
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.env.stop()
        self.temporary.cleanup()

    def _wait_idle(self):
        from PySide6.QtTest import QTest
        for _ in range(3000):
            if not self.window.job:
                break
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()

    def _open(self, inspect):
        """Open the dialog on the imported media, let ``inspect`` look at it, then cancel."""
        source_id = self.window.editor.project.sources[0].id

        def run(_dialog):
            inspect()
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, "exec", new=run):
            self.window.transcribe_dialog([source_id])

    def test_accurate_without_its_model_is_chosen_for_download_and_nothing_downloads(self):
        seen = {}

        def inspect():
            modes, note, _vad = self.window._transcribe_modes
            _dialog, model_combo, _language, download_combo, _button = self.window._transcribe_dialog
            seen["modes"] = [modes.itemData(i) for i in range(modes.count())]
            modes.setCurrentIndex(modes.findData("accurate"))
            seen["download"] = download_combo.currentData()
            seen["note"] = note.text()
            seen["job"] = self.window.job
        self._open(inspect)
        self.assertEqual(seen["modes"], ["", "draft", "accurate"], "Choosing a model by hand stays possible")
        self.assertEqual(seen["download"], transcription.MODES["accurate"])
        self.assertIn("not on this PC yet", seen["note"])
        self.assertIn("Nothing is downloaded until you press it", seen["note"])
        self.assertIsNone(seen["job"], "Choosing a quality starts no download")
        self.window._error.assert_not_called()

    def test_draft_with_its_model_on_this_pc_selects_it(self):
        small = self.models / transcription.MODELS["small"][0]
        small.write_bytes(b"s" * FAKE_SIZE)
        # The list shows the best model first (17 Nov 2026: name order put "base", the weakest, first).
        other = self.models / "ggml-medium.bin"
        other.write_bytes(b"m" * FAKE_SIZE)
        seen = {}

        def inspect():
            modes, note, _vad = self.window._transcribe_modes
            model_combo = self.window._transcribe_dialog[1]
            seen["before"] = model_combo.currentData()
            modes.setCurrentIndex(modes.findData("draft"))
            seen["after"] = model_combo.currentData()
            seen["note"] = note.text()
        with patch.dict(transcription.MODEL_FILES, {small.name: (FAKE_SIZE, "0" * 64)}):
            self._open(inspect)
        self.assertEqual(seen["before"], str(other), "The first model in the list before a quality is chosen")
        self.assertEqual(seen["after"], str(small))
        self.assertIn("already on this PC", seen["note"])

    def test_the_dialog_opens_on_accurate_when_its_model_is_on_this_pc(self):
        """The owner (17 Nov 2026): "install the best one for me and my PC" - turbo is installed; the dialog starts on
        Accurate with it, not on "Choose a model myself"."""
        turbo = self.models / transcription.MODELS[transcription.MODES["accurate"]][0]
        turbo.write_bytes(b"t" * FAKE_SIZE)
        (self.models / "ggml-base.bin").write_bytes(b"b" * FAKE_SIZE)
        seen = {}

        def inspect():
            modes, note, _vad = self.window._transcribe_modes
            seen["mode"] = modes.currentData()
            seen["model"] = self.window._transcribe_dialog[1].currentData()
            seen["note"] = note.text()
        with patch.dict(transcription.MODEL_FILES, {turbo.name: (FAKE_SIZE, "0" * 64)}):
            self._open(inspect)
        self.assertEqual(seen["mode"], "accurate")
        self.assertEqual(seen["model"], str(turbo))
        self.assertIn("already on this PC", seen["note"])

    def test_the_speech_finder_button_shows_only_when_the_finder_is_missing(self):
        (self.models / "ggml-base.bin").write_bytes(b"b" * FAKE_SIZE)
        seen = {}
        self._open(lambda: seen.setdefault("without", self.window._transcribe_modes[2].isVisibleTo(
            self.window._transcribe_dialog[0])))
        (self.models / transcription.VAD_FILE).write_bytes(b"v" * transcription.VAD_SIZE)
        self._open(lambda: seen.setdefault("with", self.window._transcribe_modes[2].isVisibleTo(
            self.window._transcribe_dialog[0])))
        self.assertEqual(seen, {"without": True, "with": False})


if __name__ == "__main__":
    unittest.main()
