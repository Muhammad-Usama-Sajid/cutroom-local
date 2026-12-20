"""Reframe modes (plan v2 B5, section 6.4 row 11): two speakers side by side become a top / bottom stack (two
clips, each half following its own face, one undo), a screen recording is followed where the picture changes (frame
differencing, no model), Auto chooses the mode from what the picture shows, and the framing jumps at a shot change
instead of gliding across it. Fake detectors and FFmpeg-made fixtures; no model file."""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from project import Clip, Editor, Project, Source
import tracking

TWO_SQUARES = ("color=c=black:s=320x180:r=10:d=3[bg];color=c=white:s=30x30:r=10:d=3[a];"
               "color=c=white:s=30x30:r=10:d=3[b];[bg][a]overlay=x=60:y='40+20*t':shortest=1[one];"
               "[one][b]overlay=x='180+10*t':y=80:shortest=1,format=yuv420p")
# A still "desktop" (grey with fixed panels) and a small bright cursor moving across it.
SCREEN = ("color=c=0x404040:s=320x180:r=10:d=3,drawbox=x=0:y=0:w=320:h=20:color=0x202060:t=fill,"
          "drawbox=x=20:y=40:w=120:h=100:color=0x606060:t=fill[bg];color=c=white:s=8x8:r=10:d=3[cursor];"
          "[bg][cursor]overlay=x='40+60*t':y='50+20*t':shortest=1,format=yuv420p")


def make_video(folder: Path, name: str, graph: str) -> Path:
    path = folder / name
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", graph, "-c:v", "libx264",
                    "-qp", "0", "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True, timeout=60,
                   **engine._process_options())
    return path


class BlobDetector:
    """A stand-in for YuNet: every white blob is a face (x, y, w, h, ten landmark values, score)."""

    def __init__(self, model, size):
        self.size = size

    def detect(self, frame):
        import cv2
        import numpy as np
        mask = (frame[:, :, 0] > 200).astype(np.uint8)
        count, _labels, stats, _centres = cv2.connectedComponentsWithStats(mask)
        rows = [[float(x), float(y), float(w), float(h)] + [0.0] * 10 + [0.9]
                for x, y, w, h, area in stats[1:count] if area >= 50]
        return len(rows), (np.array(rows, dtype=np.float32) if rows else None)


def centre_x(box):
    return box[0] + box[2] / 2


def centre_y(box):
    return box[1] + box[3] / 2


