"""Reframe for Vertical / Shorts: fill the canvas and keep a tracked subject centred - the
keyframe math (clamped pan, smoothing), the one-undo Transform edit, and the window flow
(switch to 1080x1920, track the masked subject, remove the mask)."""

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
from project import Clip, Editor, Project, Source
import tracking

FIXTURE_GRAPH = ("color=c=black:s=320x180:r=10:d=3[bg];testsrc2=s=40x40:r=10:d=3[sq];"
                 "[bg][sq]overlay=x='40+30*t':y='60+10*t':shortest=1,format=yuv420p")


class ReframeMathTests(unittest.TestCase):
    def setUp(self):
        self.project = Project.new()
        self.project.width, self.project.height, self.project.fps = 90, 160, 10
        self.source = Source("s", "clip.mp4", "clip", "Video", 3000, True, False, 320, 180, 10)

    def test_fill_scale_and_clamped_centred_pan(self):
        scale = tracking.fill_scale(self.project, self.source)
        rate = min(90 / 320, 160 / 180)
        self.assertAlmostEqual(scale, 160 / (180 * rate), places=4)
        limit = (320 * rate * scale - 90) / 2
        centred = tracking.reframe_keyframes(self.project, self.source, [(140, 70, 40, 40)], start_clock_ms=0, fps=10)
        self.assertEqual(centred["scale"], [(0, round(scale, 4))])
        self.assertEqual(centred["x"], [(0, 0.0)])
        self.assertEqual(centred["y"], [(0, 0.0)], "The 16:9 picture fills the height exactly: no vertical pan")
        left = tracking.reframe_keyframes(self.project, self.source, [(40, 70, 40, 40)], start_clock_ms=500, fps=10)
        self.assertAlmostEqual(left["x"][0][1], (160 - 60) * rate * scale, places=1)
        far = tracking.reframe_keyframes(self.project, self.source, [(-10, 70, 40, 40)], start_clock_ms=0, fps=10)
        self.assertAlmostEqual(far["x"][0][1], limit, places=1, msg="Clamped so the picture still covers the frame")
        # A moving subject: keys follow it (pan opposite to the motion) and smoothing averages neighbours.
        track = [(40 + 3 * n, 60 + n, 40, 40) for n in range(30)]
        keys = tracking.reframe_keyframes(self.project, self.source, track, start_clock_ms=0, fps=10, smoothing_ms=0)
        self.assertEqual(len(keys["x"]), 30)
        self.assertEqual([t for t, _v in keys["x"]][:3], [0, 100, 200])
        self.assertGreater(keys["x"][0][1], keys["x"][-1][1], "Subject moves right: the picture pans left")
        self.assertEqual(keys["y"], [(0, 0.0)], "Vertical pan is clamped to zero when the height is filled")
        smoothed = tracking.reframe_keyframes(self.project, self.source, track, start_clock_ms=0, fps=10, smoothing_ms=500)
        self.assertEqual(smoothed["x"][0][1], round(sum(k[1] for k in keys["x"][:6]) / 6, 2))

    def test_editor_reframe_is_one_undo_and_removes_the_mask(self):
        project = self.project
        project.sources = [self.source]
        project.clips = [Clip("c", "s", "v1", 0, 0, 3000)]
        editor = Editor(project)
        mask_id = editor.add_effect("c", "mask")
        depth = len(editor._undo)
        transform_id = editor.reframe_clip("c", {"scale": [(0, 3.16)], "x": [(0, 10.0), (1000, -20.0)], "y": [(0, 0.0)]},
                                           remove_effect_id=mask_id)
        clip = editor.project.clip("c")
        self.assertEqual([e.kind for e in clip.effects], ["transform"])
        transform = clip.effects[0]
        self.assertEqual(transform.id, transform_id)
        self.assertEqual((transform.params["scale"], transform.params["y"], transform.params["anchor_x"]), (3.16, 0.0, 0.5))
        self.assertEqual([(k.time_ms, k.value) for k in transform.keyframes["x"]], [(0, 10.0), (1000, -20.0)])
        self.assertNotIn("y", transform.keyframes)
        self.assertEqual(len(editor._undo), depth + 1)
        editor.reframe_clip("c", {"x": [(0, 5.0)]})
        self.assertEqual(editor.project.clip("c").effects[0].params["x"], 5.0)
        self.assertNotIn("x", editor.project.clip("c").effects[0].keyframes, "A constant replaces the keys")
        with self.assertRaises(ValueError):
            editor.reframe_clip("c", {"blur": [(0, 1.0)]})
        with self.assertRaises(ValueError):
            editor.reframe_clip("c", {})


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class ReframeWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_reframe_media_")
        cls.fixture = Path(cls.fixtures.name) / "moving.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", FIXTURE_GRAPH,
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(cls.fixture)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_reframe_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "moving.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=320, height=180, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.window.import_files([self.media])
        self.wait_idle()
        source_id = self.window.editor.project.sources[0].id
        self.clip_id = self.window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        self.window.editor.reset(self.window.editor.project)
        self.window._refresh()
        self.window.timeline.set_selected(self.clip_id)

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
        deadline = time.monotonic() + 120
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def test_vertical_reframe_follows_the_masked_square(self):
        editor = self.window.editor
        self.window._edit(lambda: editor.add_effect(self.clip_id, "mask"))
        mask_id = editor.project.clip(self.clip_id).effects[0].id
        self.window._edit(lambda: editor.update_effect(self.clip_id, mask_id,
                                                        {"x": 40 / 320, "y": 60 / 180, "w": 40 / 320, "h": 40 / 180}))
        self.window._seek_timeline(0)
        history = editor.history()[1]

        def accept(dialog):
            _dialog, switch_box, follow_box, remove_box, smoothing = self.window._reframe_dialog
            self.assertTrue(switch_box.isChecked() and follow_box.isChecked() and remove_box.isChecked())
            smoothing.setValue(0)
            return QDialog.DialogCode.Accepted
        with patch.object(QDialog, "exec", new=accept):
            self.window.reframe_dialog()
        self.assertIsNotNone(self.window.job, "Tracking runs as a job")
        self.wait_idle()
        project = editor.project
        self.assertEqual((project.width, project.height), (1080, 1920))
        clip = project.clip(self.clip_id)
        self.assertEqual([e.kind for e in clip.effects], ["transform"], "The mask was removed")
        transform = clip.effects[0]
        source = project.source(clip.source_id)
        self.assertAlmostEqual(transform.params["scale"], tracking.fill_scale(project, source), places=3)
        keys = transform.keyframes["x"]
        self.assertGreaterEqual(len(keys), 20)
        self.assertGreater(keys[0].value, keys[-1].value, "The square moves right, so the picture pans left")
        self.assertEqual(editor.history()[1], history + 2, "Sequence switch + reframe: two undo steps")
        self.assertIn("Reframed", self.window.statusBar().currentMessage())
        # A second, fixed reframe without a mask on an already vertical sequence needs no job.
        self.window._seek_timeline(500)

        def accept_fixed(dialog):
            _dialog, switch_box, follow_box, remove_box, _smoothing = self.window._reframe_dialog
            self.assertFalse(switch_box.isEnabled())
            self.assertFalse(follow_box.isEnabled())
            return QDialog.DialogCode.Accepted
        with patch.object(QDialog, "exec", new=accept_fixed):
            self.window.reframe_dialog()
        self.assertIsNone(self.window.job)
        transform = editor.project.clip(self.clip_id).effects[0]
        self.assertEqual(transform.params["x"], 0.0, "Fixed framing on the picture centre")
        self.assertNotIn("x", transform.keyframes)
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
