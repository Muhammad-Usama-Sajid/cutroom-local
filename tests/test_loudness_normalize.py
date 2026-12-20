"""Normalize Loudness: measured mix moves to the target in one undo step."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Clip, Editor, Project, Track


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class LoudnessNormalizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-loudness-")
        cls.root = Path(cls.directory.name)
        for name, volume in (("voice", "0.6"), ("music", "0.25")):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error",
                            "-f", "lavfi", "-i", "color=c=black:s=64x36:r=30:d=4",
                            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration=4,volume={volume}",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest",
                            str(cls.root / f"{name}.mov")],
                           check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "voice.mov"), engine.probe_media(self.root / "music.mov")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.tracks.append(Track("a-music", "A2", "Audio"))
        project.clips = [Clip("voice", project.sources[0].id, video, 0, 0, 4000),
                         Clip("music", project.sources[1].id, "a-music", 0, 0, 4000)]
        return Editor(project)

    def measure(self, project):
        output = engine.render_project(project, self.root / f"m-{os.urandom(3).hex()}.mp4")
        return engine.analyze_loudness(output)

    def test_mix_reaches_target_keeps_balance_and_undoes(self):
        editor = self.editor()
        before = editor.project.to_dict()
        measured = self.measure(editor.project)["integrated_lufs"]
        self.assertLess(measured, -18)
        depth = len(editor._undo)
        offset = editor.normalize_loudness(measured, -16.0)
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        self.assertAlmostEqual(offset, -16.0 - measured, places=1)
        gains = [t.gain_db for t in editor.project.tracks if t.id in {c.track_id for c in editor.project.clips}]
        self.assertEqual(len(set(gains)), 1, "Every sound track moves by the same amount (mix balance kept)")
        after = self.measure(editor.project)["integrated_lufs"]
        self.assertAlmostEqual(after, -16.0, delta=0.7)
        labels, index = editor.history()
        self.assertEqual(labels[index], "Normalize loudness", "Named in the History panel")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)
        for bad in (float("-inf"), float("nan")):
            with self.assertRaises(ValueError):
                editor.normalize_loudness(bad, -16.0)
        with self.assertRaises(ValueError):
            editor.normalize_loudness(-20.0, -3.0)
        with self.assertRaisesRegex(ValueError, "allowed"):
            editor.normalize_loudness(-90.0, -6.0)
        self.assertEqual(editor.project.to_dict(), before, "Refused requests change nothing")

    def test_window_applies_only_if_timeline_unchanged(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            self.assertIn("Normalize Loudness...", [a.text() for m in window.menuBar().actions() if m.menu()
                                                    for a in m.menu().actions()])
            window._replace_project(self.editor().project, saved=True)
            report = {"integrated_lufs": -30.0, "peak_dbfs": -20.0, "loudness_range_lu": 0.0, "threshold_lufs": -40.0}
            stale = window.editor.revision - 1
            window._apply_loudness(report, -14.0, stale)
            self.assertTrue(all(t.gain_db == 0 for t in window.editor.project.tracks))
            self.assertIn("changed while measuring", window.statusBar().currentMessage())
            window._apply_loudness(report, -14.0, window.editor.revision)
            self.assertIn("+16.0 dB", window.statusBar().currentMessage())
            self.assertEqual({t.gain_db for t in window.editor.project.tracks if t.id in
                              {c.track_id for c in window.editor.project.clips}}, {16.0})
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
