"""Paused frames use the shared graph without preparing the full sequence."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage

from effects import Keyframe, new_effect
from media_engine import MediaError, RenderCancelled, probe_media, render_frame, render_project, sequence_frame_time
from project import Clip, Project


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Existing FFmpeg required")
class LiveFrameEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-live-frame-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "moving-pattern.mp4"
        cls.run_tool(["-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10:duration=10",
                      "-c:v", "libx264", "-threads", "1", "-crf", "12", "-pix_fmt", "yuv420p", str(cls.source)])
        cls.original_hash = hashlib.sha256(cls.source.read_bytes()).digest()

    @classmethod
    def tearDownClass(cls):
        if hashlib.sha256(cls.source.read_bytes()).digest() != cls.original_hash:
            raise AssertionError("Paused preview modified source media")
        cls.temporary.cleanup()

    @classmethod
    def run_tool(cls, arguments):
        result = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *arguments],
                                capture_output=True, timeout=60,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        if result.returncode:
            raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
        return result.stdout

    def project(self, duration=2000):
        project = Project.new("Live frame fixture")
        project.width, project.height, project.fps = 160, 90, 10
        source = probe_media(self.source)
        project.sources = [source]
        project.clips = [Clip("picture", source.id, "v1", 0, 0, duration)]
        return project

    def image_bytes(self, path):
        return self.run_tool(["-i", str(path), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])

    def export_frame(self, path, ms):
        return self.run_tool(["-ss", f"{ms/1000:.3f}", "-i", str(path), "-frames:v", "1",
                              "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])

    def test_blur_color_frames_match_export_at_source_and_animation_times(self):
        project = self.project()
        clip = project.clips[0]
        clip.start_ms, clip.in_ms, clip.duration_ms = 300, 200, 1200
        clip.effect_offset_ms = 100
        blur, color, transform = new_effect("blur"), new_effect("color"), new_effect("transform")
        blur.params["radius"] = 4
        color.params.update(exposure=-0.5, saturation=0.6)
        transform.keyframes = {"rotation": [Keyframe(100, 0), Keyframe(1100, 15)]}
        clip.effects = [blur, color, transform]
        before = deepcopy(project.to_dict())
        output = render_project(project, self.root / "matching-export.mp4")
        for position in (600, 1000):
            paused = render_frame(project, position, self.root / f"paused-{position}.png")
            actual, expected = self.image_bytes(paused), self.export_frame(output, position)
            self.assertEqual(len(actual), 160 * 90 * 3)
            self.assertEqual(len(actual), len(expected))
            mean_error = sum(abs(a-b) for a, b in zip(actual, expected)) / len(actual)
            self.assertLess(mean_error, 9, f"Paused/export mean RGB error at {position} ms: {mean_error}")
        self.assertEqual(project.to_dict(), before)

    def test_only_active_visible_picture_layers_are_opened_and_gaps_are_black(self):
        project = self.project()
        project.clips[0].start_ms = 1000
        missing = deepcopy(project.sources[0])
        missing.id, missing.path = "not-yet-needed", str(self.root / "missing.mp4")
        project.sources.append(missing)
        project.clips.append(Clip("later", missing.id, "v2", 4000, 0, 1000))
        gap = render_frame(project, 300, self.root / "gap.png")
        self.assertLess(max(self.image_bytes(gap)), 4)
        active = render_frame(project, 1500, self.root / "active.png")
        self.assertGreater(max(self.image_bytes(active)), 100)
        with self.assertRaisesRegex(MediaError, "missing"):
            render_frame(project, 4500, self.root / "missing-frame.png")
        project.track("v2").hidden = True
        hidden = render_frame(project, 4500, self.root / "hidden-gap.png")
        self.assertLess(max(self.image_bytes(hidden)), 4)

    def test_fast_bypass_and_preview_height_do_not_change_saved_project(self):
        project = self.project()
        color = new_effect("color")
        color.params["exposure"] = -2
        project.clips[0].effects = [color]
        before = project.to_dict()
        normal = render_frame(project, 500, self.root / "dark.png", height=46)
        bypass = render_frame(project, 500, self.root / "bypass.png", height=46, bypass_effects=True)
        first, second = QImage(str(normal)), QImage(str(bypass))
        self.assertEqual((first.width(), first.height()), (82, 46))
        mean_first = sum(self.image_bytes(normal))/len(self.image_bytes(normal))
        mean_second = sum(self.image_bytes(bypass))/len(self.image_bytes(bypass))
        self.assertGreater(mean_second, mean_first + 25)
        self.assertEqual(project.to_dict(), before)

    def test_cancel_failure_and_existing_destinations_are_preserved(self):
        project = self.project()
        cancelled = threading.Event()
        cancelled.set()
        output = self.root / "existing.png"
        output.write_bytes(b"previous complete frame")
        with self.assertRaises(RenderCancelled):
            render_frame(project, 500, output, cancel_event=cancelled, overwrite=True)
        self.assertEqual(output.read_bytes(), b"previous complete frame")
        with self.assertRaisesRegex(MediaError, "already exists"):
            render_frame(project, 500, output)
        source_image = self.root / "source.png"
        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(0xff00ff00)
        image.save(str(source_image))
        image_source = probe_media(source_image)
        project.sources.append(image_source)
        with self.assertRaisesRegex(MediaError, "source media"):
            render_frame(project, 500, source_image, overwrite=True)
        with self.assertRaisesRegex(MediaError, "nonnegative"):
            render_frame(project, -1, self.root / "negative.png")
        self.assertFalse(list(self.root.glob(".*.cutroom-frame-*")))

    def test_short_and_long_duration_benchmark_and_single_frame_work(self):
        timings = []
        for duration in (2000, 10000):
            project = self.project(duration)
            blur, color = new_effect("blur"), new_effect("color")
            blur.params["radius"] = 5
            color.params["exposure"] = -0.25
            project.clips[0].effects = [blur, color]
            before = time.perf_counter()
            frame = render_frame(project, 700, self.root / f"benchmark-{duration}.png")
            frame_seconds = time.perf_counter() - before
            before = time.perf_counter()
            output = render_project(project, self.root / f"benchmark-{duration}.mp4")
            playback_seconds = time.perf_counter() - before
            self.assertEqual(QImage(str(frame)).size().width(), 160)
            self.assertAlmostEqual(probe_media(output).duration_ms, duration, delta=100)
            timings.append({"duration_ms": duration, "size": "160x90", "fps": 10,
                            "paused_frame_seconds": round(frame_seconds, 4),
                            "full_playback_render_seconds": round(playback_seconds, 4)})
        print("LIVE_FRAME_ENGINE_TIMINGS " + json.dumps(timings), flush=True)
        self.assertEqual(sequence_frame_time(self.project(), 2000), 1900)


if __name__ == "__main__":
    unittest.main()