class SpeakerPairTests(unittest.TestCase):
    def test_two_faces_give_two_tracks_that_follow_each_face(self):
        frames = []
        for n in range(20):
            left, right = (40, 50 + n, 40, 40), (220 + 2 * n, 60, 36, 36)
            frames.append([right, left] if n % 2 else [left, right])  # The detector's order does not matter.
        frames[5] = [frames[5][1]]           # One face only: it goes to the side it is nearer to ...
        frames[6] = []                       # ... and a frame without faces holds both.
        left, right = tracking.speaker_pair(frames, 320, 180)
        self.assertEqual(len(left), 20)
        self.assertEqual(len(right), 20)
        for n in (0, 3, 10, 19):
            self.assertEqual(left[n], (40.0, 50.0 + n, 40.0, 40.0))
            self.assertEqual(right[n], (220.0 + 2 * n, 60.0, 36.0, 36.0))
        self.assertEqual(right[6], right[5])
        self.assertEqual(left[6], left[5])
        self.assertLess(centre_x(left[5]), 160)
        self.assertGreater(centre_x(right[5]), 160)

    def test_frames_before_a_side_shows_take_its_first_face(self):
        frames = [[(40, 50, 40, 40)]] * 3 + [[(40, 50, 40, 40), (220, 60, 36, 36)]] * 3
        left, right = tracking.speaker_pair(frames, 320, 180)
        self.assertEqual(right[0], (220.0, 60.0, 36.0, 36.0))
        self.assertEqual(left[0], (40.0, 50.0, 40.0, 40.0))

    def test_halves_centre_each_face_in_its_half(self):
        project = Project.new()
        project.width, project.height, project.fps = 1080, 1920, 10
        source = Source("s", "talk.mp4", "talk", "Video", 3000, True, True, 1920, 1080, 10)
        rate = 1080 / 1920
        scale = (1920 / 2) / (1080 * rate)
        limit = (1920 * rate * scale - 1080) / 2
        left_track = [(700 + 10 * n, 400, 200, 200) for n in range(10)]
        right_track = [(1100 - 10 * n, 450, 200, 200) for n in range(10)]
        top = tracking.reframe_keyframes(project, source, left_track, start_clock_ms=0, fps=10, smoothing_ms=0,
                                         half="top")
        bottom = tracking.reframe_keyframes(project, source, right_track, start_clock_ms=0, fps=10, smoothing_ms=0,
                                            half="bottom")
        self.assertEqual(top["scale"], [(0, round(scale, 4))], "Each half is filled: 1080 x 960")
        self.assertEqual(top["y"], [(0, -480.0)], "The top clip's picture sits in the top half")
        self.assertEqual(bottom["y"], [(0, 480.0)])
        for keys, track in ((top, left_track), (bottom, right_track)):
            self.assertEqual(len(keys["x"]), 10)
            for (_time, pan), box in zip(keys["x"], track):
                self.assertLessEqual(abs(pan), limit + 0.01)
                if abs(pan) < limit - 1:  # Not held at the edge: the face is in the middle of the frame's width.
                    self.assertAlmostEqual(540 + pan + (centre_x(box) - 960) * rate * scale, 540, delta=0.02)
        self.assertGreater(top["x"][0][1], top["x"][-1][1], "The left face moves right: its picture pans left")
        self.assertLess(bottom["x"][0][1], bottom["x"][-1][1])
        with self.assertRaises(ValueError):
            tracking.reframe_keyframes(project, source, left_track, start_clock_ms=0, fps=10, half="left")

    def test_the_stack_is_two_clips_in_one_undo(self):
        project = Project.new()
        project.width, project.height, project.fps = 1080, 1920, 10
        project.sources = [Source("s", "talk.mp4", "talk", "Video", 3000, True, True, 1920, 1080, 10)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 3000)]
        editor = Editor(project)
        tracks_before = len(editor.project.tracks)
        mask_id = editor.add_effect("c", "mask")
        depth = len(editor._undo)
        top = {"scale": [(0, 1.58)], "x": [(0, 100.0), (1000, 50.0)], "y": [(0, -480.0)]}
        bottom = {"scale": [(0, 1.58)], "x": [(0, -100.0)], "y": [(0, 480.0)]}
        editor.reframe_clip("c", top, remove_effect_id=mask_id, lower_values=bottom)
        self.assertEqual(len(editor._undo), depth + 1, "One undo for the whole stack")
        clips = editor.project.clips
        self.assertEqual(len(clips), 2)
        upper, lower = editor.project.clip("c"), next(clip for clip in clips if clip.id != "c")
        self.assertEqual([e.kind for e in upper.effects], ["transform", "crop"], "The mask is gone")
        self.assertEqual([e.kind for e in lower.effects], ["transform", "crop"])
        self.assertEqual(upper.effects[1].params["bottom"], 0.5)
        self.assertEqual(upper.effects[1].params["top"], 0.0)
        self.assertEqual(lower.effects[1].params["top"], 0.5)
        self.assertEqual(lower.effects[1].params["bottom"], 0.0)
        self.assertEqual(upper.effects[0].params["y"], -480.0)
        self.assertEqual([(k.time_ms, k.value) for k in upper.effects[0].keyframes["x"]], [(0, 100.0), (1000, 50.0)])
        self.assertEqual((lower.effects[0].params["x"], lower.effects[0].params["y"]), (-100.0, 480.0))
        self.assertNotEqual(upper.effects[0].id, lower.effects[0].id)
        self.assertFalse(lower.sound, "The sound plays once")
        self.assertTrue(upper.sound)
        self.assertEqual((lower.start_ms, lower.in_ms, lower.duration_ms), (0, 0, 3000))
        track = editor.project.track(lower.track_id) if hasattr(editor.project, "track") else next(
            item for item in editor.project.tracks if item.id == lower.track_id)
        self.assertEqual(track.kind, "Video")
        self.assertEqual(len(editor.project.tracks), tracks_before + 1)
        # A second reframe of the top clip reuses its crop instead of adding another.
        editor.reframe_clip("c", top, lower_values=bottom)
        self.assertEqual([e.kind for e in editor.project.clip("c").effects], ["transform", "crop"])
        editor.undo()
        editor.undo()
        self.assertEqual([clip.id for clip in editor.project.clips], ["c"])
        self.assertEqual(len(editor.project.tracks), tracks_before)
        # The old call without lower_values still makes one clip.
        editor.reframe_clip("c", {"x": [(0, 5.0)]})
        self.assertEqual(len(editor.project.clips), 1)


