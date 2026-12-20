"""Phase B vision, the core part (docs/PHASE_B_VISION.md section 1): content keys, the shot / frame / face caches,
the sampler and its cap, the face map through a clip's fit and Transform, the graphic boxes, the picture under the
titles, thumbnail scores, observe() on changed ranges, the pause and the cancel, and the window filling the caches
after an import while holding during playback. Real FFmpeg on lavfi files made in a temporary folder; faces come
from a fake detector (no face model is ever downloaded)."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from effects import Graphic
import media_engine as engine
from project import Editor
import vision

FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def ffmpeg(*arguments):
    subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", *arguments],
                   check=True, capture_output=True, timeout=120, creationflags=FLAGS)


def joined(path, first, second):
    """Two lavfi pictures one after the other in one H.264 file."""
    ffmpeg("-f", "lavfi", "-i", first, "-f", "lavfi", "-i", second, "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]",
           "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30", str(path))
    return path


def single(path, picture, *filters):
    ffmpeg("-f", "lavfi", "-i", picture, *filters, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
           "-g", "30", str(path))
    return path


class FakeDetector:
    """A face a quarter of the frame in from the top left, a quarter of its size (score 0.9), and a weak one (0.3)
    that must be dropped. Counts its calls."""
    calls = 0
    sizes = []

    def __init__(self, model, size):
        self.size = size
        FakeDetector.sizes.append(size)

    def detect(self, frame):
        import numpy as np
        FakeDetector.calls += 1
        height, width = frame.shape[:2]
        assert (width, height) == self.size
        face = [width / 4, height / 4, width / 4, height / 4] + [0.0] * 10 + [0.9]
        weak = [0.0, 0.0, 10.0, 10.0] + [0.0] * 10 + [0.3]
        return 2, np.array([face, weak], dtype=np.float32)


class Counting:
    """Wraps a function and counts its calls."""

    def __init__(self, function):
        self.function, self.calls = function, 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return self.function(*args, **kwargs)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe are needed")
class VisionCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])  # Titles are rasterized through Qt.
        if not vision.tracking.available():
            raise unittest.SkipTest("OpenCV and numpy are needed")
        cls.media = tempfile.TemporaryDirectory(prefix="cutroom-vision-media-")
        root = Path(cls.media.name)
        # 12 s of 960x540: 6 s of testsrc2, a hard cut at 6.000 s, 6 s of colour bars.
        cls.talk = joined(root / "talk.mp4", "testsrc2=size=960x540:rate=30:duration=6",
                          "smptebars=size=960x540:rate=30:duration=6")
        cls.dark = joined(root / "dark.mp4", "color=black:size=320x180:rate=30:duration=2",
                          "testsrc2=size=320x180:rate=30:duration=2")
        cls.sharp = single(root / "sharp.mp4", "testsrc2=size=640x360:rate=30:duration=3")
        cls.blurred = single(root / "blurred.mp4", "testsrc2=size=640x360:rate=30:duration=3", "-vf",
                             "gblur=sigma=8")
        cls.black = single(root / "black.mp4", "color=black:size=640x360:rate=30:duration=3")
        cls.pan = single(root / "pan.mp4", "testsrc2=size=1280x720:rate=30:duration=3", "-vf",
                         "crop=w=640:h=360:x='min(600,t*600)':y=100")
        cls.still = root / "still.png"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=size=400x300", "-frames:v", "1", str(cls.still))

    @classmethod
    def tearDownClass(cls):
        cls.media.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-vision-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        FakeDetector.calls, FakeDetector.sizes = 0, []
        self.store = vision.VisionStore(self.root / "data", detector_factory=FakeDetector)

    def editor_with(self, path, *, width=1920, height=1080, duration=None, start=0, track="v1"):
        editor = Editor()
        editor.set_sequence_settings(width=width, height=height, fps=30)
        source = editor.add_source(engine.probe_media(path))
        clip = editor.add_clip(source, track, start, 0, duration)
        return editor, clip

    # -- the caches --------------------------------------------------------------------------------------------
    def test_content_keys_are_stable_by_content_and_differ_between_files(self):
        key = vision.content_key(self.talk)
        self.assertEqual(len(key), 64)
        vision._KEYS.clear()
        self.assertEqual(vision.content_key(self.talk), key, "Stable when read again")
        copy = shutil.copyfile(self.talk, self.root / "renamed copy.mp4")
        self.assertEqual(vision.content_key(copy), key, "A copy under another name keeps its caches")
        self.assertNotEqual(vision.content_key(self.dark), key)
        self.assertNotEqual(vision.content_key(self.sharp), vision.content_key(self.blurred))
        with open(copy, "ab") as handle:
            handle.write(b"changed")
        self.assertNotEqual(vision.content_key(copy), key, "A changed file gets new caches")
        with self.assertRaisesRegex(engine.MediaError, "missing"):
            vision.content_key(self.root / "nothing.mp4")

    def test_shots_are_found_once_and_cached_by_content_key(self):
        counting = Counting(vision._run)
        with patch.object(vision, "_run", counting):
            shots = self.store.shots(self.talk)
            self.assertEqual(len(shots), 1, shots)
            self.assertAlmostEqual(shots[0], 6000, delta=40)
            self.assertEqual(counting.calls, 1, "12 s is one chunk: one FFmpeg run")
            again = vision.VisionStore(self.root / "data")  # A new store on the same folder reads the file.
            self.assertEqual(again.shots(self.talk), shots)
            copy = shutil.copyfile(self.talk, self.root / "copy.mp4")
            self.assertEqual(again.shots(copy), shots)
            self.assertEqual(self.store.shots(self.still), [], "A still picture has no shots")
        self.assertEqual(counting.calls, 1, "The second, third and fourth look ran no FFmpeg")
        self.assertEqual(shots, vision.planner.scene_changes(self.talk), "The planner's own detector")
        self.assertTrue((self.root / "data" / "vision" / "shots" / f"{vision.content_key(self.talk)}.json").is_file())
        # A minute at a time on a long file; a cut right on a chunk's edge is still found (each starts 1 s early).
        chunked = vision.VisionStore(self.root / "chunked")
        counting = Counting(vision._run)
        with patch.object(vision, "SHOT_CHUNK_MS", 6000), patch.object(vision, "_run", counting):
            self.assertEqual(chunked.shots(self.talk), shots)
        self.assertEqual(counting.calls, 2)

    def test_shot_chunks_done_are_kept_across_a_cancel(self):
        cancel = threading.Event()
        runs = []
        original = vision._run

        def run(arguments, *args, **kwargs):
            runs.append(arguments)
            if len(runs) == 2:
                cancel.set()
            return original(arguments, *args, **kwargs)
        with patch.object(vision, "SHOT_CHUNK_MS", 4000), patch.object(vision, "_run", run):
            with self.assertRaises(engine.RenderCancelled):
                self.store.shots(self.talk, cancel)
            self.assertEqual(len(runs), 2)
            shots = self.store.shots(self.talk)
        rest = -(-(self.store.info(self.talk)["duration_ms"] - 4000) // 4000)
        self.assertEqual(len(runs), 2 + rest, "The first chunk was not read again")
        self.assertEqual(len(shots), 1)
        self.assertAlmostEqual(shots[0], 6000, delta=40)

    def test_frames_are_read_in_batches_of_one_ffmpeg_call_and_cached(self):
        counting = Counting(vision._run)
        times = list(range(100, 11000, 500))  # 22 times: two batches.
        with patch.object(vision, "_run", counting):
            frames = self.store.frames(self.talk, times)
            self.assertEqual(counting.calls, 2, "One FFmpeg call per batch of 16")
            self.assertEqual(self.store.frames(self.talk, list(reversed(times))), list(reversed(frames)))
            self.assertEqual(counting.calls, 2, "Cached: no FFmpeg the second time")
            last = self.store.frames(self.talk, [60_000])[0]
            still = self.store.frames(self.still, [0, 4000])
        self.assertEqual(counting.calls, 4)
        folder = self.root / "data" / "vision" / "frames" / vision.content_key(self.talk)
        self.assertEqual(frames[0], folder / "100.jpg")
        picture = vision._picture(frames[0])
        self.assertEqual(picture.shape[:2], (360, 640), "360 px high")
        self.assertGreater(abs(int(vision._picture(frames[0]).mean()) - int(vision._picture(frames[-1]).mean())), 3,
                           "The bars after the cut are another picture")
        self.assertTrue(last.is_file() and last.parent == folder, "Past the end: the last frame")
        self.assertEqual(still[0], still[1], "Every time of a still is the picture")
        self.assertEqual(vision._picture(still[0]).shape[:2], (300, 400), "Never more than the file's own height")
        self.assertEqual(list(folder.glob(".*")), [], "No temporary files left")
        with self.assertRaisesRegex(ValueError, "16 to 2160"):
            self.store.frames(self.talk, [0], height=8)

    # -- the sampler -------------------------------------------------------------------------------------------
    def test_sample_points_give_each_reason_and_the_cap_keeps_those_nearest_graphics(self):
        editor, clip = self.editor_with(self.talk)
        editor.add_graphic(Graphic(kind="text", text="Title"), "v2", 2500, 1000, "Title")
        points = vision.sample_points(editor.project, self.store)
        self.assertEqual([(point.timeline_ms, point.reason) for point in points],
                         [(100, "cut"), (3000, "graphic"), (4000, "steady"), (6100, "shot"), (10000, "steady"),
                          (11900, "cut")])
        self.assertEqual({point.clip_id for point in points}, {clip})
        self.assertEqual({point.path for point in points}, {str(self.talk)})
        self.assertEqual([point.source_ms for point in points][:2], [100, 3000])
        without_store = vision.sample_points(editor.project)
        self.assertNotIn("shot", {point.reason for point in without_store}, "No store: no shots")
        with patch.object(vision, "MAX_POINTS", 3):
            capped = vision.sample_points(editor.project, self.store)
        self.assertEqual([(point.timeline_ms, point.reason) for point in capped],
                         [(100, "cut"), (3000, "graphic"), (4000, "steady")], "The ones nearest the graphic")
        # A sped-up clip later on the timeline: source times follow its speed; a still has no steady points.
        editor.set_clip_speed(clip, 2.0)
        still = editor.add_source(engine.probe_media(self.still))
        picture = editor.add_clip(still, "v1", 20000, 0, 9000)
        points = vision.sample_points(editor.project, self.store)
        fast = [point for point in points if point.clip_id == clip]
        self.assertEqual([(point.timeline_ms, point.source_ms) for point in fast][:3],
                         [(100, 200), (3000, 6000), (3100, 6200)], "The middle of the title, the shot 100 ms in")
        self.assertEqual([point.reason for point in points if point.clip_id == picture], ["cut", "cut"])

    # -- faces -------------------------------------------------------------------------------------------------
    def test_faces_map_to_canvas_boxes_through_the_fit_and_the_transform(self):
        editor, clip = self.editor_with(self.talk)
        found = self.store.faces(self.talk, [1000, 1000, 2000])
        self.assertEqual(found[1000], [(240.0, 135.0, 240.0, 135.0, 0.9)], "Source pixels; the weak face dropped")
        self.assertEqual(FakeDetector.sizes, [(320, 180)], "YuNet sees at most 320 px")
        self.assertEqual(FakeDetector.calls, 2)
        self.assertEqual(vision.face_boxes(editor.project, self.store, 1000), [(480.0, 270.0, 480.0, 270.0)],
                         "Fitted: twice the source pixels on the 1920 x 1080 canvas")
        editor.set_transform_values(clip, {"scale": 0.5, "x": 100.0, "y": -50.0})
        self.assertEqual(vision.face_boxes(editor.project, self.store, 1000), [(820.0, 355.0, 240.0, 135.0)],
                         "Scaled about the centre and moved")
        self.assertEqual(vision.face_boxes(editor.project, self.store, 1100), [(820.0, 355.0, 240.0, 135.0)],
                         "Within 250 ms the cached sample stands in")
        self.assertEqual(FakeDetector.calls, 2, "Cached")
        vertical, _clip = self.editor_with(self.talk, width=720, height=1280)
        self.assertEqual(vision.face_boxes(vertical.project, self.store, 2000), [(180.0, 538.8, 180.0, 101.2)],
                         "A 16:9 picture letterboxed in a 9:16 sequence")
        self.assertEqual(vision.face_boxes(editor.project, self.store, 13000), [], "Nothing shown, no faces")
        nothing = vision.VisionStore(self.root / "empty")
        self.assertFalse(nothing.available(), "No face model in this data folder")
        self.assertEqual(nothing.faces(self.talk, [1000]), {})
        self.assertEqual(vision.face_boxes(editor.project, nothing, 1000), [])
        self.assertTrue((self.root / "data" / "vision" / "faces" / f"{vision.content_key(self.talk)}.json").is_file())

    def test_a_face_under_an_opaque_picture_above_is_hidden_and_a_picture_in_picture_adds_its_own(self):
        editor, clip = self.editor_with(self.talk)
        corner = editor.add_clip(editor.project.clips[0].source_id, "v2", 0, 0, 4000)
        editor.set_transform_values(corner, {"scale": 0.25, "x": 600.0, "y": -300.0})
        boxes = vision.face_boxes(editor.project, self.store, 1000)
        self.assertIn((480.0, 270.0, 480.0, 270.0), boxes, "The full-frame picture's face")
        self.assertEqual(len(boxes), 2, boxes)
        editor.set_transform_values(corner, {"scale": 1.0, "x": 0.0, "y": 0.0})
        self.assertEqual(vision.face_boxes(editor.project, self.store, 1000), [(480.0, 270.0, 480.0, 270.0)],
                         "The top picture covers the canvas: only its face")

    # -- graphics ----------------------------------------------------------------------------------------------
    def test_graphic_boxes_of_a_caption_a_title_a_shape_and_a_motion_title(self):
        from motion_templates import starter_title
        editor, _clip = self.editor_with(self.talk)
        captions = editor.add_track("Video")
        editor.rename_track(captions, "Captions")
        caption = editor.add_graphic(Graphic(kind="text", text="Hello", x=150, y=800, width=1620, height=200),
                                     captions, 0, 2000, "Hello")
        # x 100: effects.Graphic's own default (80, 80) is placed inside the 5 % title-safe margin by add_graphic.
        title = editor.add_graphic(Graphic(kind="text", text="Title", x=100, y=80, width=600, height=120), "v2",
                                   1000, 3000, "Title")
        shapes = editor.add_track("Video")
        shape = editor.add_graphic(Graphic(kind="rectangle", text="", x=100, y=100, width=200, height=100), shapes,
                                   0, 5000, "Box")
        editor.set_transform_values(shape, {"x": 50.0, "y": 20.0})
        self.assertEqual(vision.graphic_boxes(editor.project, 1500), [
            (title, (100.0, 80.0, 600.0, 120.0), "title"), (caption, (150.0, 800.0, 1620.0, 200.0), "caption"),
            (shape, (150.0, 120.0, 200.0, 100.0), "graphic")], "Bottom layer first; the shape moved by its Transform")
        self.assertEqual([item[0] for item in vision.graphic_boxes(editor.project, 4500)], [shape], "Only what shows")
        editor.set_clips_enabled([shape], False)
        self.assertEqual(vision.graphic_boxes(editor.project, 4500), [], "A disabled clip shows nothing")
        editor.insert_motion_title(starter_title(editor.project, "Lower Third"), 6000)
        (motion, box, role), = vision.graphic_boxes(editor.project, 7000)
        self.assertEqual(role, "title")
        self.assertEqual(box, (96.0, 756.0, 1152.0, 237.6), "The box around the composition's own layers")
        self.assertEqual(vision.graphic_boxes(editor.project, 9500), [], "After the motion title's end")

    # -- the picture under the graphics ------------------------------------------------------------------------
    def test_frame_luma_is_black_under_a_title_over_a_black_section_and_not_elsewhere(self):
        editor, _clip = self.editor_with(self.dark, width=320, height=180)
        editor.add_graphic(Graphic(kind="text", text="Over black", x=0, y=0, width=320, height=180,
                                   background="#ffffff"), "v2", 0, 4000, "Title")
        counting = Counting(engine.render_frame)
        with patch.object(engine, "render_frame", counting):
            dark = vision.frame_luma(editor.project, 1000, self.store)
            bright = vision.frame_luma(editor.project, 3000, self.store)
            self.assertLess(dark, vision.BLACK_LUMA, "The white title is not part of the picture under it")
            self.assertGreater(bright, 40)
            self.assertEqual(counting.calls, 2)
            title = editor.project.clips[-1].id
            editor.set_transform_values(title, {"x": 40.0})
            self.assertEqual(vision.frame_luma(editor.project, 1000, self.store), dark)
            self.assertEqual(counting.calls, 2, "Moving the title renders nothing again")
            self.assertEqual(vision.frame_luma(editor.project, 6000, self.store), 0.0, "Past the end")
        empty = Editor()
        self.assertEqual(vision.frame_luma(empty.project, 0, self.store), 0.0, "No picture: the black canvas")

    def test_observe_finds_a_title_over_black_and_where_the_picture_starts(self):
        editor, _clip = self.editor_with(self.dark, width=320, height=180)
        black_title = editor.add_graphic(Graphic(kind="text", text="Too soon"), "v2", 0, 1800, "Title")
        later = editor.add_graphic(Graphic(kind="text", text="Fine"), "v2", 2500, 1000, "Later")
        seen = vision.observe(editor.project, self.store)
        record = seen.black_under[black_title]
        self.assertEqual(record["black_fraction"], 1.0)
        self.assertAlmostEqual(record["first_bright_ms"], 2000, delta=40, msg="The first frame of the picture")
        self.assertEqual(seen.black_under[later]["black_fraction"], 0.0)
        self.assertIsNone(seen.black_under[later]["first_bright_ms"])
        self.assertEqual(seen.summary()["black_titles"], 1)

    # -- thumbnails --------------------------------------------------------------------------------------------
    def test_thumbnail_scores_rank_a_sharp_well_exposed_frame_above_a_black_and_a_blurred_one(self):
        scores = {}
        for name, path in (("sharp", self.sharp), ("blurred", self.blurred), ("black", self.black)):
            editor, _clip = self.editor_with(path, width=640, height=360)
            (best,) = vision.thumbnail_scores(editor.project, self.store, 1)
            scores[name] = best
        self.assertGreater(scores["sharp"]["score"], scores["blurred"]["score"] + 0.15, scores)
        self.assertGreater(scores["blurred"]["score"], scores["black"]["score"] + 0.15, scores)
        self.assertTrue(scores["sharp"]["why"].startswith("Sharp, well exposed"), scores["sharp"])
        self.assertTrue(scores["blurred"]["why"].startswith("Blurred"), scores["blurred"])
        self.assertIn("black", scores["black"]["why"])
        self.assertNotIn("motion blur", scores["sharp"]["why"] + scores["blurred"]["why"], "Nothing moves there")
        # A camera pan for the first second, then a still picture: the moving frame scores lower.
        editor, _clip = self.editor_with(self.pan, width=640, height=360)
        moving, steady = sorted(vision.thumbnail_scores(editor.project, self.store, 6), key=lambda pick: pick["ms"])
        self.assertEqual((moving["ms"], steady["ms"]), (100, 2900))
        self.assertIn("motion blur", moving["why"])
        self.assertGreater(steady["score"], moving["score"])
        editor = Editor()
        editor.set_sequence_settings(width=640, height=360, fps=30)
        for start, path in ((0, self.black), (3000, self.blurred), (6000, self.sharp)):
            editor.add_clip(editor.add_source(engine.probe_media(path)), "v1", start, 0, 3000)
        picks = vision.thumbnail_scores(editor.project, self.store, 2)
        self.assertEqual(len(picks), 2)
        self.assertTrue(all(6000 <= pick["ms"] < 9000 for pick in picks), picks)
        self.assertGreaterEqual(abs(picks[0]["ms"] - picks[1]["ms"]), 1000, "Spaced apart")
        self.assertEqual(set(picks[0]), {"ms", "score", "why"})
        self.assertEqual(vision.thumbnail_scores(Editor().project, self.store), [], "No picture, no thumbnails")

    def test_a_vision_models_opinion_is_mixed_in_when_a_provider_can_see(self):
        editor, _clip = self.editor_with(self.sharp, width=640, height=360)
        plain = vision.thumbnail_scores(editor.project, self.store, 2)
        provider = Mock(supports_images=True)
        module = Mock()
        module.thumbnail_opinion = Mock(side_effect=lambda _provider, frames, cancel=None: [0.0] + [None] * (
            len(frames) - 1))  # The best frame scored 0, the other given no opinion (None).
        with patch.dict("sys.modules", {"vision_models": module}):
            judged = vision.thumbnail_scores(editor.project, self.store, 2, provider=provider)
        self.assertEqual(judged[0], plain[1], "No opinion: its own score stands, and it is the best now")
        self.assertEqual(judged[1]["ms"], plain[0]["ms"])
        self.assertLess(judged[1]["score"], plain[0]["score"])
        self.assertIn("vision model rates it 0/10", judged[1]["why"])
        frames = module.thumbnail_opinion.call_args.args[1]
        self.assertEqual(len(frames), 2)
        self.assertTrue(all(Path(frame).suffix == ".jpg" and Path(frame).is_file() for frame in frames))
        module.thumbnail_opinion.side_effect = RuntimeError("model gone")
        with patch.dict("sys.modules", {"vision_models": module}):
            self.assertEqual(vision.thumbnail_scores(editor.project, self.store, 2, provider=provider), plain,
                             "A failing model changes nothing")
        self.assertEqual(vision.thumbnail_scores(editor.project, self.store, 2, provider=Mock(supports_images=False)),
                         plain, "A provider that cannot see is not asked")

    # -- observe -----------------------------------------------------------------------------------------------
    def test_observe_looks_only_at_changed_ranges_and_merges_into_the_last_look(self):
        editor, clip = self.editor_with(self.talk)
        title = editor.add_graphic(Graphic(kind="text", text="Title", x=800, y=200, width=600, height=120), "v2",
                                   2500, 1000, "Title")
        full = vision.observe(editor.project, self.store)
        self.assertEqual(full.times(), [100, 3000, 4000, 6100, 10000, 11900])
        self.assertTrue(full.faces_available)
        self.assertEqual(full.faces[3000], [(480.0, 270.0, 480.0, 270.0)])
        self.assertEqual(full.graphics[3000], [(title, (800.0, 200.0, 600.0, 120.0), "title")])
        self.assertEqual(full.graphics[100], [])
        self.assertEqual(full.faces_at(2990), full.faces[3000])
        self.assertTrue(all(path.is_file() for paths in full.frames.values() for path in paths))
        self.assertEqual(full.notes, [])
        self.assertEqual(full.scenes, {})
        self.store.save_scenes(self.talk, [{"start_ms": 0, "end_ms": 6000, "description": "test pattern",
                                            "objects": [], "tags": []}])
        editor.set_transform_values(title, {"y": 300.0})
        counting = Counting(vision._run)
        with patch.object(vision, "_run", counting):
            part = vision.observe(editor.project, self.store, changed=[(2500, 3500)])
        self.assertEqual(counting.calls, 0, "Every frame there was cached")
        self.assertEqual(part.changed, [(2500, 3500)])
        self.assertEqual(part.times(), [3000])
        self.assertEqual(list(part.black_under), [title])
        self.assertEqual(part.scenes[str(self.talk)][0]["description"], "test pattern")
        merged = full.merged(part)
        self.assertEqual(merged.times(), full.times())
        self.assertEqual(merged.graphics[3000], [(title, (800.0, 500.0, 600.0, 120.0), "title")], "The new look")
        self.assertEqual(merged.faces[100], full.faces[100], "Outside the change: the last look")
        self.assertEqual(vision.observe(editor.project, self.store, changed=[]).times(), [], "Nothing changed")
        blind = vision.observe(editor.project, vision.VisionStore(self.root / "blind"), luma=False)
        self.assertFalse(blind.faces_available)
        self.assertEqual(blind.notes, [vision.NO_FACE_MODEL], "Said once, never an error")
        self.assertEqual(set(map(tuple, blind.faces.values())), {()})
        self.assertEqual(blind.black_under, {})
        self.assertEqual({point.clip_id for point in full.points}, {clip})

    # -- pausing and cancelling --------------------------------------------------------------------------------
    def test_the_paused_event_holds_work_and_a_cancel_raises(self):
        counting = Counting(vision._run)
        self.store.paused.set()
        cancel = threading.Event()
        outcome = {}

        def work(times):
            try:
                outcome["frames"] = self.store.frames(self.talk, times, cancel=cancel)
            except engine.RenderCancelled as error:
                outcome["cancelled"] = str(error)
        with patch.object(vision, "_run", counting):
            worker = threading.Thread(target=work, args=([500, 1500],))
            worker.start()
            worker.join(0.6)
            self.assertTrue(worker.is_alive(), "Held while paused")
            self.assertEqual(counting.calls, 0, "No FFmpeg while paused")
            cancel.set()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertIn("cancelled", outcome["cancelled"])
            cancel.clear()
            worker = threading.Thread(target=work, args=([2500],))
            worker.start()
            worker.join(0.3)
            self.assertTrue(worker.is_alive())
            self.store.paused.clear()
            worker.join(30)
        self.assertEqual(counting.calls, 1, "It goes on once playback stops")
        self.assertTrue(outcome["frames"][0].is_file())
        cancel.set()
        for call in (lambda: self.store.shots(self.talk, cancel), lambda: vision.observe(Editor().project, self.store,
                                                                                        cancel=cancel),
                     lambda: vision.fill_caches(self.editor_with(self.talk)[0].project, self.store, cancel)):
            with self.assertRaises(engine.RenderCancelled):
                call()
        self.store.paused.set()
        self.assertEqual(self.store.frames(self.talk, [2500]), outcome["frames"],
                         "The interface thread is never held (only it can end the pause)")

    def test_playback_stops_a_running_ffmpeg_at_once_and_it_runs_again_after(self):
        long_run = [shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                    "testsrc2=size=1920x1080:rate=30:duration=600", "-f", "null", "-"]
        paused = threading.Event()
        threading.Timer(0.3, paused.set).start()
        started = time.monotonic()
        with self.assertRaises(vision.Interrupted):
            vision._run(long_run, paused=paused)
        self.assertLess(time.monotonic() - started, 5)
        launches = []
        popen = subprocess.Popen

        def launch(*args, **kwargs):
            launches.append(time.monotonic())
            return popen(*args, **kwargs)
        short_run = [shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                     "testsrc2=size=1920x1080:rate=30:duration=20", "-f", "null", "-"]
        outcome = {}
        worker = threading.Thread(target=lambda: outcome.update(result=self.store._ffmpeg(short_run)))
        with patch.object(vision.subprocess, "Popen", side_effect=launch):
            worker.start()
            self.assertTrue(self.wait_for(lambda: launches))
            self.store.paused.set()  # The owner presses Play.
            time.sleep(0.5)
            self.assertEqual(len(launches), 1, "Stopped, not started again while playing")
            self.assertTrue(worker.is_alive())
            self.store.paused.clear()
            worker.join(60)
        self.assertEqual(len(launches), 2, "Run again from the start after playback")
        self.assertEqual(outcome["result"][0], 0)

    @staticmethod
    def wait_for(condition, timeout=10):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.02)
        return condition()

    def test_a_cancel_stops_a_running_ffmpeg_at_once(self):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        started = time.monotonic()
        with self.assertRaises(engine.RenderCancelled):
            vision._run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                         "testsrc2=size=1920x1080:rate=30:duration=600", "-f", "null", "-"], cancel)
        self.assertLess(time.monotonic() - started, 5)

    def test_fill_caches_reads_shots_frames_and_faces_and_skips_what_cannot_be_read(self):
        editor, _clip = self.editor_with(self.talk)
        broken = self.root / "broken.mp4"
        broken.write_bytes(b"not a video at all" * 100)
        source = engine.probe_media(self.sharp)
        source.path = str(broken)
        editor.add_source(source)
        report = vision.fill_caches(editor.project, self.store)
        self.assertEqual(report["files"], 2)
        self.assertEqual(report["failed"], [str(broken)])
        self.assertTrue(report["faces"])
        key = vision.content_key(self.talk)
        frames = sorted((self.root / "data" / "vision" / "frames" / key).glob("*.jpg"))
        self.assertEqual(len(frames), report["points"])
        self.assertEqual(self.store.shots(self.talk)[0] // 100, 60)
        counting = Counting(vision._run)
        with patch.object(vision, "_run", counting):
            self.assertEqual(vision.fill_caches(editor.project, self.store, skip=[str(broken)])["failed"], [])
        self.assertEqual(counting.calls, 0, "The second fill is all cached")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe are needed")
class VisionWindowTests(unittest.TestCase):
    """The window fills the vision caches for the open project after an import (in the background, low priority)
    and holds while the timeline or the source monitor plays."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not vision.tracking.available():
            raise unittest.SkipTest("OpenCV and numpy are needed")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-vision-window-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.media = joined(self.root / "talk.mp4", "testsrc2=size=640x360:rate=30:duration=5",
                            "smptebars=size=640x360:rate=30:duration=5")
        modal = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        modal.start()
        self.addCleanup(modal.stop)

    def pump(self, condition, timeout=60):
        from PySide6.QtTest import QTest
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(20)
        self.app.processEvents()
        return condition()

    def test_the_window_fills_the_caches_after_an_import_and_holds_while_playing(self):
        from main_window import MainWindow
        from PySide6.QtMultimedia import QMediaPlayer
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = Mock()
        window.VISION_DELAY_MS = 50
        window.vision.detector_factory = FakeDetector
        window.show()
        self.app.processEvents()
        try:
            self.assertEqual(window.vision.root, self.root / "appdata" / "vision")
            window.live_playback.stateChanged.emit(True)
            self.assertTrue(window.vision.paused.is_set(), "The timeline plays: the analysis holds")
            window.import_files([self.media])
            self.assertTrue(self.pump(lambda: window.job is None))
            source = window.editor.project.sources[0]
            window._edit(lambda: window.editor.add_clip(source.id, "v1", 0, 0, 10000))
            self.assertTrue(self.pump(lambda: window._vision_job is not None, 10), "The analysis started")
            key = vision.content_key(self.media)
            shots = window.vision.root / "shots" / f"{key}.json"
            self.pump(lambda: False, 1.5)
            self.assertFalse(shots.exists(), "Nothing is read while the timeline plays")
            window.live_playback.stateChanged.emit(False)
            self.assertFalse(window.vision.paused.is_set())
            faces = window.vision.root / "faces" / f"{key}.json"
            self.assertTrue(self.pump(lambda: faces.is_file() and window._vision_job is None, 60), "Filled")
            self.assertAlmostEqual(window.vision.shots(self.media)[0], 5000, delta=40)
            points = vision.sample_points(window.editor.project, window.vision)
            folder = window.vision.frame_folder(self.media)
            self.assertTrue(all((folder / f"{point.source_ms}.jpg").is_file() for point in points))
            self.assertEqual(len(window.vision.faces(self.media, [point.source_ms for point in points])), len(points))
            self.assertEqual(window._vision_revision, window.editor.revision, "Done for this version of the edit")
            picks = window.thumbnail_scores(2)  # The extension host service (api.thumbnail_scores) on these caches.
            self.assertEqual(len(picks), 2)
            self.assertTrue(all(0 <= pick["ms"] < 10000 and pick["why"] for pick in picks), picks)
            window._transport_state_changed(QMediaPlayer.PlaybackState.PlayingState)
            self.assertTrue(window.vision.paused.is_set(), "The source monitor plays: held too")
            window._transport_state_changed(QMediaPlayer.PlaybackState.PausedState)
            self.assertFalse(window.vision.paused.is_set())
            window._error.assert_not_called()
        finally:
            window.live_playback.stop()
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()
        self.assertIsNone(window._vision_job)


if __name__ == "__main__":
    unittest.main()
