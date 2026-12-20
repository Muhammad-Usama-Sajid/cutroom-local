"""Motion tracking (tracking.py): a square moving across a synthetic clip is followed
within a few pixels; the track becomes mask keyframes (the mask follows) or Transform
keyframes (a title attached to the object); the window runs it as a job in one undo."""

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
from PySide6.QtWidgets import QApplication, QMessageBox

import media_engine as engine
from project import Clip, Editor, Project
import tracking

# x(t) = 40 + 30 t, y(t) = 60 + 10 t: a 40 px textured square moving over black, 320x180 at 10 fps for 3 s.
# (overlay takes time expressions; drawbox's "t" is its thickness, not time.)
FIXTURE_GRAPH = ("color=c=black:s=320x180:r=10:d=3[bg];testsrc2=s=40x40:r=10:d=3[sq];"
                 "[bg][sq]overlay=x='40+30*t':y='60+10*t':shortest=1,format=yuv420p")


def make_fixture(path):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", FIXTURE_GRAPH,
                    "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(path)],
                   check=True, capture_output=True, timeout=60, **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class TrackingEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-tracking-")
        cls.root = Path(cls.directory.name)
        cls.clip = cls.root / "moving.mp4"
        make_fixture(cls.clip)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_square_is_followed_within_a_few_pixels(self):
        progress = []
        track = tracking.track_region(self.clip, in_ms=0, duration_ms=3000, fps=10, region=(40, 60, 40, 40),
                                      progress=progress.append)
        self.assertEqual(len(track), 30)
        self.assertEqual(track[0], (40, 60, 40, 40))
        for index in (10, 20, 29):
            x, y, w, h = track[index]
            expected_x, expected_y = 40 + 30 * index / 10, 60 + 10 * index / 10
            self.assertLessEqual(abs(x - expected_x), 4, (index, track[index]))
            self.assertLessEqual(abs(y - expected_y), 4, (index, track[index]))
            self.assertLessEqual(abs(w - 40), 8, (index, track[index]))
        self.assertEqual(progress[-1], 100)

    def test_keyframe_conversion(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        source = engine.probe_media(self.clip)
        track = [(40, 60, 40, 40), (70, 70, 40, 40), (100, 80, 40, 40)]
        keys = tracking.mask_keyframes(project, source, track, start_clock_ms=500, fps=10)
        self.assertEqual([t for t, _v in keys["x"]], [500, 600, 700])
        self.assertAlmostEqual(keys["x"][2][1], 100 / 320, places=4)
        self.assertAlmostEqual(keys["y"][2][1], 80 / 180, places=4)
        self.assertAlmostEqual(keys["w"][0][1], 40 / 320, places=4)
        moved = tracking.transform_keyframes(project, source, track, start_clock_ms=0, fps=10, base_x=5.0, base_y=-2.0)
        self.assertEqual(moved["x"], [(0, 5.0), (100, 35.0), (200, 65.0)])
        self.assertEqual(moved["y"], [(0, -2.0), (100, 8.0), (200, 18.0)])
        # A smaller canvas than the source: the fit rate scales positions.
        project.width, project.height = 160, 90
        keys = tracking.mask_keyframes(project, source, track, start_clock_ms=0, fps=10)
        self.assertAlmostEqual(keys["x"][2][1], 100 / 320, places=4)  # Fractions are canvas-relative, so unchanged.
        self.assertEqual(tracking.mask_region_to_source(project, source, {"x": 100 / 320, "y": 80 / 180, "w": 40 / 320, "h": 40 / 180}),
                         (100.0, 80.0, 40.0, 40.0))


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class TrackingUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_tracking_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "moving.mp4"
        make_fixture(cls.fixture)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_tracking_ui_")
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
        self.clip_id = self.window.editor.add_clip(source_id, "v1", start_ms=1000, in_ms=0, duration_ms=3000)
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

    def test_mask_follows_and_a_title_transform_attaches(self):
        editor = self.window.editor
        self.window._edit(lambda: editor.add_effect(self.clip_id, "mask"))
        mask_id = editor.project.clip(self.clip_id).effects[0].id
        self.window._edit(lambda: editor.update_effect(self.clip_id, mask_id,
                                                        {"x": 40 / 320, "y": 60 / 180, "w": 40 / 320, "h": 40 / 180}))
        self.window._seek_timeline(1000)
        history = editor.history()[1]
        # Every message shown: a paused-frame update may replace "Tracked ..." before the check reads the bar.
        shown = []
        self.window.statusBar().messageChanged.connect(shown.append)
        self.window.track_effect_motion(self.clip_id, mask_id)
        self.assertIsNotNone(self.window.job, "Tracking runs as a job")
        self.wait_idle()
        mask = editor.project.clip(self.clip_id).effects[0]
        self.assertEqual(set(mask.keyframes), {"x", "y", "w", "h"})
        self.assertEqual(mask.keyframes["x"][0].time_ms, 0)
        at_two_seconds = next(key for key in mask.keyframes["x"] if key.time_ms == 2000)
        self.assertLessEqual(abs(at_two_seconds.value - 100 / 320), 5 / 320, at_two_seconds.value)
        self.assertEqual(editor.history()[1], history + 1, "One undo")
        self.assertTrue(any("Tracked" in message for message in shown), shown)
        # A title's Transform follows the same object (keys relative to the first frame).
        self.window._edit(lambda: editor.add_effect(self.clip_id, "transform"))
        transform_id = editor.project.clip(self.clip_id).effects[1].id
        self.window._seek_timeline(1000)
        self.window.track_effect_motion(self.clip_id, transform_id)
        self.wait_idle()
        transform = editor.project.clip(self.clip_id).effects[1]
        self.assertEqual(set(transform.keyframes), {"x", "y"})
        moved = next(key for key in transform.keyframes["x"] if key.time_ms == 2000)
        self.assertLessEqual(abs(moved.value - 60), 5, moved.value)
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