class ShotResetTests(unittest.TestCase):
    def setUp(self):
        self.project = Project.new()
        self.project.width, self.project.height, self.project.fps = 90, 160, 10
        self.source = Source("s", "clip.mp4", "clip", "Video", 3000, True, False, 320, 180, 10)

    def test_the_framing_jumps_at_a_shot_change(self):
        track = [(60, 70, 40, 40)] * 15 + [(200, 70, 40, 40)] * 15
        glide = tracking.reframe_keyframes(self.project, self.source, track, start_clock_ms=0, fps=10,
                                           smoothing_ms=500)
        jump = tracking.reframe_keyframes(self.project, self.source, track, start_clock_ms=0, fps=10,
                                          smoothing_ms=500, cuts=[15])
        before, after = glide["x"][0][1], glide["x"][-1][1]
        self.assertNotEqual(glide["x"][14][1], before, "Without the shot change the pan glides across the cut")
        values = dict(jump["x"])
        self.assertEqual(values[1400], before, "The last frame of the first shot keeps its own framing")
        self.assertEqual(values[1500], after, "The first frame of the next shot already has the new framing")
        self.assertEqual(len({value for time_ms, value in jump["x"] if time_ms < 1500}), 1)
        self.assertEqual(len({value for time_ms, value in jump["x"] if time_ms >= 1500}), 1)

    def test_cut_frames_keep_their_keys_when_keys_are_thinned(self):
        with patch("effects.MAX_KEYFRAMES", 8):
            kept = tracking._kept_frames(100, [37])
        self.assertIn(36, kept)
        self.assertIn(37, kept)
        self.assertIn(0, kept)
        self.assertIn(99, kept)
        self.assertLessEqual(len(kept), 8)

    def test_shot_times_become_frame_indices_inside_the_range(self):
        frames = tracking.shot_frames("x.mp4", in_ms=1000, duration_ms=3000, fps=10, shots=[500, 1000, 2500, 3990,
                                                                                            4000, 6000])
        self.assertEqual(frames, [15, 30])
        self.assertEqual(tracking.shot_frames("x.mp4", in_ms=0, duration_ms=2000, fps="30000/1001", shots=[1001]),
                         [30])
        with patch("planner.scene_changes", side_effect=engine.MediaError("no")):
            self.assertEqual(tracking.shot_frames("x.mp4", in_ms=0, duration_ms=2000, fps=10), [])


