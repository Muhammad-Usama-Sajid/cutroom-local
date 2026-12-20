"""Instant paused frames (order of work step 8): the persistent decoders (frame_server.py) and the in-process filter
graph (frame_graph.py) give pixel-identical paused frames to FFmpeg decoding and filtering the file itself - H.264
with B-frames and colour tags, other frame rates, HEVC and a variable frame rate, run in this process or through
FFmpeg's command line with the decoded frames - the decoders are reused while scrubbing, and sources the fast path
does not serve (rotated pictures) still render exactly as before. The graph parser follows libavfilter's rules."""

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

from PySide6.QtWidgets import QApplication

import frame_graph
import frame_server
import media_engine
from media_engine import discover_tools, probe_media, render_frame
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ffmpeg(*arguments):
    ffmpeg, _probe = discover_tools()
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", *map(str, arguments)], check=True,
                   capture_output=True, timeout=300, creationflags=NO_WINDOW)


@unittest.skipUnless(frame_server.available(), "PyAV is not installed")
class FrameServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-frame-server-"))
        cls.raster_dir, media_engine.RASTER_CACHE_DIR = media_engine.RASTER_CACHE_DIR, cls.folder / "rasters"
        cls.enabled = frame_server.ENABLED, frame_graph.ENABLED
        source = "testsrc2=s={size}:r={rate}:d={seconds}"
        cls.media = {}
        # H.264 with B-frames, a keyframe every 2 s, BT.709 tags (phones and cameras).
        cls.media["h264_tagged"] = cls.folder / "h264-tagged.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(size="1280x720", rate=30, seconds=12), "-c:v", "libx264",
                "-preset", "veryfast", "-g", "60", "-bf", "3", "-pix_fmt", "yuv420p", "-colorspace", "bt709",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", cls.media["h264_tagged"])
        # 25 fps H.264 without colour tags in a 30 fps sequence, long GOP (screen recordings).
        cls.media["h264_25"] = cls.folder / "h264-25.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(size="640x360", rate=25, seconds=12), "-c:v", "libx264",
                "-preset", "veryfast", "-g", "250", "-pix_fmt", "yuv420p", cls.media["h264_25"])
        # HEVC at 29.97.
        cls.media["hevc"] = cls.folder / "hevc.mp4"
        try:
            _ffmpeg("-f", "lavfi", "-i", source.format(size="640x360", rate="30000/1001", seconds=10), "-c:v",
                    "libx265", "-preset", "ultrafast", "-x265-params", "keyint=48:log-level=error", "-pix_fmt",
                    "yuv420p", "-tag:v", "hvc1", cls.media["hevc"])
        except subprocess.CalledProcessError:
            cls.media.pop("hevc")
        # A variable frame rate (a phone screen recording): gaps, then dense frames.
        cls.media["vfr"] = cls.folder / "vfr.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(size="640x360", rate=30, seconds=10), "-vf",
                "setpts='if(gt(N,90),N*1.5,N)/30/TB'", "-fps_mode", "passthrough", "-c:v", "libx264", "-preset",
                "veryfast", "-g", "90", "-pix_fmt", "yuv420p", cls.media["vfr"])
        # A rotated picture (display matrix): not served, still exact. A vertically flipped one has a display
        # matrix with no rotation: served upside-down until 2026-11-06.
        cls.media["rotated"] = cls.folder / "rotated.mp4"
        _ffmpeg("-display_rotation", "90", "-i", cls.media["h264_25"], "-c", "copy", cls.media["rotated"])
        cls.media["flipped"] = cls.folder / "flipped.mp4"
        _ffmpeg("-display_vflip", "-i", cls.media["h264_25"], "-c", "copy", cls.media["flipped"])
        # Photos of a slideshow: decoded in this process like the cache's PNGs (item 82).
        for suffix in ("jpg", "bmp", "webp"):
            cls.media[f"still_{suffix}"] = cls.folder / f"photo.{suffix}"
            _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=960x540:r=1:d=1", "-frames:v", "1", "-pix_fmt",
                    "yuvj420p" if suffix == "jpg" else "bgr24" if suffix == "bmp" else "yuv420p",
                    cls.media[f"still_{suffix}"])

    @classmethod
    def tearDownClass(cls):
        frame_server.ENABLED, frame_graph.ENABLED = cls.enabled
        frame_server.POOL.close_all()
        media_engine.RASTER_CACHE_DIR = cls.raster_dir
        shutil.rmtree(cls.folder, ignore_errors=True)

    def _project(self, key, *, in_ms=1500, effects=True):
        from effects import Graphic
        editor = Editor(Project.new("Frame server"))
        editor.set_sequence_settings(width=1280, height=720, fps=30)
        source = editor.add_source(probe_media(self.media[key]))
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=in_ms, duration_ms=6000)
        if effects:
            color = editor.add_effect(clip, "color")
            editor.update_effect(clip, color, {"exposure": 0.2, "saturation": 1.3})
            transform = editor.add_effect(clip, "transform")
            editor.set_keyframe(clip, transform, "scale", 0, 1.0)
            editor.set_keyframe(clip, transform, "scale", 6000, 1.3)
        editor.add_graphic(Graphic(kind="text", text="Exact", x=60, y=560, width=700, height=100, font_size=48),
                           "v2", 0, 6000)
        return editor.project

    def _pixels(self, project, position, enabled, in_process=True):
        import cv2
        frame_server.ENABLED = enabled
        frame_graph.ENABLED = enabled and in_process
        target = self.folder / f"frame-{enabled}-{position}.png"
        render_frame(project, position, target, height=360, overwrite=True)
        return cv2.imread(str(target), cv2.IMREAD_UNCHANGED)

    def _assert_identical(self, key, positions, *, served=True, in_process=True, ran_here=None, **options):
        import numpy as np
        project = self._project(key, **options)
        before, graphs = frame_server.STATS["served"], frame_graph.STATS["in_process"]
        for position in positions:
            with self.subTest(source=key, position=position, in_process=in_process):
                expected = self._pixels(project, position, False)
                actual = self._pixels(project, position, True, in_process)
                self.assertEqual(expected.shape, actual.shape)
                self.assertTrue(np.array_equal(expected, actual),
                                f"{key} at {position} ms differs (max {int(np.abs(expected.astype(int) - actual).max())})")
        if served:
            self.assertGreater(frame_server.STATS["served"], before, f"{key}: the decoded frames were used")
        else:
            self.assertEqual(frame_server.STATS["served"], before, f"{key}: not served by the decoder")
        if in_process if ran_here is None else ran_here:
            self.assertGreater(frame_graph.STATS["in_process"], graphs, f"{key}: the graph ran in this process")
        else:
            self.assertEqual(frame_graph.STATS["in_process"], graphs, f"{key}: FFmpeg's command line rendered it")

    def test_h264_with_b_frames_and_colour_tags_is_identical_while_scrubbing(self):
        # Forward steps, a step back, a jump, a frame on each side of a keyframe (2 s = 60 frames).
        self._assert_identical("h264_tagged", [700, 733, 766, 1000, 966, 2466, 2500, 2533, 4000, 1200])
        # FFmpeg's command line reading the decoded frames (raw-video NUT files): identical too.
        self._assert_identical("h264_tagged", [733, 2466, 2533], in_process=False)

    def test_other_rates_long_gops_hevc_and_variable_rate_are_identical(self):
        self._assert_identical("h264_25", [900, 933, 2400, 4100, 3000], in_ms=2000)
        if "hevc" in self.media:
            self._assert_identical("hevc", [600, 633, 1700, 3300], in_ms=500)
        self._assert_identical("vfr", [500, 2900, 3000, 3033, 4500, 5200], in_ms=0, effects=False)

    def test_rotated_sources_keep_ffmpeg_decoding(self):
        self._assert_identical("rotated", [900, 2400], served=False, ran_here=False, in_ms=2000)
        self._assert_identical("flipped", [900, 2400], served=False, ran_here=False, in_ms=2000)

    def test_close_marks_the_decoder_before_waiting_for_its_lock(self):
        """close() set ``closing`` only after a failed 50 ms wait for the lock; a decode finishing in between
        missed it and the decoder stayed open until garbage collection."""
        decoder = frame_server.SourceDecoder(str(self.media["h264_25"]))
        seen = []

        class BusyLock:
            def acquire(self, timeout=None):
                seen.append(decoder.closing)  # What a decode finishing right now would see.
                return False
        real_lock, decoder.lock = decoder.lock, BusyLock()
        try:
            decoder.close()
            self.assertEqual(seen, [True], "Marked before the wait for the lock")
            self.assertTrue(decoder.closing)
            self.assertFalse(decoder.closed, "Not closed under a running decode")
        finally:
            decoder.lock = real_lock
        decoder.close()
        self.assertTrue(decoder.closed)
        self.assertFalse(decoder.closing, "Cleared once closed")

    def test_idle_decoders_close_without_another_paused_frame(self):
        """After scrubbing stops nothing asked for a paused frame, and only prepare() closed idle decoders: up to
        three stayed open with their frames for as long as the project. A timer now closes them."""
        project = self._project("h264_tagged", effects=False)
        frame_server.ENABLED = frame_graph.ENABLED = True
        frame_server.POOL.close_all()  # Also drops a pending check armed with the normal interval.
        limits = frame_server.IDLE_CLOSE_S, frame_server.IDLE_CHECK_S
        # The check runs every 0.1 s; the idle limit is lowered only AFTER the frame is drawn (on a busy PC the
        # drawing itself can take longer than a short limit, and the decoder would be gone before this test looks).
        frame_server.IDLE_CHECK_S = 0.1
        try:
            render_frame(project, 1000, self.folder / "idle.png", height=360, overwrite=True)
            decoders = list(frame_server.POOL._decoders.values())
            self.assertEqual(len(decoders), 1, "The paused frame left its decoder open")
            frame_server.IDLE_CLOSE_S = 0.3
            deadline = time.monotonic() + 5
            while frame_server.POOL._decoders and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(frame_server.POOL._decoders), 0, "The idle decoder closed on its own")
            self.assertTrue(decoders[0].closed)
            self.assertIsNone(frame_server._IDLE["timer"], "Nothing open: no further check")
        finally:
            frame_server.IDLE_CLOSE_S, frame_server.IDLE_CHECK_S = limits
            frame_server.POOL.close_all()

    def test_a_different_ffmpeg_on_the_command_line_turns_the_in_process_graph_off(self):
        """PyAV's libavfilter must be the command line's version, or a paused frame filtered here could differ
        from the export; the decoded frames are still served, through FFmpeg's command line."""
        import numpy as np
        project = self._project("h264_tagged", effects=False)
        expected = self._pixels(project, 1000, False)
        checked = frame_graph._LIBRARIES_MATCH
        frame_graph._LIBRARIES_MATCH = None
        try:
            with patch.object(frame_graph, "cli_library_versions", return_value={"libavutil": (60, 3), "libavfilter": (11, 2)}), \
                    self.assertLogs("cutroom.frame_graph", level="WARNING") as logs:
                served, graphs = frame_server.STATS["served"], frame_graph.STATS["in_process"]
                actual = self._pixels(project, 1000, True)
                self.assertFalse(frame_graph.ENABLED, "The in-process graph is off for this process")
                self.assertTrue(np.array_equal(expected, actual))
                self.assertGreater(frame_server.STATS["served"], served, "The decoded frames were still served")
                self.assertEqual(frame_graph.STATS["in_process"], graphs, "...and FFmpeg's command line filtered them")
                self._pixels(project, 1033, True)  # The next frame: no second warning.
            self.assertEqual(len(logs.output), 1, logs.output)
            self.assertIn("not the command line's version", logs.output[0])
            self.assertIn("libavfilter 12.1 in PyAV, 11.2 on the command line", logs.output[0])
        finally:
            frame_graph._LIBRARIES_MATCH = checked
        self.assertTrue(frame_graph.libraries_match(), "This PC: PyAV and the command line share FFmpeg's version")

    def test_photos_render_in_process_and_identical(self):
        """A JPEG, BMP or WebP photo on the timeline (a slideshow) used to send the whole frame to FFmpeg; it is
        decoded here now, and the frame equals the command line's pixel for pixel (with a colour effect and a title
        on top, at 540p and when scaled)."""
        import numpy as np
        from effects import Graphic
        for suffix in ("jpg", "bmp", "webp"):
            with self.subTest(suffix=suffix):
                editor = Editor(Project.new("Slideshow"))
                editor.set_sequence_settings(width=1280, height=720, fps=30)
                photo = editor.add_source(probe_media(self.media[f"still_{suffix}"], "Image"))
                clip = editor.add_clip(photo, "v1", start_ms=0, in_ms=0, duration_ms=4000)
                color = editor.add_effect(clip, "color")
                editor.update_effect(clip, color, {"exposure": 0.1})
                editor.add_graphic(Graphic(kind="text", text="Photo", x=60, y=560, width=600, height=100,
                                           font_size=48), "v2", 0, 4000)
                project = editor.project
                graphs = frame_graph.STATS["in_process"]
                for position in (500, 2500):
                    expected = self._pixels(project, position, False)
                    actual = self._pixels(project, position, True)
                    self.assertEqual(expected.shape, actual.shape)
                    self.assertTrue(np.array_equal(expected, actual),
                                    f"{suffix} at {position} ms differs (max "
                                    f"{int(np.abs(expected.astype(int) - actual).max())})")
                self.assertGreater(frame_graph.STATS["in_process"], graphs, f"{suffix}: rendered in this process")

    def test_two_clips_of_one_source_each_keep_their_own_decoder(self):
        """A picture in picture of one file (In 1.5 s and In 5 s) shared one decoder before 2026-11-06, which
        seeked twice on every paused frame while stepping (the other clip's position was never in reach). One decoder
        per clip: one seek each, then forward decoding; and the frame stays identical to FFmpeg's."""
        import numpy as np
        editor = Editor(Project.new("Picture in picture"))
        editor.set_sequence_settings(width=1280, height=720, fps=30)
        source = editor.add_source(probe_media(self.media["h264_tagged"]))
        editor.add_clip(source, "v1", start_ms=0, in_ms=1500, duration_ms=4000)
        small = editor.add_clip(source, "v2", start_ms=0, in_ms=5000, duration_ms=4000)
        transform = editor.add_effect(small, "transform")
        editor.update_effect(small, transform, {"scale": 0.4, "x": 300, "y": 180})
        project = editor.project
        frame_server.POOL.close_all()
        frame_server.ENABLED = frame_graph.ENABLED = True
        for position in (500, 533, 566, 600, 633):
            render_frame(project, position, self.folder / "pip.png", height=360, overwrite=True)
        decoders = list(frame_server.POOL._decoders.values())
        self.assertEqual(len(decoders), 2, "One decoder per clip of the same file")
        self.assertEqual([decoder.seeks for decoder in decoders], [1, 1], "One seek each, then forward decoding")
        expected = self._pixels(project, 600, False)
        actual = self._pixels(project, 600, True)
        self.assertTrue(np.array_equal(expected, actual), "The picture in picture is identical to FFmpeg's")

    def test_scrubbing_reuses_the_decoder(self):
        project = self._project("h264_tagged", effects=False)
        frame_server.ENABLED = frame_graph.ENABLED = True
        frame_server.POOL.close_all()
        for position in (1000, 1033, 1066, 1100, 1133):
            render_frame(project, position, self.folder / "scrub.png", height=360, overwrite=True)
        decoders = list(frame_server.POOL._decoders.values())
        self.assertEqual(len(decoders), 1, "One clip: one decoder (keyed by clip since item 82)")
        self.assertEqual(decoders[0].seeks, 1, "Neighbouring frames decode on without seeking again")
        leftovers = list(self.folder.glob(".cutroom-decoded-*.nut"))
        self.assertEqual(leftovers, [], "The decoded-frame files are removed after each frame")
        served = frame_server.STATS["served"]
        frame_server.POOL.close_all()  # Another project: the decoders close and open again when needed.
        render_frame(project, 1166, self.folder / "scrub.png", height=360, overwrite=True)
        self.assertEqual(frame_server.STATS["served"], served + 1)


