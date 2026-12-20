"""Clean Up Speech and Captions from Transcript in the real window (no whisper needed:
candidates are injected so the review flow is deterministic)."""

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


class SpeechCleanupUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_cleanup_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "talk.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=4",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_cleanup_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "talk.mp4"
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
        self.wait_idle()
        source_id = self.window.editor.project.sources[0].id
        self.clip_id = self.window.editor.add_clip(source_id, "v1", start_ms=1000, in_ms=0, duration_ms=4000)
        self.window.editor.reset(self.window.editor.project)
        self.window._refresh()
        self.window.timeline.set_selected(self.clip_id)
        # A fake model file so the dialog opens without a real download.
        folder = self.root / "appdata" / "models" / "whisper"
        folder.mkdir(parents=True)
        (folder / "ggml-base.bin").write_bytes(b"\0" * 2_000_000)

    def tearDown(self):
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

    def wait_idle(self):
        deadline = time.monotonic() + 60
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def test_review_removes_only_ticked_candidates_in_one_undo(self):
        candidates = [(1500, 1700, "filler", "um"), (2000, 2600, "repeat", "i want to"), (3300, 3500, "noise", "")]
        seen = {}

        def accept(dialog):
            if dialog.windowTitle().startswith("Clean Up Speech (review first)"):
                _d, model_combo, language_combo, extra = self.window._cleanup_options_dialog
                seen["model"] = model_combo.currentData()
                language_combo.setCurrentIndex(language_combo.findData("ur"))
                extra.setText("basically, یعنی")
                return QDialog.DialogCode.Accepted
            _d, listing = self.window._cleanup_dialog
            seen["rows"] = [(listing.item(i).text(), listing.item(i).checkState()) for i in range(listing.count())]
            listing.item(1).setCheckState(Qt.CheckState.Unchecked)  # Keep the restart this time.
            return QDialog.DialogCode.Accepted
        calls = {}

        def fake_find(project, clip_id, model, *, language, extra_fillers, cancel_event=None, progress=None):
            calls.update(model=model, language=language, extra=list(extra_fillers), clip=clip_id)
            progress(100)
            return candidates
        history = self.window.editor.history()[1]
        with patch("speech_cleanup.find_candidates", new=fake_find), patch.object(QDialog, "exec", new=accept), \
                patch("transcription.has_whisper_filter", return_value=True):
            self.window.speech_cleanup_dialog()
            self.wait_idle()
        self.assertTrue(seen["model"].endswith("ggml-base.bin"))
        self.assertEqual((calls["language"], calls["extra"], calls["clip"]), ("ur", ["basically", "یعنی"], self.clip_id))
        self.assertEqual([state for _text, state in seen["rows"]],
                         [Qt.CheckState.Checked, Qt.CheckState.Checked, Qt.CheckState.Unchecked])
        self.assertIn("Filler: um", seen["rows"][0][0])
        self.assertIn("Noise burst", seen["rows"][2][0])
        total = sum(clip.duration_ms for clip in self.window.editor.project.clips)
        self.assertEqual(total, 4000 - 200, "Only the ticked 200 ms filler was removed (the clip is split around it)")
        self.assertEqual(self.window.editor.project.duration_ms, 1000 + 3800)
        self.assertEqual(self.window.editor.history()[1], history + 1)
        self.assertIn("Removed 1 range", self.window.statusBar().currentMessage())
        self.window.editor.undo()
        self.window._refresh()
        self.assertEqual([clip.duration_ms for clip in self.window.editor.project.clips], [4000])
        self.window._error.assert_not_called()

    def test_fillers_heard_with_no_word_start_ticked(self):
        # The owner's decision 62 (14 November): a filler heard starts ticked (it started unticked before); a
        # rejected dialog still removes nothing.
        seen = {}

        def look(dialog):
            _d, listing = self.window._cleanup_dialog
            seen["rows"] = [(listing.item(i).text(), listing.item(i).checkState()) for i in range(listing.count())]
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, "exec", new=look):
            self.window._review_cleanup([(1500, 1700, "filler", "um"), (2400, 2700, "voiced", "")],
                                        self.window.editor.revision)
        self.assertEqual([state for _text, state in seen["rows"]], [Qt.CheckState.Checked, Qt.CheckState.Checked],
                         "A sound heard with no word starts ticked; the person unticks what to keep")
        self.assertIn("Filler heard", seen["rows"][1][0])
        self.assertEqual(sum(clip.duration_ms for clip in self.window.editor.project.clips), 4000, "Nothing removed")

    def test_captions_from_transcript_make_caption_clips(self):
        source_id = self.window.editor.project.sources[0].id
        self.window._edit(lambda: self.window.editor.set_source_transcript(
            source_id, [[0, 1500, "Salaam"], [1500, 3000, "Dunya"], [3500, 3900, "End"]]))
        self.window.timeline.set_selected(self.clip_id)
        before = len(self.window.editor.project.clips)
        history = self.window.editor.history()[1]
        self.window.captions_from_transcript()
        project = self.window.editor.project
        captions = [clip for clip in project.clips if project.track(clip.track_id).name.casefold().startswith("caption")]
        self.assertEqual(len(captions), 3)
        self.assertEqual(sorted(clip.start_ms for clip in captions), [1000, 2500, 4500], "Timeline positions follow the clip")
        texts = sorted(project.source(clip.source_id).graphic.text for clip in captions)
        self.assertEqual(texts, ["Dunya", "End", "Salaam"])
        self.assertEqual(len(project.clips), before + 3)
        self.assertEqual(self.window.editor.history()[1], history + 1)
        self.assertIn("caption clips created", self.window.statusBar().currentMessage())
        self.window.timeline.set_selected(None)
        self.window.captions_from_transcript()  # No selection: nothing happens.
        self.assertEqual(len(self.window.editor.project.clips), before + 3)


if __name__ == "__main__":
    unittest.main()
