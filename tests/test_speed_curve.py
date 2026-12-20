"""Smooth (continuous) speed ramp rendered as new media: every output frame shows the
source frame the curve predicts (within one frame), monotonic, speed really glides;
sound follows the same curve (clicks land where the picture does) with pitch kept;
new length; Editor switch is one undo; validation; original untouched; dialog."""

import hashlib
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import Clip, Editor, Project
from speed_curve import curve, speed_curve_media

FPS = 30


def run(args, **kwargs):
    return subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True, capture_output=True,
                          timeout=120, **engine._process_options(), **kwargs)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class SpeedCurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-speed-curve-")
        cls.root = Path(cls.directory.name)
        # Frame n has flat luma 16 + 3n (identifiable); a 1 kHz click every 0.5 s of SOURCE time.
        run(["-f", "lavfi", "-i", f"color=c=gray:s=64x36:r={FPS}:d=3,format=yuv420p,geq=lum='16+3*N':cb=128:cr=128",
             "-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t\\,0.5)\\,0.02)\\,sin(2*PI*1000*t)\\,0)':s=48000:d=3",
             "-c:v", "libx264", "-qp", "0", "-c:a", "pcm_s16le", str(cls.root / "src.mov")])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, in_ms=500, duration_ms=2000):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, FPS
        project.sources = [engine.probe_media(self.root / "src.mov")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 1000, in_ms, duration_ms)]
        return project

    def frames(self, path):
        # Raw yuv420p: read the Y plane as stored (a "gray" conversion would expand TV range).
        raw = run(["-i", str(path), "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"]).stdout
        size = 64 * 36 * 3 // 2
        return [round((raw[i * size + 18 * 64 + 32] - 16) / 3) for i in range(len(raw) // size)]

    def clicks(self, path):
        raw = run(["-i", str(path), "-ac", "1", "-ar", "48000", "-f", "s16le", "-"]).stdout
        samples = [int.from_bytes(raw[i:i + 2], "little", signed=True) for i in range(0, len(raw), 2)]
        onsets, last = [], -10**9
        for index, value in enumerate(samples):
            if abs(value) > 3000 and index - last > 4800:  # New click (>100 ms after the previous).
                onsets.append(index / 48000)
            if abs(value) > 3000:
                last = index
        return onsets

    def test_frames_follow_the_curve_and_sound_follows_the_picture(self):
        project = self.project()
        source_bytes = hashlib.sha256((self.root / "src.mov").read_bytes()).hexdigest()
        path, length = speed_curve_media(project, "c", self.root / "out", start_speed=1.0, end_speed=0.3)
        duration, _k, tau, inverse = curve(1.0, 0.3, 2.0)
        self.assertAlmostEqual(duration, 2 * 2.0 / 1.3)
        self.assertEqual(length, math.floor(math.floor(duration * FPS) * 1000 / FPS))
        self.assertGreaterEqual(engine.probe_media(path).duration_ms + 50, length)
        shown = self.frames(path)
        self.assertGreaterEqual(len(shown), math.floor(duration * FPS))
        first = 500 * FPS // 1000  # Source frame index at the in-point.
        for n, index in enumerate(shown[:math.floor(duration * FPS)]):
            expected = first + tau(n / FPS) * FPS
            self.assertLessEqual(abs(index - expected), 1.0, (n, index, expected))
        self.assertEqual(shown, sorted(shown), "Never runs backwards")
        early = shown[10] - shown[0]
        late = shown[-1] - shown[-11]
        self.assertGreaterEqual(early, 8, "Near 100% at the start")
        self.assertLessEqual(late, 5, "Near 30% at the end (frames repeat)")
        # Source clicks at 0.5 (the in-point), 1.0, 1.5, 2.0 s are 0, 0.5, 1.0, 1.5 s into the clip.
        expected_clicks = [inverse(t) for t in (0.0, 0.5, 1.0, 1.5)]
        heard = self.clicks(path)
        self.assertEqual(len(heard), 4, heard)
        for got, want in zip(heard, expected_clicks):
            self.assertLessEqual(abs(got - want), 0.04, (heard, expected_clicks))
        self.assertEqual(hashlib.sha256((self.root / "src.mov").read_bytes()).hexdigest(), source_bytes)
        silent, _ = speed_curve_media(project, "c", self.root / "out", start_speed=0.5, end_speed=2.0, keep_sound=False)
        self.assertFalse(engine.probe_media(silent).has_audio)
        self.assertNotEqual(silent, path, "Unique names; nothing overwritten")

    def test_editor_switch_is_one_undo_and_validation(self):
        project = self.project()
        editor = Editor(project)
        path, length = speed_curve_media(project, "c", self.root / "edit", start_speed=2.0, end_speed=1.0)
        before = editor.project.to_dict()
        new_id = editor.retime_clip_media("c", engine.probe_media(path), length)
        clip = editor.project.clip("c")
        self.assertEqual((clip.source_id, clip.in_ms, clip.duration_ms, clip.speed, clip.start_ms),
                         (new_id, 0, length, 1.0, 1000))
        self.assertEqual(len(editor.project.sources), 2, "Original stays in the bin")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)
        with self.assertRaises(ValueError):
            editor.retime_clip_media("c", engine.probe_media(path), length + 5000)
        # A slower (longer) result that would run into the next clip is refused; nothing changes.
        editor.project.clips.append(Clip("next", project.sources[0].id, "v1", 3000, 0, 500))
        slow, slow_length = speed_curve_media(editor.project, "c", self.root / "edit", start_speed=1.0,
                                              end_speed=0.5, keep_sound=False)
        before = editor.project.to_dict()
        with self.assertRaises(ValueError):
            editor.retime_clip_media("c", engine.probe_media(slow), slow_length)
        self.assertEqual(editor.project.to_dict(), before)
        editor.project.clips.pop()
        for bad in ({"start_speed": 1.0, "end_speed": 1.0}, {"start_speed": 0.1, "end_speed": 1.0},
                    {"start_speed": 1.0, "end_speed": 5.0}):
            with self.assertRaises(ValueError):
                speed_curve_media(project, "c", self.root / "bad", **bad)
        from unittest.mock import patch
        import speed_curve
        with patch.object(speed_curve, "has_rubberband", lambda: False):
            with self.assertRaises(ValueError):  # Sound needs rubberband; a silent ramp still works.
                speed_curve_media(project, "c", self.root / "bad", start_speed=1.0, end_speed=0.5)
            silent, _ = speed_curve_media(project, "c", self.root / "bad", start_speed=1.0, end_speed=0.5,
                                          keep_sound=False)
            self.assertTrue(silent.is_file())
        project.clips[0].speed = 2.0
        with self.assertRaises(ValueError):
            speed_curve_media(project, "c", self.root / "bad", start_speed=1.0, end_speed=0.5)

    def test_dialog_renders_and_switches_the_clip(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "app", offer_recovery=False)
        original_exec = QDialog.exec
        try:
            window.editor = Editor(self.project())
            window._selected_clip = lambda: window.editor.project.clip("c")

            def accept(dialog):
                _dialog, start, end, sound = window._smooth_ramp_dialog
                start.setValue(100)
                end.setValue(50)
                sound.setChecked(False)
                return QDialog.DialogCode.Accepted
            QDialog.exec = accept
            cancel = threading.Event()
            window._start_job = lambda work, done, label, kind: done(work(cancel, lambda value: None))
            window.smooth_ramp_dialog()
            clip = window.editor.project.clip("c")
            new = window.editor.project.source(clip.source_id)
            self.assertEqual(Path(new.path).parent, window.data_dir / "ramped")
            self.assertFalse(new.has_audio)
            self.assertEqual(clip.duration_ms, math.floor(math.floor(2 * 2.0 / 1.5 * FPS) * 1000 / FPS))
        finally:
            QDialog.exec = original_exec
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