class AutoChoiceTests(unittest.TestCase):
    def test_auto_picks_by_content(self):
        two = [[(40, 50, 40, 40), (220, 60, 36, 36)]] * 8 + [[(40, 50, 40, 40)]] * 2
        self.assertEqual(tracking.choose_mode(two, [0.01] * 10, 320), "two speakers")
        one = [[(140, 50, 40, 40)]] * 10
        self.assertEqual(tracking.choose_mode(one, [0.2] * 10, 320), "speaker")
        close = [[(120, 50, 40, 40), (165, 60, 40, 40)]] * 10   # Two faces close together: one shot of a speaker.
        self.assertEqual(tracking.choose_mode(close, [0.0] * 10, 320), "speaker")
        small = [[(40, 50, 40, 40), (220, 60, 8, 8)]] * 10      # A big face and a tiny one (a photo behind).
        self.assertEqual(tracking.choose_mode(small, [0.0] * 10, 320), "speaker")
        screen = [0.0, 0.002, 0.003, 0.0, 0.004, 0.002, 0.0, 0.003, 0.001, 0.002]
        self.assertEqual(tracking.choose_mode([[]] * 10, screen, 320), "screen recording")
        self.assertEqual(tracking.choose_mode([], screen, 320), "screen recording", "No face model: no faces")
        self.assertEqual(tracking.choose_mode([[]] * 10, [0.5] * 10, 320), "fixed", "Moving everywhere: centred")
        self.assertEqual(tracking.choose_mode([[]] * 10, [0.0] * 10, 320), "fixed", "A still picture: centred")


