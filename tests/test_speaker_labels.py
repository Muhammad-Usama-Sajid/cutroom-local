"""Speaker labels: WebVTT voice tags and ASS Name fields become 'Name: text', VTT styling tags are
stripped, SRT 'Name:' prefixes recognised (Urdu too), timestamps are not speakers, transcript
search filters by speaker:Name."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from project import Editor, Source
from subtitles import parse_sidecar, speaker_of, speakers

VTT = """WEBVTT

00:00:01.000 --> 00:00:02.000
<v Ali Khan>Hello <i>everyone</i> &amp; welcome</v>

00:00:03.000 --> 00:00:04.000
<v.loud Sara>Thank you</v>

00:00:05.000 --> 00:00:06.000
No speaker here
"""
ASS = """[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:01.00,0:00:02.00,Default,Interviewer,0,0,0,,{\\i1}Why now?{\\i0}
Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,Unnamed line
"""
SRT = """1
00:00:01,000 --> 00:00:02,000
علی: سلام دوستو

2
00:00:03,000 --> 00:00:04,000
[Sara]: Hi

3
00:00:05,000 --> 00:00:06,000
10:30 is when we start
"""


class SpeakerLabelTests(unittest.TestCase):
    def test_formats(self):
        vtt = parse_sidecar(VTT)
        self.assertEqual([c[2] for c in vtt], ["Ali Khan: Hello everyone & welcome", "Sara: Thank you", "No speaker here"])
        ass = parse_sidecar(ASS)
        self.assertEqual([c[2] for c in ass], ["Interviewer: Why now?", "Unnamed line"])
        srt = parse_sidecar(SRT)
        self.assertEqual([speaker_of(c[2]) for c in srt],
                         [("علی", "سلام دوستو"), ("Sara", "Hi"), ("", "10:30 is when we start")])
        self.assertEqual(speakers(vtt + srt), ["Ali Khan", "Sara", "علی"])

    def test_transcript_search_by_speaker(self):
        app = QApplication.instance() or QApplication([])
        import main_window
        with tempfile.TemporaryDirectory() as folder:
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                editor = Editor()
                editor.add_source(Source(id="s", path=f"{folder}/a.mp4", name="Interview", media_type="Video",
                                         duration_ms=60000, has_video=True, has_audio=True, width=64, height=36, fps=30))
                editor.set_source_transcript("s", parse_sidecar(VTT))
                window.editor = editor
                self.assertEqual([m[1] for m in window.transcript_matches("speaker:Sara")], [3000])
                self.assertEqual([m[1] for m in window.transcript_matches("speaker:Ali_Khan welcome")], [1000])
                self.assertEqual(window.transcript_matches("speaker:Sara welcome"), [])
                self.assertEqual([m[1] for m in window.transcript_matches("welcome")], [1000])
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
