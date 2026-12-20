"""Object Mask (object_mask.py): a click masks an object and the mask follows it through the clip without a model.

The synthetic clip: a red, lightly textured 48 px square moving right over a textured blue-grey background, 320x180 at
15 fps for 3 s; from frame 30 it speeds up and leaves the picture. Checked: the click's mask and a dragged box's mask
cover the square; the followed mask covers it on every frame while it is in view (IoU >= 0.8) and not the
background; "lost" is reported once it has left; a seed in the middle is followed backwards too; the record is a
person-mask record (the Subject Isolation effect's graph reads the mask files); Blur Object and Recolour Object change
pixels only inside; mask.object is one undo; the optional model refuses without its file and checksum."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import media_engine as engine
import object_mask
from project import Editor, Project
import subject_isolation

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - the installer ships both
    cv2 = np = None

W, H, FPS, FRAMES, SIDE = 320, 180, 15, 45, 48


def square_at(index: int) -> tuple[int, int]:
    """Top-left corner of the square in frame ``index``."""
    if index < 30:
        return 40 + 5 * index, 60 + index // 3
    return 185 + 22 * (index - 29), 70


def truth(index: int, width=W, height=H):
    mask = np.zeros((height, width), dtype=bool)
    x, y = square_at(index)
    mask[max(0, y):max(0, min(height, y + SIDE)), max(0, x):max(0, min(width, x + SIDE))] = True
    return mask


def make_fixture(path: Path) -> None:
    rng = np.random.default_rng(7)
    background = np.zeros((H, W, 3), dtype=np.uint8)
    noise = rng.integers(0, 90, size=(H // 4, W // 4), dtype=np.uint8)
    noise = cv2.resize(noise, (W, H), interpolation=cv2.INTER_NEAREST)
    background[:, :, 0] = 110 + noise          # Blue-grey blocks (BGR).
    background[:, :, 1] = 70 + noise // 2
    background[:, :, 2] = 60 + noise // 3
    texture = rng.integers(-18, 18, size=(SIDE, SIDE), dtype=np.int16)
    square = np.zeros((SIDE, SIDE, 3), dtype=np.int16)
    square[:, :, 0], square[:, :, 1], square[:, :, 2] = 30 + texture, 30 + texture, 210 + texture
    square = np.clip(square, 0, 255).astype(np.uint8)
    process = subprocess.Popen(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0", "-c:v", "libx264", "-qp", "0",
                                "-pix_fmt", "yuv444p", "-g", "5", str(path)],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    for index in range(FRAMES):
        frame = background.copy()
        x, y = square_at(index)
        x0, x1 = max(0, x), min(W, x + SIDE)
        if x0 < x1:
            frame[y:y + SIDE, x0:x1] = square[:, x0 - x:x1 - x]
        process.stdin.write(frame.tobytes())
    process.stdin.close()
    process.wait(timeout=120)


def iou(a, b) -> float:
    union = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / union) if union else 1.0


@unittest.skipUnless(shutil.which("ffmpeg") and object_mask.available(), "FFmpeg and OpenCV needed")
class ObjectMaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()   # Editor.mask_object (attached like every command module's methods).
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-object-mask-")
        cls.root = Path(cls.directory.name)
        cls.media = cls.root / "square.mp4"
        make_fixture(cls.media)
        cls.saved_mask_dir = subject_isolation.MASK_DIR
        subject_isolation.MASK_DIR = cls.root / "masks"
        cls.result = object_mask.track_object(cls.media, in_ms=0, duration_ms=3000, rate=FPS,
                                              seeds=[{"time_ms": 0, "point": [(40 + 24) / W, (60 + 24) / H]}])

    @classmethod
    def tearDownClass(cls):
        subject_isolation.MASK_DIR = cls.saved_mask_dir
        cls.directory.cleanup()

    def masks(self, record):
        folder = subject_isolation.mask_folder(record["key"])
        return [cv2.imread(str(folder / f"f{index:06d}.png"), cv2.IMREAD_GRAYSCALE) > 128
                for index in range(subject_isolation.mask_frames(record))]

    def test_a_click_and_a_box_mask_the_square(self):
        frame = object_mask.frame_at(self.media, self.result["record"], 10)
        x, y = square_at(10)
        clicked = object_mask.mask_from_click(frame, point=((x + 10) / W, (y + 30) / H)) > 0.5
        self.assertGreaterEqual(iou(clicked, truth(10)), 0.85)
        boxed = object_mask.mask_from_click(frame, box=((x - 8) / W, (y - 8) / H, (SIDE + 16) / W, (SIDE + 16) / H))
        self.assertGreaterEqual(iou(boxed > 0.5, truth(10)), 0.85)
        with self.assertRaises(ValueError):
            object_mask.mask_from_click(frame)

    def test_the_mask_follows_the_square_and_reports_where_it_was_lost(self):
        record = self.result["record"]
        self.assertEqual(set(record), {"key", "in_ms", "duration_ms", "rate", "width", "height"})
        self.assertEqual((record["width"], record["height"]), (W, H))
        masks = self.masks(record)
        self.assertEqual(len(masks), FRAMES)
        for index in range(30):
            self.assertGreaterEqual(iou(masks[index], truth(index)), 0.8, f"frame {index}")
            far = ~cv2.dilate(truth(index).astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
            self.assertLess(masks[index][far].mean(), 0.01, f"frame {index}: the background stays out")
        # The square is gone from frame 36 on: lost, said in plain words with the time, and nothing is masked.
        self.assertTrue(self.result["lost_ms"], self.result["quality"])
        lost = self.result["lost_ms"][0]
        self.assertTrue(30 * 1000 / FPS <= lost <= 40 * 1000 / FPS, lost)
        self.assertEqual(self.result["warnings"][0],
                         f"The object was lost at 0:0{int(lost // 1000)} - add a point there.")
        for index in range(40, FRAMES):
            self.assertFalse(masks[index].any(), f"frame {index}")
        info = object_mask.meta(record)
        self.assertEqual(info["kind"], "object")
        self.assertEqual(info["seeds"][0]["time_ms"], 0)
        keys = [item for item in info["quality"] if not item.get("seed")]
        self.assertTrue(keys and all({"changed", "confidence", "lost"} <= set(item) for item in keys))
        self.assertTrue(object_mask.is_object_mask(record))
        # A finished folder is reused.
        again = object_mask.track_object(self.media, in_ms=0, duration_ms=3000, rate=FPS,
                                         seeds=[{"time_ms": 0, "point": [(40 + 24) / W, (60 + 24) / H]}])
        self.assertEqual(again["record"], record)
        self.assertEqual(again["lost_ms"], self.result["lost_ms"])

    def test_a_seed_in_the_middle_is_followed_backwards_and_a_second_point_restarts(self):
        x, y = square_at(15)
        seeds = [{"time_ms": 1000, "box": [(x - 6) / W, (y - 6) / H, (SIDE + 12) / W, (SIDE + 12) / H]}]
        with patch.object(object_mask, "BACK_CHUNK", 6):   # Several backward chunks.
            result = object_mask.track_object(self.media, in_ms=0, duration_ms=2000, rate=FPS, seeds=seeds,
                                              every_n=3)
        masks = self.masks(result["record"])
        self.assertEqual(len(masks), 30)
        for index in (0, 4, 9, 15, 22, 29):
            self.assertGreaterEqual(iou(masks[index], truth(index)), 0.8, f"frame {index}")
        x2, y2 = square_at(24)
        two = object_mask.track_object(self.media, in_ms=0, duration_ms=2000, rate=FPS,
                                       seeds=seeds + [{"time_ms": 1600, "point": [(x2 + 20) / W, (y2 + 20) / H]}],
                                       every_n=3)
        self.assertNotEqual(two["record"]["key"], result["record"]["key"])
        self.assertEqual(len(object_mask.meta(two["record"])["seeds"]), 2)
        self.assertGreaterEqual(iou(self.masks(two["record"])[26], truth(26)), 0.8)

    def test_the_model_cuts_only_the_clicked_frame_and_the_following_is_unchanged(self):
        calls = []

        class Counting:   # A "model" that knows where the square is.
            name = "efficientsam_ti"
            last_used = False

            def __call__(self, frame, point=None, box=None):
                calls.append(frame.shape)
                self.last_used = True
                return truth(0).astype(np.uint8)

        seeds = [{"time_ms": 0, "point": [(40 + 24) / W, (60 + 24) / H]}]
        result = object_mask.track_object(self.media, in_ms=0, duration_ms=3000, rate=FPS, seeds=seeds,
                                          segmenter=Counting())
        self.assertEqual(len(calls), 1, "One clicked frame: the model ran once; the key frames stay GrabCut's")
        self.assertNotEqual(result["record"]["key"], self.result["record"]["key"], "A model mask has its own key")
        self.assertEqual(object_mask.meta(result["record"])["seed_methods"], ["efficientsam_ti"])
        self.assertEqual(object_mask.meta(self.result["record"])["seed_methods"], ["grabcut"])
        masks = self.masks(result["record"])
        for index in (0, 10, 20, 29):
            self.assertGreaterEqual(iou(masks[index], truth(index)), 0.8, f"frame {index}")
        self.assertTrue(result["lost_ms"], "Lost when it leaves, as before")

    def test_seeds_are_checked(self):
        for bad in ({"time_ms": 0}, {"time_ms": -1, "point": [0.5, 0.5]}, {"time_ms": 0, "point": [1.5, 0.5]},
                    {"time_ms": 0, "box": [0.9, 0.9, 0.5, 0.5]}, "point"):
            with self.assertRaises(ValueError, msg=bad):
                object_mask.checked_seed(bad)
        with self.assertRaises(engine.MediaError):
            object_mask.object_record(self.media, in_ms=0, duration_ms=1000, rate=FPS,
                                      seeds=[{"time_ms": 0, "point": [0.5, 0.5]}], every_n=4)

    # ------------------------------------------------------------------ the mask's users
    def project(self):
        project = Project.new("Object")
        project.width, project.height, project.fps = W, H, FPS
        editor = Editor(project)
        source = engine.probe_media(self.media)
        source_id = editor.add_source(source)
        video = next(track.id for track in editor.project.tracks if track.kind == "Video")
        clip_id = editor.add_clip(source_id, video, start_ms=0, in_ms=0, duration_ms=3000)
        return Editor(editor.project), clip_id

    def test_mask_object_is_one_undo_and_feeds_the_subject_effect(self):
        editor, clip_id = self.project()
        record = self.result["record"]
        effect_id = editor.mask_object(clip_id, record=record, effect="subject")
        clip = editor.project.clip(clip_id)
        self.assertEqual(clip.subject_mask, record)
        self.assertEqual(clip.effects[0].id, effect_id)
        effect = clip.effects[0]
        editor.update_effect(clip_id, effect_id, {"background": "remove", "feather": 0.0})
        inputs, _graph = engine._build_graph(editor.project, W, H)
        self.assertIn(str(subject_isolation.mask_folder(record["key"]) / "f%06d.png"), inputs)
        frame = cv2.imread(str(engine.render_frame(editor.project, 600, self.root / "cut.png", overwrite=True,
                                                   transparent=True)), cv2.IMREAD_UNCHANGED)
        x, y = square_at(9)
        self.assertGreater(frame[y + 24, x + 24, 3], 240, "The object stays")
        self.assertLess(frame[150, 20, 3], 10, "What is around it is removed")
        self.assertEqual(effect.kind, "subject")
        # One undo takes the mask and the effect away together.
        editor.undo()
        editor.undo()
        clip = editor.project.clip(clip_id)
        self.assertEqual(clip.subject_mask, {})
        self.assertEqual(clip.effects, [])
        with self.assertRaises(ValueError):
            editor.mask_object(clip_id, record=record, effect="glow")

    def test_text_behind_takes_an_object_mask(self):
        from effects import Graphic
        editor, clip_id = self.project()
        editor.mask_object(clip_id, record=self.result["record"], effect="blur_object")
        title = editor.add_graphic(Graphic(kind="text", text="Behind", x=20, y=40, width=280, height=80), "v2", 0, 2000,
                                   name="Title")
        copy_id = editor.put_title_behind_subject(title, clip_id)
        copy = editor.project.clip(copy_id)
        self.assertEqual(copy.subject_mask, self.result["record"], "The copy carries the object mask")
        self.assertEqual([effect.kind for effect in copy.effects][0], "subject")
        self.assertEqual(copy.effects[0].params["background"], "remove")

    def render_pair(self, kind, values):
        editor, clip_id = self.project()
        plain = cv2.imread(str(engine.render_frame(editor.project, 600, self.root / f"plain-{kind}.png",
                                                   overwrite=True)))
        effect_id = editor.mask_object(clip_id, record=self.result["record"], effect=kind)
        editor.update_effect(clip_id, effect_id, values)
        changed = cv2.imread(str(engine.render_frame(editor.project, 600, self.root / f"{kind}.png", overwrite=True)))
        inside = truth(9)
        outside = ~cv2.dilate(inside.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
        difference = np.abs(plain.astype(np.int16) - changed.astype(np.int16)).max(axis=2)
        return plain, changed, inside, outside, difference

    def test_blur_object_changes_pixels_only_inside(self):
        _plain, changed, inside, outside, difference = self.render_pair("blur_object", {"radius": 12.0,
                                                                                         "feather": 0.0})
        self.assertLessEqual(int(difference[outside].max()), 3, "Outside the object nothing changes")
        self.assertGreater(float(difference[inside].mean()), 3.0, "Inside, the object is blurred")
        x, y = square_at(9)
        core = changed[y + 8:y + SIDE - 8, x + 8:x + SIDE - 8].astype(np.float32)
        self.assertLess(float(core[:, :, 2].std()), 8.0, "The square's texture is smoothed away")

    def test_recolour_object_changes_the_colour_only_inside(self):
        _plain, changed, inside, outside, difference = self.render_pair("recolour_object", {"hue_shift": 120.0,
                                                                                             "feather": 0.0})
        self.assertLessEqual(int(difference[outside].max()), 3, "Outside the object nothing changes")
        x, y = square_at(9)
        b, g, r = changed[y + 24, x + 24].astype(int)
        self.assertGreater(g, r, "Red turned green inside")


def still_frame(index: int):
    """Frame ``index`` of the fixture, drawn here (no FFmpeg): the same background, square and texture."""
    rng = np.random.default_rng(7)
    background = np.zeros((H, W, 3), dtype=np.uint8)
    noise = cv2.resize(rng.integers(0, 90, size=(H // 4, W // 4), dtype=np.uint8), (W, H),
                       interpolation=cv2.INTER_NEAREST)
    background[:, :, 0], background[:, :, 1], background[:, :, 2] = 110 + noise, 70 + noise // 2, 60 + noise // 3
    texture = rng.integers(-18, 18, size=(SIDE, SIDE), dtype=np.int16)
    square = np.zeros((SIDE, SIDE, 3), dtype=np.int16)
    square[:, :, 0], square[:, :, 1], square[:, :, 2] = 30 + texture, 30 + texture, 210 + texture
    x, y = square_at(index)
    background[y:y + SIDE, x:x + SIDE] = np.clip(square, 0, 255).astype(np.uint8)
    return background


class FakeSamSession:
    """Stands in for EfficientSAM-Ti's graph: three masks in the size of the picture it is given - the whole picture
    (rated best, but too big to believe), a patch away from the click (rated second) and ``answer`` (rated last)."""

    def __init__(self, answer=None):
        self.answer = answer
        self.feeds = []

    def run(self, _outputs, feeds):
        self.feeds.append(feeds)
        _batch, _channels, height, width = feeds["batched_images"].shape
        whole = np.ones((height, width), np.float32)
        patch = -np.ones((height, width), np.float32)
        patch[:10, :10] = 1.0
        answer = -np.ones((height, width), np.float32)
        if self.answer is not None:
            answer[cv2.resize(self.answer.astype(np.uint8), (width, height),
                              interpolation=cv2.INTER_NEAREST) > 0] = 1.0
        return [np.stack([whole, patch, answer])[None, None], np.array([[[0.99, 0.95, 0.80]]], np.float32)]


@unittest.skipUnless(object_mask.available(), "OpenCV needed")
class PromptModelTests(unittest.TestCase):
    """The EfficientSAM-Ti runner (object_mask.PromptSegmenter): the clicked object from the model when it is
    installed; GrabCut when it is not, or when the model finds nothing believable."""

    def test_the_model_cuts_the_clicked_object_out(self):
        frame, x, y = still_frame(10), *square_at(10)
        session = FakeSamSession(truth(10))
        segmenter = object_mask.PromptSegmenter(session)
        mask = object_mask.mask_from_click(frame, point=((x + 10) / W, (y + 30) / H), segmenter=segmenter) > 0.5
        self.assertTrue(segmenter.last_used)
        self.assertGreaterEqual(iou(mask, truth(10)), 0.95)
        feeds = session.feeds[-1]
        self.assertEqual(feeds["batched_images"].shape, (1, 3, H, W))
        self.assertLessEqual(float(feeds["batched_images"].max()), 1.0, "RGB 0..1")
        numpy_click = feeds["batched_point_coords"][0, 0, 0]
        self.assertAlmostEqual(float(numpy_click[0]), x + 10, delta=1)
        self.assertAlmostEqual(float(numpy_click[1]), y + 30, delta=1)
        self.assertEqual(feeds["batched_point_labels"].tolist(), [[[1.0]]], "1: the object")
        boxed = object_mask.mask_from_click(frame, box=((x - 8) / W, (y - 8) / H, (SIDE + 16) / W, (SIDE + 16) / H),
                                            segmenter=segmenter) > 0.5
        self.assertGreaterEqual(iou(boxed, truth(10)), 0.95)
        self.assertEqual(session.feeds[-1]["batched_point_labels"].tolist(), [[[2.0, 3.0]]], "A box's two corners")
        corners = session.feeds[-1]["batched_point_coords"][0, 0]
        self.assertAlmostEqual(float(corners[1][0] - corners[0][0]), SIDE + 16, delta=1)

    def test_a_big_frame_is_shrunk_for_the_model_and_the_mask_comes_back_full_size(self):
        frame = cv2.resize(still_frame(10), (W * 8, H * 8), interpolation=cv2.INTER_NEAREST)
        big_truth = cv2.resize(truth(10).astype(np.uint8), (W * 8, H * 8), interpolation=cv2.INTER_NEAREST) > 0
        session = FakeSamSession(big_truth)
        x, y = square_at(10)
        found = object_mask.PromptSegmenter(session)(frame, point=((x + 10) / W, (y + 30) / H))
        self.assertEqual(max(session.feeds[-1]["batched_images"].shape[2:]), object_mask.MODEL_SIDE)
        self.assertEqual(found.shape, (H * 8, W * 8))
        self.assertGreaterEqual(iou(found > 0, big_truth), 0.97)

    def test_grabcut_does_the_click_when_the_model_finds_nothing_or_fails(self):
        frame, x, y = still_frame(10), *square_at(10)
        point = ((x + 10) / W, (y + 30) / H)
        nothing = object_mask.PromptSegmenter(FakeSamSession(None))   # Only the whole picture and a far patch.
        mask = object_mask.mask_from_click(frame, point=point, segmenter=nothing) > 0.5
        self.assertFalse(nothing.last_used)
        self.assertGreaterEqual(iou(mask, truth(10)), 0.85, "GrabCut's own mask")

        class Broken:
            def run(self, *_args):
                raise RuntimeError("the graph failed")

        mask = object_mask.mask_from_click(frame, point=point, segmenter=object_mask.PromptSegmenter(Broken())) > 0.5
        self.assertGreaterEqual(iou(mask, truth(10)), 0.85)

    def test_the_model_is_used_only_when_installed_with_its_checksum(self):
        import ai_local
        import onnx_runtime
        from checksums import file_sha256
        saved = (object_mask.DATA_DIR, ai_local._FOLDER)
        self.addCleanup(lambda: (object_mask.configure(saved[0]), setattr(ai_local, "_FOLDER", saved[1]),
                                 object_mask._SESSIONS.clear(), object_mask._CHECKED.clear()))
        ai_local._FOLDER = None
        object_mask.configure(None)
        self.assertIsNone(object_mask.data_dir(), "No folder set: no model, and the owner's folder is never read")
        self.assertIsNone(object_mask.prompt_segmenter())
        with tempfile.TemporaryDirectory() as folder:
            object_mask.configure(folder)
            self.assertIsNone(object_mask.prompt_segmenter(), "Not installed")
            path = object_mask.model_path(folder, object_mask.MODEL_NAME)
            path.parent.mkdir(parents=True)
            path.write_bytes(b"pretend model")
            self.assertIsNone(object_mask.prompt_segmenter(), "A file with another checksum is never used")
            pinned = {**object_mask.PROMPT_MODELS[object_mask.MODEL_NAME], "sha256": file_sha256(path)}
            object_mask._CHECKED.clear()
            fake = FakeSamSession(truth(10))
            with patch.dict(object_mask.PROMPT_MODELS, {object_mask.MODEL_NAME: pinned}), \
                    patch.object(onnx_runtime, "available", return_value=True), \
                    patch.object(onnx_runtime, "session", return_value=fake) as opened:
                segmenter = object_mask.prompt_segmenter()
                self.assertIsInstance(segmenter, object_mask.PromptSegmenter)
                self.assertIs(object_mask.prompt_segmenter().session, fake)
                self.assertEqual(opened.call_count, 1, "Loaded once, then kept")
                x, y = square_at(10)
                object_mask.mask_from_click(still_frame(10), point=((x + 10) / W, (y + 30) / H))
                self.assertTrue(fake.feeds, "mask_from_click asked the installed model ('auto')")
                object_mask.configure(None)
                ai_local._FOLDER = Path(folder) / "ai"   # The open window's data folder.
                self.assertEqual(object_mask.data_dir(), Path(folder))
                self.assertIsNotNone(object_mask.prompt_segmenter())


@unittest.skipUnless(object_mask.available(), "OpenCV needed")
class RealPromptModelTests(unittest.TestCase):
    """The real EfficientSAM-Ti (test_media/models; skipped without it or ONNX Runtime): the square's click and box,
    and a box around the man in the portrait photo against MediaPipe's person mask (when that model is there too)."""

    @classmethod
    def setUpClass(cls):
        root = Path(__file__).resolve().parents[1] / "test_media"
        cls.root = root
        model = root / "models" / object_mask.PROMPT_MODELS[object_mask.MODEL_NAME]["file"]
        if not model.is_file():
            raise unittest.SkipTest("test_media/models/efficient_sam_vitt.onnx is not on this PC")
        session = object_mask.checked_session(model, object_mask.PROMPT_MODELS[object_mask.MODEL_NAME]["sha256"])
        if session is None:
            raise unittest.SkipTest("ONNX Runtime is not installed")
        cls.segmenter = object_mask.PromptSegmenter(session)

    @classmethod
    def tearDownClass(cls):
        object_mask._SESSIONS.clear()

    def test_the_square_by_a_click_and_by_a_box(self):
        frame, x, y = still_frame(10), *square_at(10)
        clicked = self.segmenter(frame, point=((x + 10) / W, (y + 30) / H))
        self.assertGreaterEqual(iou(clicked > 0, truth(10)), 0.95)   # 0.998 measured; GrabCut 0.998 too
        boxed = self.segmenter(frame, box=((x - 8) / W, (y - 8) / H, (SIDE + 16) / W, (SIDE + 16) / H))
        self.assertGreaterEqual(iou(boxed > 0, truth(10)), 0.95)

    def test_a_real_photo_better_than_grabcut(self):
        person_model = self.root / "models" / "selfie_segmenter_landscape.tflite"
        photo_path = self.root / "photos" / "portrait.jpg"
        if not person_model.is_file() or not photo_path.is_file():
            self.skipTest("The person model or the portrait photo is not on this PC")
        photo = cv2.resize(cv2.imread(str(photo_path)), (960, 640), interpolation=cv2.INTER_AREA)
        try:
            person = subject_isolation.segment_image(photo, model=person_model) > 127
        except engine.MediaError as error:
            self.skipTest(f"The person model cannot run here: {error}")
        ys, xs = np.nonzero(person)
        box = (max(0.0, xs.min() / 960 - 0.02), max(0.0, ys.min() / 640 - 0.02))
        box = (*box, min(1.0, (xs.max() + 1) / 960 + 0.02) - box[0], min(1.0, (ys.max() + 1) / 640 + 0.02) - box[1])
        model = object_mask.mask_from_click(photo, box=box, segmenter=self.segmenter) > 0.5
        grabcut = object_mask.mask_from_click(photo, box=box, segmenter=None) > 0.5
        self.assertTrue(self.segmenter.last_used)
        self.assertGreaterEqual(iou(model, person), 0.8, "0.85 measured on 14 November 2026")
        self.assertGreater(iou(model, person), iou(grabcut, person), "GrabCut 0.71: it ran into the window")


