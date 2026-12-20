"""Surface (planar) tracking: a textured plane warped by an animated perspective is followed
by homographies within a few pixels; the track becomes Corner Pin keyframes (canvas
fractions); the window tracks the shot BELOW the pinned clip as a job in one undo."""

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
from project import Project
import tracking

# Frame n (perspective counts input frames from 1): the plane's corners are
# TL (10 + 3n, 10 + n), TR (300 - n, 20), BL (30, 170 - n), BR (310, 160 + n / 2); outside is black.
WARP = ("x0='10+3*(in-1)':y0='10+(in-1)':x1='300-(in-1)':y1=20:x2=30:y2='170-(in-1)':x3=310:y3='160+0.5*(in-1)'"
        ":sense=destination:eval=frame")
# A rigid textured plane: one test-pattern frame (testsrc2 itself animates) looped and warped.
FIXTURE_GRAPH = ("[0:v]format=gbrap,split[c][m];"
                 f"[c]perspective={WARP}[w];"
                 f"[m]crop=iw-2:ih-2:1:1,pad=iw+2:ih+2:1:1:color=black@0,alphaextract,perspective={WARP}[ma];"
                 "[w][ma]alphamerge[p];color=c=black:s=320x180:r=10:d=3[bg];"
                 "[bg][p]overlay=x=0:y=0:format=auto:shortest=1,format=yuv420p")
FIRST_QUAD = [(10.0, 10.0), (300.0, 20.0), (30.0, 170.0), (310.0, 160.0)]


def expected_corners(n):
    return [(10 + 3 * n, 10 + n), (300 - n, 20), (30, 170 - n), (310, 160 + n / 2)]


