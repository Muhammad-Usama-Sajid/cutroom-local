"""The lost-aware tracker (plan v2 B6, section 6.5 row 7): tracking.track_region_report gives a confidence per
frame, says where the object was lost, holds the last trusted box instead of drifting, finds the object again
(on_lost="refind") or stops there ("stop"); Track Motion keys only the trusted frames and says "lost at 0:01 ..."."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
import tracking

WIDTH, HEIGHT, FPS = 320, 180, 10
FRAMES = 30
GONE = range(15, 22)          # The object is hidden in these frames (1.5 s - 2.1 s) ...
BACK_AT = (220, 40)           # ... and comes back here (still) from frame 22.


def object_at(index):
    """Where the 40 px object is in frame ``index`` (None while it is hidden)."""
    if index in GONE:
        return None
    if index >= GONE.stop:
        return BACK_AT
    return 40 + 3 * index, 60 + index


def make_fixture(path):
    """A textured 40 px square moving over a dark, flat background; hidden for 0.7 s, then elsewhere."""
    import numpy as np
    generator = np.random.default_rng(7)
    texture = generator.integers(0, 256, size=(10, 10), dtype=np.uint8).repeat(4, 0).repeat(4, 1)
    frames = []
    for index in range(FRAMES):
        frame = np.full((HEIGHT, WIDTH), 20, dtype=np.uint8)
        place = object_at(index)
        if place is not None:
            x, y = place
            frame[y:y + 40, x:x + 40] = texture
        frames.append(np.repeat(frame[:, :, None], 3, axis=2))
    data = b"".join(frame.tobytes() for frame in frames)
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", f"{WIDTH}x{HEIGHT}", "-r", str(FPS), "-i", "pipe:0", "-c:v", "libx264", "-qp", "0",
                    "-pix_fmt", "yuv444p", str(path)], input=data, check=True, capture_output=True, timeout=60,
                   **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class LostTrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-tracker-lost-")
        cls.clip = Path(cls.directory.name) / "hidden.mp4"
        make_fixture(cls.clip)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def report(self, **options):
        return tracking.track_region_report(self.clip, in_ms=0, duration_ms=3000, fps=FPS, region=(40, 60, 40, 40),
                                            **options)

    def test_confidence_per_frame_and_where_it_was_lost(self):
        report = self.report()
        self.assertEqual(len(report.boxes), FRAMES)
        self.assertEqual(len(report.confidence), FRAMES)
        self.assertTrue(all(score >= 0.7 for score in report.confidence[:14]), report.confidence[:15])
        self.assertTrue(all(score < tracking.LOST_SCORE for score in report.confidence[15:17]), report.confidence)
        self.assertEqual(report.lost_at_index, 15)
        self.assertEqual(report.lost_at_ms, 1500)

    def test_holds_the_last_trusted_box_while_lost_and_finds_the_object_again(self):
        report = self.report()
        last_seen = report.boxes[14]
        self.assertLessEqual(abs(last_seen[0] - (40 + 3 * 14)), 4, last_seen)
        for index in GONE:   # No drift: the box stays where the object was last seen.
            self.assertEqual(report.boxes[index], last_seen, index)
        self.assertEqual(report.lost[0][1], GONE.stop)
        self.assertEqual(report.refound_at_ms, 2200)
        for index in range(GONE.stop, FRAMES):
            x, y, _w, _h = report.boxes[index]
            self.assertLessEqual(abs(x - BACK_AT[0]), 3, (index, report.boxes[index]))
            self.assertLessEqual(abs(y - BACK_AT[1]), 3, (index, report.boxes[index]))
        self.assertEqual(report.trusted_count(), FRAMES)
        self.assertIn("found it again", report.message(1000))

    def test_hold_never_searches_and_stop_ends_the_boxes_at_the_loss(self):
        held = self.report(on_lost="hold")
        self.assertEqual(held.lost[0], (15, None))
        self.assertEqual(held.boxes[-1], held.boxes[14])
        self.assertEqual(held.trusted_count(), 15)
        self.assertEqual(len(held.trusted_boxes()), 15)
        stopped = self.report(on_lost="stop")
        self.assertTrue(stopped.stopped)
        self.assertEqual(len(stopped.boxes), 15)
        self.assertEqual(len(stopped.confidence), 15)
        # The plain list API keeps one box per frame and holds instead of drifting.
        boxes = tracking.track_region(self.clip, in_ms=0, duration_ms=3000, fps=FPS, region=(40, 60, 40, 40),
                                      on_lost="hold")
        self.assertEqual(len(boxes), FRAMES)
        self.assertEqual(boxes[20], boxes[14])
        with self.assertRaises(ValueError):
            self.report(on_lost="guess")

    def test_message_names_the_time_and_what_to_do(self):
        report = tracking.TrackReport([(0, 0, 4, 4)] * 130, [1.0] * 130, [(120, None)], 10.0)
        self.assertEqual(report.lost_at_ms, 12000)
        self.assertEqual(report.message(0), "Lost the object at 0:12 - move the mask onto it there and add a point "
                                            "(Track Motion again).")
        self.assertEqual(tracking.clock_text(3_725_000), "1:02:05")
        self.assertEqual(tracking.TrackReport([(0, 0, 4, 4)], [1.0], [], 10.0).message(), "")


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class TrackMotionLostUiTests(unittest.TestCase):
    """Track Motion keys only the trusted frames and the status bar names where the object was lost."""

    def test_track_motion_says_where_it_lost_the_object(self):
        import time
        from unittest.mock import Mock, patch
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox
        from main_window import MainWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom_tracker_lost_ui_") as folder:
            root = Path(folder)
            media = root / "hidden.mp4"
            make_fixture(media)
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            window._error = Mock()
            real = tracking.track_region_report

            def wait_idle():
                deadline = time.monotonic() + 120
                while window.job and time.monotonic() < deadline:
                    app.processEvents()
                    QTest.qWait(10)
                app.processEvents()
            try:
                with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok):
                    window.editor.set_sequence_settings(width=WIDTH, height=HEIGHT, fps=FPS)
                    window.import_files([media])
                    wait_idle()
                    editor = window.editor
                    source_id = editor.project.sources[0].id
                    clip_id = editor.add_clip(source_id, "v1", start_ms=1000, in_ms=0, duration_ms=3000)
                    mask_id = editor.add_effect(clip_id, "mask")
                    editor.update_effect(clip_id, mask_id, {"x": 40 / WIDTH, "y": 60 / HEIGHT, "w": 40 / WIDTH,
                                                            "h": 40 / HEIGHT})
                    window._refresh()
                    window._seek_timeline(1000)
                    with patch.object(tracking, "track_region_report",
                                      lambda *args, **kwargs: real(*args, **{**kwargs, "on_lost": "hold"})):
                        window.track_effect_motion(clip_id, mask_id)
                        wait_idle()
                    message = window.statusBar().currentMessage()
                    self.assertIn("Lost the object at 0:02", message)   # 1.0 s on the timeline + 1.5 s, rounded.
                    self.assertIn("add a point", message)
                    keys = editor.project.clip(clip_id).effects[0].keyframes["x"]
                    self.assertLessEqual(keys[-1].time_ms, 1400, "No keys after the loss")
                    window._error.assert_not_called()
            finally:
                if window.job:
                    window.job.cancel()
                    wait_idle()
                window.live_playback.stop()
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
