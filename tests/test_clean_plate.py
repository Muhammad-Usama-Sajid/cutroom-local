"""Remove Object / Clean Plate (clean_plate.py): the masked object is removed and the background from other frames
shows through, without a model.

The synthetic clips are made here: a textured background (blurred noise and blocks) with a red 36 px square moving
across it, and the square's mask. Checked: on a still camera the square's red is gone and the pixels where it was
match the true background (mean error measured, after the x264 round trip too); on a moving camera (the background
slides 3 px a frame) the aligned samples still recover most of it; a square that never moves leaves nothing to
copy, so OpenCV inpaint smooths it in and the report says so; clip.remove_object is one undo, the original stays in
the Media Bin and the mask's effect is switched off; a picture clip loses a box; the optional model refuses
without its file and checksum. Nothing is downloaded."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import clean_plate
import command_catalog
import media_engine as engine
from project import Editor, Project
import subject_isolation

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - the installer ships both
    cv2 = np = None

W, H, FPS, FRAMES, SIDE = 320, 180, 15, 45, 36
RED = (30, 30, 220)   # BGR


def background(width=W, height=H, seed=3):
    rng = np.random.default_rng(seed)
    noise = rng.integers(0, 256, size=(height // 6 + 1, width // 6 + 1, 3), dtype=np.uint8)
    picture = cv2.resize(noise, (width, height), interpolation=cv2.INTER_CUBIC)
    picture = cv2.GaussianBlur(picture, (0, 0), 1.2)
    for _ in range(25):   # Hard-edged blocks give ORB corners to follow.
        x, y = int(rng.integers(0, width - 20)), int(rng.integers(0, height - 20))
        colour = tuple(int(v) for v in rng.integers(40, 200, size=3))
        cv2.rectangle(picture, (x, y), (x + int(rng.integers(6, 20)), y + int(rng.integers(6, 20))), colour, -1)
    picture[:, :, 2] = np.minimum(picture[:, :, 2], 150)   # No strong red in the background: red means the square.
    return picture


def square_at(index: int) -> tuple[int, int]:
    return 10 + 6 * index, 70 + (index % 6)


def square_mask(index: int, place=square_at):
    mask = np.zeros((H, W), np.float32)
    x, y = place(index)
    mask[y:y + SIDE, max(0, x):max(0, min(W, x + SIDE))] = 1.0
    return mask


def scene(index: int, *, pan: int = 0, place=square_at, wide=None):
    """(frame, true background, mask) of frame ``index``; ``pan`` px a frame of camera move to the right."""
    plate = wide[:, pan * index:pan * index + W].copy() if pan else wide.copy()
    frame = plate.copy()
    mask = square_mask(index, place)
    frame[mask > 0] = RED
    return frame, plate, mask


def write_video(path: Path, frames) -> None:
    process = subprocess.Popen(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                                "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0", "-c:v", "libx264", "-qp", "0",
                                "-pix_fmt", "yuv444p", "-g", "5", str(path)],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               **engine._process_options())
    for frame in frames:
        process.stdin.write(frame.tobytes())
    process.stdin.close()
    process.wait(timeout=120)


def write_mask_record(masks, key: str) -> dict:
    """An object-mask record and its folder, as object_mask.track_object leaves them."""
    folder = subject_isolation.mask_folder(key)
    folder.mkdir(parents=True, exist_ok=True)
    for index, mask in enumerate(masks):
        cv2.imwrite(str(folder / f"f{index:06d}.png"), (mask * 255).astype(np.uint8))
    (folder / "object.json").write_text(json.dumps({"kind": "object", "seeds": []}), encoding="utf-8")
    (folder / ".complete").write_text(f"{len(masks)}\n", encoding="ascii")
    return {"key": key, "in_ms": 0, "duration_ms": FRAMES * 1000 // FPS, "rate": str(FPS), "width": W, "height": H}


def redness(pixels) -> float:
    """Share of pixels that look like the square's red."""
    pixels = pixels.astype(np.int16)
    return float(((pixels[..., 2] > 180) & (pixels[..., 1] < 80) & (pixels[..., 0] < 80)).mean())


