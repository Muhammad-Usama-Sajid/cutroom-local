"""The live meters (audio_meter.py, live_playback.py; UI_GAP_LIST.md row 18, docs/STEP16_BATCH2.md section 5).

The levels come from the 16-bit sound live playback writes to the sound card: a full-scale sine reads 0 dBFS peak
and -3 dBFS RMS on each channel, silence reads -inf, and the K-weighted short-term loudness agrees with FFmpeg's
EBU R128 meter (media_engine.analyze_loudness) within 1 LU on tones where the weighting matters. Measuring 50 ms
costs well under a millisecond. LivePlayback sends levels while it feeds the sink, when the sink has played them,
and rests the meters once when the sound stops. The Meters panel holds peaks for 1.5 s and lets them fall, lights
its clip lights at -0.1 dBFS until clicked, reads the loudness out, rests at "-inf", and fits a 60 px column.
"""

import math
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import audio_meter
from audio_meter import (
    BAR_FALL_DB_PER_S, CLIP_DBFS, FLOOR_DB, HOLD_FALL_DB_PER_S, PEAK_HOLD_MS, SILENT, LevelAnalyzer, LevelMeter,
    MetersPanel, ShortTermLoudness, k_weighting, loudness_of, measure_pcm,
)
from live_playback import AUDIO_CHUNK, AUDIO_RATE, LivePlayback
import media_engine as engine


def sine_pcm(seconds, frequency=997.0, left=1.0, right=1.0, rate=48000) -> bytes:
    """Interleaved 16-bit stereo: a sine at ``left`` / ``right`` of full scale."""
    import numpy
    t = numpy.arange(round(seconds * rate)) / rate
    wave = numpy.sin(2 * math.pi * frequency * t)
    channels = [numpy.round(32767 * gain * wave) for gain in (left, right)]
    return numpy.stack(channels, axis=1).astype("<i2").tobytes()


class LevelTests(unittest.TestCase):
    def test_a_full_scale_sine_and_silence(self):
        block = measure_pcm(sine_pcm(0.05))
        for channel in range(2):
            self.assertAlmostEqual(block.peak_db[channel], 0.0, delta=0.01)
            self.assertAlmostEqual(block.rms_db[channel], -3.01, delta=0.05)
        silence = measure_pcm(bytes(2400 * 4))
        self.assertEqual(silence.peak_db, (SILENT, SILENT))
        self.assertEqual(silence.rms_db, (SILENT, SILENT))
        self.assertEqual(silence.lufs, SILENT)
        one_side = measure_pcm(sine_pcm(0.05, left=0.5, right=0.0))
        self.assertAlmostEqual(one_side.peak_db[0], -6.02, delta=0.02)
        self.assertEqual(one_side.peak_db[1], SILENT)

    def test_blocks_are_50_ms_whatever_the_pieces(self):
        pcm = sine_pcm(0.2, left=0.5, right=0.25)
        analyzer = LevelAnalyzer()
        pieces = [analyzer.feed(pcm[start:start + 1000]) for start in range(0, len(pcm), 1000)]
        blocks = [block for piece in pieces for block in piece]
        self.assertEqual(len(blocks), 4, "200 ms is four blocks")
        whole = LevelAnalyzer().feed(pcm)
        for one, other in zip(blocks, whole):
            self.assertEqual(one.peak_db, other.peak_db)
            self.assertAlmostEqual(one.power, other.power, places=12)
        self.assertAlmostEqual(blocks[-1].peak_db[0], -6.02, delta=0.02)
        self.assertAlmostEqual(blocks[-1].peak_db[1], -12.04, delta=0.02)

    def test_the_k_filter_is_the_standards_at_48_khz(self):
        shelf, high_pass = k_weighting(48000)  # ITU-R BS.1770-4, table 1 and table 2.
        for got, want in zip(shelf[0] + shelf[1][1:], (1.53512485958697, -2.69169618940638, 1.19839281085285,
                                                       -1.69065929318241, 0.73248077421585)):
            self.assertAlmostEqual(got, want, places=9)
        for got, want in zip(high_pass[0] + high_pass[1][1:], (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621)):
            self.assertAlmostEqual(got, want, places=9)

    def test_a_full_scale_1_khz_sine_on_both_channels_is_0_lufs(self):
        analyzer, window = LevelAnalyzer(), ShortTermLoudness()
        for block in analyzer.feed(sine_pcm(3.5)):
            lufs = window.add(block.power)
        self.assertAlmostEqual(lufs, 0.0, delta=0.05)  # -3.01 dB per channel, +3.01 for two, K: +0.69, -0.691.
        self.assertEqual(loudness_of(0.0), SILENT)
        self.assertEqual(ShortTermLoudness().lufs(), SILENT)

    def test_measuring_50_ms_costs_well_under_a_millisecond(self):
        chunk = sine_pcm(0.05, left=0.3, right=0.2)
        analyzer = LevelAnalyzer()
        analyzer.feed(chunk)  # The filter's response is computed once, before the first block.
        times = []
        for _round in range(200):
            start = time.perf_counter()
            analyzer.feed(chunk)
            times.append((time.perf_counter() - start) * 1000)
        self.assertLess(statistics.median(times), 1.0, f"median {statistics.median(times):.3f} ms per 50 ms")


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class LoudnessAgainstFFmpegTests(unittest.TestCase):
    def test_short_term_loudness_matches_the_ebu_r128_meter_within_1_lu(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-sndD-meter-") as folder:
            # Tones where the K filter matters: +4 dB near 5 kHz, -3 dB near 60 Hz. Not exactly 5000 Hz: FFmpeg
            # 9.0.2 takes a WAV file of that sine for an MPEG-TS stream (its bytes repeat like TS packets).
            for frequency, volume in ((997, 0.5), (4987, 0.25), (61, 0.7)):
                path = Path(folder) / f"tone-{frequency}.wav"
                subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                                f"sine=frequency={frequency}:sample_rate=48000:duration=4", "-af", f"volume={volume}",
                                "-ac", "2", str(path)], check=True, capture_output=True, timeout=60,
                               **engine._process_options())
                expected = engine.analyze_loudness(path)["integrated_lufs"]
                pcm = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-f", "s16le",
                                      "-ac", "2", "-ar", "48000", "-"], check=True, capture_output=True, timeout=60,
                                     **engine._process_options()).stdout
                analyzer, window = LevelAnalyzer(), ShortTermLoudness()
                plain = []
                for start in range(0, len(pcm), AUDIO_CHUNK):  # In the pieces live playback writes.
                    for block in analyzer.feed(pcm[start:start + AUDIO_CHUNK]):
                        lufs = window.add(block.power)
                        plain.append(sum(10 ** (rms / 10) for rms in block.rms_db))
                self.assertLess(abs(lufs - expected), 1.0, (frequency, lufs, expected))
                unweighted = -0.691 + 10 * math.log10(sum(plain[-60:]) / 60)
                if frequency != 997:  # Without the K filter these would be 3-4 dB off: it is doing its work.
                    self.assertGreater(abs(unweighted - expected), 2.0, (frequency, unweighted, expected))


