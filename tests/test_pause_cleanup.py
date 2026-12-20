"""Pause cleanup candidates: long pauses found (short ones kept), breathing room kept, nothing
changes until ticked ranges are removed in one undo; other tracks cut in sync; window review."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from pause_cleanup import find_pauses
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class PauseCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-pauses-")
        cls.root = Path(cls.directory.name)
        speech = "if(between(t,1,2)+between(t,3,3.3),0,0.5*sin(2*PI*440*t))"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=32x18:r=30:d=4.3",
                        "-f", "lavfi", "-i", f"aevalsrc='{speech}':s=48000:d=4.3", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(cls.root / "talk.mov")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=300:sample_rate=48000:duration=6", str(cls.root / "music.wav")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / "talk.mov"), engine.probe_media(self.root / "music.wav")]
        project.clips = [Clip("talk", project.sources[0].id, "v1", 0, 0, 4300),
                         Clip("music", project.sources[1].id, "a1", 0, 0, 4300)]
        return Editor(project)

    def test_long_pause_found_short_kept_and_removed_in_one_undo(self):
        editor = self.editor()
        before = editor.project.to_dict()
        ranges = find_pauses(editor.project, "talk")
        self.assertEqual(editor.project.to_dict(), before, "Finding pauses changes nothing")
        self.assertEqual(len(ranges), 1, ranges)
        (start, end), = ranges
        # The silence is 1.0 - 2.0 s; 120 ms is kept after the sound stops and 200 ms before it starts again
        # (was 150 ms on each side before the speech map).
        self.assertLessEqual(abs(start - 1120), 30, ranges)
        self.assertLessEqual(abs(end - 1800), 30, ranges)
        self.assertEqual(ranges.method, "loudness", "A steady tone is no voice: the level measured from the floor")
        self.assertIn("Digital silence for 1.0 s", ranges.why[0])
        depth = len(editor._undo)
        removed = editor.extract_ranges(ranges)
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertEqual(editor.project.duration_ms, 4300 - removed)
        talk = sorted((c for c in editor.project.clips if c.track_id == "v1"), key=lambda c: c.start_ms)
        music = sorted((c for c in editor.project.clips if c.track_id == "a1"), key=lambda c: c.start_ms)
        self.assertEqual([(c.start_ms, c.in_ms) for c in talk], [(0, 0), (start, end)])
        self.assertEqual([(c.start_ms, c.in_ms) for c in music], [(0, 0), (start, end)], "Music cut in sync")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)
        offset = self.editor()
        offset.project.clips[0].start_ms = 2000
        offset.project.clips[1].start_ms = 2000
        moved = find_pauses(offset.project, "talk")
        self.assertLessEqual(abs(moved[0][0] - 3120), 30, "Timeline positions follow the clip start")
        with self.assertRaises(ValueError):
            editor.extract_ranges([(2000, 2500), (2400, 2600)])
        with self.assertRaises(ValueError):
            editor.extract_ranges([])

    def test_window_review_removes_only_ticked(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = QDialog.exec
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("talk")
            window._start_job = lambda work, done, label, kind: done(work(None, None))

            def untick_all(dialog):
                _dialog, listing = window._pause_dialog
                self.assertIn("Digital silence", listing.item(0).text(), "Each pause says why it was found")
                self.assertIn("Digital silence", listing.item(0).toolTip())
                for row in range(listing.count()):
                    listing.item(row).setCheckState(Qt.CheckState.Unchecked)
                return QDialog.DialogCode.Accepted
            QDialog.exec = untick_all
            window.find_pauses_dialog()
            self.assertEqual(window.editor.project.duration_ms, 4300, "Unticked: nothing removed")
            QDialog.exec = lambda dialog: QDialog.DialogCode.Accepted
            window.find_pauses_dialog()
            self.assertLess(window.editor.project.duration_ms, 3700)
            self.assertIn("Removed 1 pauses", window.statusBar().currentMessage())
        finally:
            QDialog.exec = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_cut_by_transcript_maps_lines_and_removes_ticked(self):
        from pause_cleanup import transcript_lines
        editor = self.editor()
        with self.assertRaises(ValueError):
            transcript_lines(editor.project, "talk")
        editor.set_source_transcript(editor.project.sources[0].id,
                                     [(0, 1000, "Hello"), (2000, 3000, "um, so"), (3300, 4300, "the point")])
        editor.project.clips[0].in_ms, editor.project.clips[0].duration_ms = 500, 3800
        editor.project.clips[0].start_ms = 1000
        lines = transcript_lines(editor.project, "talk")
        self.assertEqual(lines, [(1000, 1500, "Hello"), (2500, 3500, "um, so"), (3800, 4800, "the point")],
                         "Cues clipped to the clip and placed on the timeline")
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata2", offer_recovery=False)
        original = QDialog.exec
        try:
            window.editor = editor
            window._selected_clip = lambda: window.editor.project.clip("talk")
            def tick_second(dialog):
                _dialog, listing = window._transcript_cut_dialog
                self.assertEqual(listing.item(0).checkState(), Qt.CheckState.Unchecked, "Nothing ticked at first")
                listing.item(1).setCheckState(Qt.CheckState.Checked)
                return QDialog.DialogCode.Accepted
            QDialog.exec = tick_second
            duration = window.editor.project.duration_ms
            window.cut_by_transcript_dialog()
            self.assertEqual(window.editor.project.duration_ms, duration - 1000)
            talk = sorted((c for c in window.editor.project.clips if c.track_id == "v1"), key=lambda c: c.start_ms)
            self.assertEqual([(c.start_ms, c.in_ms) for c in talk], [(1000, 500), (2500, 3000)], "'um, so' removed")
        finally:
            QDialog.exec = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