class ScreenFollowTests(unittest.TestCase):
    def test_frame_changes_follow_a_moving_square_on_a_still_background(self):
        import numpy as np
        frames = []
        for n in range(12):
            frame = np.full((90, 160), 60, dtype=np.uint8)
            frame[10:30, 10:60] = 120          # A still panel.
            x, y = 20 + 8 * n, 40 + 2 * n
            frame[y:y + 6, x:x + 6] = 255      # The cursor.
            frames.append(frame)
        frames.append(frames[-1].copy())        # Nothing changes: no change found.
        frames.append(np.full((90, 160), 200, dtype=np.uint8))  # Everything changes: a new shot, not a cursor.
        changes = tracking.frame_changes(frames)
        self.assertIsNone(changes[0])
        for n in range(1, 12):
            cx, cy, share = changes[n]
            self.assertAlmostEqual(cx, 20 + 8 * n - 4 + 3, delta=1.0)   # Between the old and the new place.
            self.assertAlmostEqual(cy, 40 + 2 * n - 1 + 3, delta=1.0)
            self.assertLess(share, 0.01)
        self.assertIsNone(changes[12])
        self.assertTrue(math.isnan(changes[13][0]))
        track = tracking.change_track(changes, 320, 180, scale_x=2, scale_y=2)
        self.assertEqual(len(track), 14)
        for got, wanted in zip(track[0], (160 - 320 / 6, 90 - 30, 320 / 3, 60)):
            self.assertAlmostEqual(got, wanted, places=6, msg="Before any change: the middle")
        self.assertAlmostEqual(centre_x(track[11]), 2 * changes[11][0], places=4)
        self.assertEqual(track[12], track[11], "Held while nothing changes")
        self.assertEqual(track[13], track[11], "Held over a whole-picture change")


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class ReframeTrackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_reframe_modes_")
        folder = Path(cls.fixtures.name)
        cls.two = make_video(folder, "two.mp4", TWO_SQUARES)
        cls.screen = make_video(folder, "screen.mp4", SCREEN)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def test_two_speakers_follow_each_square(self):
        result = tracking.reframe_track(self.two, mode="two speakers", in_ms=0, duration_ms=3000, fps=10,
                                        detector_factory=BlobDetector, shots=[])
        self.assertEqual(result.mode, "two speakers")
        self.assertFalse(result.chosen)
        left, right = result.tracks
        self.assertEqual(len(left), 30)
        self.assertEqual(len(right), 30)
        for n in (0, 10, 25):
            self.assertLessEqual(abs(left[n][0] - 60), 2, left[n])
            self.assertLessEqual(abs(left[n][1] - (40 + 2 * n)), 2, left[n])
            self.assertLessEqual(abs(right[n][0] - (180 + n)), 2, right[n])
            self.assertLessEqual(abs(right[n][1] - 80), 2, right[n])
        with self.assertRaises(engine.MediaError):
            tracking.reframe_track(self.two, mode="two speakers", in_ms=0, duration_ms=1000, fps=10, shots=[])

    def test_screen_recording_follows_the_cursor(self):
        result = tracking.reframe_track(self.screen, mode="screen recording", in_ms=0, duration_ms=3000, fps=10,
                                        shots=[])
        track = result.tracks[0]
        self.assertEqual(len(track), 30)
        for n in (5, 15, 28):
            t = n / 10
            self.assertLessEqual(abs(centre_x(track[n]) - (40 + 60 * t + 4)), 6, (n, track[n]))
            self.assertLessEqual(abs(centre_y(track[n]) - (50 + 20 * t + 4)), 6, (n, track[n]))
        self.assertGreater(centre_x(track[28]), centre_x(track[5]) + 100)

    def test_auto_chooses_from_the_picture(self):
        screen = tracking.reframe_track(self.screen, mode="auto", in_ms=0, duration_ms=3000, fps=10, shots=[])
        self.assertEqual((screen.mode, screen.chosen), ("screen recording", True), "No face model: the screen")
        two = tracking.reframe_track(self.two, mode="auto", in_ms=0, duration_ms=3000, fps=10,
                                     detector_factory=BlobDetector, shots=[])
        self.assertEqual(two.mode, "two speakers")
        self.assertEqual(len(two.tracks), 2)

    def test_the_rendered_stack_shows_one_speaker_in_each_half(self):
        import cv2
        import numpy as np
        graph = ("color=c=black:s=320x180:r=10:d=1[bg];color=c=red:s=40x40:r=10:d=1[a];"
                 "color=c=blue:s=40x40:r=10:d=1[b];[bg][a]overlay=x=50:y=70[one];[one][b]overlay=x=230:y=70,"
                 "format=yuv420p")
        folder = Path(self.fixtures.name)
        video = make_video(folder, "red_blue.mp4", graph)
        project = Project.new()
        project.width, project.height, project.fps = 1080, 1920, 10
        source = engine.probe_media(video)
        source.id = "s"
        project.sources = [source]
        project.clips = [Clip("c", "s", "v1", 0, 0, 1000)]
        editor = Editor(project)
        top = tracking.reframe_keyframes(project, source, [(50, 70, 40, 40)] * 10, start_clock_ms=0, fps=10,
                                         half="top")
        bottom = tracking.reframe_keyframes(project, source, [(230, 70, 40, 40)] * 10, start_clock_ms=0, fps=10,
                                            half="bottom")
        editor.reframe_clip("c", top, lower_values=bottom)
        target = folder / "stack.png"
        engine.render_frame(editor.project, 500, target, height=640, overwrite=True)
        picture = cv2.imread(str(target))
        half = picture.shape[0] // 2
        for part, shown, hidden in ((picture[:half], 2, 0), (picture[half:], 0, 2)):
            seen = (part[:, :, shown] > 150) & (part[:, :, hidden] < 100)
            other = (part[:, :, hidden] > 150) & (part[:, :, shown] < 100)
            self.assertGreater(int(seen.sum()), 1000)
            self.assertEqual(int(other.sum()), 0, "The other speaker is not in this half")
            ys, _xs = np.nonzero(seen)
            self.assertAlmostEqual(ys.mean(), half / 2, delta=4, msg="The face is in the middle of its half")

    def test_shot_changes_reach_the_result(self):
        result = tracking.reframe_track(self.screen, mode="screen recording", in_ms=1000, duration_ms=2000, fps=10,
                                        shots=[1500, 2500])
        self.assertEqual(result.cuts, [5, 15])
        off = tracking.reframe_track(self.screen, mode="screen recording", in_ms=0, duration_ms=1000, fps=10,
                                     shots=[500], reset_at_shots=False)
        self.assertEqual(off.cuts, [])
        with self.assertRaises(ValueError):
            tracking.reframe_track(self.screen, mode="wobble", in_ms=0, duration_ms=1000, fps=10)


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class ReframeDialogModesTests(unittest.TestCase):
    """The dialog offers the modes and makes the two-speaker stack in one undo step."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_reframe_modes_ui_")
        cls.fixture = make_video(Path(cls.fixtures.name), "two.mp4", TWO_SQUARES)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def wait_idle(self, window):
        from PySide6.QtTest import QTest
        deadline = time.monotonic() + 60
        while window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(window.job)

    def test_two_speakers_from_the_dialog(self):
        from PySide6.QtWidgets import QDialog, QMessageBox
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom_reframe_modes_win_") as folder:
            root = Path(folder)
            media = root / "two.mp4"
            shutil.copyfile(self.fixture, media)
            model = root / "yunet.onnx"
            model.write_bytes(b"0" * 150_000)
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            window._error = Mock()
            window.show()
            self.app.processEvents()
            modal = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
            modal.start()
            try:
                window.editor.set_sequence_settings(width=320, height=180, fps=10)
                window.editor.mark_saved()
                window._refresh()
                window.import_files([media])
                self.wait_idle(window)
                source_id = window.editor.project.sources[0].id
                clip_id = window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
                window.editor.reset(window.editor.project)
                window._refresh()
                window.timeline.set_selected(clip_id)
                window._seek_timeline(0)
                seen = {}

                def fake_track(path, **options):
                    seen.update(options)
                    left = [(60, 40 + 2 * n, 30, 30) for n in range(30)]
                    right = [(180 + n, 80, 30, 30) for n in range(30)]
                    return tracking.ReframeTrack("two speakers", [left, right], [12])

                def choose_two(dialog):
                    subject = window._reframe_subject
                    self.assertEqual([subject.itemData(row) for row in range(subject.count())],
                                     ["mask", "face", "two", "screen", "auto"])
                    self.assertTrue(all(subject.model().item(row).isEnabled() for row in range(1, 5)))
                    subject.setCurrentIndex(3)
                    self.assertTrue(window._reframe_dialog[2].isEnabled(), "A screen recording can be followed")
                    subject.setCurrentIndex(0)
                    self.assertFalse(window._reframe_dialog[2].isEnabled(), "No mask: nothing to follow")
                    subject.setCurrentIndex(2)
                    self.assertTrue(window._reframe_dialog[2].isChecked())
                    self.assertTrue(window._reframe_shots.isChecked())
                    return QDialog.DialogCode.Accepted
                # Every status message is kept: the paused-frame update may replace the last one right after the job
                # (it did in the full suite run 11: "Updating paused frame...").
                bar = window.statusBar()
                with patch.dict(os.environ, {"CUTROOM_FACE_MODEL": str(model)}), \
                        patch.object(tracking, "reframe_track", side_effect=fake_track), \
                        patch.object(QDialog, "exec", new=choose_two), \
                        patch.object(bar, "showMessage", wraps=bar.showMessage) as shown:
                    window.reframe_dialog()
                    self.assertIsNotNone(window.job)
                    history = window.editor.history()[1]
                    self.wait_idle(window)
                self.assertEqual(seen["mode"], "two speakers")
                self.assertEqual(seen["model"], model)
                self.assertTrue(seen["reset_at_shots"])
                project = window.editor.project
                self.assertEqual((project.width, project.height), (1080, 1920))
                self.assertEqual(window.editor.history()[1], history + 1, "The stack is one undo step")
                clips = [clip for clip in project.clips if clip.source_id == source_id]
                self.assertEqual(len(clips), 2)
                upper = project.clip(clip_id)
                lower = next(clip for clip in clips if clip.id != clip_id)
                self.assertFalse(lower.sound)
                self.assertEqual(upper.effects[0].params.get("y"), -480.0)
                self.assertEqual(lower.effects[0].params.get("y"), 480.0)
                keys = {k.time_ms: k.value for k in lower.effects[0].keyframes["x"]}
                self.assertIn(1100, keys)
                self.assertIn(1200, keys, "The frames on both sides of the shot change keep their keys")
                self.assertTrue(any("speaker" in str(call.args[0]) for call in shown.call_args_list if call.args),
                                [call.args for call in shown.call_args_list])
                window._error.assert_not_called()
            finally:
                modal.stop()
                window.live_playback.stop()
                window.live_preview.stop()
                if window.job:
                    window.job.cancel()
                    self.wait_idle(window)
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
