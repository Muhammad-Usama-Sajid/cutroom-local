"""After a seek the persistent decoder (frame_server.py) skips the non-reference frames between the keyframe and
the frames it keeps anyway (plan v2 B4 part 2, "skip frames that are never needed after a seek"): the frames it
serves are byte-identical to decoding everything - H.264 with B-frames and a B-pyramid, a 25 fps long GOP, HEVC,
a variable frame rate with a hole, and footage without B-frames - whether the run then continues forward, steps
back inside what was kept, seeks back beyond it, or lands in a hole (the decoder then decodes again without
skipping)."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import frame_server
from media_engine import discover_tools

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _ffmpeg(*arguments):
    ffmpeg, _probe = discover_tools()
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", *map(str, arguments)], check=True,
                   capture_output=True, timeout=300, creationflags=NO_WINDOW)


@unittest.skipUnless(frame_server.available(), "PyAV is not installed")
class SkipNonReferenceFramesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-frame-skip-"))
        cls.settings = frame_server.SKIP_NONREF, frame_server.KEEP_BYTES
        source = "testsrc2=s=640x360:r={rate}:d={seconds}"
        cls.media = {}
        # H.264, keyframe every 8 s, three B-frames with a pyramid: about half the frames are non-reference.
        cls.media["pyramid"] = cls.folder / "pyramid.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(rate=30, seconds=12), "-c:v", "libx264", "-preset", "veryfast",
                "-g", "240", "-bf", "3", "-b-pyramid", "normal", "-pix_fmt", "yuv420p", cls.media["pyramid"])
        # 25 fps, a 10 s group of pictures (screen recordings), two B-frames.
        cls.media["long_gop_25"] = cls.folder / "long-gop-25.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(rate=25, seconds=12), "-c:v", "libx264", "-preset", "veryfast",
                "-g", "250", "-bf", "2", "-pix_fmt", "yuv420p", cls.media["long_gop_25"])
        # No B-frames at all (phones): nothing to skip, the same frames.
        cls.media["no_b"] = cls.folder / "no-b.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(rate=30, seconds=12), "-c:v", "libx264", "-preset", "veryfast",
                "-g", "240", "-bf", "0", "-pix_fmt", "yuv420p", cls.media["no_b"])
        # A variable frame rate with a two-second hole after 3 s (a phone screen recording).
        cls.media["hole"] = cls.folder / "hole.mp4"
        _ffmpeg("-f", "lavfi", "-i", source.format(rate=30, seconds=10), "-vf",
                "setpts='if(gt(N,90),(N+60)/30/TB,N/30/TB)'", "-fps_mode", "passthrough", "-c:v", "libx264",
                "-preset", "veryfast", "-g", "240", "-bf", "3", "-pix_fmt", "yuv420p", cls.media["hole"])
        cls.media["hevc"] = cls.folder / "hevc.mp4"
        try:
            _ffmpeg("-f", "lavfi", "-i", source.format(rate=30, seconds=12), "-c:v", "libx265", "-preset",
                    "ultrafast", "-x265-params", "keyint=240:bframes=4:b-pyramid=1:log-level=error", "-pix_fmt",
                    "yuv420p", "-tag:v", "hvc1", cls.media["hevc"])
        except subprocess.CalledProcessError:
            cls.media.pop("hevc")

    @classmethod
    def tearDownClass(cls):
        frame_server.SKIP_NONREF, frame_server.KEEP_BYTES = cls.settings
        shutil.rmtree(cls.folder, ignore_errors=True)

    def tearDown(self):
        frame_server.SKIP_NONREF, frame_server.KEEP_BYTES = self.settings

    @staticmethod
    def _served(path, requests, skip):
        """[(pts, digest) per frame] for each (first s, last s) request, with the decoder's counters."""
        frame_server.SKIP_NONREF = skip
        decoder = frame_server.SourceDecoder(str(path))
        try:
            served, seeks = [], []
            for first, last in requests:
                before = decoder.seeks
                tb = decoder.time_base
                frames = decoder.frames_around(int(first / tb), int(last / tb))
                served.append([(frame.pts, hashlib.sha1(frame.to_ndarray().tobytes()).hexdigest()) for frame in frames])
                seeks.append(decoder.seeks - before)
            return served, seeks, decoder.skipped, decoder.decoded
        finally:
            decoder.close()

    REQUESTS = [(7.5, 7.6),      # A jump deep into the group of pictures.
                (7.533, 7.633),  # The next frame (decoded on).
                (7.466, 7.566),  # One frame back (kept).
                (7.3, 7.4),      # Back inside what the run keeps.
                (3.0, 3.1),      # Back beyond it: a seek, skipping again.
                (8.5, 8.6),      # Forward within reach: decoded on without a seek.
                (11.8, 11.9),    # Near the end of the file.
                (0.1, 0.2)]      # Back to the start.

    def _assert_same_frames(self, key, requests=None, keep_frames=None):
        requests = requests or self.REQUESTS
        if keep_frames is not None:
            frame_server.KEEP_BYTES = keep_frames * 640 * 360 * 3 // 2
        plain, plain_seeks, _skipped, plain_decoded = self._served(self.media[key], requests, False)
        skipped, skip_seeks, packets, decoded = self._served(self.media[key], requests, True)
        for number, (expected, actual) in enumerate(zip(plain, skipped)):
            with self.subTest(source=key, request=requests[number], keep_frames=keep_frames):
                self.assertEqual([pts for pts, _digest in actual], [pts for pts, _digest in expected])
                self.assertEqual(actual, expected, "the served frames differ from decoding everything")
        self.assertEqual(skip_seeks, plain_seeks, f"{key}: the skipping decoder seeks exactly when the plain one does")
        return packets, plain_decoded, decoded

    def test_h264_with_a_b_pyramid_serves_the_same_frames_with_fewer_decoded(self):
        for keep_frames in (None, 6):
            packets, plain_decoded, decoded = self._assert_same_frames("pyramid", keep_frames=keep_frames)
            self.assertGreater(packets, 0, "packets were handed over with the discard on")
            self.assertLess(decoded, plain_decoded, "fewer frames were decoded")

    def test_long_gop_no_b_frames_and_hevc_serve_the_same_frames(self):
        self._assert_same_frames("long_gop_25", [(9.5, 9.6), (9.54, 9.64), (9.0, 9.1), (2.0, 2.1), (11.5, 11.6)],
                                 keep_frames=6)
        packets, plain_decoded, decoded = self._assert_same_frames("no_b", keep_frames=6)
        self.assertEqual(decoded, plain_decoded, "nothing to skip without B-frames: the same frames are decoded")
        if "hevc" in self.media:
            self._assert_same_frames("hevc", keep_frames=6)

    def test_a_hole_before_the_frame_decodes_again_without_skipping(self):
        # The last frame at or before 4.9 s is the one at 3.0 s, before the kept window: it could have been a
        # skipped one, so the decoder seeks again and decodes everything (two seeks for that request).
        frame_server.KEEP_BYTES = 6 * 640 * 360 * 3 // 2
        requests = [(4.9, 5.0), (5.1, 5.2), (2.5, 2.6), (6.0, 6.1)]
        plain, plain_seeks, _p, _d = self._served(self.media["hole"], requests, False)
        skipped, skip_seeks, packets, _decoded = self._served(self.media["hole"], requests, True)
        self.assertEqual(skipped, plain)
        self.assertEqual(plain_seeks[0], 1)
        self.assertEqual(skip_seeks[0], 2, "the skipping pass was not trusted: decoded again in full")
        self.assertGreater(packets, 0)

    def test_the_run_keeps_no_frame_before_the_skipped_region(self):
        frame_server.SKIP_NONREF = True
        frame_server.KEEP_BYTES = 6 * 640 * 360 * 3 // 2
        decoder = frame_server.SourceDecoder(str(self.media["pyramid"]))
        try:
            tb = decoder.time_base
            decoder.frames_around(int(7.5 / tb), int(7.6 / tb))
            skip_before = decoder._skip_before(int(7.5 / tb))
            self.assertTrue(all(frame.pts >= skip_before for frame in decoder.run),
                            "frames before the skipped region may have gaps and are never kept")
            self.assertEqual([frame.pts for frame in decoder.run], sorted(frame.pts for frame in decoder.run))
            # The frame right before the margin is served by a fresh seek, not from the run's edge.
            seeks = decoder.seeks
            earlier = decoder.frames_around(skip_before - int(0.1 / tb), skip_before - int(0.05 / tb))
            self.assertEqual(decoder.seeks, seeks + 1)
            self.assertLessEqual(earlier[0].pts, skip_before - int(0.1 / tb))
        finally:
            decoder.close()

    def test_switched_off_the_decoder_hands_over_no_packet_with_the_discard_on(self):
        frame_server.SKIP_NONREF = False
        decoder = frame_server.SourceDecoder(str(self.media["pyramid"]))
        try:
            tb = decoder.time_base
            decoder.frames_around(int(7.5 / tb), int(7.6 / tb))
            self.assertEqual(decoder.skipped, 0)
            self.assertIsNone(decoder._skip_before(int(7.5 / tb)))
        finally:
            decoder.close()


if __name__ == "__main__":
    unittest.main()