class ObjectModelTests(unittest.TestCase):
    def test_the_model_refuses_without_its_file_and_checksum(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch("urllib.request.urlopen", side_effect=AssertionError("no network")) as opened:
                self.assertEqual(object_mask.model_status(folder), "unrecorded")
                with self.assertRaisesRegex(engine.MediaError, "checksum is not recorded"):
                    object_mask.load_model(folder)
                with self.assertRaisesRegex(engine.MediaError, "not recorded"):
                    object_mask.download_model(folder)
                pinned = {**object_mask.PROMPT_MODELS["efficientsam_s"], "sha256": "a" * 64}
                with patch.dict(object_mask.PROMPT_MODELS, {"efficientsam_s": pinned}):
                    self.assertEqual(object_mask.model_status(folder), "missing")
                    with self.assertRaisesRegex(engine.MediaError, "not on this PC"):
                        object_mask.load_model(folder)
                    path = object_mask.model_path(folder)
                    path.parent.mkdir(parents=True)
                    path.write_bytes(b"not the model")
                    self.assertEqual(object_mask.model_status(folder), "mismatch")
                    with self.assertRaisesRegex(engine.MediaError, "does not match"):
                        object_mask.load_model(folder)
                    with self.assertRaisesRegex(engine.MediaError, "not recorded"):
                        object_mask.download_model(folder)   # No URL recorded either.
                opened.assert_not_called()

    def test_efficientsam_ti_is_pinned_a_wrong_download_is_removed_and_the_real_file_verifies(self):
        import io
        entry = object_mask.PROMPT_MODELS["efficientsam_ti"]
        self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn(f"/{object_mask._EFFICIENTSAM_COMMIT}/", entry["url"], "A fixed commit, never main")
        doc = Path(__file__).resolve().parents[1] / "docs" / "research" / "object-masks.md"
        self.assertIn(entry["sha256"], doc.read_text(encoding="utf-8"))

        class Response(io.BytesIO):
            headers = {"Content-Length": "2000000"}

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        with tempfile.TemporaryDirectory() as folder:
            with patch("urllib.request.urlopen", return_value=Response(b"x" * 2_000_000)):
                with self.assertRaisesRegex(engine.MediaError, "checksum"):
                    object_mask.download_model(folder, "efficientsam_ti")
            self.assertEqual(object_mask.model_status(folder, "efficientsam_ti"), "missing", "A wrong file is removed")
            real = Path(__file__).resolve().parents[1] / "test_media" / "models" / entry["file"]
            if not real.is_file():
                self.skipTest(f"test_media/models/{entry['file']} is not on this PC")
            self.assertEqual(real.stat().st_size, entry["size"])
            shutil.copyfile(real, object_mask.model_path(folder, "efficientsam_ti"))
            self.assertEqual(object_mask.model_status(folder, "efficientsam_ti"), "ready")
            self.assertEqual(object_mask.load_model(folder, "efficientsam_ti"),
                             object_mask.model_path(folder, "efficientsam_ti"))


if __name__ == "__main__":
    unittest.main()
