"""Plan v2 B4 (section 6.1): the waveform pyramid.

The pyramid's min / max at every level equal a direct computation from the decoded samples; the old 0..255 peak
bytes are unchanged; a short loud spike shows at every zoom (one 10 ms bucket a pixel used to skip it); the cache
keeps the min / max; ``partial`` shows the peaks read so far; the timeline reads the level for its zoom, scaled by
the clip's gain and volume keys, and draws a 2-hour sound in a few milliseconds at any zoom."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import media_engine as engine
import waveforms
from waveforms import BUCKET_MS, LEVEL_FACTOR, Peaks, Pyramid, cached_peaks, compute_pyramid, load_or_compute


def _ffmpeg():
    try:
        return engine.discover_tools()[0]
    except engine.MediaError:
        return None


FFMPEG = _ffmpeg()


@unittest.skipUnless(FFMPEG, "FFmpeg needed")
class PyramidFromAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-pyramid-")
        cls.root = Path(cls.directory.name)
        cls.audio = cls.root / "talk.wav"
        # 40 s: a tone whose loudness swells, a noise burst, and one 10 ms click at 25 s in near silence.
        subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                        "aevalsrc='0.4*sin(2*PI*220*t)*(0.5+0.5*sin(2*PI*t/7))*lt(t,20)"
                        "+0.3*(random(0)-0.5)*between(t,20,22)+0.9*between(t,25,25.01)':s=48000:d=40",
                        "-c:a", "pcm_s16le", str(cls.audio)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())
        decoded = subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-i", str(cls.audio), "-map", "0:a:0",
                                  "-ac", "1", "-ar", str(waveforms.SAMPLE_RATE), "-f", "s16le", "-"],
                                 check=True, capture_output=True, timeout=60, **engine._process_options()).stdout
        cls.samples = np.frombuffer(decoded, "<i2").astype(np.int32)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def direct(self, level):
        """min / max >> 8 of every whole group of 20 * 4**level samples (the last, shorter group too)."""
        per_bucket = waveforms.SAMPLE_RATE // waveforms.BUCKETS_PER_SECOND
        samples = self.samples[:len(self.samples) // per_bucket * per_bucket]
        size = per_bucket * LEVEL_FACTOR ** level
        groups = [samples[i:i + size] for i in range(0, len(samples), size)]
        return (np.array([g.min() >> 8 for g in groups]), np.array([g.max() >> 8 for g in groups]))

    def test_every_level_equals_a_direct_computation_and_the_old_peak_bytes_are_unchanged(self):
        peaks = compute_pyramid(self.audio)
        self.assertIsInstance(peaks, Peaks)
        self.assertAlmostEqual(len(peaks), 4000, delta=2)
        for level in range(len(peaks.pyramid.levels)):
            with self.subTest(level=level):
                low, high = peaks.pyramid.levels[level]
                want_low, want_high = self.direct(level)
                np.testing.assert_array_equal(low, want_low)
                np.testing.assert_array_equal(high, want_high)
        self.assertEqual(len(peaks.pyramid.levels[-1][0]), 1)
        # The 0..255 bytes, as the pure-Python reduction made them before (the Source monitor reads them).
        per_bucket = 20
        old = bytearray()
        for start in range(0, len(self.samples) // per_bucket * per_bucket, per_bucket):
            window = self.samples[start:start + per_bucket].tolist()
            old.append(min(255, max(-min(window), max(window)) * 255 // 32767))
        self.assertEqual(bytes(peaks), bytes(old))

    def test_the_cache_keeps_the_min_and_max_and_old_caches_still_draw(self):
        cache = self.root / "cache"
        computed = load_or_compute(cache, self.audio)
        files = sorted(path.suffix for path in cache.iterdir())
        self.assertEqual(files, [".minmax", ".peaks"])
        with patch("waveforms.compute_pyramid", side_effect=AssertionError("cached")):
            again = load_or_compute(cache, self.audio)
        self.assertEqual(bytes(again), bytes(computed))
        np.testing.assert_array_equal(again.pyramid.levels[3][1], computed.pyramid.levels[3][1])
        next(cache.glob("*.minmax")).unlink()  # A cache from before the pyramid: symmetric, from the bytes.
        old = cached_peaks(cache, self.audio)
        np.testing.assert_array_equal(old.pyramid.levels[0][1],
                                      (np.frombuffer(bytes(old), np.uint8).astype(np.int16) * 127 + 127) // 255)
        np.testing.assert_array_equal(old.pyramid.levels[0][0], -old.pyramid.levels[0][1])

    def test_partial_peaks_arrive_while_a_long_sound_is_read(self):
        seen = []
        with patch.object(waveforms, "PARTIAL_SECONDS", 8), patch.object(waveforms, "READ_BYTES", 4096):
            final = compute_pyramid(self.audio, partial=lambda peaks: seen.append(len(peaks)))
        self.assertGreaterEqual(len(seen), 3)
        self.assertEqual(seen, sorted(seen))
        self.assertLess(seen[0], len(final))


class PyramidColumnTests(unittest.TestCase):
    def setUp(self):
        generator = np.random.default_rng(7)
        self.high = generator.integers(0, 60, 50_000).astype(np.int8)
        self.low = (-generator.integers(0, 60, 50_000)).astype(np.int8)
        self.high[31_337], self.low[31_337] = 127, -128  # One 10 ms click.
        self.pyramid = Pyramid(self.low, self.high)

    def test_a_pixel_shows_the_min_and_max_of_all_the_sound_it_covers_at_every_zoom(self):
        for ms_per_pixel in (3.0, 10.0, 37.5, 160.0, 1000.0, 4800.0):
            level = self.pyramid.level_for(ms_per_pixel)
            self.assertLessEqual(Pyramid.bin_ms(level), max(ms_per_pixel, BUCKET_MS))
            start = 1234.5
            count = 400
            mins, maxs, valid = self.pyramid.columns(start, ms_per_pixel, count)
            factor = LEVEL_FACTOR ** level
            for pixel in range(0, count, 37):
                if not valid[pixel]:
                    continue
                with self.subTest(ms_per_pixel=ms_per_pixel, pixel=pixel):
                    begin = start + pixel * ms_per_pixel
                    first = int(begin // Pyramid.bin_ms(level))
                    last = max(int((begin + ms_per_pixel) // Pyramid.bin_ms(level)), first + 1)
                    base = slice(first * factor, min(last * factor, len(self.high)))
                    self.assertEqual(maxs[pixel], self.high[base].max())
                    self.assertEqual(mins[pixel], self.low[base].min())
            if ms_per_pixel >= 10:
                spike = int((31_337 * BUCKET_MS - start) // ms_per_pixel)
                if 0 <= spike < count:
                    self.assertEqual((mins[spike], maxs[spike]), (-128, 127), "The click is never skipped")

    def test_pixels_outside_the_sound_are_empty(self):
        mins, maxs, valid = self.pyramid.columns(-500, 10, 100)
        self.assertFalse(valid[:50].any())
        self.assertTrue(valid[50:].all())
        mins, maxs, valid = self.pyramid.columns(len(self.high) * BUCKET_MS - 100, 10, 50)
        self.assertEqual(int(valid.sum()), 10)
        empty = Pyramid([], [])
        self.assertFalse(empty.columns(0, 10, 20)[2].any())


class TimelineWaveformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from project import Clip, Project, Source
        from timeline_widget import TimelineWidget
        self.directory = tempfile.TemporaryDirectory(prefix="cutroom-pyramid-ui-")
        path = Path(self.directory.name) / "bayan.m4a"
        path.write_bytes(b"not decoded by the view")
        hours = 2 * 60 * 60 * 1000
        self.project = Project.new()
        self.project.sources = [Source("bayan", str(path), "bayan.m4a", "Audio", hours, False, True)]
        track = next(t.id for t in self.project.tracks if t.kind == "Audio")
        self.project.clips = [Clip("talk", "bayan", track, 0, 0, hours)]
        generator = np.random.default_rng(3)
        bins = hours // BUCKET_MS
        high = generator.integers(10, 50, bins).astype(np.int8)
        high[bins // 4] = 127  # One loud moment half an hour in.
        self.peaks = Peaks(np.minimum(255, high.astype(np.int16) * 2).astype(np.uint8).tobytes(), Pyramid(-high, high))
        self.widget = TimelineWidget()
        self.widget.resize(1600, 400)
        self.widget.set_project(self.project)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.directory.cleanup()

    def columns(self):
        clip = self.project.clips[0]
        rect = self.widget._clip_rect(clip)
        area = rect.adjusted(3, rect.height() * .45, -3, -3)
        return self.widget.waveform_columns(clip, rect, max(area.left(), 0), 1500), area

    def test_the_timeline_reads_the_level_for_its_zoom_and_keeps_the_loud_moment(self):
        self.widget.set_waveform("bayan", self.peaks)
        self.widget.set_zoom(self.widget.MIN_ZOOM)  # 2 000 ms a pixel: the first 50 minutes shown.
        (xs, tops, bottoms), area = self.columns()
        self.assertGreater(len(xs), 1000)
        loudest = int(np.argmin(tops))
        self.assertAlmostEqual(tops[loudest], area.center().y() - area.height() / 2 * 127 / 128, delta=0.01)
        with patch.object(Pyramid, "columns", wraps=self.peaks.pyramid.columns) as read:
            self.columns()
        level = self.peaks.pyramid.level_for(1000 / self.widget.MIN_ZOOM)
        self.assertGreaterEqual(level, 3, "Zoomed out it reads a coarse level")
        self.assertEqual(read.call_count, 1)

    def test_gain_and_volume_keys_scale_the_drawn_waveform(self):
        self.widget.set_waveform("bayan", self.peaks)
        self.widget.set_zoom(100)
        (xs, tops, bottoms), area = self.columns()
        middle = area.center().y()
        clip = self.project.clips[0]
        clip.audio_gain_db = -6.0
        (_xs, quieter, _b), _area = self.columns()
        np.testing.assert_allclose(middle - quieter, (middle - tops) * 10 ** (-6 / 20), atol=1e-6)
        clip.audio_gain_db = 0.0
        clip.volume_keys = [[0, 0.0], [10_000, -60.0]]  # Down to -60 dB over the first 10 s.
        (_xs, faded, _b), _area = self.columns()
        self.assertAlmostEqual(middle - faded[0], middle - tops[0], delta=0.1)  # 30 ms in: -0.2 dB.
        self.assertLess((middle - faded[-1]) / max(middle - tops[-1], 1e-9), 0.01)

    def test_plain_peak_bytes_still_draw_and_two_hours_draw_quickly_at_any_zoom(self):
        self.widget.set_waveform("bayan", bytes(self.peaks))  # Bytes without a pyramid (an older caller).
        self.assertIsNotNone(self.widget.waveform_pyramid("bayan"))
        self.assertIs(self.widget.waveform_pyramid("bayan"), self.widget.waveform_pyramid("bayan"), "Built once")
        self.widget.set_waveform("bayan", self.peaks)
        timings = {}
        for zoom in (self.widget.MIN_ZOOM, 2.0, 20.0, 80.0, self.widget.MAX_ZOOM):
            self.widget.set_zoom(zoom)
            self.widget.viewport().repaint()
            started = time.perf_counter()
            for _ in range(3):
                self.widget.viewport().repaint()
            timings[zoom] = (time.perf_counter() - started) / 3 * 1000
        # Generous for a loaded test PC: the whole timeline paint (clips, ruler, waveform) at 1600 px.
        self.assertLess(max(timings.values()), 150, timings)


if __name__ == "__main__":
    unittest.main()
