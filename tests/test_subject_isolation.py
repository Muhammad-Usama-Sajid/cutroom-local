"""Subject isolation: person masks made offline and applied first in the clip's chain.

A synthetic "person" (a white disc with red dots, moving right) crosses green stripes;
a fake segmenter thresholds the red channel, so masks are exact and every check is
deterministic. Checked: the mask sequence (working size, frame count, stride
interpolation, reuse), the clip record (validation, schema, undo), the shared graph
(background blur keeps the subject sharp, remove gives alpha, a Transform moves the
mask with the picture, splits and windowed renders stay aligned, paused frames equal
the export, a missing mask is a clear error), live playback, and the window's flow.
With the real MediaPipe model and a portrait photo in test_media (git-ignored), the
model's preprocessing is checked on a real person too."""

from fractions import Fraction
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import SCHEMA_VERSION, Editor, Project
import subject_isolation

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover - the installer ships both
    cv2 = np = None

W, H, FPS = 160, 90, 10
ROOT_TEST_MEDIA = Path(__file__).resolve().parent.parent / "test_media"


def disc_centre(seconds):
    return 40 + 20 * seconds, 45


class FakeSegmenter:
    """Person = red channel above 128 (the white disc and its red dots; the stripes are dark)."""

    def __init__(self, model=None, size=None):
        pass

    def mask(self, frame):
        return (frame[:, :, 2] > 128).astype(np.float32)  # BGR frame: index 2 is red.


def make_fixture(path: Path):
    frames = path.parent / "fixture-frames"
    frames.mkdir(exist_ok=True)
    for n in range(40):  # 4 s at 10 fps
        seconds = n / FPS
        image = np.zeros((H, W, 3), dtype=np.uint8)
        for x in range(W):
            image[:, x] = (20, 80, 20) if (x // 4) % 2 == 0 else (20, 160, 20)  # BGR green stripes.
        cx, cy = disc_centre(seconds)
        cv2.circle(image, (int(round(cx)), cy), 18, (255, 255, 255), -1)
        for dx, dy in ((-6, -6), (6, -6), (0, 6)):
            cv2.circle(image, (int(round(cx)) + dx, cy + dy), 2, (0, 0, 180), -1)  # Dark red dots (BGR).
        cv2.imwrite(str(frames / f"f{n:04d}.png"), image)
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-framerate", str(FPS), "-i", str(frames / "f%04d.png"),
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4", "-shortest",
                    "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", "-g", "5", "-c:a", "pcm_s16le", str(path)],
                   check=True, capture_output=True, timeout=120, **engine._process_options())


def rgba(path):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGBA8888)
    return image


def pixel(image, x, y):
    colour = image.pixelColor(int(x), int(y))
    return colour.red(), colour.green(), colour.blue(), colour.alpha()


def stripe_contrast(image, y=80, x0=100, x1=150):
    """Mean |difference| between neighbouring columns on a background row (stripes = high)."""
    values = [image.pixelColor(x, y).green() for x in range(x0, x1)]
    return sum(abs(a - b) for a, b in zip(values, values[1:])) / (len(values) - 1)


