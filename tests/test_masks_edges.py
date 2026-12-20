"""Person-mask edges (plan v2 B6, section 6.5 rows 1-2): the guided-filter refinement, the 640 px default size,
the temporal stability and the landscape model's loader.

Synthetic, no model: a sharp-edged disc on a textured picture is the "person"; the model's answer is a soft (blurred)
copy of the disc's mask. Measured: on the disc's middle row the soft edge (values between 10 % and 90 %) is many
pixels wide before refinement and a few after, and the mean error against the true disc drops by more than half.
The temporal blend keeps the frame count, weights the first frame 3/4 + 1/4 as before, and 5 taps calm a flickering
edge more than 3. mask_record carries the size (640 x 360 for 1080p by default; 320 still works), and its key
changes with size, refinement and stability. The landscape model is used for a wide clip only when its file is
there; its download refuses in plain words while no checksum is recorded, removes a file with the wrong checksum,
and the recorded checksum matches the real file in test_media/models when it is there (no network in tests)."""

from fractions import Fraction
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
import subject_isolation

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - the installer ships both
    cv2 = np = None


def disc_scene(width=640, height=360, radius=100, sigma=6.0, noise=18, shift=0):
    """(BGR frame, true mask, soft mask): a bright noisy disc on a dark noisy background (noise = +-levels of 255),
    and the disc's mask blurred (sigma px) and moved ``shift`` px right, as a 256 px model answers it."""
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:height, 0:width]
    inside = (xx - width / 2) ** 2 + (yy - height / 2) ** 2 <= radius * radius
    truth = inside.astype(np.float32)
    frame = np.empty((height, width, 3), dtype=np.uint8)
    base = np.where(inside, 190, 60) + rng.integers(-noise, noise + 1, size=(height, width))
    for channel in range(3):
        frame[:, :, channel] = np.clip(base + (channel - 1) * 8, 0, 255)
    soft = cv2.GaussianBlur(np.roll(truth, shift, axis=1), (0, 0), sigma)
    return frame, truth, soft


def crossing(mask, row: int) -> float:
    """Where the mask's left edge crosses 0.5 on ``row`` (a pixel position, interpolated)."""
    values = mask[row]
    index = int(np.argmax(values >= 0.5))
    before, after = float(values[index - 1]), float(values[index])
    return index - 1 + (0.5 - before) / max(1e-6, after - before)


@unittest.skipUnless(cv2 is not None, "OpenCV and numpy needed")
class GuidedEdgeTests(unittest.TestCase):
    def test_refinement_makes_the_stored_edge_sharper_and_closer_to_the_truth(self):
        # What is stored is the refined mask after the smoothstep (segment_clip's write): measure that.
        frame, truth, soft = disc_scene()
        refined = subject_isolation.refine_mask(frame, soft)
        self.assertEqual(refined.dtype, np.float32)
        self.assertEqual((float(refined.min()) >= 0.0, float(refined.max()) <= 1.0), (True, True))
        row = truth.shape[0] // 2
        stored_soft, stored_refined = subject_isolation._tighten(soft), subject_isolation._tighten(refined)
        before, after = subject_isolation.edge_width(stored_soft, row), subject_isolation.edge_width(stored_refined, row)
        self.assertGreaterEqual(before, 6, f"The model's edge stays soft after the smoothstep: {before} px")
        self.assertLessEqual(after, 2, f"After refinement it is sharp: {after} px (was {before})")
        error_before = float(np.abs(stored_soft - truth).mean())
        error_after = float(np.abs(stored_refined - truth).mean())
        self.assertLess(error_after, error_before / 5, f"Mean error {error_before:.4f} -> {error_after:.4f}")
        self.assertGreater(stored_refined[row, 320], 0.99, "Inside the disc")
        self.assertLess(stored_refined[row, 20], 0.01, "Outside the disc")

    def test_a_mask_the_model_put_a_few_pixels_off_moves_back_onto_the_pictures_edge(self):
        frame, truth, soft = disc_scene(shift=3)
        row = truth.shape[0] // 2
        stored_soft = subject_isolation._tighten(soft)
        stored_refined = subject_isolation._tighten(subject_isolation.refine_mask(frame, soft))
        self.assertGreater(abs(crossing(stored_soft, row) - crossing(truth, row)), 2.5, "The model's edge is 3 px off")
        self.assertLess(abs(crossing(stored_refined, row) - crossing(truth, row)), 1.0, "Refined: back on the edge")
        error_before = float(np.abs(stored_soft - truth).mean())
        error_after = float(np.abs(stored_refined - truth).mean())
        self.assertLess(error_after, error_before / 3, f"Mean error {error_before:.4f} -> {error_after:.4f}")
        quiet_frame, _truth, quiet_soft = disc_scene(noise=6, shift=3)
        quiet = subject_isolation._tighten(subject_isolation.refine_mask(quiet_frame, quiet_soft))
        self.assertLess(float(np.abs(quiet - truth).mean()), error_before / 3, "Also on a quieter picture")

    def test_the_numpy_box_filter_matches_opencv_and_the_radius_follows_the_size(self):
        rng = np.random.default_rng(1)
        image = rng.random((40, 56), dtype=np.float32)
        fast = subject_isolation._box_mean(image, 3)
        with patch.dict("sys.modules", {"cv2": None}):
            slow = subject_isolation._box_mean(image, 3)
        self.assertLess(float(np.abs(fast - slow).max()), 1e-4)
        self.assertEqual(subject_isolation.guided_radius(640, 360), 8)
        self.assertEqual(subject_isolation.guided_radius(320, 180), 4)
        self.assertEqual(subject_isolation.guided_radius(160, 90), 2)

    def test_segment_image_refines_unless_told_not_to(self):
        frame, _truth, soft = disc_scene(320, 180, 50, 4.0)

        class SoftSegmenter:
            def __init__(self, model=None, size=None):
                pass

            def mask(self, picture):
                return soft
        plain = subject_isolation.segment_image(frame, segmenter_factory=SoftSegmenter, refine=False)
        refined = subject_isolation.segment_image(frame, segmenter_factory=SoftSegmenter)
        row = 90
        self.assertLess(subject_isolation.edge_width(refined, row), subject_isolation.edge_width(plain, row))
        self.assertEqual(refined.dtype, np.uint8)