def make_fixture(path):
    texture = Path(path).with_suffix(".png")
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=0.2",
                    "-frames:v", "1", str(texture)], check=True, capture_output=True, timeout=60, **engine._process_options())
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-loop", "1", "-framerate", "10", "-t", "3",
                    "-i", str(texture), "-filter_complex", FIXTURE_GRAPH, "-r", "10",
                    "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(path)],
                   check=True, capture_output=True, timeout=120, **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class PlaneTrackingEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-plane-")
        cls.root = Path(cls.directory.name)
        cls.clip = cls.root / "plane.mp4"
        make_fixture(cls.clip)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_surface_corners_are_followed_within_a_few_pixels(self):
        progress = []
        track = tracking.track_plane(self.clip, in_ms=0, duration_ms=3000, fps=10, quad=FIRST_QUAD, progress=progress.append)
        self.assertEqual(len(track), 30)
        self.assertEqual(track[0], FIRST_QUAD)
        for n in (10, 20, 29):
            for corner, (x, y) in zip(track[n], expected_corners(n)):
                self.assertLessEqual(abs(corner[0] - x), 5, (n, track[n]))
                self.assertLessEqual(abs(corner[1] - y), 5, (n, track[n]))
        self.assertEqual(progress[-1], 100)
        with self.assertRaises(engine.MediaError):
            tracking.track_plane(self.clip, in_ms=0, duration_ms=1000, fps=10, quad=[(5, 5), (6, 5), (5, 6), (6, 6)])

    def test_corner_pin_keyframes_are_canvas_fractions(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        source = engine.probe_media(self.clip)
        track = [expected_corners(n) for n in (0, 1, 2)]
        keys = tracking.corner_pin_keyframes(project, source, track, start_clock_ms=500, fps=10)
        self.assertEqual(set(keys), set(tracking.PIN_CORNERS))
        self.assertEqual([t for t, _v in keys["x0"]], [500, 600, 700])
        self.assertAlmostEqual(keys["x0"][2][1], 16 / 320, places=4)
        self.assertAlmostEqual(keys["y3"][2][1], 161 / 180, places=4)
        values = {"x0": 16 / 320, "y0": 12 / 180, "x1": 298 / 320, "y1": 20 / 180,
                  "x2": 30 / 320, "y2": 168 / 180, "x3": 310 / 320, "y3": 161 / 180}
        quad = tracking.quad_to_source(project, source, values)
        for (x, y), (ex, ey) in zip(quad, expected_corners(2)):
            self.assertAlmostEqual(x, ex, places=3)
            self.assertAlmostEqual(y, ey, places=3)
        # A smaller canvas: fractions stay canvas-relative, the source quad scales back.
        project.width, project.height = 160, 90
        self.assertAlmostEqual(tracking.quad_to_source(project, source, values)[0][0], 16.0, places=3)
        self.assertAlmostEqual(tracking.corner_pin_keyframes(project, source, track, start_clock_ms=0, fps=10)["x0"][2][1],
                               16 / 320, places=4)


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class PlaneTrackingUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_plane_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "plane.mp4"
        make_fixture(cls.fixture)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_plane_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "plane.mp4"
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
        self.shot_id = self.window.editor.add_clip(source_id, "v1", start_ms=1000, in_ms=0, duration_ms=3000)
        self.insert_id = self.window.editor.add_clip(source_id, "v2", start_ms=1000, in_ms=0, duration_ms=3000)
        self.window.editor.reset(self.window.editor.project)
        self.window._refresh()
        self.window.timeline.set_selected(self.insert_id)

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

    def test_corner_pin_tracks_the_shot_below(self):
        editor = self.window.editor
        self.window._edit(lambda: editor.add_effect(self.insert_id, "corner_pin"))
        pin_id = editor.project.clip(self.insert_id).effects[0].id
        quad = {"x0": 10 / 320, "y0": 10 / 180, "x1": 300 / 320, "y1": 20 / 180,
                "x2": 30 / 320, "y2": 170 / 180, "x3": 310 / 320, "y3": 160 / 180}
        self.window._edit(lambda: editor.update_effect(self.insert_id, pin_id, quad))
        self.window._seek_timeline(1000)
        self.assertEqual(self.window.effects_panel.track_button.text(), "Track Surface Forward from Playhead (shot below)")
        history = editor.history()[1]
        self.window.track_effect_motion(self.insert_id, pin_id)
        self.assertIsNotNone(self.window.job, "Surface tracking runs as a job")
        self.wait_idle()
        pin = editor.project.clip(self.insert_id).effects[0]
        self.assertEqual(set(pin.keyframes), set(tracking.PIN_CORNERS))
        self.assertEqual(pin.keyframes["x0"][0].time_ms, 0)
        self.assertEqual(len(pin.keyframes["x0"]), 30)
        at_one_second = next(key for key in pin.keyframes["x0"] if key.time_ms == 1000)
        self.assertLessEqual(abs(at_one_second.value - 40 / 320), 5 / 320, at_one_second.value)
        bottom_right = next(key for key in pin.keyframes["y3"] if key.time_ms == 2000)  # n = 20: 160 + 10.
        self.assertLessEqual(abs(bottom_right.value - 170 / 180), 5 / 180, bottom_right.value)
        top_right = next(key for key in pin.keyframes["x1"] if key.time_ms == 2000)  # n = 20: 300 - 20.
        self.assertLessEqual(abs(top_right.value - 280 / 320), 5 / 320, top_right.value)
        self.assertEqual(editor.history()[1], history + 1, "One undo")
        self.assertIn("Tracked the surface", self.window.statusBar().currentMessage())
        self.window._error.assert_not_called()
        # Nothing below the shot itself: the window says where the surface must be.
        self.window._edit(lambda: editor.add_effect(self.shot_id, "corner_pin"))
        shot_pin = editor.project.clip(self.shot_id).effects[0].id
        self.window.track_effect_motion(self.shot_id, shot_pin)
        self.assertIsNone(self.window.job)
        self.assertIn("below", self.window.statusBar().currentMessage())


if __name__ == "__main__":
    unittest.main()