@unittest.skipUnless(shutil.which("ffmpeg") and cv2 is not None, "FFmpeg and OpenCV needed")
class SubjectIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-subject-")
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

    def record(self, in_ms=0, duration_ms=4000, stride=1):
        record = subject_isolation.mask_record(self.media, in_ms=in_ms, duration_ms=duration_ms, rate=FPS,
                                               model=self.model, stride=stride)
        subject_isolation.segment_clip(self.media, record, model=self.model, stride=stride,
                                       segmenter_factory=FakeSegmenter)
        return record

    def project(self, values=None, in_ms=500, duration_ms=3000):
        project = Project.new()
        project.width, project.height, project.fps = W, H, FPS
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.media))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=in_ms, duration_ms=duration_ms)
        record = self.record()
        editor.isolate_subject(clip_id, record, values or {"background": "keep", "background_blur": 6.0})
        return editor, clip_id

    def test_sizes_rates_records_and_validation(self):
        # Plan v2 B6: masks are stored at 640 px by default (320 before; still a choice, tests/test_masks_edges.py).
        self.assertEqual(subject_isolation.working_size(1920, 1080), (640, 360))
        self.assertEqual(subject_isolation.working_size(1080, 1920), (360, 640))
        self.assertEqual(subject_isolation.working_size(3840, 2160), (640, 360))
        self.assertEqual(subject_isolation.working_size(160, 90), (160, 90))
        self.assertEqual(subject_isolation.working_size(1000, 563), (640, 360))
        self.assertEqual(subject_isolation.analysis_rate(30), 30)
        self.assertEqual(subject_isolation.analysis_rate(30, 2.0), 15, "Double speed: half the source frames are shown")
        self.assertEqual(subject_isolation.analysis_rate("30000/1001", 0.5), Fraction(60000, 1001))
        record = subject_isolation.mask_record(self.media, in_ms=0, duration_ms=4000, rate=FPS, model=self.model)
        self.assertEqual(set(record), {"key", "in_ms", "duration_ms", "rate", "width", "height"})
        self.assertEqual((record["width"], record["height"], record["rate"]), (W, H, "10"))
        other = subject_isolation.mask_record(self.media, in_ms=100, duration_ms=4000, rate=FPS, model=self.model)
        self.assertNotEqual(record["key"], other["key"], "The range is part of the mask's name")
        self.assertGreaterEqual(SCHEMA_VERSION, 12)
        editor, clip_id = self.project()
        clip = editor.project.clip(clip_id)
        self.assertEqual(clip.effects[0].kind, "subject", "Subject Isolation comes first")
        restored = Project.from_dict(editor.project.to_dict())
        self.assertEqual(restored.clip(clip_id).subject_mask, clip.subject_mask)
        for broken in ({"key": "nothex"}, {**record, "key": "zz" * 12}, {**record, "rate": "0"},
                       {**record, "width": 1}, {k: v for k, v in record.items() if k != "rate"}):
            bad = Project.from_dict(editor.project.to_dict())
            bad.clip(clip_id).subject_mask = broken
            with self.assertRaises(ValueError):
                bad.validate()
        editor.undo()
        self.assertEqual(editor.project.clip(clip_id).subject_mask, {}, "One undo removes mask and effect")
        self.assertFalse(any(e.kind == "subject" for e in editor.project.clip(clip_id).effects))
        editor.redo()
        editor.remove_subject_isolation(clip_id)
        self.assertEqual(editor.project.clip(clip_id).subject_mask, {})

    def test_mask_sequence_frames_stride_and_reuse(self):
        record = self.record()
        folder = subject_isolation.mask_folder(record["key"])
        self.assertEqual(subject_isolation.mask_frames(record), 40)
        first = cv2.imread(str(folder / "f000000.png"), cv2.IMREAD_GRAYSCALE)
        self.assertEqual(first.shape, (H, W))
        cx, cy = disc_centre(0)
        self.assertGreater(int(first[cy, int(cx)]), 240, "Inside the person")
        self.assertLess(int(first[10, 150]), 15, "Background")
        stamp = (folder / "f000010.png").stat().st_mtime_ns
        time.sleep(0.02)
        subject_isolation.segment_clip(self.media, record, model=self.model, segmenter_factory=FakeSegmenter)
        self.assertEqual((folder / "f000010.png").stat().st_mtime_ns, stamp, "A complete mask is reused")
        # Every 2nd frame through the model, the ones between interpolated: same count, close masks.
        fast = self.record(stride=2)
        self.assertNotEqual(fast["key"], record["key"])
        self.assertEqual(subject_isolation.mask_frames(fast), 40)
        a = cv2.imread(str(folder / "f000021.png"), cv2.IMREAD_GRAYSCALE).astype(int)
        b = cv2.imread(str(subject_isolation.mask_folder(fast["key"]) / "f000021.png"), cv2.IMREAD_GRAYSCALE).astype(int)
        self.assertLess(abs(a - b).mean(), 12)
        # Frame lookup for clips cut from the masked range.
        editor, clip_id = self.project()
        clip = editor.project.clip(clip_id)  # in_ms 500 on a mask starting at 0
        self.assertEqual(subject_isolation.mask_frame_index(clip.subject_mask, clip, FPS, 0), 5)
        self.assertEqual(subject_isolation.mask_frame_index(clip.subject_mask, clip, FPS, 7), 12)

    def test_background_blur_keeps_the_subject_sharp_and_paused_frames_match(self):
        editor, clip_id = self.project()
        project = editor.project
        plain = Project.from_dict(project.to_dict())
        plain.clip(clip_id).effects = []
        plain.clip(clip_id).subject_mask = {}
        for position in (0, 1500, 2900):
            seconds = 0.5 + position / 1000
            cx, cy = disc_centre(seconds)
            isolated = rgba(engine.render_frame(project, position, self.root / f"iso-{position}.png", overwrite=True))
            original = rgba(engine.render_frame(plain, position, self.root / f"plain-{position}.png", overwrite=True))
            self.assertLessEqual(max(abs(a - b) for a, b in zip(pixel(isolated, cx, cy), pixel(original, cx, cy))), 3,
                                 "The subject keeps its own pixels")
            # 4 px stripes 80 apart: neighbouring columns differ by 80 at every 4th step (mean 20).
            self.assertGreater(stripe_contrast(original), 15, "The plain background has hard stripes")
            self.assertLess(stripe_contrast(isolated), stripe_contrast(original) * 0.3, "The isolated background is blurred")
        # The export through the shared graph: frame 15 (1.5 s) equals the paused frame.
        movie = engine.render_project(project, self.root / "iso.nut", intermediate=True)
        still = self.root / "iso-movie15.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf", "select=eq(n\\,15)",
                        "-frames:v", "1", str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = rgba(still)
        paused = rgba(self.root / "iso-1500.png")
        cx, cy = disc_centre(2.0)
        self.assertLessEqual(max(abs(a - b) for a, b in zip(pixel(exported, cx, cy)[:3], pixel(paused, cx, cy)[:3])), 6)
        self.assertLess(stripe_contrast(exported), 6)
        # A windowed render (frames 10-20) seeks the picture and the mask and equals the full render.
        full = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(movie), "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "pipe:1"], check=True, capture_output=True, timeout=60, **engine._process_options()).stdout
        window = engine.render_project(project, self.root / "iso-window.nut", intermediate=True, frame_window=(10, 20))
        part = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(window), "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "pipe:1"], check=True, capture_output=True, timeout=60, **engine._process_options()).stdout
        size = W * H * 3
        self.assertEqual(part, full[10 * size:20 * size])

    def test_remove_background_transform_split_and_missing_mask(self):
        editor, clip_id = self.project({"background": "remove", "feather": 0.0})
        project = editor.project
        frame = rgba(engine.render_frame(project, 1000, self.root / "removed.png", overwrite=True, transparent=True))
        cx, cy = disc_centre(1.5)
        self.assertGreater(pixel(frame, cx, cy)[3], 240, "The person stays opaque")
        self.assertLess(pixel(frame, 150, 10)[3], 10, "The background is transparent")
        # A Transform after the mask: scale 0.5 about the centre moves the person and its mask together.
        editor.add_effect(clip_id, "transform")
        effect = editor.project.clip(clip_id).effects[-1]
        editor.update_effect(clip_id, effect.id, {"scale": 0.5})
        scaled = rgba(engine.render_frame(editor.project, 1000, self.root / "scaled.png", overwrite=True, transparent=True))
        sx = W / 2 + (cx - W / 2) * 0.5
        sy = H / 2 + (cy - H / 2) * 0.5
        self.assertGreater(pixel(scaled, sx, sy)[3], 240, "The mask moved with the picture")
        # (cx - 15, cy) is inside the original disc (radius 18) but outside the scaled one (radius 9 at sx).
        self.assertGreater(pixel(frame, cx - 15, cy)[3], 240)
        self.assertLess(pixel(scaled, cx - 15, cy)[3], 10, "...and is not left at the old place")
        # A split clip: the right part still finds its own mask frames.
        before = rgba(engine.render_frame(editor.project, 2300, self.root / "unsplit.png", overwrite=True, transparent=True))
        editor.split_clip(clip_id, 1700)
        after = rgba(engine.render_frame(editor.project, 2300, self.root / "split.png", overwrite=True, transparent=True))
        for x in range(0, W, 7):
            for y in range(0, H, 7):
                self.assertLessEqual(abs(pixel(before, x, y)[3] - pixel(after, x, y)[3]), 3, (x, y))
        # A missing mask is a clear error, not a silent wrong picture.
        shutil.rmtree(subject_isolation.mask_folder(editor.project.clip(clip_id).subject_mask["key"]))
        try:
            with self.assertRaises(engine.MediaError) as caught:
                engine.render_frame(editor.project, 500, self.root / "missing.png", overwrite=True)
            self.assertIn("Isolate Subject", str(caught.exception))
        finally:
            self.record()  # Rebuild the shared mask for the other tests.

    def test_half_speed_clip_has_its_own_mask_on_every_timeline_frame(self):
        """analysis_rate multiplied by the speed instead of dividing (found 2026-11-06): at half
        speed only every second timeline frame had a mask of its own and the mask trailed the
        person by 2 px on the others. The disc moves 1 px per timeline frame here, so the mask's
        centroid must sit on the disc's on every frame."""
        speed = 0.5
        rate = subject_isolation.analysis_rate(FPS, speed)
        self.assertEqual(rate, 20)
        project = Project.new()
        project.width, project.height, project.fps = W, H, FPS
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.media))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        editor.set_clip_speed(clip_id, speed)
        clip = editor.project.clip(clip_id)
        self.assertEqual(clip.duration_ms, 4000)
        record = subject_isolation.mask_record(self.media, in_ms=clip.in_ms, duration_ms=clip.out_ms - clip.in_ms, rate=rate,
                                               model=self.model)
        subject_isolation.segment_clip(self.media, record, model=self.model, segmenter_factory=FakeSegmenter)
        self.assertEqual(subject_isolation.mask_frames(record), 40, "One mask per timeline frame of the slowed clip")
        editor.isolate_subject(clip_id, record, {"background": "remove", "feather": 0.0})
        plain = Project.from_dict(editor.project.to_dict())
        plain.clip(clip_id).effects = []
        plain.clip(clip_id).subject_mask = {}

        def centroid_x(hit):
            columns = np.nonzero(hit)[1]
            self.assertGreater(len(columns), 100)
            return float(columns.mean())
        for position in (200, 300, 1100, 2600, 3700):  # Timeline frames 2, 3, 11, 26 and 37 of 40.
            masked = cv2.imread(str(engine.render_frame(editor.project, position, self.root / f"half-{position}.png",
                                                        overwrite=True, transparent=True)), cv2.IMREAD_UNCHANGED)
            picture = cv2.imread(str(engine.render_frame(plain, position, self.root / f"half-plain-{position}.png",
                                                         overwrite=True)))
            mask_x = centroid_x(masked[:, :, 3] > 128)
            disc_x = centroid_x((picture > 200).all(axis=2))  # The white disc without its dark red dots.
            self.assertAlmostEqual(mask_x, disc_x, delta=0.05, msg=f"{position} ms: the mask sits on the person")

    def test_live_playback_and_keep_without_changes(self):
        from live_playback import LivePlayback
        editor, clip_id = self.project()
        live = LivePlayback(self.root / "live")
        try:
            built = live._build({"token": 1, "project": editor.project, "position": 1000, "height": H,
                                 "bypass": False, "audio": False})
            graph = Path(built["video"][0][built["video"][0].index("-/filter_complex") + 1]).read_text(encoding="utf-8")
            self.assertIn("alphamerge", graph)
            self.assertIn("-start_number", built["video"][0], "Live playback reads the mask from the playhead")
            for path in built["temporary"]:
                Path(path).unlink(missing_ok=True)
        finally:
            live.stop()
        # "Keep" with no blur / dim / black & white changes nothing: no mask input at all.
        effect = editor.project.clip(clip_id).effects[0]
        editor.update_effect(clip_id, effect.id, {"background_blur": 0.0})
        inputs, graph = engine._build_graph(editor.project, W, H)
        self.assertNotIn("alphamerge", graph)
        self.assertNotIn("-start_number", inputs)

    def test_window_flow_with_the_dialog(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            window.editor.set_sequence_settings(width=W, height=H, fps=FPS)
            window.editor.mark_saved()
            window.import_files([self.media])
            deadline = time.monotonic() + 30
            while window.job and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            source_id = window.editor.project.sources[0].id
            clip_id = window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
            window._refresh()
            window.timeline.set_selected(clip_id)
            self.assertEqual(subject_isolation.MASK_DIR, self.root / "appdata" / "masks", "The window sets the mask folder")
            subject_isolation.MASK_DIR = self.root / "masks"

            def accept(dialog):
                _dialog, background, quality = window._isolate_dialog
                background.setCurrentIndex(3)  # Remove the background.
                quality.setCurrentIndex(1)     # Every 2nd frame.
                return QDialog.DialogCode.Accepted
            messages = []
            window.statusBar().messageChanged.connect(messages.append)
            with patch.object(subject_isolation, "model_available", return_value=self.model), \
                    patch.object(subject_isolation, "_Segmenter", FakeSegmenter), \
                    patch.object(QDialog, "exec", new=accept):
                window.isolate_subject_dialog()
                deadline = time.monotonic() + 60
                while window.job and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.app.processEvents()
            clip = window.editor.project.clip(clip_id)
            self.assertTrue(clip.subject_mask, "The mask was attached")
            self.assertEqual(clip.effects[0].kind, "subject")
            self.assertEqual(clip.effects[0].params["background"], "remove")
            self.assertTrue(any("Person isolated" in message for message in messages), messages)
            window.editor.undo()
            self.assertEqual(window.editor.project.clip(clip_id).subject_mask, {})
            # Adding the effect from the effects browser asks for the mask first.
            requested = []
            window.effects_panel.isolateRequested.disconnect()
            window.effects_panel.isolateRequested.connect(requested.append)
            window.effects_panel.set_context(window.editor.project, clip_id, 0)
            index = window.effects_panel.kind_combo.findData("subject")
            window.effects_panel.kind_combo.setCurrentIndex(index)
            window.effects_panel.add_effect()
            self.assertEqual(requested, [clip_id])
        finally:
            subject_isolation.MASK_DIR = self.root / "masks"
            window.live_preview.stop()
            window.live_playback.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    @unittest.skipUnless((ROOT_TEST_MEDIA / "models" / "selfie_segmenter.tflite").is_file()
                         and (ROOT_TEST_MEDIA / "photos" / "portrait.jpg").is_file(),
                         "Real person model and portrait photo not in test_media")
    def test_real_model_finds_a_person_in_a_portrait(self):
        segmenter = subject_isolation._Segmenter(ROOT_TEST_MEDIA / "models" / "selfie_segmenter.tflite")
        image = cv2.imread(str(ROOT_TEST_MEDIA / "photos" / "portrait.jpg"))
        mask = segmenter.mask(image)
        height, width = mask.shape
        self.assertEqual((height, width), image.shape[:2])
        share = float((mask > 0.5).mean())
        self.assertTrue(0.2 < share < 0.6, share)
        self.assertGreater(float(mask[int(height * 0.45), int(width * 0.64)]), 0.8, "The face is the person")
        self.assertLess(float(mask[int(height * 0.1), int(width * 0.08)]), 0.1, "The dark wall is background")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(cv2 is not None, "OpenCV needed")
class SegmentImageTests(unittest.TestCase):
    """Step 12 (the Asset Hub's remove_background): the person mask of ONE still picture through the same model
    path as the clips, with the fake segmenter; every refusal says "no person found" and why."""

    def frame(self, person=True):
        image = np.zeros((H, W, 3), dtype=np.uint8)
        for x in range(W):
            image[:, x] = (20, 80, 20) if (x // 4) % 2 == 0 else (20, 160, 20)
        if person:
            cv2.circle(image, (60, 45), 18, (255, 255, 255), -1)
        return image

    def test_a_still_picture_gives_a_mask_from_an_array_or_a_file(self):
        mask = subject_isolation.segment_image(self.frame(), segmenter_factory=FakeSegmenter)
        self.assertEqual((mask.dtype, mask.shape), (np.uint8, (H, W)))
        self.assertEqual(int(mask[45, 60]), 255, "The disc is the person")
        self.assertEqual(int(mask[10, 10]), 0, "The stripes are background")
        with tempfile.TemporaryDirectory(prefix="cutroom-segment-image-") as folder:
            path = Path(folder) / "still.png"
            cv2.imwrite(str(path), self.frame())
            from_file = subject_isolation.segment_image(path, segmenter_factory=FakeSegmenter)
            self.assertTrue(np.array_equal(from_file, mask), "A file gives the same mask as its array")
            with self.assertRaisesRegex(engine.MediaError, "could not be read"):
                subject_isolation.segment_image(Path(folder) / "missing.png", segmenter_factory=FakeSegmenter)

    def test_no_person_no_model_and_no_opencv_are_clear_refusals(self):
        with self.assertRaisesRegex(engine.MediaError, "no person found"):
            subject_isolation.segment_image(self.frame(person=False), segmenter_factory=FakeSegmenter)
        with tempfile.TemporaryDirectory(prefix="cutroom-segment-image-") as folder:
            environment = {"CUTROOM_SEGMENT_MODEL": "", "LOCALAPPDATA": folder}
            with patch.dict(os.environ, environment), \
                    patch.object(subject_isolation, "MASK_DIR", Path(folder) / "masks"):
                self.assertIsNone(subject_isolation.default_model())
                with self.assertRaisesRegex(engine.MediaError, "no person found.*not installed"):
                    subject_isolation.segment_image(self.frame())
        with patch.object(subject_isolation, "available", return_value=False):
            with self.assertRaisesRegex(engine.MediaError, "OpenCV add-on"):
                subject_isolation.segment_image(self.frame())


class SubjectEffectPanelTests(unittest.TestCase):
    """Review item E6: the Subject Isolation effect always merges first (media_engine applies the mask before
    every other effect), so Up / Down are switched off for it and say why; for other effects they work."""

    def test_up_and_down_are_off_for_the_person_mask_effect(self):
        from effects import new_effect
        from effects_panel import EffectsPanel
        app = QApplication.instance() or QApplication([])
        editor = Editor(Project.new("Panel"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(_synthetic_source())
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        color = editor.add_effect(clip, "color")
        project = editor.project
        project.clip(clip).subject_mask = {"key": "0123456789abcdef01234567", "in_ms": 0, "duration_ms": 2000,
                                           "rate": "30", "width": 192, "height": 108}
        project.clip(clip).effects.insert(0, new_effect("subject"))
        panel = EffectsPanel()
        panel.set_context(project, clip, 0)
        app.processEvents()
        panel.stack.setCurrentRow(0)  # The person mask (first in the stack).
        self.assertEqual(panel._effect().kind, "subject")
        self.assertEqual([button.isEnabled() for button, _tip in panel.move_buttons], [False, False])
        self.assertIn("always comes first", panel.move_buttons[0][0].toolTip())
        panel.stack.setCurrentRow(1)
        self.assertEqual(panel._effect().id, color)
        self.assertEqual([button.isEnabled() for button, _tip in panel.move_buttons], [True, True])
        self.assertEqual(panel.move_buttons[0][0].toolTip(), "Move the selected effect earlier in the stack")


def _synthetic_source():
    from project import Source
    return Source("src-panel", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)


class MaskPruneTests(unittest.TestCase):
    """OWNER_REQUESTS 80 (review E5): mask folders no project references are removed after a few days (question
    21's default), unfinished ones after a day, referenced ones never, and the open project's keys include the other
    sequences and compositions."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-masks-")
        self.saved = subject_isolation.MASK_DIR
        subject_isolation.MASK_DIR = Path(self.temporary.name)

    def tearDown(self):
        subject_isolation.MASK_DIR = self.saved
        self.temporary.cleanup()

    def _folder(self, key: str, *, age_days: float, complete: bool = True) -> Path:
        folder = Path(self.temporary.name) / f"mask-{key}"
        folder.mkdir()
        (folder / "f000000.png").write_bytes(b"x" * 10)
        if complete:
            (folder / ".complete").write_text("1", encoding="ascii")
        old = time.time() - age_days * 86400
        for path in folder.iterdir():
            os.utime(path, (old, old))
        os.utime(folder, (old, old))
        return folder

    def test_old_unreferenced_masks_go_referenced_and_fresh_ones_stay(self):
        self._folder("oldused", age_days=30)
        self._folder("oldfree", age_days=30)
        self._folder("fresh", age_days=1)
        self._folder("halfdone", age_days=2, complete=False)
        self._folder("justcancelled", age_days=0.5, complete=False)
        (Path(self.temporary.name) / "not-a-mask.txt").write_text("x", encoding="ascii")
        self.assertEqual(subject_isolation.unused_masks({"oldused"}), (4, 42), "4 folders; the .complete markers count")
        removed = subject_isolation.prune_masks({"oldused"})
        self.assertEqual(removed, ["halfdone", "oldfree"])
        left = sorted(path.name for path in Path(self.temporary.name).iterdir())
        self.assertEqual(left, ["mask-fresh", "mask-justcancelled", "mask-oldused", "not-a-mask.txt"])
        self.assertEqual(subject_isolation.prune_masks({"oldused"}, max_age_days=0), ["fresh", "justcancelled"],
                         "Clear Unused Person Masks: whatever the age, never the referenced one")
        self.assertTrue((Path(self.temporary.name) / "mask-oldused").is_dir())
        subject_isolation.MASK_DIR = None
        self.assertEqual(subject_isolation.prune_masks(set()), [], "No folder yet: nothing to do")

    def test_the_projects_mask_keys_include_other_sequences_and_compositions(self):
        from command_fixtures import basic
        from composition_data import create_composition
        editor, refs = basic()
        project = editor.project
        project.clip(refs["v1a"]).subject_mask = {"key": "0123456789abcdef01234567", "in_ms": 0, "duration_ms": 10000,
                                                   "rate": "30", "width": 192, "height": 108}
        project.clip(refs["v1b"]).subject_mask = {"key": "fedcba9876543210fedcba98", "in_ms": 20000, "duration_ms": 10000,
                                                   "rate": "30", "width": 192, "height": 108}
        create_composition(project, "Nested", [refs["v1b"]])  # The masked clip now lives inside a composition.
        editor = type(editor)(project)
        editor.add_sequence("Other")
        other = editor.project
        self.assertEqual(other.sequence_name, "Other")
        self.assertEqual(subject_isolation.mask_keys(other), {"0123456789abcdef01234567", "fedcba9876543210fedcba98"},
                         "Keys of the other sequence and of the composition inside it count as referenced")


class MaskPruneWindowTests(unittest.TestCase):
    """Item 80 in the window: Sequence > Clear Unused Person Masks... removes what no clip of the open project uses
    (after the question), and opening another project prunes unreferenced masks older than a week by itself."""

    def test_clear_unused_person_masks_and_the_prune_on_project_change(self):
        from unittest import mock
        import main_window
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-mask-window-") as folder:
            window = main_window.MainWindow(data_dir=Path(folder) / "data", offer_recovery=False)
            try:
                masks = Path(subject_isolation.MASK_DIR)
                masks.mkdir(parents=True, exist_ok=True)
                for key, age in (("0123456789abcdef01234567", 30), ("fedcba9876543210fedcba98", 0)):
                    mask = masks / f"mask-{key}"
                    mask.mkdir()
                    (mask / "f000000.png").write_bytes(b"x" * 10)
                    (mask / ".complete").write_text("1", encoding="ascii")
                    old = time.time() - age * 86400
                    for path in list(mask.iterdir()) + [mask]:
                        os.utime(path, (old, old))
                window._replace_project(Project.new("Other"), saved=True)
                self.assertFalse((masks / "mask-0123456789abcdef01234567").exists(), "A month old and unused: gone")
                self.assertTrue((masks / "mask-fedcba9876543210fedcba98").exists(), "Fresh: kept")
                with mock.patch.object(main_window.QMessageBox, "question",
                                       staticmethod(lambda *a, **k: main_window.QMessageBox.StandardButton.Yes)):
                    window.clear_unused_masks()
                self.assertFalse((masks / "mask-fedcba9876543210fedcba98").exists(), "Cleared on request")
                self.assertIn("Removed 1", window.statusBar().currentMessage())
                window.clear_unused_masks()
                self.assertIn("No unused", window.statusBar().currentMessage())
            finally:
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()