@unittest.skipUnless(cv2 is not None, "OpenCV and numpy needed")
class TemporalBlendTests(unittest.TestCase):
    def run_blend(self, taps, masks):
        written = []
        blend = subject_isolation._TemporalBlend(taps, written.append)
        for mask in masks:
            blend.push(mask)
        blend.finish()
        return written

    def test_the_count_is_kept_and_the_ends_weight_the_edge_as_before(self):
        masks = [np.full((2, 2), value, dtype=np.float32) for value in (0.0, 1.0, 0.0, 1.0, 0.0)]
        out = self.run_blend(3, masks)
        self.assertEqual(len(out), 5)
        self.assertAlmostEqual(float(out[0][0, 0]), 0.25, places=6, msg="3/4 of itself + 1/4 of the next")
        self.assertAlmostEqual(float(out[1][0, 0]), 0.5, places=6, msg="1/4 + 1/2 + 1/4")
        self.assertAlmostEqual(float(out[-1][0, 0]), 0.25, places=6)
        self.assertEqual(len(self.run_blend(5, masks[:1])), 1, "One frame: itself")
        self.assertEqual(len(self.run_blend(7, masks[:2])), 2)

    def test_more_taps_calm_a_flickering_edge_more(self):
        rng = np.random.default_rng(5)
        masks = [np.full((4, 4), 0.5 + 0.5 * (-1) ** index, dtype=np.float32) + rng.random((4, 4), dtype=np.float32) * 0.1
                 for index in range(20)]
        spreads = []
        for taps in (3, 5, 7):
            out = self.run_blend(taps, masks)
            self.assertEqual(len(out), 20)
            middle = [float(mask[0, 0]) for mask in out[5:15]]
            spreads.append(max(middle) - min(middle))
        self.assertGreater(spreads[0], spreads[1])
        self.assertGreater(spreads[1], spreads[2])
        self.assertEqual(subject_isolation.STABILITY_TAPS, (3, 5, 7))