class _Reader:
    """Stands in for the sound reader: the chunks FFmpeg would have sent."""

    def __init__(self, chunks):
        self.items, self.finished, self.failed = list(chunks), False, ""

    def take(self):
        return self.items.pop(0) if self.items else None

    def pending(self):
        return len(self.items)

    def cancel(self):
        self.items = []

    def wait(self, timeout=3.0):
        return True


class _Sink:
    """Stands in for QAudioSink: room for everything, and as much played as the test says."""

    def __init__(self):
        self.played_us, self.stopped, self.suspended = 0, False, False

    def bytesFree(self):  # noqa: N802 - Qt API
        return 10 ** 9

    def processedUSecs(self):  # noqa: N802 - Qt API
        return self.played_us

    def stop(self):
        self.stopped = True

    def suspend(self):
        self.suspended = True

    def deleteLater(self):  # noqa: N802 - Qt API
        pass


class _Device:
    def __init__(self):
        self.written = bytearray()

    def write(self, data):
        self.written += data
        return len(data)


class LivePlaybackLevelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="cutroom-sndD-live-")
        self.playback = LivePlayback(Path(self.folder.name))
        self.levels, self.loudness = [], []
        self.playback.levels.connect(lambda left, right: self.levels.append((left, right)))
        self.playback.loudness.connect(self.loudness.append)

    def tearDown(self):
        self.playback.stop()
        self.playback.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def feeding(self, pcm):
        chunks = [pcm[start:start + AUDIO_CHUNK] for start in range(0, len(pcm), AUDIO_CHUNK)]
        self.sink, self.device = _Sink(), _Device()
        self.playback._audio, self.playback._sink, self.playback._sink_io = _Reader(chunks), self.sink, self.device
        self.playback.playing = True
        return chunks

    def test_levels_are_sent_when_the_sound_is_heard(self):
        self.assertEqual(AUDIO_RATE, 48000)
        chunks = self.feeding(sine_pcm(0.1, left=0.5, right=0.25))
        self.playback._feed_audio()
        self.assertEqual(bytes(self.device.written), b"".join(chunks), "The sound card gets the same sound")
        self.assertEqual(self.levels, [], "Written is not heard yet")
        self.sink.played_us = 49_999
        self.playback._feed_audio()
        self.assertEqual(self.levels, [])
        self.sink.played_us = 50_000  # The first 50 ms have been played.
        self.playback._feed_audio()
        self.assertEqual(len(self.levels), 1)
        left, right = self.levels[0]
        self.assertAlmostEqual(left, -6.02, delta=0.02)
        self.assertAlmostEqual(right, -12.04, delta=0.02)
        self.assertEqual(len(self.loudness), 1)
        self.assertTrue(math.isfinite(self.loudness[0]))
        self.sink.played_us = 400_000
        self.playback._feed_audio()
        self.playback._feed_audio()
        self.assertEqual(len(self.levels), 2, "Two blocks, two levels: nothing is sent twice")
        self.playback.pause()
        self.assertEqual(self.levels[-1], (SILENT, SILENT), "Paused: the meters fall to silence")
        self.assertEqual(self.loudness[-1], SILENT)
        self.playback.pause()
        self.assertEqual(len(self.levels), 3, "Once")

    def test_slow_mode_mutes_the_sound_and_rests_the_meters(self):
        self.feeding(sine_pcm(0.05))
        self.playback._shown_since = time.perf_counter()
        self.sink.played_us = 60_000
        self.playback._feed_audio()
        self.assertAlmostEqual(self.levels[-1][0], 0.0, delta=0.01)
        self.playback._enter_slow_mode()
        self.assertTrue(self.sink.suspended)
        self.assertEqual(self.levels[-1], (SILENT, SILENT))
        self.assertEqual(self.loudness[-1], SILENT)

    def test_a_new_sink_starts_counting_again(self):
        self.feeding(sine_pcm(0.05))
        self.playback._feed_audio()
        self.playback._stop_streams()  # An edit while playing: new streams, a new sink.
        self.feeding(sine_pcm(0.05, left=0.5, right=0.5))
        self.sink.played_us = 50_000
        self.playback._feed_audio()
        self.assertEqual(len(self.levels), 1, "The old sink's sound is never sent")
        self.assertAlmostEqual(self.levels[0][0], -6.02, delta=0.02)


class MetersPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = MetersPanel()
        self.panel.resize(90, 420)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def test_the_peak_hold_stays_then_falls(self):
        panel = self.panel
        panel.set_levels(-6.0, -12.0, now_ms=0)
        self.assertEqual((panel.bars(), panel.holds()), ((-6.0, -12.0), (-6.0, -12.0)))
        panel.set_levels(-30.0, -30.0, now_ms=500)
        fall = BAR_FALL_DB_PER_S * 0.5
        self.assertEqual(panel.bars(), (-6.0 - fall, -12.0 - fall), "A bar falls, it does not drop")
        self.assertEqual(panel.holds(), (-6.0, -12.0), "The hold stays")
        panel.set_levels(-30.0, -30.0, now_ms=1000)
        self.assertEqual(panel.bars(), (-30.0, -30.0))
        self.assertEqual(panel.holds(), (-6.0, -12.0))
        panel.set_levels(-30.0, -30.0, now_ms=PEAK_HOLD_MS + 500)
        fallen = HOLD_FALL_DB_PER_S * 0.5
        self.assertEqual(panel.holds(), (-6.0 - fallen, -12.0 - fallen), "After 1.5 s the hold falls")
        panel.set_levels(-30.0, -30.0, now_ms=PEAK_HOLD_MS + 1500)
        self.assertEqual(panel.holds(), (-30.0, -30.0), "...down to the bar, never below it")
        panel.set_levels(-20.0, SILENT, now_ms=PEAK_HOLD_MS + 1550)
        self.assertEqual(panel.holds()[0], -20.0, "A new peak above it takes the hold")
        self.assertEqual(panel.bars()[1], -30.0 - BAR_FALL_DB_PER_S * 0.05, "Silence: the bar falls")

    def test_the_clip_lights_stay_lit_until_clicked(self):
        panel = self.panel
        panel.set_levels(-0.11, -6.0, now_ms=0)
        self.assertEqual(panel.clipped(), (False, False))
        panel.set_levels(CLIP_DBFS, -6.0, now_ms=50)
        self.assertEqual(panel.clipped(), (True, False))
        panel.set_levels(-0.0, -0.05, now_ms=100)
        self.assertEqual(panel.clipped(), (True, True))
        panel.set_levels(-40.0, -40.0, now_ms=5000)
        panel.rest()
        self.assertEqual(panel.clipped(), (True, True), "Resting does not hide a clip")
        light = panel.canvas.layout_rects()["lights"][0].center().toPoint()
        QTest.mouseClick(panel.canvas, Qt.MouseButton.LeftButton, pos=light)
        self.assertEqual(panel.clipped(), (False, False))

    def test_the_loudness_readout_and_its_target(self):
        panel = self.panel
        self.assertEqual(panel.readout.text(), "-inf")
        self.assertTrue(panel.resting())
        panel.set_levels(-10.0, -10.0, now_ms=0)
        panel.set_loudness(-14.36)
        self.assertEqual(panel.readout.text(), "-14.4")
        self.assertIn("#7cc59a", panel.readout.styleSheet(), "On the target: green")
        panel.set_loudness(-9.0)
        self.assertIn("#f0b45c", panel.readout.styleSheet(), "Louder than the target")
        self.assertEqual(panel.target(), -14.0)
        changed = []
        panel.targetChanged.connect(changed.append)
        panel.target_button.click()
        self.assertEqual((panel.target(), changed), (-16.0, [-16.0]))
        self.assertIn("-16", panel.target_button.text())
        with self.assertRaises(ValueError):
            panel.set_target(-23.0)
        panel.rest()
        self.assertEqual(panel.readout.text(), "-inf")
        self.assertEqual((panel.bars(), panel.holds()), ((FLOOR_DB, FLOOR_DB), (FLOOR_DB, FLOOR_DB)))

    def test_no_levels_for_half_a_second_rests_the_meters(self):
        panel = self.panel
        panel.set_levels(-10.0, -10.0)
        panel.set_loudness(-12.0)
        self.assertFalse(panel.resting())
        self.assertTrue(panel._rest_timer.isActive())
        self.assertEqual(panel._rest_timer.interval(), audio_meter.REST_AFTER_MS)
        panel._rest_timer.timeout.emit()
        self.assertTrue(panel.resting())
        self.assertEqual(panel.readout.text(), "-inf")
        self.assertFalse(panel._rest_timer.isActive(), "Resting runs nothing")

    def test_fits_a_60_px_column(self):
        panel = self.panel
        panel.resize(60, 300)
        self.app.processEvents()
        self.assertLessEqual(panel.minimumSizeHint().width(), 60)
        panel.set_levels(-3.0, -20.0, now_ms=0)
        panel.set_loudness(-15.8)
        for text in ("-inf", "-15.8", "-60.0"):
            panel.readout.setText(text)
            self.assertLessEqual(panel.readout.sizeHint().width(), panel.width(), text)
        panel.set_loudness(-15.8)
        bounds = QRect(0, 0, panel.width(), panel.height())
        for widget in panel.findChildren(QWidget):
            if widget.isVisible():
                rect = QRect(widget.mapTo(panel, QPoint(0, 0)), widget.size())
                self.assertTrue(bounds.contains(rect), (widget.accessibleName() or widget, rect))
        rects = panel.canvas.layout_rects()
        bars = rects["bars"]
        self.assertGreaterEqual(min(bar.width() for bar in bars), 3)
        self.assertGreater(rects["scale"].width(), 10, "Room for the scale's numbers")
        for left, right in zip(bars, bars[1:]):
            self.assertLessEqual(left.right(), right.left(), "The bars do not overlap")
        self.assertLessEqual(bars[-1].right(), panel.canvas.width())
        self.assertGreater(rects["bottom"] - rects["top"], 150, "The meter stays tall")
        for light, bar in zip(rects["lights"], bars):
            self.assertLess(light.bottom(), bar.top())
        self.assertFalse(panel.grab().toImage().isNull())

    def test_a_short_dock_moves_the_four_readings_to_the_tooltip(self):
        """B3c's M / I / LRA / TP lines took 44 px from the meter (141 px in a 60 x 300 column): in a short dock they
        go to the readout's tooltip and the meter keeps its height; a taller dock shows them again."""
        panel = self.panel
        panel.set_meters({"momentary": -13.04, "integrated": -14.46, "range": 5.25, "true_peak": -1.26})
        panel.resize(60, 300)
        self.app.processEvents()
        self.assertFalse(panel.details_shown())
        self.assertFalse(panel.details.isVisible())
        self.assertIn("M -13.0   I -14.5   LRA 5.2   TP -1.3", panel.readout.toolTip())
        self.assertIn("true peak", panel.readout.toolTip())
        rects = panel.canvas.layout_rects()
        self.assertGreater(rects["bottom"] - rects["top"], 150)
        panel.resize(60, 460)
        self.app.processEvents()
        self.assertTrue(panel.details.isVisible())
        self.assertEqual(panel.details.text(), "M -13.0\nI -14.5\nLRA 5.2\nTP -1.3")
        self.assertNotIn("TP -1.3", panel.readout.toolTip())
        rects = panel.canvas.layout_rects()
        self.assertGreaterEqual(rects["bottom"] - rects["top"], audio_meter.DETAILS_MIN_METER_PX - 1,
                                "Shown only while the meter keeps its height")

    def test_the_monitors_meter_follows_live_playback(self):
        meter = LevelMeter()
        meter.set_live(-6.5, SILENT)
        self.assertEqual(meter.current, (-6.5, FLOOR_DB))
        meter.set_live(SILENT, SILENT)
        self.assertEqual(meter.current, (FLOOR_DB, FLOOR_DB))
        meter.deleteLater()


if __name__ == "__main__":
    unittest.main()