@unittest.skipUnless(clean_plate.available(), "OpenCV needed")
class FillFrameTests(unittest.TestCase):
    """The clean plate of one frame, in memory (no codec)."""

    @classmethod
    def setUpClass(cls):
        cls.wide = background(W + 3 * FRAMES + 10)

    def frames(self, pan=0, place=square_at):
        wide = self.wide if pan else self.wide[:, :W]
        return [scene(index, pan=pan, place=place, wide=wide) for index in range(FRAMES)]

    def test_a_still_camera_shows_the_true_background(self):
        frames = self.frames()
        index = 22
        frame, plate, mask = frames[index]
        samples = [(f, m, None) for number, (f, _p, m) in enumerate(frames) if number != index and number % 2 == 0]
        cleaned, invented, count = clean_plate.fill_frame(frame, mask, samples)
        inside = mask > 0
        self.assertEqual(invented, 0)
        self.assertGreater(count, inside.sum())   # The grown, feathered region is larger than the square.
        self.assertGreater(redness(frame[inside]), 0.99)
        self.assertEqual(redness(cleaned[inside]), 0.0)
        error = np.abs(cleaned.astype(np.int16) - plate.astype(np.int16))[inside].mean()
        self.assertLess(error, 1.0, error)   # Measured: 0.0 (every sample is the exact background).
        outside = ~cv2.dilate(inside.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        self.assertTrue(np.array_equal(cleaned[outside], frame[outside]), "nothing changes away from the object")

    def test_a_moving_camera_is_lined_up_first(self):
        frames = self.frames(pan=3)
        index = 22
        frame, plate, mask = frames[index]
        samples = [(f, m, None) for number, (f, _p, m) in enumerate(frames)
                   if number != index and abs(number - index) <= 12 and number % 2 == 0]
        inside = mask > 0
        aligned, invented, count = clean_plate.fill_frame(frame, mask, samples, camera="auto")
        error = np.abs(aligned.astype(np.int16) - plate.astype(np.int16))[inside].mean()
        unaligned, _i, _c = clean_plate.fill_frame(frame, mask, samples, camera="static")
        wrong = np.abs(unaligned.astype(np.int16) - plate.astype(np.int16))[inside].mean()
        self.assertEqual(redness(aligned[inside]), 0.0)
        self.assertLess(invented / count, 0.05)
        close = (np.abs(aligned.astype(np.int16) - plate.astype(np.int16)).max(axis=2) <= 12)[inside].mean()
        self.assertGreater(close, 0.9, close)   # Measured: 1.0 of the square within 12 levels.
        self.assertLess(error, 3.0, error)       # Measured: 0.015 (static: 48 - the background smeared).
        self.assertGreater(wrong, 2 * error, (wrong, error))   # Without lining up, the background is smeared.

    def test_a_region_never_uncovered_is_smoothed_in(self):
        frames = self.frames(place=lambda index: (140, 70))   # The square never moves.
        frame, plate, mask = frames[10]
        samples = [(f, m, None) for number, (f, _p, m) in enumerate(frames) if number != 10]
        cleaned, invented, count = clean_plate.fill_frame(frame, mask, samples)
        inside = mask > 0
        self.assertEqual(invented, count)   # No frame showed the background there.
        self.assertLess(redness(cleaned[inside]), 0.01)
        self.assertLess(float(cleaned[inside][:, 2].mean()), 150)   # The red is gone: smoothed from around it.
        self.assertIn("100 % of the masked area had to be invented by smoothing - check those frames (0:00",
                      clean_plate.report_text(1.0, [0, 66]))
        self.assertIn("nothing had to be invented", clean_plate.report_text(0.0, []))

    def test_a_still_picture_loses_a_box(self):
        frame, _plate, mask = self.frames()[5]
        x, y = square_at(5)
        box = [(x - 2) / W, (y - 2) / H, (SIDE + 4) / W, (SIDE + 4) / H]
        cleaned = clean_plate.inpaint_still(frame, clean_plate.box_mask(box, W, H))
        self.assertLess(redness(cleaned[mask > 0]), 0.01)
        with self.assertRaises(ValueError):
            clean_plate.box_mask([0.5, 0.5, 0, 0.1], W, H)


GREEN = (40, 200, 40)   # BGR: what the fake model paints into the hole.


class FakeMiganSession:
    """Stands in for MI-GAN's pipeline: uint8 RGB image and mask (255 keep, 0 fill) in; the hole painted green."""

    def __init__(self):
        self.feeds = []

    def run(self, _outputs, feeds):
        self.feeds.append(feeds)
        result = feeds["image"].copy()
        hole = feeds["mask"][0, 0] == 0
        for channel, value in enumerate(reversed(GREEN)):   # RGB
            result[0, channel][hole] = value
        return [result]


def greenness(pixels) -> float:
    pixels = pixels.astype(np.int16)
    return float(((pixels[..., 1] > 150) & (pixels[..., 0] < 90) & (pixels[..., 2] < 90)).mean())


@unittest.skipUnless(clean_plate.available(), "OpenCV needed")
class InpaintModelTests(unittest.TestCase):
    """The MI-GAN runner (clean_plate.ModelInpainter): the still's box and the frames no other frame uncovers are
    filled by the model when it is installed; OpenCV inpaint stays the fallback."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-clean-model-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.wide = background()

    def test_a_still_is_filled_by_the_model_and_nothing_else_changes(self):
        frame, _plate, mask = scene(5, wide=self.wide)
        x, y = square_at(5)
        box = clean_plate.box_mask([(x - 2) / W, (y - 2) / H, (SIDE + 4) / W, (SIDE + 4) / H], W, H)
        session = FakeMiganSession()
        cleaned = clean_plate.inpaint_still(frame, box, clean_plate.ModelInpainter(session))
        feeds = session.feeds[-1]
        self.assertEqual((feeds["image"].dtype, feeds["image"].shape), (np.uint8, (1, 3, H, W)))
        self.assertEqual(int(feeds["image"][0, 0, y + 10, x + 10]), RED[2], "RGB order: the red square's red first")
        self.assertEqual(set(np.unique(feeds["mask"]).tolist()), {0, 255}, "255 keeps, 0 is filled")
        self.assertTrue((feeds["mask"][0, 0][mask > 0] == 0).all(), "The whole square is in the hole")
        self.assertGreater(greenness(cleaned[mask > 0]), 0.95, "The model's fill is used")
        far = ~cv2.dilate((box > 0).astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        self.assertEqual(int(np.abs(cleaned.astype(int) - frame.astype(int))[far].max()), 0)
        picture = self.root / "still.png"
        cv2.imwrite(str(picture), frame)
        report = clean_plate.remove_object_image(picture, self.root, box=[(x - 2) / W, (y - 2) / H, (SIDE + 4) / W,
                                                                          (SIDE + 4) / H],
                                                 inpainter=clean_plate.ModelInpainter(FakeMiganSession()))
        self.assertEqual(report["method"], "migan")
        self.assertIn("inpainting model (MI-GAN)", report["text"])
        self.assertGreater(greenness(cv2.imread(str(report["path"]))[mask > 0]), 0.95)
        report = clean_plate.remove_object_image(picture, self.root, box=[0.1, 0.1, 0.2, 0.2], inpainter=None)
        self.assertEqual(report["method"], "smoothing")
        self.assertIn("OpenCV inpaint", report["text"])

    def test_opencv_inpaint_when_the_model_fails(self):
        frame, _plate, mask = scene(5, wide=self.wide)

        class Broken:
            def run(self, *_args):
                raise RuntimeError("the graph failed")

        class Wrong:
            def run(self, _outputs, feeds):
                return [feeds["image"][:, :, :10]]   # Another shape: not believed.

        for session in (Broken(), Wrong()):
            inpainter = clean_plate.ModelInpainter(session)
            cleaned = clean_plate.inpaint_still(frame, mask, inpainter)
            self.assertFalse(inpainter.used)
            self.assertLess(redness(cleaned[mask > 0]), 0.01, "Smoothed in instead")
            self.assertLess(greenness(cleaned[mask > 0]), 0.2, "Not the model's green")

    def test_frames_no_other_frame_uncovers_use_the_model_the_others_do_not(self):
        still = [scene(index, place=lambda _index: (140, 70), wide=self.wide) for index in range(FRAMES)]
        frame, _plate, mask = still[10]
        samples = [(f, m, None) for number, (f, _p, m) in enumerate(still) if number != 10]
        session = FakeMiganSession()
        cleaned, invented, count = clean_plate.fill_frame(frame, mask, samples,
                                                          inpainter=clean_plate.ModelInpainter(session))
        self.assertEqual(invented, count, "No frame showed the background there")
        self.assertGreater(greenness(cleaned[mask > 0]), 0.95, "The model filled it, not Telea")
        self.assertEqual(session.feeds[-1]["image"].shape, (1, 3, H, W), "The model sees the whole frame")
        # The next frame of the still shot: the same hole, the same picture around it - the last fill again.
        inpainter = clean_plate.ModelInpainter(session)
        for number in (11, 12):
            frame, _plate, mask = still[number]
            samples = [(f, m, None) for other, (f, _p, m) in enumerate(still) if other != number]
            again, _invented, _count = clean_plate.fill_frame(frame, mask, samples, inpainter=inpainter)
            self.assertGreater(greenness(again[mask > 0]), 0.95)
        self.assertEqual((len(session.feeds), inpainter.reused), (2, 1), "One more model call, then reused")
        brighter = np.clip(still[13][0].astype(np.int16) + 30, 0, 255).astype(np.uint8)
        clean_plate.fill_frame(brighter, still[13][2], samples, inpainter=inpainter)
        self.assertEqual(len(session.feeds), 3, "A changed picture around the hole: the model again")
        moving =[scene(index, wide=self.wide) for index in range(FRAMES)]
        frame, plate, mask = moving[10]
        samples = [(f, m, None) for number, (f, _p, m) in enumerate(moving) if number != 10]
        session = FakeMiganSession()
        cleaned, invented, count = clean_plate.fill_frame(frame, mask, samples, camera="static",
                                                          inpainter=clean_plate.ModelInpainter(session))
        self.assertEqual((invented, session.feeds), (0, []), "The other frames showed it all: no model call")
        self.assertLess(float(np.abs(cleaned.astype(int) - plate.astype(int))[mask > 0].mean()), 3.0, "The plate")
        self.assertIn("by the inpainting model (MI-GAN) - check those frames (0:00",
                      clean_plate.report_text(1.0, [0], "migan"))

    def test_the_model_is_used_only_when_installed_and_asked_for_by_name(self):
        import ai_local
        import object_mask
        import onnx_runtime
        from checksums import file_sha256
        saved = (object_mask.DATA_DIR, ai_local._FOLDER)
        self.addCleanup(lambda: (object_mask.configure(saved[0]), setattr(ai_local, "_FOLDER", saved[1]),
                                 object_mask._SESSIONS.clear(), object_mask._CHECKED.clear()))
        ai_local._FOLDER = None
        object_mask.configure(None)
        self.assertIsNone(clean_plate.model_inpainter(), "No data folder: never a model")
        data = self.root / "data"
        object_mask.configure(data)
        self.assertIsNone(clean_plate.model_inpainter(), "Not installed")
        frame, _plate, _mask = scene(5, wide=self.wide)
        picture = self.root / "still.png"
        cv2.imwrite(str(picture), frame)
        with self.assertRaisesRegex(engine.MediaError, "not on this PC"):
            clean_plate.remove_object_image(picture, self.root, box=[0.1, 0.1, 0.2, 0.2], use_model="migan",
                                            data_dir=data)
        path = clean_plate.model_path(data, "migan")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"pretend model")
        self.assertIsNone(clean_plate.model_inpainter(), "Another checksum: never used")
        pinned = {**clean_plate.INPAINT_MODELS["migan"], "sha256": file_sha256(path)}
        object_mask._CHECKED.clear()
        with patch.dict(clean_plate.INPAINT_MODELS, {"migan": pinned}), \
                patch.object(onnx_runtime, "available", return_value=True), \
                patch.object(onnx_runtime, "session", return_value=FakeMiganSession()):
            self.assertIsInstance(clean_plate.model_inpainter(), clean_plate.ModelInpainter)
            report = clean_plate.remove_object_image(picture, self.root, box=[0.1, 0.1, 0.2, 0.2])
            self.assertEqual(report["method"], "migan", "'auto' finds the installed model")
            report = clean_plate.remove_object_image(picture, self.root, box=[0.1, 0.1, 0.2, 0.2],
                                                     use_model="migan", data_dir=data)
            self.assertEqual(report["method"], "migan")


@unittest.skipUnless(clean_plate.available(), "OpenCV needed")
class RealInpaintModelTests(unittest.TestCase):
    """The real MI-GAN pipeline (test_media/models; skipped without it or ONNX Runtime) on the real portrait photo:
    a box cut out of the picture is filled, nothing outside it changes, and at the jacket's edge it is far closer to
    the true picture than OpenCV inpaint (measured 15.1 against 32.7 levels, 14 November 2026)."""

    def test_a_real_photo(self):
        import object_mask
        root = Path(__file__).resolve().parents[1] / "test_media"
        model, photo_path = root / "models" / "migan_pipeline_v2.onnx", root / "photos" / "portrait.jpg"
        if not model.is_file() or not photo_path.is_file():
            self.skipTest("test_media/models/migan_pipeline_v2.onnx or the portrait photo is not on this PC")
        session = object_mask.checked_session(model, clean_plate.INPAINT_MODELS["migan"]["sha256"])
        self.addCleanup(object_mask._SESSIONS.clear)
        if session is None:
            self.skipTest("ONNX Runtime is not installed")
        photo = cv2.imread(str(photo_path))
        height, width = photo.shape[:2]
        inpainter = clean_plate.ModelInpainter(session)
        for box, most in (([0.05, 0.05, 0.2, 0.2], 4.0), ([0.80, 0.55, 0.12, 0.2], 25.0)):
            mask = clean_plate.box_mask(box, width, height)
            inside = mask > 0
            filled = clean_plate.inpaint_still(photo, mask, inpainter)
            self.assertTrue(inpainter.used)
            error = float(np.abs(filled.astype(int) - photo.astype(int))[inside].mean())
            self.assertLess(error, most, f"{box}: {error:.1f} levels from the true picture")
            far = ~cv2.dilate(inside.astype(np.uint8), np.ones((41, 41), np.uint8)).astype(bool)
            self.assertEqual(int(np.abs(filled.astype(int) - photo.astype(int))[far].max()), 0, "Outside: unchanged")
        smoothed = clean_plate.inpaint_still(photo, mask)
        self.assertGreater(float(np.abs(smoothed.astype(int) - photo.astype(int))[inside].mean()), error,
                           "At the jacket's edge the model is closer to the truth than OpenCV inpaint")


@unittest.skipUnless(shutil.which("ffmpeg") and clean_plate.available(), "FFmpeg and OpenCV needed")
class RemoveObjectClipTests(unittest.TestCase):
    """The clip: render-and-replace through FFmpeg, the command and its undo."""

    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()   # Editor.remove_object (attached like every command module's methods).
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-clean-plate-")
        cls.root = Path(cls.directory.name)
        cls.saved_mask_dir = subject_isolation.MASK_DIR
        subject_isolation.MASK_DIR = cls.root / "masks"
        cls.plate = background()
        frames = [scene(index, wide=cls.plate) for index in range(FRAMES)]
        cls.media = cls.root / "media" / "square.mp4"
        cls.media.parent.mkdir()
        write_video(cls.media, [frame for frame, _p, _m in frames])
        cls.record = write_mask_record([mask for _f, _p, mask in frames], "c1" * 12)

    @classmethod
    def tearDownClass(cls):
        subject_isolation.MASK_DIR = cls.saved_mask_dir
        cls.directory.cleanup()

    def editor(self):
        editor = Editor(Project.new("Clean plate"))
        editor.set_sequence_settings(width=W, height=H, fps=FPS)
        source = editor.add_source(engine.probe_media(self.media))
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=FRAMES * 1000 // FPS)
        editor.mask_object(clip, record=self.record, effect="blur_object")
        return Editor(editor.project), clip, source

    def read(self, path):
        frames = []
        for _index, frame in clean_plate._reader(path, 0, FRAMES * 1000 // FPS, FPS, W, H):
            frames.append(frame)
        return frames

    def test_the_rendered_clip_has_no_square_and_the_background_back(self):
        editor, clip, _source = self.editor()
        progress = []
        report = clean_plate.remove_object_media(editor.project, clip, self.root / "out", progress=progress.append)
        self.assertTrue(report["path"].is_file())
        self.assertEqual(report["path"].parent, self.root / "out")
        self.assertEqual(progress[-1], 100)
        self.assertEqual(report["frames"], FRAMES)
        self.assertEqual(report["masked_frames"], FRAMES)
        self.assertLess(report["invented_share"], 0.05, report)
        frames = self.read(report["path"])
        self.assertEqual(len(frames), FRAMES)
        errors, baseline = [], []
        for index in range(4, FRAMES - 4):
            inside = square_mask(index) > 0
            self.assertLess(redness(frames[index][inside]), 0.01, f"frame {index}")
            difference = np.abs(frames[index].astype(np.int16) - self.plate.astype(np.int16))
            errors.append(difference[inside].mean())
            far = ~cv2.dilate(inside.astype(np.uint8), np.ones((21, 21), np.uint8)).astype(bool)
            baseline.append(difference[far].mean())
        # Measured: 7.4 inside the square against 6.9 away from it - the x264 CRF 14 4:2:0 round trip of this noisy
        # texture alone (the fill on the decoded frames, before encoding, is 0.43 against a decoding error of 0.40).
        self.assertLess(float(np.mean(errors)), 10.0, np.mean(errors))
        self.assertLess(float(np.mean(errors)), float(np.mean(baseline)) + 1.5, (np.mean(errors), np.mean(baseline)))

    def test_remove_object_is_one_undo_and_keeps_the_original(self):
        editor, clip, source = self.editor()
        sources_before = [item.id for item in editor.project.sources]
        new_id = editor.remove_object(clip)   # Renders now, next to the source media.
        target = editor.project.clip(clip)
        self.assertEqual(target.source_id, new_id)
        made = Path(editor.project.source(new_id).path)
        self.assertEqual(made.parent, self.media.parent)
        self.assertIn("object removed", made.name)
        self.assertTrue(self.media.is_file())
        self.assertIn(source, [item.id for item in editor.project.sources])   # The original stays in the bin.
        self.assertEqual(target.subject_mask, {})
        self.assertFalse(next(e for e in target.effects if e.kind == "blur_object").enabled)
        editor.undo()
        target = editor.project.clip(clip)
        self.assertEqual(target.source_id, source)
        self.assertEqual(target.subject_mask["key"], self.record["key"])
        self.assertTrue(next(e for e in target.effects if e.kind == "blur_object").enabled)
        self.assertEqual([item.id for item in editor.project.sources], sources_before)
        made.unlink()

    def test_refusals_in_plain_words(self):
        editor, clip, _source = self.editor()
        bare = Editor(Project.from_dict(editor.project.to_dict()))
        bare.project.clip(clip).subject_mask = {}
        with self.assertRaisesRegex(ValueError, "Mask the object first"):
            bare.remove_object(clip)
        with self.assertRaisesRegex(ValueError, "auto, static or moving"):
            clean_plate.remove_object_media(editor.project, clip, self.root / "out", camera="tripod")
        missing = dict(self.record, key="d" * 24)
        with self.assertRaisesRegex(ValueError, "object mask of this clip is missing"):
            clean_plate.remove_object_media(editor.project, clip, self.root / "out", record=missing)

    def test_a_picture_clip_loses_its_box(self):
        picture = self.root / "media" / "still.png"
        frame, _plate, mask = scene(5, wide=self.plate)
        cv2.imwrite(str(picture), frame)
        editor = Editor(Project.new("Still"))
        editor.set_sequence_settings(width=W, height=H, fps=FPS)
        source = editor.add_source(engine.probe_media(picture))
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        x, y = square_at(5)
        new_id = editor.remove_object(clip, box=[(x - 2) / W, (y - 2) / H, (SIDE + 4) / W, (SIDE + 4) / H])
        made = Path(editor.project.source(new_id).path)
        self.assertEqual(made.suffix, ".png")
        cleaned = cv2.imread(str(made))
        self.assertLess(redness(cleaned[mask > 0]), 0.01)
        self.assertEqual(editor.project.clip(clip).duration_ms, 3000)
        editor.undo()
        self.assertEqual(editor.project.clip(clip).source_id, source)
        with self.assertRaisesRegex(ValueError, "box"):
            editor.remove_object(clip)

    def test_the_inpainting_model_refuses_without_file_and_checksum(self):
        data = self.root / "data"
        self.assertEqual(clean_plate.model_status(data, "lama"), "unrecorded")
        self.assertEqual(clean_plate.model_status(data, "migan"), "missing", "MI-GAN is recorded since 14 November")
        with self.assertRaisesRegex(engine.MediaError, "not recorded"):
            clean_plate.load_model(data, "lama")
        with self.assertRaisesRegex(engine.MediaError, "not recorded"):
            clean_plate.download_model(data, "lama")
        unrecorded = {**clean_plate.INPAINT_MODELS["migan"], "sha256": "", "url": ""}
        with patch.dict(clean_plate.INPAINT_MODELS, {"migan": unrecorded}), \
                patch("urllib.request.urlopen", side_effect=AssertionError("no network")):
            self.assertEqual(clean_plate.model_status(data, "migan"), "unrecorded")
            with self.assertRaisesRegex(engine.MediaError, "not recorded"):
                clean_plate.download_model(data, "migan")
        with self.assertRaisesRegex(engine.MediaError, "not recorded"):
            clean_plate.remove_object_image(self.media, use_model="lama", data_dir=data, box=[0, 0, .5, .5])
        recorded = {**clean_plate.INPAINT_MODELS["lama"], "sha256": "a" * 64, "url": "https://example.invalid/x"}
        with patch.dict(clean_plate.INPAINT_MODELS, {"lama": recorded}):
            self.assertEqual(clean_plate.model_status(data, "lama"), "missing")
            with self.assertRaisesRegex(engine.MediaError, "not on this PC"):
                clean_plate.load_model(data, "lama")
            path = clean_plate.model_path(data, "lama")
            path.parent.mkdir(parents=True)
            path.write_bytes(b"not the model")
            self.assertEqual(clean_plate.model_status(data, "lama"), "mismatch")
            with patch("subject_isolation._download") as fetch:   # Never online in a test.
                clean_plate.download_model(data, "lama")
                fetch.assert_called_once()
        for entry in clean_plate.INPAINT_MODELS.values():
            self.assertIn(entry["licence"], ("Apache-2.0", "MIT"))

    def test_mi_gan_is_pinned_a_wrong_download_is_removed_and_the_real_file_verifies(self):
        import io
        entry = clean_plate.INPAINT_MODELS["migan"]
        self.assertRegex(entry["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn(f"/resolve/{clean_plate._MIGAN_REVISION}/", entry["url"], "A fixed revision, never main")
        doc = Path(__file__).resolve().parents[1] / "docs" / "research" / "clean-plate.md"
        self.assertIn(entry["sha256"], doc.read_text(encoding="utf-8"))

        class Response(io.BytesIO):
            headers = {"Content-Length": "2000000"}

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        data = self.root / "data-migan"
        with patch("urllib.request.urlopen", return_value=Response(b"x" * 2_000_000)):
            with self.assertRaisesRegex(engine.MediaError, "checksum"):
                clean_plate.download_model(data, "migan")
        self.assertEqual(clean_plate.model_status(data, "migan"), "missing", "A wrong file is removed, never used")
        real = Path(__file__).resolve().parents[1] / "test_media" / "models" / "migan_pipeline_v2.onnx"
        if not real.is_file():
            self.skipTest("test_media/models/migan_pipeline_v2.onnx is not on this PC")
        self.assertEqual(real.stat().st_size, entry["size"])
        shutil.copyfile(real, clean_plate.model_path(data, "migan"))
        self.assertEqual(clean_plate.model_status(data, "migan"), "ready")
        self.assertEqual(clean_plate.load_model(data, "migan"), clean_plate.model_path(data, "migan"))


if __name__ == "__main__":
    unittest.main()
