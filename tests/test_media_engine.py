"""Real, short offline FFmpeg fixtures for Core Editor timing and safe writes."""

from __future__ import annotations

import array
from copy import deepcopy
import hashlib
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from media_engine import (
    MediaError,
    RenderCancelled,
    discover_tools,
    probe_media,
    render_project,
)
from project import Clip, Project


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Local FFmpeg tools required")
class MediaEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom-engine-")
        cls.root = Path(cls.fixtures.name)
        cls.ffmpeg, cls.ffprobe = discover_tools()
        cls.red = cls.root / "red clip.mp4"
        cls.blue = cls.root / "blue clip.mp4"
        for path, color, frequency in (
            (cls.red, "red", 440), (cls.blue, "blue", 880),
        ):
            cls.run_tool(
                ["-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=30:d=1.6",
                 "-f", "lavfi", "-i", f"sine=frequency={frequency}:sample_rate=48000:duration=1.6",
                 "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
                 "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
            )
        cls.audio = cls.root / "separate sound.wav"
        cls.run_tool(["-f", "lavfi", "-i", "sine=frequency=660:sample_rate=44100:duration=1.6", str(cls.audio)])
        cls.image = cls.root / "still \u753b\u50cf.bmp"
        # A tiny green 24-bit BMP, generated without another graphics dependency.
        width = height = 32
        pixels = bytes((0, 255, 0)) * width * height
        header = struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
        info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 0, 0, 0, 0)
        cls.image.write_bytes(header + info + pixels)
        cls.hashes = {path: hashlib.sha256(path.read_bytes()).hexdigest() for path in (cls.red, cls.blue, cls.audio, cls.image)}

    @classmethod
    def tearDownClass(cls) -> None:
        for path, digest in cls.hashes.items():
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise AssertionError(f"Source fixture was modified: {path}")
        cls.fixtures.cleanup()

    @classmethod
    def run_tool(cls, arguments: list[str]) -> bytes:
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        result = subprocess.run(
            [cls.ffmpeg, "-v", "error", "-nostdin", "-y", *arguments],
            capture_output=True, timeout=45, **options,
        )
        if result.returncode:
            raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
        return result.stdout

    def project(self) -> Project:
        project = Project.new("Engine fixture")
        project.width, project.height = 320, 180
        project.sources = [probe_media(self.red), probe_media(self.blue)]
        project.clips = [
            Clip("red", project.sources[0].id, "v1", 0, 300, 700),
            Clip("blue", project.sources[1].id, "v1", 700, 500, 600),
        ]
        project.validate()
        return project

    def pixel(self, path: Path, seconds: float) -> tuple[int, ...]:
        data = self.run_tool(["-ss", str(seconds), "-i", str(path), "-frames:v", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
        self.assertEqual(len(data), 3)
        return tuple(data)

    def audio_samples(self, path: Path, seconds: float, duration: float = 0.15) -> array.array:
        data = self.run_tool(["-ss", str(seconds), "-i", str(path), "-t", str(duration), "-vn", "-ar", "48000", "-ac", "1", "-f", "s16le", "pipe:1"])
        return array.array("h", data)

    @staticmethod
    def tone_strength(samples: array.array, frequency: int) -> float:
        real = sum(value * math.cos(2 * math.pi * frequency * index / 48000) for index, value in enumerate(samples))
        imaginary = sum(value * math.sin(2 * math.pi * frequency * index / 48000) for index, value in enumerate(samples))
        return math.hypot(real, imaginary) / max(1, len(samples))

    def test_probe_local_types_rotation_and_bad_inputs(self) -> None:
        video = probe_media(self.red)
        audio = probe_media(self.audio)
        image = probe_media(self.image)
        self.assertTrue(video.has_video and video.has_audio)
        self.assertEqual((video.width, video.height), (320, 180))
        self.assertAlmostEqual(video.fps, 30)
        self.assertEqual(audio.media_type, "Audio")
        self.assertFalse(audio.has_video)
        self.assertEqual((image.media_type, image.duration_ms, image.has_audio), ("Image", 5000, False))
        rotated = self.root / "rotated.mov"
        self.run_tool(["-display_rotation", "90", "-i", str(self.red), "-c", "copy", str(rotated)])
        rotated_source = probe_media(rotated)
        self.assertEqual((rotated_source.width, rotated_source.height), (180, 320))
        bad = self.root / "broken.mp4"
        bad.write_bytes(b"not a video")
        for path in (bad, self.root / "missing.mp4", self.root):
            with self.subTest(path=path), self.assertRaises(MediaError):
                probe_media(path)
        with self.assertRaisesRegex(MediaError, "media type"):
            probe_media(self.red, "Audio")
        hdr = self.root / "hdr.mp4"
        self.run_tool(["-i", str(self.red), "-t", "0.2", "-an", "-vf", "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc", "-c:v", "libx264", "-threads", "2", "-x264-params", "colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc", str(hdr)])
        hdr_source = probe_media(hdr)  # HDR imports; the shared graph tone-maps it (test_hdr_tone_mapping).
        self.assertEqual((hdr_source.color_transfer, hdr_source.color_primaries, hdr_source.color_space),
                         ("smpte2084", "bt2020", "bt2020nc"))
        self.assertTrue(hdr_source.is_hdr)
        self.assertIn("HDR", hdr_source.warning)
        self.assertEqual(video.color_transfer, "", "SDR files carry no HDR flag")

    def test_trimmed_two_clip_cuts_audio_preview_and_export_agree(self) -> None:
        project = self.project()
        full = self.root / "two clips.mp4"
        lower = self.root / "two clips-preview.mp4"
        progress = []
        before = deepcopy(project.to_dict())
        render_project(project, full, progress=progress.append)
        render_project(project, lower, height=90)
        self.assertEqual(project.to_dict(), before)
        self.assertEqual((progress[0], progress[-1]), (0, 100))
        self.assertEqual((probe_media(full).width, probe_media(full).height), (320, 180))
        self.assertEqual((probe_media(lower).width, probe_media(lower).height), (160, 90))
        for output in (full, lower):
            self.assertAlmostEqual(probe_media(output).duration_ms, 1300, delta=40)
            red, green, blue = self.pixel(output, 0.35)
            self.assertGreater(red, max(green, blue) + 100)
            red, green, blue = self.pixel(output, 1.0)
            self.assertGreater(blue, max(red, green) + 100)
            first, second = self.audio_samples(output, 0.3), self.audio_samples(output, 0.95)
            self.assertGreater(self.tone_strength(first, 440), self.tone_strength(first, 880) * 5)
            self.assertGreater(self.tone_strength(second, 880), self.tone_strength(second, 440) * 5)

    def test_multitrack_picture_still_audio_gaps_and_track_switches(self) -> None:
        project = self.project()
        image = probe_media(self.image)
        separate_audio = probe_media(self.audio)
        project.sources += [image, separate_audio]
        project.clips += [
            Clip("image", image.id, "v2", 200, 0, 300),
            Clip("separate", separate_audio.id, "a1", 1400, 200, 400),
        ]
        project.track("v1").muted = True
        output = self.root / "layered.mp4"
        render_project(project, output)
        red, green, blue = self.pixel(output, 0.3)
        self.assertGreater(green, max(red, blue) + 100)
        self.assertTrue(all(value < 10 for value in self.pixel(output, 1.35)))
        silence = self.audio_samples(output, 0.8)
        self.assertLess(max(abs(value) for value in silence), 30)
        separate = self.audio_samples(output, 1.5)
        self.assertGreater(self.tone_strength(separate, 660), 500)
        project.track("v2").hidden = True
        hidden = self.root / "hidden.mp4"
        render_project(project, hidden)
        red, green, blue = self.pixel(hidden, 0.3)
        self.assertGreater(red, max(green, blue) + 100)

    def test_nonzero_source_inpoint_and_original_av_offset(self) -> None:
        changing = self.root / "changing source.mp4"
        self.run_tool([
            "-i", str(self.red), "-i", str(self.blue),
            "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-threads", "2",
            "-c:a", "aac", str(changing),
        ])
        project = Project.new("Source time fixture")
        project.width, project.height = 320, 180
        source = probe_media(changing)
        project.sources = [source]
        project.clips = [Clip("trim", source.id, "v1", 0, 1800, 500)]
        output = self.root / "selected blue section.mp4"
        render_project(project, output)
        red, green, blue = self.pixel(output, 0.2)
        self.assertGreater(blue, max(red, green) + 100)
        selected_sound = self.audio_samples(output, 0.15)
        self.assertGreater(self.tone_strength(selected_sound, 880), self.tone_strength(selected_sound, 440) * 5)

        offset = self.root / "delayed picture.mkv"
        self.run_tool([
            "-f", "lavfi", "-i", "color=c=red:s=320x180:r=30:d=1.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.2",
            "-vf", "setpts=PTS+0.2/TB", "-fps_mode", "vfr",
            "-c:v", "libx264", "-threads", "2", "-c:a", "pcm_s16le", str(offset),
        ])
        source = probe_media(offset)
        project.sources = [source]
        project.clips = [Clip("offset", source.id, "v1", 0, 0, 1000)]
        delayed_output = self.root / "preserved source offset.mp4"
        render_project(project, delayed_output)
        self.assertTrue(all(value < 10 for value in self.pixel(delayed_output, 0.1)))
        red, green, blue = self.pixel(delayed_output, 0.4)
        self.assertGreater(red, max(green, blue) + 100)
        self.assertGreater(self.tone_strength(self.audio_samples(delayed_output, 0.05), 440), 250)

    def test_safe_destinations_missing_inputs_and_failure_preserve_outputs(self) -> None:
        project = self.project()
        existing = self.root / "existing.mp4"
        existing.write_bytes(b"existing completed export")
        with self.assertRaisesRegex(MediaError, "already exists"):
            render_project(project, existing)
        self.assertEqual(existing.read_bytes(), b"existing completed export")
        with self.assertRaisesRegex(MediaError, "source media"):
            render_project(project, self.red, overwrite=True)
        with self.assertRaisesRegex(MediaError, r"\.mp4"):
            render_project(project, self.root / "bad.wav")
        missing = deepcopy(project)
        missing.sources[0].path = str(self.root / "missing source.mp4")
        with self.assertRaisesRegex(MediaError, "Relink"):
            render_project(missing, existing, overwrite=True)
        broken = self.root / "damaged render.mp4"
        broken.write_bytes(b"bad data")
        invalid = deepcopy(project)
        invalid.sources[0].path = str(broken)
        with self.assertRaisesRegex(MediaError, "could not finish"):
            render_project(invalid, existing, overwrite=True)
        self.assertEqual(existing.read_bytes(), b"existing completed export")
        self.assertFalse(list(self.root.glob(".*.cutroom-*")))

    def test_cancellation_and_destination_race_are_safe(self) -> None:
        project = self.project()
        destination = self.root / "cancel.mp4"
        destination.write_bytes(b"old valid export")
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(RenderCancelled):
            render_project(project, destination, overwrite=True, cancel_event=cancelled)
        cancelled.clear()
        def cancel_during_render(value: int) -> None:
            if value > 0:
                cancelled.set()
        with self.assertRaises(RenderCancelled):
            render_project(project, destination, overwrite=True, cancel_event=cancelled, progress=cancel_during_render)
        self.assertEqual(destination.read_bytes(), b"old valid export")
        self.assertFalse(any(thread.name == "cutroom-ffmpeg-progress" and thread.is_alive() for thread in threading.enumerate()))
        race = self.root / "race.mp4"
        def create_competing_file(value: int) -> None:
            if not race.exists():
                race.write_bytes(b"other app export")
        with self.assertRaises(MediaError):
            render_project(project, race, progress=create_competing_file)
        self.assertEqual(race.read_bytes(), b"other app export")
        self.assertFalse(list(self.root.glob(".*.cutroom-*")))


if __name__ == "__main__":
    unittest.main()
