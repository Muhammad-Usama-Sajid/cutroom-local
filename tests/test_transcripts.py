"""Transcript-linked selects: attach SRT to a source, search, insert the lines."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from project import Editor, Project, Source

SRT = """1
00:00:01,000 --> 00:00:03,000
Welcome to the interview

2
00:00:05,000 --> 00:00:07,500
سلام، آج ہم بات کریں گے

3
00:00:09,000 --> 00:00:11,000
The interview ends here

4
00:10:00,000 --> 00:10:05,000
Past the end of the media
"""


class TranscriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_attach_search_insert_and_roundtrip(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-transcript-") as directory:
            root = Path(directory)
            srt = root / "interview.srt"
            srt.write_text(SRT, encoding="utf-8")
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            window._error = lambda *a: self.fail(a)
            try:
                editor = Editor()
                editor.add_source(Source(id="s", path=str(root / "a.mp4"), name="Interview", media_type="Video",
                                         duration_ms=60000, has_video=True, has_audio=True, width=320, height=180, fps=30))
                window.editor = editor
                window._refresh()
                depth = len(window.editor._undo)
                self.assertEqual(window.attach_transcript("s", str(srt)), 3, "Cue past the media end is dropped")
                self.assertEqual(len(window.editor._undo), depth + 1)
                self.assertEqual([m[1] for m in window.transcript_matches("interview")], [1000, 9000])
                self.assertEqual(window.transcript_matches("بات")[0][1:3], (5000, 7500))
                self.assertEqual(window.transcript_matches("welcome interview")[0][1], 1000)
                self.assertEqual(window.transcript_matches(""), [])
                video = next(t.id for t in window.editor.project.tracks if t.kind == "Video")
                window.track_combo.setCurrentIndex(window.track_combo.findData(video))
                window._playhead_ms = 0
                self.assertTrue(window.insert_transcript_range("s", 1000, 7500))
                clip = window.editor.project.clips[-1]
                self.assertEqual((clip.in_ms, clip.duration_ms), (1000, 6500))
                reopened = Project.from_dict(json.loads(json.dumps(window.editor.project.to_dict())))
                self.assertEqual(reopened.source("s").transcript[1][2], "سلام، آج ہم بات کریں گے")
                legacy = window.editor.project.to_dict()
                for source in legacy["sources"]:
                    source.pop("transcript")
                self.assertEqual(Project.from_dict(legacy).source("s").transcript, [], "Old files still load")
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_validation(self):
        editor = Editor()
        editor.add_source(Source(id="s", path="C:/x/a.mp4", name="a", media_type="Video", duration_ms=10000,
                                 has_video=True, has_audio=True, width=320, height=180, fps=30))
        editor.set_source_transcript("s", [(0, 1000, "ok"), (2000, 1000, "backwards"), (500, 900, "   ")])
        self.assertEqual(editor.project.source("s").transcript, [[0, 1000, "ok"]])
        editor.project.source("s").transcript.append([5, 1, "bad"])
        with self.assertRaises(ValueError):
            editor.project.validate()


if __name__ == "__main__":
    unittest.main()
