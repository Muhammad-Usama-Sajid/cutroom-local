"""Paused pixels must agree with the unencoded authoritative playback graph."""
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from effects import Keyframe, new_effect
import media_engine as engine
from project import Clip, Project
from frame_identity import visual_frame_identity


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class FrameSamplingTests(unittest.TestCase):
    def test_high_depth_source_keeps_original_in_and_late_selection(self):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with tempfile.TemporaryDirectory(prefix="cutroom-ten-bit-") as directory:
            root = Path(directory)
            path = root / "sdr10.mkv"
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                "testsrc2=s=96x64:r=30:d=2", "-vf", "format=yuv420p10le", "-c:v", "ffv1", str(path)],
                capture_output=True, check=True, timeout=20, creationflags=flags)
            source = engine.probe_media(path)
            self.assertFalse(engine._can_select_early(source))
            project = Project.new()
            project.width, project.height = 96, 64
            project.sources = [source]
            project.clips = [Clip("c", source.id, "v1", 0, 0, 1500)]
            self.assertEqual(engine.visual_frame_snapshot(project, 700, optimize_seek=True)[3]["c"][1], 0)
            inputs, graph = engine._build_graph(project, 96, 64, include_audio=False)
            raw = subprocess.run([shutil.which("ffmpeg"), "-v", "error", *inputs,
                "-filter_complex_threads", "1", "-filter_complex", graph, "-map", "[video]", "-frames:v", "22",
                "-pix_fmt", "rgb24", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"],
                capture_output=True, check=True, timeout=20, creationflags=flags).stdout
            actual = engine.render_frame(project, 700, root / "frame.png")
            image = QImage(str(actual)).convertToFormat(QImage.Format.Format_RGB888)
            self.assertEqual(bytes(image.constBits()), raw[21*96*64*3:22*96*64*3])

    def test_verified_tick_seek_matches_original_in_and_probes_once_per_version(self):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with tempfile.TemporaryDirectory(prefix="cutroom-timebase-hint-") as directory:
            root = Path(directory)
            source = root / "source.mkv"
            subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                "testsrc2=s=96x64:r=30000/1001:d=3", "-c:v", "ffv1", str(source)],
                capture_output=True, check=True, timeout=20, creationflags=flags)
            project = Project.new()
            project.width, project.height = 96, 64
            project.sources = [engine.probe_media(source)]
            project.clips = [Clip("c", project.sources[0].id, "v1", 17, 83, 1170)]
            selection = engine.visual_frame_snapshot(project, 700, optimize_seek=True)[3]
            self.assertGreater(selection["c"][1], 0)
            key = visual_frame_identity(project, 700)[0]
            fast = engine.render_frame(project, 700, root / "fast.png")
            with patch("media_engine._safe_seek", return_value=(0, 0)):
                slow = engine.render_frame(project, 700, root / "reference.png")
            def pixels(path):
                image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
                return bytes(image.constBits())
            self.assertEqual(pixels(fast), pixels(slow))
            with engine._TIMEBASE_LOCK:
                engine._SOURCE_TIMEBASES.pop(engine._media_stamp(source))
            with patch("media_engine._run_probe", wraps=engine._run_probe) as probe:
                engine.render_frame(project, 700, root / "cold-metadata.png")
                engine.render_frame(project, 733, root / "warm-metadata.png")
                self.assertEqual(probe.call_count, 1)
            self.assertEqual(visual_frame_identity(project, 700)[0], key)
            replacement = root / "replacement.mkv"
            shutil.copyfile(source, replacement)
            os.replace(replacement, source)
            selection = engine.visual_frame_snapshot(project, 700, optimize_seek=True)[3]
            self.assertEqual(selection["c"][1], 0, "Replaced media cannot inherit stale timebase hints")
            self.assertNotEqual(visual_frame_identity(project, 700)[0], key)

    def test_rounded_display_timestamp_cannot_cross_a_real_clip_boundary(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-subframe-boundary-") as directory:
            root = Path(directory)
            source = root / "still.png"
            image = QImage(16, 16, QImage.Format.Format_RGB32)
            image.fill(0xffff0000)
            image.save(str(source))
            project = Project.new()
            project.width, project.height, project.fps = 16, 16, 60
            project.sources = [engine.probe_media(source)]
            project.clips = [Clip("c", project.sources[0].id, "v1", 17, 0, 100)]
            self.assertEqual(engine.sequence_frame_time(project, 17), 17)
            self.assertLess(engine.sequence_frame_stamp(project, 17), 17)
            result = engine.render_frame(project, 17, root / "before.png")
            result_image = QImage(str(result)).convertToFormat(QImage.Format.Format_RGB888)
            self.assertEqual(max(bytes(result_image.constBits())), 0)

    def test_paused_matches_full_graph_for_vfr_offsets_and_fractional_boundaries(self):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        def tool(args):
            return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *args],
                capture_output=True, check=True, timeout=30, creationflags=flags).stdout
        with tempfile.TemporaryDirectory(prefix="cutroom-sampling-") as directory:
            root = Path(directory)
            for vfr in (False, True):
                source = root / f"pattern-{vfr}.mkv"
                tool(["-f", "lavfi", "-i", "testsrc2=s=96x64:r=30000/1001:d=3",
                      *(["-vf", "select=not(eq(mod(n\\,5)\\,1))", "-fps_mode", "vfr"] if vfr else []),
                      "-c:v", "ffv1", str(source)])
                for rate in (30, "30000/1001", "24000/1001"):
                    project = Project.new()
                    project.width, project.height, project.fps = 96, 64, rate
                    project.sources = [engine.probe_media(source)]
                    transform = new_effect("transform")
                    transform.keyframes["x"] = [Keyframe(0, 0), Keyframe(1000, 20)]
                    project.clips = [Clip("first", project.sources[0].id, "v1", 17, 83, 1170, [transform]),
                                     Clip("next", project.sources[0].id, "v1", 1187, 1500, 500)]
                    inputs, graph = engine._build_graph(project, 96, 64, include_audio=False)
                    count = math.ceil(project.duration_ms*project.frame_rate/1000)
                    reference = tool(["-filter_complex_threads", "1", *inputs, "-filter_complex", graph,
                        "-map", "[video]", "-an", "-frames:v", str(count), "-pix_fmt", "rgb24",
                        "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"])
                    frame_size = 96*64*3
                    self.assertEqual(len(reference), count*frame_size)
                    for position in (0, 17, 35, 100, 367, 700, 1185, 1200, 1500):
                        with self.subTest(vfr=vfr, rate=rate, position=position):
                            path = engine.render_frame(project, position, root / "paused.png", overwrite=True)
                            image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
                            actual = bytes(image.constBits())
                            index = min(count-1, round(position*project.frame_rate/1000))
                            expected = reference[index*frame_size:(index+1)*frame_size]
                            errors = [abs(a-b) for a,b in zip(actual, expected)]
                            self.assertEqual(actual, expected,
                                f"Different sample: mean {sum(errors)/len(errors):.6f}, max {max(errors)}")


if __name__ == "__main__":
    unittest.main()
