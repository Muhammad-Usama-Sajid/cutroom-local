"""Sync by sound: the cross-correlated loudness envelope finds a 1.3 s offset between two
recordings of the same sound; the clip moves so they line up (one undo); unrelated sound
is refused; window job flow."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog

import media_engine as engine
from audio_sync import envelope, find_lag_ms, sync_start_ms
from project import Clip, Editor, Project

GATE = "volume='if(gt(sin(2.1*t)+sin(3.7*t)+sin(0.9*t+1),1.1),1,0.05)':eval=frame"


def run(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *args], check=True, capture_output=True,
                   timeout=120, **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class AudioSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-sync-")
        cls.root = Path(cls.directory.name)
        # Camera A: 20 s of a never-repeating loud/quiet pattern.
        run("-f", "lavfi", "-i", "anoisesrc=d=20:c=pink:seed=7:a=0.5", "-af", GATE, "-ar", "48000",
            str(cls.root / "a.wav"))
        # Camera B: the same sound starting 1.3 s later, plus its own room noise.
        run("-i", str(cls.root / "a.wav"), "-f", "lavfi", "-i", "anoisesrc=d=18:c=white:seed=3:a=0.05",
            "-filter_complex", "[0:a]atrim=start=1.3,asetpts=PTS-STARTPTS[s];[s][1:a]amix=inputs=2:normalize=0",
            "-t", "18", "-ar", "48000", str(cls.root / "b.wav"))
        run("-f", "lavfi", "-i", "anoisesrc=d=18:c=brown:seed=11:a=0.5", "-af",
            "volume='if(gt(sin(1.3*t)+sin(5.1*t),0.8),1,0.05)':eval=frame", "-ar", "48000", str(cls.root / "other.wav"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, target="b.wav"):
        project = Project.new()
        project.sources = [engine.probe_media(self.root / "a.wav"), engine.probe_media(self.root / target)]
        project.clips = [Clip("A", project.sources[0].id, "a1", 0, 0, 20_000),
                         Clip("B", project.sources[1].id, "a2", 5000, 0, 18_000)]
        return Editor(project)

    def test_finds_offset_and_moves_clip_in_one_undo(self):
        editor = self.editor()
        start, confidence = sync_start_ms(editor.project, "A", "B")
        self.assertLessEqual(abs(start - 1300), 10, (start, confidence))
        self.assertGreater(confidence, 0.6)
        depth = len(editor._undo)
        editor.move_clip("B", start)
        self.assertEqual(len(editor._undo), depth + 1)
        # Reference trimmed: A starts 2 s later in its source and on the timeline -> B moves to keep sync.
        editor.project.clip("A").in_ms, editor.project.clip("A").duration_ms = 2000, 18_000
        editor.project.clip("A").start_ms = 4000
        start, _confidence = sync_start_ms(editor.project, "A", "B")
        self.assertLessEqual(abs(start - 3300), 10, start)

    def test_lag_maths_and_refusals(self):
        pattern = [0.0] * 50 + [5.0, 1.0, 7.0, 2.0, 9.0, 0.5, 4.0] * 40 + [0.0] * 50
        delayed = [0.0] * 23 + pattern
        lag, confidence = find_lag_ms(pattern, delayed)
        self.assertEqual(lag, 230)
        self.assertGreater(confidence, 0.9)
        self.assertEqual(len(envelope(self.root / "a.wav", 0, 1000)), 100, "10 ms windows")
        unrelated = self.editor("other.wav")
        with self.assertRaisesRegex(ValueError, "No clear common sound"):
            sync_start_ms(unrelated.project, "A", "B")
        with self.assertRaises(ValueError):
            sync_start_ms(unrelated.project, "A", "A")

    def test_window_job_moves_the_selected_clip(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QInputDialog)["getItem"]  # As stored: put back unchanged
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("B")
            QInputDialog.getItem = staticmethod(lambda _p, _t, _l, names, *a, **k: (names[0], True))
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.sync_by_sound_dialog()
            self.assertLessEqual(abs(window.editor.project.clip("B").start_ms - 1300), 10)
            self.assertIn("Synced by sound", window.statusBar().currentMessage())
        finally:
            QInputDialog.getItem = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
