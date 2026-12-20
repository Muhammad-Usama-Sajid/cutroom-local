"""Shot matching: a Color Wheels effect makes the target's per-channel mean/spread match the
reference; inserted first, one undo; neutral when already matched; window job flow."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog

import media_engine as engine
from project import Clip, Editor, Project, Track
from shot_match import channel_stats, match_params, wheel_params


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ShotMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-shot-match-")
        cls.root = Path(cls.directory.name)
        ramps = {  # Horizontal ramps with different casts / contrast per channel.
            "warm": "r='clip(60+X*1.2,0,255)':g='clip(40+X*0.9,0,255)':b='clip(30+X*0.5,0,255)'",
            "cool": "r='clip(20+X*0.6,0,255)':g='clip(50+X*1.0,0,255)':b='clip(70+X*1.3,0,255)'",
        }
        for name, expression in ramps.items():
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            "color=c=black:s=128x72:r=30:d=2", "-vf", f"format=gbrp,geq={expression}",
                            "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / f"{name}.mp4")],
                           check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 128, 72, 30
        project.sources = [engine.probe_media(self.root / "warm.mp4"), engine.probe_media(self.root / "cool.mp4")]
        project.clips = [Clip("target", project.sources[0].id, "v1", 0, 0, 2000),
                         Clip("ref", project.sources[1].id, "v1", 2000, 0, 2000)]
        return Editor(project)

    def test_matched_target_has_the_reference_statistics(self):
        editor = self.editor()
        reference = channel_stats(editor.project, "ref")
        before = channel_stats(editor.project, "target")
        self.assertGreater(abs(before[2][0] - reference[2][0]), 0.15, "Very different blue to start with")
        editor.add_effect("target", "vignette")  # An existing effect stays after the match.
        params = match_params(editor.project, "target", "ref")
        depth = len(editor._undo)
        effect_id = editor.apply_color_match("target", params)
        self.assertEqual(len(editor._undo), depth + 1)
        stack = editor.project.clip("target").effects
        self.assertEqual((stack[0].id, stack[0].kind, stack[1].kind), (effect_id, "color_wheels", "vignette"))
        editor.set_effect_enabled("target", stack[1].id, False)
        after = channel_stats(editor.project, "target")
        for channel, ((m_a, s_a), (m_r, s_r)) in enumerate(zip(after, reference)):
            self.assertLessEqual(abs(m_a - m_r), 0.02, (channel, after, reference))
            self.assertLessEqual(abs(s_a - s_r), 0.02, (channel, after, reference))
        editor.undo()
        editor.undo()
        self.assertEqual([e.kind for e in editor.project.clip("target").effects], ["vignette"])

    def test_identity_clamps_and_refusals(self):
        same = [(0.4, 0.2), (0.5, 0.1), (0.3, 0.25)]
        identity = wheel_params(same, same)
        for channel in "rgb":
            self.assertAlmostEqual(identity[f"lift_{channel}"], 0.0, places=4)
            self.assertAlmostEqual(identity[f"gain_{channel}"], 1.0, places=4)
        extreme = wheel_params([(0.1, 0.001), (0.9, 0.5), (0.5, 0.01)], [(0.9, 0.3), (0.1, 0.01), (0.5, 0.5)])
        for name, value in extreme.items():
            low, high = (-0.5, 0.5) if name.startswith("lift") else (0.0, 4.0) if name.startswith("gain") else (1, 1)
            self.assertTrue(low <= value <= high, (name, value))
        editor = self.editor()
        with self.assertRaises(ValueError):
            match_params(editor.project, "target", "target")

    def test_auto_white_balance_neutralises_the_cast(self):
        from shot_match import auto_white_balance_params
        editor = self.editor()
        before = channel_stats(editor.project, "target")
        means = [m for m, _s in before]
        self.assertGreater(max(means) - min(means), 0.15, "Warm cast to start with")
        editor.apply_color_match("target", auto_white_balance_params(editor.project, "target"))
        after = [m for m, _s in channel_stats(editor.project, "target")]
        self.assertLessEqual(max(after) - min(after), 0.02, after)
        self.assertLessEqual(abs(sum(after) / 3 - sum(means) / 3), 0.02, "Overall brightness kept")
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata-wb", offer_recovery=False)
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("target")
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.auto_white_balance()
            self.assertEqual(window.editor.project.clip("target").effects[0].kind, "color_wheels")
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_window_job_applies_the_match(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QInputDialog)["getItem"]  # As stored: put back unchanged
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("target")
            QInputDialog.getItem = staticmethod(lambda _p, _t, _l, names, *a, **k: (names[0], True))
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.match_colour_dialog()
            self.assertEqual(window.editor.project.clip("target").effects[0].kind, "color_wheels")
            self.assertTrue(any(a.text() == "Match Colour to Reference Clip..."
                                for a in window.findChildren(main_window.QAction)))
        finally:
            QInputDialog.getItem = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