class FrameGraphParserTests(unittest.TestCase):
    """frame_graph.parse follows libavfilter's graph syntax (av_get_token's quoting and escaping)."""

    def test_chains_labels_quotes_and_escapes(self):
        text = ("color=c=black:s=64x36:d=0.04[base];[0:v:0]setpts=PTS+512,trim=start=0:duration=5,"
                r"geq=lum='p(X,Y)':cb=128[a];[base][a]overlay=x=if(gt(t\,1)\,10\,0):y=0[video]")
        chains = frame_graph.parse(text)
        self.assertEqual([[spec.name for spec in chain] for chain in chains],
                         [["color"], ["setpts", "trim", "geq"], ["overlay"]])
        self.assertEqual(chains[0][0].outputs, ["base"])
        self.assertEqual(chains[1][0].inputs, ["0:v:0"])
        # Quotes are removed with their text kept; outside quotes a backslash escapes the next character.
        self.assertEqual(chains[1][2].args, "lum=p(X,Y):cb=128")
        self.assertEqual(chains[2][0].inputs, ["base", "a"])
        self.assertEqual(chains[2][0].args, "x=if(gt(t,1),10,0):y=0")
        self.assertEqual(chains[2][0].outputs, ["video"])

    def test_av_get_token_rules(self):
        token = frame_graph._token
        self.assertEqual(token("  scale=w=2 ,x", 0, "=,;["), ("scale", 7))
        self.assertEqual(token(r"a\,b,c", 0, ",;"), ("a,b", 4))
        self.assertEqual(token("'x, y' ,z", 0, ",;"), ("x, y", 7))
        self.assertEqual(token(r"trail\  ,", 0, ","), ("trail ", 8))

    def test_unsupported_inputs_fall_back(self):
        with self.assertRaises(frame_graph.Unsupported):
            frame_graph.run(["-ss", "1", "-i", "clip.mp4"], "[0:v:0]null[video]", {})


if __name__ == "__main__":
    unittest.main()
