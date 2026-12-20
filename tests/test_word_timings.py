"""Per-word transcript timings: whisper's one-word cues grouped into caption-length lines,
stored on the source (schema 11), carried into caption clips as word windows, and chosen in
the Transcribe dialog (one pass with max_len=1)."""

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
from motion_templates import default_caption, insert_captions
from project import SCHEMA_VERSION, Editor, Project, Source
import transcription

WORDS = [[100, 400, "Hello"], [400, 700, "world."], [900, 1200, "This"], [1200, 1500, "is"], [1500, 1900, "fine"],
         [3000, 3300, "After"], [3300, 3600, "a"], [3600, 4000, "pause"]]


class WordGroupingTests(unittest.TestCase):
    def test_lines_break_at_sentences_pauses_and_length(self):
        cues = transcription.group_words(WORDS)
        self.assertEqual(cues, [[100, 700, "Hello world."], [900, 1900, "This is fine"], [3000, 4000, "After a pause"]])
        long = [[i * 300, i * 300 + 250, "wordy"] for i in range(10)]
        lines = transcription.group_words(long, max_chars=20)
        self.assertEqual([len(cue[2]) <= 20 for cue in lines], [True] * len(lines))
        self.assertEqual(" ".join(cue[2] for cue in lines).split(), ["wordy"] * 10)
        self.assertEqual(transcription.group_words([]), [])
        self.assertEqual(transcription.group_words([[0, 500, "  "], [500, 900, "ok"]]), [[500, 900, "ok"]])

    def test_source_keeps_word_timings_and_captions_get_windows(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 11, "Schema 11 introduced transcript_words")
        project = Project.new()
        project.sources = [Source("s", "talk.mp4", "talk", "Video", 5000, True, True, 64, 36, 30)]
        editor = Editor(project)
        editor.set_source_transcript("s", transcription.group_words(WORDS), WORDS)
        source = editor.project.source("s")
        self.assertEqual(len(source.transcript), 3)
        self.assertEqual(source.transcript_words[0], [100, 400, "Hello"])
        reloaded = Project.from_dict(editor.project.to_dict())
        self.assertEqual(reloaded.source("s").transcript_words, source.transcript_words)
        old = editor.project.to_dict()
        old["schema_version"] = 10
        for record in old["sources"]:
            record.pop("transcript_words")
        self.assertEqual(Project.from_dict(old).source("s").transcript_words, [])
        editor.set_source_transcript("s", [[0, 1000, "plain"]])
        self.assertEqual(editor.project.source("s").transcript_words, [], "A transcript without words drops stale ones")
        broken = Project.from_dict(project.to_dict())
        broken.source("s").transcript_words = [[0, 100]]
        with self.assertRaises(ValueError):
            broken.validate()
        # Caption clips: a cue with per-word timeline times gets graphic-time word windows.
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        payload = default_caption(project)
        created = insert_captions(project, payload, [(1000, 1600, "Hello world.", [(1100, 1400, "Hello"), (1400, 1700, "world.")]),
                                                      (2000, 2500, "no words"), (3000, 3500, "count off", [(3000, 3100, "x")])])
        graphics = [project.source(project.clip(i).source_id).graphic for i in created]
        self.assertEqual(graphics[0].word_times, [[100, 400], [400, 600]], "Clamped to the cue, relative to its start")
        self.assertEqual(graphics[1].word_times, [])
        self.assertEqual(graphics[2].word_times, [], "A mismatching word count leaves the even split")
        project.validate()


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class WordTimingWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_words_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "talk.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                        "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(cls.fixture)], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_words_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "talk.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.model = self.root / "ggml-fake.bin"
        self.model.write_bytes(b"0" * 2_000_000)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.env = patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": str(self.model)})
        self.env.start()
        self.window.import_files([self.media])
        self.wait_idle()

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

    def test_dialog_runs_one_word_timed_pass_and_captions_carry_the_words(self):
        calls = []

        def fake_transcribe(path, model, *, language="auto", cancel_event=None, progress=None, **options):
            calls.append(options)
            return [list(word) for word in WORDS] if options.get("max_len") == 1 else [[0, 1900, "Hello world. This is fine"]]
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        with patch.object(transcription, "has_whisper_filter", return_value=True), \
                patch.object(transcription, "transcribe", side_effect=fake_transcribe), \
                patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
            self.assertIsNone(getattr(self.window, "_transcribe_words_box", None))
            self.window.transcribe_dialog()
            self.assertTrue(self.window._transcribe_words_box.isChecked(), "Word timing is the default")
            self.wait_idle()
        self.assertEqual(calls, [{"max_len": 1}])
        source = self.window.editor.project.sources[0]
        self.assertEqual([cue[2] for cue in source.transcript], ["Hello world.", "This is fine", "After a pause"])
        self.assertEqual(len(source.transcript_words), 8)
        self.assertIn("word timings", self.window.statusBar().currentMessage())
        # Captions from this transcript carry the word windows.
        editor = self.window.editor
        clip_id = editor.add_clip(source.id, "v1", start_ms=500, in_ms=0, duration_ms=4500)
        editor.reset(editor.project)
        self.window._refresh()
        self.window.timeline.set_selected(clip_id)
        self.window.captions_from_transcript()
        self.app.processEvents()
        captions = [c for c in editor.project.clips if c.id != clip_id]
        self.assertEqual(len(captions), 3)
        first = editor.project.source(captions[0].source_id).graphic
        self.assertEqual(first.text, "Hello world.")
        self.assertEqual(first.word_times, [[0, 300], [300, 600]])
        self.assertIn("word timings", self.window.statusBar().currentMessage())
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
