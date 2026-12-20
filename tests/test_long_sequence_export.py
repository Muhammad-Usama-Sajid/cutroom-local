"""Sequences too large for one FFmpeg command line (Windows: 32 767 characters).

Every clip is an input; hundreds of captions or a talk cut into hundreds of
pieces exceed the limit. Exports then render the picture in frame-exact parts
joined without re-encoding and the sound once with one input per file; live
playback streams consecutive windows. Both must equal the direct render. Also
covered: sound inputs are opened before the In point so no cut starts with the
audio frame FFmpeg drops after a seek (a hole of 12-65 ms before this fix)."""

import array
import json
import math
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
from PySide6.QtWidgets import QApplication

from effects import Graphic
import media_engine as engine
from live_playback import LivePlayback
from project import Editor, Project

FPS = 30


def run(args, **kwargs):
    return subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True, capture_output=True,
                          timeout=300, **engine._process_options(), **kwargs)


def frames(path, width=64, height=36):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "pipe:1"], check=True, capture_output=True, timeout=300, **engine._process_options()).stdout
    size = width * height * 3
    return [out[i:i + size] for i in range(0, len(out), size)]


def samples(path):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", "48000",
                          "pipe:1"], check=True, capture_output=True, timeout=300, **engine._process_options()).stdout
    values = array.array("f")
    values.frombytes(out)
    return values