class SizeAndRecordTests(unittest.TestCase):
    def test_the_default_mask_size_is_640_and_320_still_works(self):
        with patch.dict(os.environ, {"CUTROOM_MASK_SIZE": ""}):
            self.assertEqual(subject_isolation.working_size(1920, 1080), (640, 360))
            self.assertEqual(subject_isolation.working_size(1080, 1920), (360, 640))
            self.assertEqual(subject_isolation.working_size(3840, 2160), (640, 360))
            self.assertEqual(subject_isolation.working_size(1920, 1080, 320), (320, 180))
            self.assertEqual(subject_isolation.working_size(1920, 1080, 720), (640, 360),
                             "720 has no whole factor for 1080p: the next whole one below")
            self.assertEqual(subject_isolation.working_size(1280, 720, 720), (640, 360))
            self.assertEqual(subject_isolation.working_size(2160, 1440, 720), (720, 480))
            self.assertEqual(subject_isolation.working_size(160, 90), (160, 90))
        with patch.dict(os.environ, {"CUTROOM_MASK_SIZE": "720"}):
            self.assertEqual(subject_isolation.mask_size_setting(), 720)
            self.assertEqual(subject_isolation.working_size(2160, 1440), (720, 480))
        with self.assertRaisesRegex(engine.MediaError, "320, 640, 720"):
            subject_isolation.working_size(1920, 1080, 500)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_the_record_carries_the_size_and_its_key_follows_every_setting(self):
        from project import SUBJECT_MASK_KEYS
        with tempfile.TemporaryDirectory(prefix="cutroom-mask-record-") as directory:
            root = Path(directory)
            media = root / "wide.mp4"
            subprocess.run([engine.discover_tools()[0], "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=gray:s=1920x1080:r=30:d=0.2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(media)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
            model = root / "model.tflite"
            model.write_bytes(b"0" * 200_000)
            with patch.dict(os.environ, {"CUTROOM_MASK_SIZE": ""}):
                default = subject_isolation.mask_record(media, in_ms=0, duration_ms=200, rate=30, model=model)
                old = subject_isolation.mask_record(media, in_ms=0, duration_ms=200, rate=30, model=model, size=320)
                calm = subject_isolation.mask_record(media, in_ms=0, duration_ms=200, rate=30, model=model, stability=2)
                raw = subject_isolation.mask_record(media, in_ms=0, duration_ms=200, rate=30, model=model, refine=False)
            self.assertEqual((default["width"], default["height"]), (640, 360))
            self.assertEqual((old["width"], old["height"]), (320, 180))
            self.assertEqual(set(default), SUBJECT_MASK_KEYS, "The project's record keeps its shape")
            self.assertEqual(len({default["key"], old["key"], calm["key"], raw["key"]}), 4, "Each setting: its own folder")
            with self.assertRaisesRegex(engine.MediaError, "0, 1 or 2"):
                subject_isolation.mask_record(media, in_ms=0, duration_ms=200, rate=30, model=model, stability=5)


class LandscapeModelTests(unittest.TestCase):
    def test_the_landscape_model_serves_wide_clips_only_when_its_file_is_there(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-landscape-") as directory, \
                patch.dict(os.environ, {"CUTROOM_SEGMENT_MODEL": "", "CUTROOM_SEGMENT_MODEL_LANDSCAPE": ""}):
            data = Path(directory)
            self.assertIsNone(subject_isolation.model_for(data, 1920, 1080), "Nothing installed")
            portrait = subject_isolation.model_path(data)
            portrait.parent.mkdir(parents=True)
            portrait.write_bytes(b"0" * 200_000)
            self.assertEqual(subject_isolation.model_for(data, 1920, 1080), portrait, "The portrait model as before")
            landscape = subject_isolation.landscape_model_path(data)
            landscape.write_bytes(b"0" * 200_000)
            self.assertEqual(subject_isolation.model_for(data, 1920, 1080), landscape)
            self.assertEqual(subject_isolation.model_for(data, 1080, 1920), portrait, "A tall clip keeps the square model")
            self.assertTrue(subject_isolation.is_landscape_model(landscape))
            self.assertFalse(subject_isolation.is_landscape_model(portrait))
            self.assertEqual(subject_isolation.LANDSCAPE_INPUT, (256, 144))

    def test_the_download_refuses_in_plain_words_while_no_checksum_is_recorded(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-landscape-dl-") as directory, \
                patch.object(subject_isolation, "LANDSCAPE_MODEL_SHA256", ""):
            with patch("urllib.request.urlopen", side_effect=AssertionError("no network in tests")):
                with self.assertRaisesRegex(engine.MediaError, "checksum is not recorded"):
                    subject_isolation.download_landscape_model(Path(directory))
            self.assertFalse(subject_isolation.landscape_model_path(Path(directory)).exists())
            doc = Path(__file__).resolve().parent.parent / "docs" / "research" / "person-masks.md"
            self.assertIn("selfie_segmenter_landscape.tflite", doc.read_text(encoding="utf-8"))

    def test_the_recorded_checksum_is_pinned_and_a_wrong_file_is_refused(self):
        import io
        sha = subject_isolation.LANDSCAPE_MODEL_SHA256
        self.assertEqual(len(sha), 64)
        self.assertIn("/float16/1/", subject_isolation.LANDSCAPE_MODEL_URL)
        self.assertNotIn("/latest/", subject_isolation.LANDSCAPE_MODEL_URL)
        doc = Path(__file__).resolve().parent.parent / "docs" / "research" / "person-masks.md"
        self.assertIn(sha, doc.read_text(encoding="utf-8"), "The doc records the same checksum")

        class Response(io.BytesIO):
            headers = {"Content-Length": "200000"}

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        with tempfile.TemporaryDirectory(prefix="cutroom-landscape-bad-") as directory:
            with patch("urllib.request.urlopen", return_value=Response(b"x" * 200_000)):
                with self.assertRaisesRegex(engine.MediaError, "did not match its published checksum"):
                    subject_isolation.download_landscape_model(Path(directory))
            target = subject_isolation.landscape_model_path(Path(directory))
            self.assertFalse(target.exists(), "A wrong file is removed, never used")
            self.assertEqual(list(target.parent.iterdir()), [], "Nothing is left behind")

    def test_the_real_landscape_model_matches_the_recorded_checksum(self):
        from checksums import file_sha256
        model = Path(__file__).resolve().parents[1] / "test_media" / "models" / subject_isolation.LANDSCAPE_MODEL_FILE
        if not model.is_file():
            self.skipTest(f"test_media/models/{subject_isolation.LANDSCAPE_MODEL_FILE} is not on this PC")
        self.assertEqual(model.stat().st_size, subject_isolation.LANDSCAPE_MODEL_SIZE)
        self.assertEqual(file_sha256(model), subject_isolation.LANDSCAPE_MODEL_SHA256)
        with tempfile.TemporaryDirectory(prefix="cutroom-landscape-ok-") as directory:
            target = subject_isolation.landscape_model_path(Path(directory))
            target.parent.mkdir(parents=True)
            shutil.copyfile(model, target)
            with patch("urllib.request.urlopen", side_effect=AssertionError("a good file is not fetched again")):
                self.assertEqual(subject_isolation.download_landscape_model(Path(directory)), target)


@unittest.skipUnless(shutil.which("ffmpeg") and cv2 is not None, "FFmpeg and OpenCV needed")
class ClipTests(unittest.TestCase):
    """The whole sequence on the synthetic clip of test_subject_isolation (a white disc crossing green stripes)."""

    @classmethod
    def setUpClass(cls):
        from tests.test_subject_isolation import make_fixture
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-mask-edges-clip-")
        cls.root = Path(cls.directory.name)
        cls.media = cls.root / "person.mov"
        make_fixture(cls.media)
        cls.model = cls.root / "fake-model.tflite"
        cls.model.write_bytes(b"0" * 200_000)
        cls.saved_mask_dir = subject_isolation.MASK_DIR
        subject_isolation.MASK_DIR = cls.root / "masks"

    @classmethod
    def tearDownClass(cls):
        subject_isolation.MASK_DIR = cls.saved_mask_dir
        cls.directory.cleanup()

    def test_refined_stable_masks_keep_the_person_and_the_background_on_every_frame(self):
        from tests.test_subject_isolation import FakeSegmenter, disc_centre
        record = subject_isolation.mask_record(self.media, in_ms=0, duration_ms=4000, rate=10, model=self.model,
                                               stride=2, stability=2)
        folder = subject_isolation.segment_clip(self.media, record, model=self.model, stride=2,
                                                segmenter_factory=FakeSegmenter, stability=2)
        self.assertEqual(subject_isolation.mask_frames(record), 40)
        for n in (0, 7, 21, 39):
            mask = cv2.imread(str(folder / f"f{n:06d}.png"), cv2.IMREAD_GRAYSCALE)
            cx, cy = disc_centre(n / 10)
            self.assertGreater(int(mask[cy, int(cx)]), 240, f"Inside the person on frame {n}")
            self.assertLess(int(mask[10, 150]), 15, f"Background on frame {n}")
            self.assertEqual(mask.shape, (90, 160))
        plain = subject_isolation.mask_record(self.media, in_ms=0, duration_ms=4000, rate=10, model=self.model,
                                              refine=False)
        subject_isolation.segment_clip(self.media, plain, model=self.model, segmenter_factory=FakeSegmenter, refine=False)
        self.assertEqual(subject_isolation.mask_frames(plain), 40)
        self.assertNotEqual(plain["key"], record["key"])


if __name__ == "__main__":
    unittest.main()