def rgb_bytes(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    stride = image.bytesPerLine()
    data = bytes(image.constBits())
    width = image.width() * 3
    return b"".join(data[row * stride:row * stride + width] for row in range(image.height()))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class LongSequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-long-sequence-")
        cls.root = Path(cls.directory.name)
        # A moving picture with a continuous 440 Hz tone: any hole or shift in the sound shows.
        run(["-f", "lavfi", "-i", f"testsrc2=s=64x36:r={FPS}:d=3", "-f", "lavfi", "-i",
             "sine=frequency=440:sample_rate=48000:duration=3", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.root / "talk.mp4")])
        run(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3", "-c:a", "libmp3lame",
             str(cls.root / "music.mp3")])
        # The same talk with PCM sound: decoding is then independent of the seek point, so
        # the direct and the parts render must agree bit for bit.
        run(["-i", str(cls.root / "talk.mp4"), "-c:v", "copy", "-c:a", "pcm_s16le", str(cls.root / "talk.mov")])

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def cut_project(self, title=True, media="talk.mp4"):
        """Thirty 100 ms pieces of one file out of source order (a jump cut) plus a title."""
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, FPS
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.root / media))
        for number in range(30):
            editor.add_clip(source_id, "v1", start_ms=number * 100, in_ms=((number * 7) % 30) * 100, duration_ms=100)
        if title:
            editor.add_graphic(Graphic(text="PART", x=4, y=4, width=56, height=28, font_size=12), "v2", 700, 1900)
        return editor.project

    def test_window_grain_keeps_part_lengths_exact(self):
        """Part lengths are whole microseconds (the concat clock) and whole 48 kHz samples."""
        for fps, grain in ((30, 30), ("30000/1001", 30), (25, 25), (24, 24), ("24000/1001", 24), (60, 60),
                           ("60000/1001", 60), (48, 48), (50, 50)):
            project = Project.new()
            project.fps = fps
            self.assertEqual(engine._window_grain(project), grain, fps)
            micro = grain * 1_000_000 * project.frame_rate.denominator
            self.assertEqual(micro % project.frame_rate.numerator, 0, fps)
            self.assertEqual((grain * 48000 * project.frame_rate.denominator) % project.frame_rate.numerator, 0, fps)

    def test_fitted_windows_take_the_longest_fitting_window_each_time(self):
        windows = engine._fitted_windows(0, 200, 30, lambda a, b: b - a <= 70)
        self.assertEqual(windows, [(0, 60), (60, 120), (120, 180), (180, 200)])
        self.assertEqual(engine._fitted_windows(10, 50, 30, lambda a, b: True), [(10, 50)])
        self.assertEqual(engine._fitted_windows(0, 200, 30, lambda a, b: b - a <= 100), [(0, 90), (90, 180), (180, 200)])
        with self.assertRaises(engine.MediaError):
            engine._fitted_windows(0, 200, 30, lambda a, b: False)

    def test_parts_export_equals_the_direct_export(self):
        for media, sound_tolerance in (("talk.mov", 0.0), ("talk.mp4", 1e-3)):
            # PCM sound: bit-identical. AAC: FFmpeg's decoder output depends on where decoding
            # started at the 1e-5 level (measured: 3e-5 across a whole segment), far below hearing.
            with self.subTest(media=media):
                project = self.cut_project(media=media)
                stem = media.split(".")[0] + "-" + media.split(".")[1]
                calls = []
                original = engine._run_render
                recording = patch.object(engine, "_run_render",
                                         lambda command, *a, **k: (calls.append(command), original(command, *a, **k))[1])
                with recording:
                    direct = engine.render_project(project, self.root / f"direct-{stem}.nut", intermediate=True)
                # A budget that fits one second of this sequence (ten clips and the title) but not two.
                fixed = engine.command_length(calls[0]) - engine.command_length(engine._build_graph(project, 64, 36)[0])
                one, two = (engine.command_length(engine._build_graph(project, 64, 36, include_audio=False, render_window=w)[0])
                            for w in ((0, 30), (0, 60)))
                budget = fixed + (one + two) // 2
                calls.clear()
                with patch.object(engine, "MAX_COMMAND_CHARS", budget), recording:
                    parts = engine.render_project(project, self.root / f"parts-{stem}.nut", intermediate=True)
                self.assertEqual(len(calls), 5, "Sound pass, three one-second picture parts, the join")
                self.assertTrue(all(engine.command_length(c) <= budget for c in calls[:-1]), "Every part command fits the budget")
                self.assertEqual(calls[0].count("-i"), 1, "The sound pass opens the one talk file once")
                self.assertEqual(sum("concat" in c for c in calls), 1)
                direct_frames, parts_frames = frames(direct), frames(parts)
                self.assertEqual(len(direct_frames), 90)
                self.assertEqual(len(parts_frames), 90, "Frame-exact join")
                self.assertEqual(sum(a == b for a, b in zip(direct_frames, parts_frames)), 90, "Every frame identical (lossless)")
                direct_sound, parts_sound = samples(direct), samples(parts)
                self.assertEqual(len(direct_sound), len(parts_sound))
                self.assertLessEqual(max(abs(a - b) for a, b in zip(direct_sound, parts_sound)), sound_tolerance,
                                     "The sound rendered once with merged inputs equals the direct mix")
                self.assertEqual([p.name for p in self.root.glob(f".parts-{stem}.cutroom-*")], [], "Part files are removed")
        # The delivered MP4 goes the same way: the same frames, the sound encoded once.
        project = self.cut_project(media="talk.mov")
        mp4_direct = engine.render_project(project, self.root / "direct.mp4")
        with patch.object(engine, "MAX_COMMAND_CHARS", budget):
            mp4_parts = engine.render_project(project, self.root / "parts.mp4")
        a, b = frames(mp4_direct), frames(mp4_parts)
        self.assertEqual(len(a), 90)
        self.assertEqual(len(b), 90)
        for index, (x, y) in enumerate(zip(a, b)):
            self.assertLess(sum(abs(p - q) for p, q in zip(x, y)) / len(x), 8, f"frame {index}: encoder noise only")
        self.assertEqual(max(abs(x - y) for x, y in zip(samples(mp4_direct), samples(mp4_parts))), 0.0,
                         "Identical AAC from identical samples")

    def test_memory_budget_splits_parts_and_later_parts_seek_into_long_clips(self):
        """A part may hold only so many inputs (one FFmpeg process keeps every input's frames);
        a later part seeks a long clip to the part instead of decoding it from its In point."""
        project = self.cut_project(title=False, media="talk.mov")
        editor = Editor(project)
        editor.add_clip(project.sources[0].id, "v2", start_ms=0, in_ms=0, duration_ms=3000)  # Spans every part.
        logo_track = editor.add_track("Video")
        editor.add_graphic(Graphic(text="LOGO", x=2, y=2, width=30, height=12, font_size=8), logo_track, 0, 3000)
        project = editor.project
        direct = engine.render_project(project, self.root / "memory-direct.nut", intermediate=True)
        whole = sum(engine._input_memory(project, clip, project.source(clip.source_id), 64, 36) for clip in project.clips)
        calls = []
        original = engine._run_render
        with patch.object(engine, "PART_MEMORY_BYTES", whole * 2 // 5), \
                patch.object(engine, "_run_render", lambda command, *a, **k: (calls.append(command), original(command, *a, **k))[1]):
            parts = engine.render_project(project, self.root / "memory-parts.nut", intermediate=True)
        self.assertGreaterEqual(len(calls), 5, "Sound, at least three parts, the join")
        later = [c for c in calls[1:-1] if "-noaccurate_seek" in c]
        self.assertGreaterEqual(len(later), 2, "Parts after the first seek the spanning clip into the part")
        for command in later:
            self.assertNotIn("-ss 0.000", " ".join(command))
        self.assertEqual(frames(direct), frames(parts), "Seeked parts are frame-exact")
        self.assertEqual(max(abs(a - b) for a, b in zip(samples(direct), samples(parts))), 0.0)
        seeks, offsets = engine._window_seeks(project, 60)
        spanning = [c for c in project.clips if c.track_id == "v2"][0]
        logo = [c for c in project.clips if c.track_id == logo_track][0]
        self.assertIn(spanning.id, seeks, "A verified video input seeks")
        self.assertEqual(offsets[logo.id], 2000, "The title's one frame is placed at the part")
        self.assertEqual(engine._window_seeks(project, 0), ({}, {}), "The first part decodes from the In points")

    def test_parts_join_with_the_hardware_encoder_too(self):
        """Hardware-encoded parts (Quick Sync and friends) concatenate as cleanly as x264 ones. The encoder is the
        first H.264 one this PC's test passed that takes the project's small 64 x 36 picture (hardware.fits: NVENC
        needs at least 145 x 49, so on the RTX 2060 laptop this is Quick Sync; Cutroom itself exports such a small
        picture with the processor)."""
        import hardware
        hardware.reset_for_tests()
        project = self.cut_project(media="talk.mov")
        tested = hardware.probe()
        usable = [row["encoder"] for row in tested["tested"] if row.get("ok") and row.get("codec") == "h264"
                  and hardware.fits(row["encoder"], project.width, project.height)]
        if not usable:
            self.skipTest(f"No hardware H.264 encoder that takes {project.width} x {project.height} passed the "
                          "operation test on this machine: " + tested["detail"])
        probe = {"encoder": usable[0]}
        software = engine.render_project(project, self.root / "gpu-reference.mp4")
        calls = []
        original = engine._run_render
        with patch.object(engine, "_run_render", lambda command, *a, **k: (calls.append(command), original(command, *a, **k))[1]):
            direct = engine.render_project(project, self.root / "gpu-direct.mp4", video_encoder=probe["encoder"])
        fixed = engine.command_length(calls[0]) - engine.command_length(engine._build_graph(project, 64, 36)[0])
        one, two = (engine.command_length(engine._build_graph(project, 64, 36, include_audio=False, render_window=w)[0])
                    for w in ((0, 30), (0, 60)))
        calls.clear()
        with patch.object(engine, "MAX_COMMAND_CHARS", fixed + (one + two) // 2), \
                patch.object(engine, "_run_render", lambda command, *a, **k: (calls.append(command), original(command, *a, **k))[1]):
            parts = engine.render_project(project, self.root / "gpu-parts.mp4", video_encoder=probe["encoder"])
        self.assertEqual(len(calls), 5)
        self.assertTrue(all(probe["encoder"] in c for c in calls[1:-1]), "Every part uses the hardware encoder")

        def timestamps(path):
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time",
                                  "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=120,
                                 **engine._process_options()).stdout.split()
            return [value.strip(",") for value in out]
        self.assertEqual(len(timestamps(parts)), 90)
        self.assertEqual(timestamps(parts), timestamps(direct), "Same frames and timestamps as the direct hardware render")
        self.assertEqual(timestamps(parts), timestamps(software))
        for index, (x, y) in enumerate(zip(frames(parts), frames(software))):
            self.assertLess(sum(abs(p - q) for p, q in zip(x, y)) / len(x), 12, f"frame {index}: encoder differences only")
        self.assertEqual(max(abs(a - b) for a, b in zip(samples(parts), samples(software))), 0.0, "Identical sound")

    def test_hundreds_of_captions_export_beyond_the_windows_limit(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, FPS
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.root / "talk.mp4"))
        editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        count = 400
        for number in range(count):
            editor.add_graphic(Graphic(text=f"w{number}", x=2, y=2, width=60, height=30, font_size=10), "v2",
                               number * 50, 50)
        project = editor.project
        generated = {}
        rasters = []
        from composition_rendering import raster_items, render_rasters
        for source in project.sources:
            if source.media_type == "Graphic":
                rasters.extend(raster_items(source.id, source, 64, 36))
        generated = render_rasters(rasters, self.root, [], None)
        inputs, _graph = engine._build_graph(project, 64, 36, source_paths=generated)
        self.assertGreater(engine.command_length(inputs), 32767, "The direct command really exceeds the Windows limit")
        progress = []
        output = engine.render_project(project, self.root / "captions.mp4", progress=progress.append)
        self.assertEqual(progress[-1], 100)
        self.assertEqual(progress, sorted(progress), "Progress only moves forward across the parts")
        out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                              "stream=nb_read_frames,duration", "-of", "json", str(output)], check=True, capture_output=True,
                             text=True, timeout=120, **engine._process_options()).stdout
        stream = json.loads(out)["streams"][0]
        self.assertEqual(int(stream["nb_read_frames"]), count * 50 * FPS // 1000)
        self.assertAlmostEqual(float(stream["duration"]), 20.0, delta=0.05)

    def test_sound_has_no_hole_after_a_cut(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, FPS
        editor = Editor(project)
        talk = editor.add_source(engine.probe_media(self.root / "talk.mp4"))
        music = editor.add_source(engine.probe_media(self.root / "music.mp3"))
        editor.add_clip(talk, "v1", start_ms=0, in_ms=1234, duration_ms=1000)
        editor.add_clip(music, "a1", start_ms=1000, in_ms=500, duration_ms=1000)
        editor.add_clip(talk, "v1", start_ms=2000, in_ms=0, duration_ms=1000)
        output = engine.render_project(editor.project, self.root / "cuts.nut", intermediate=True)
        sound = samples(output)
        reference = math.sqrt(sum(v * v for v in sound[96000:192000]) / 96000)  # 0.5 s into the second clip.
        for clip_start_ms, codec in ((0, "AAC"), (1000, "MP3"), (2000, "AAC at the file start")):
            first = clip_start_ms * 96  # stereo samples
            window = sound[first:first + 48 * 2 * 20]  # the first 20 ms
            level = math.sqrt(sum(v * v for v in window) / len(window))
            self.assertGreater(level, 0.5 * reference, f"{codec}: the first 20 ms after the cut carry sound ({level:.4f} vs {reference:.4f})")
        arguments, graph = engine._build_graph(editor.project, 64, 36)
        self.assertEqual(arguments.count("-i"), 5, "A picture and a sound input per talk clip; the music clip has sound only")
        self.assertIn("atrim=start=0.200:duration=1.000,asetpts=PTS-0.200/TB,", graph, "Sound trimmed after the preroll")
        self.assertIn("atrim=start=0.000:duration=1.000,asetpts=PTS-0.000/TB,", graph, "In at the file start: no seek at all")
        pictures, _ = engine._build_graph(editor.project, 64, 36, include_audio=False)
        self.assertEqual(pictures.count("-i"), 3, "Picture-only graphs (paused frames, live pictures) keep one input per clip, as before")
        self.assertEqual(pictures.count("-ss"), 3, "...seeked straight to the In point")
        self.assertNotIn("atrim", _)

    def test_live_playback_streams_a_long_sequence_in_windows(self):
        project = self.cut_project(title=False)  # Plain clips: the live picture equals the exact renderer.
        # A clip spanning every window on top: later windows re-base it (In advances by the
        # window start) and must still show its exact frames.
        Editor(project).add_clip(project.sources[0].id, "v2", start_ms=0, in_ms=0, duration_ms=3000)
        project = Editor(project).project
        playback = LivePlayback(self.root / "live")
        built = playback._build({"token": 1, "project": project, "position": 0, "height": 36, "bypass": False, "audio": False})
        self.assertEqual(len(built["video"]), 1, "A small sequence streams as one command")
        for path in built["temporary"]:
            Path(path).unlink(missing_ok=True)
        # A budget that fits one second of pictures (ten clips) but not two.
        fixed = engine.command_length(built["video"][0]) - engine.command_length(engine._build_graph(
            project, 64, 36, include_audio=False)[0])
        one, two = (engine.command_length(engine._build_graph(project, 64, 36, include_audio=False, render_window=w)[0])
                    for w in ((0, 30), (0, 60)))
        with patch.object(engine, "MAX_COMMAND_CHARS", fixed + (one + two) // 2):
            built = playback._build({"token": 2, "project": project, "position": 0, "height": 36, "bypass": False, "audio": True})
            self.assertEqual(len(built["video"]), 3, "Over the budget: three one-second windows")
            self.assertIsNotNone(built["audio"])
            self.assertEqual(built["audio"].count("-i"), 1, "The sound command opens the talk once")
            for path in built["temporary"]:
                Path(path).unlink(missing_ok=True)
            frames_shown, ended = [], []
            playback.frameReady.connect(lambda image, position: frames_shown.append((image, position)))
            playback.ended.connect(ended.append)
            playback.start(project, 0, height=36, with_audio=False)
            deadline = time.monotonic() + 60
            while not ended and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.004)
            self.app.processEvents()
        self.assertEqual(ended, [3000], "Playback runs through every window to the end")
        positions = [position for _image, position in frames_shown]
        self.assertEqual(positions, sorted(positions))
        self.assertGreaterEqual(len(frames_shown), 80, "Nearly every frame of 90 shown on an idle machine")
        shown = {position: image for image, position in frames_shown}
        for position in (967, 1000, 1033, 2000, 2967):
            self.assertIn(position, shown, "Frames around the window boundaries are shown")
            exact = rgb_bytes(QImage(str(engine.render_frame(project, position, self.root / f"exact_{position}.png",
                                                             height=36, overwrite=True))))
            live = rgb_bytes(shown[position])
            self.assertEqual(len(live), len(exact))
            differences = [abs(a - b) for a, b in zip(live, exact)]
            self.assertLessEqual(sum(differences) / len(differences), 1.0, position)
        playback.stop()


if __name__ == "__main__":
    unittest.main()
