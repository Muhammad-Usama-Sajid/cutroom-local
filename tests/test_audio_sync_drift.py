"""Sync by Sound, rewritten (plan v2 B3, section 6.3 row 3): FFT search at any offset, a drift line, sub-ms lags.

Every recording is made here: a click track with irregular gaps (so only one offset fits), written at 48 kHz; the
second recording holds the same clicks shifted by a known offset and running 0.05 % fast (a recorder whose clock
differs), with its own room noise. Nothing touches the network.
"""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import command_catalog
import command_layer
import media_engine as engine
from audio_sync import _pearson_all, analyse, find_lag_ms, sync_by_sound, sync_start_ms
from project import Clip, Editor, Project

RATE = 48000


def click_times(seed, total_s, regular=False):
    """Click moments (seconds): irregular gaps of 0.25-1.1 s, or every 0.5 s."""
    if regular:
        return np.arange(0.3, total_s, 0.5)
    rng = np.random.default_rng(seed)
    return np.cumsum(rng.uniform(0.25, 1.1, int(total_s * 4) + 10))


def write_clicks(path, length_s, times_s, noise_seed, gain=1.0):
    """A mono 48 kHz WAV: soft room noise and a 2 ms decaying burst at each click time (rounded to a sample)."""
    rng = np.random.default_rng(noise_seed)
    signal = rng.normal(0, 60, int(length_s * RATE))
    burst = np.random.default_rng(99).normal(0, 9000, 96) * np.exp(-np.arange(96) / 20)
    for moment in times_s:
        index = int(round(moment * RATE))
        if 0 <= index < len(signal) - len(burst):
            signal[index:index + len(burst)] += gain * burst
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(np.clip(signal, -32767, 32767).astype("<i2").tobytes())


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class SyncDriftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-syncdrift-")
        cls.root = Path(cls.directory.name)
        times = click_times(5, 200)
        cls.times = times
        # Reference: 90 s. Target: 80 s, its clock runs 0.05 % fast, so a click at reference time u is at
        # u * 1.0005 - 2.3456 s in the target (lag -2345.6 ms at the reference's start).
        cls.lag_s, cls.drift = -2.3456, 0.0005
        write_clicks(cls.root / "ref.wav", 90, times[times < 90], 1)
        target_times = cls.lag_s + times * (1 + cls.drift)
        write_clicks(cls.root / "drift.wav", 80, target_times[(target_times > 0) & (target_times < 80)], 2, 0.6)
        # No drift, a fractional-ms offset: the target holds the reference from 0.7374 s on.
        shifted = times - 0.7374
        write_clicks(cls.root / "nodrift.wav", 60, shifted[(shifted > 0) & (shifted < 60)], 3)
        # Far apart: the target holds the reference from 45.25 s on (the old search stopped at 30 s).
        far = times - 45.25
        write_clicks(cls.root / "far.wav", 40, far[(far > 0) & (far < 40)], 4)
        write_clicks(cls.root / "other.wav", 60, click_times(77, 60)[click_times(77, 60) < 60], 5)
        regular = click_times(0, 90, regular=True)
        write_clicks(cls.root / "regular-a.wav", 60, regular[regular < 60], 6)
        write_clicks(cls.root / "regular-b.wav", 50, (regular - 3.25)[(regular > 3.25) & (regular < 53)], 7)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, target, reference="ref.wav", target_start=20_000):
        project = Project.new()
        project.sources = [engine.probe_media(self.root / reference), engine.probe_media(self.root / target)]
        tracks = [track.id for track in project.tracks if track.kind == "Audio"]
        if len(tracks) < 2:
            raise unittest.SkipTest("The new project needs two audio tracks")
        project.clips = [Clip("A", project.sources[0].id, tracks[0], 0, 0, project.sources[0].duration_ms),
                         Clip("B", project.sources[1].id, tracks[1], target_start, 0, project.sources[1].duration_ms)]
        return Editor(project)

    def test_offset_and_drift_are_found_and_corrected_in_one_undo(self):
        editor = self.editor("drift.wav")
        result = sync_by_sound(editor.project, "A", "B")
        self.assertTrue(result.sure, result.message)
        self.assertLessEqual(abs(result.lag_ms - self.lag_s * 1000), 1.0, result)
        self.assertAlmostEqual(result.drift, self.drift, delta=0.00003)
        self.assertEqual(result.speed, 1.0005)
        expected = -self.lag_s * 1000 / 1.0005  # Reference at 0: the target's start at its corrected speed.
        self.assertLessEqual(abs(result.start_ms - expected), 1, (result.start_ms, expected))
        self.assertRegex(result.message, r"^Moved by -17\.65\d s; drift 0\.05 % - corrected \(match 0\.\d\d\)\.$")
        self.assertEqual([command for command, _args in result.commands], ["clip.speed", "clip.move"])
        steps = len(editor._undo)
        with command_layer.group(editor, "Sync by sound"):
            for command, args in result.commands:
                command_layer.run(editor, command, args, source_name="ui")
        self.assertEqual(len(editor._undo), steps + 1, "One undo step")
        clip = editor.project.clip("B")
        self.assertEqual((clip.start_ms, clip.speed), (result.start_ms, 1.0005))
        # Lined up: a click late in the overlap lands where the reference has it, within a millisecond.
        moment = float(self.times[(self.times > 60) & (self.times < 70)][0]) * 1000
        timeline = clip.start_ms + (self.lag_s * 1000 + moment * (1 + self.drift)) / clip.speed
        self.assertLessEqual(abs(timeline - moment), 1.0)
        again = sync_by_sound(editor.project, "A", "B")  # Synced already: nothing more to do.
        self.assertEqual(again.commands, [])
        self.assertTrue(again.message.startswith("Already in sync; drift 0.05 % - corrected"), again.message)
        editor.undo()
        self.assertEqual((editor.project.clip("B").start_ms, editor.project.clip("B").speed), (20_000, 1.0))

    def test_sub_millisecond_offset_without_drift(self):
        editor = self.editor("nodrift.wav", target_start=0)
        result = sync_by_sound(editor.project, "A", "B")
        self.assertTrue(result.sure, result.message)
        self.assertLessEqual(abs(result.lag_ms + 737.4), 0.25, result.lag_ms)
        self.assertLess(abs(result.drift), 0.00002)
        self.assertEqual(result.speed, 1.0)
        self.assertEqual(result.start_ms, 737)  # 737.4 ms, on whole timeline ms.
        self.assertIn("Moved by 0.737 s; no drift", result.message)
        self.assertEqual(result.commands, [("clip.move", {"clip_id": "B", "start_ms": 737})])
        start, confidence = sync_start_ms(editor.project, "A", "B")  # The old call gives the same answer.
        self.assertEqual(start, 737)
        self.assertGreater(confidence, 0.6)

    def test_any_offset(self):
        editor = self.editor("far.wav", target_start=0)
        result = sync_by_sound(editor.project, "A", "B")
        self.assertTrue(result.sure, result.message)
        self.assertLessEqual(abs(result.lag_ms + 45_250), 1.0)
        self.assertEqual(result.start_ms, 45_250)

    def test_not_sure_moves_nothing(self):
        result = sync_by_sound(self.editor("other.wav").project, "A", "B")
        self.assertFalse(result.sure)
        self.assertTrue(result.message.startswith("Not sure: the two sounds do not match well (match "),
                        result.message)
        self.assertEqual(result.commands, [])
        with self.assertRaisesRegex(ValueError, "No clear common sound"):
            sync_start_ms(self.editor("other.wav").project, "A", "B")
        repeating = sync_by_sound(self.editor("regular-b.wav", "regular-a.wav").project, "A", "B")
        self.assertFalse(repeating.sure)
        self.assertTrue(repeating.message.startswith("Not sure: the sound repeats"), repeating.message)


class LagMathsTests(unittest.TestCase):
    def test_pearson_over_every_lag_equals_the_direct_sum(self):
        rng = np.random.default_rng(3)
        a, b = rng.normal(size=300), rng.normal(size=250)
        lags, r = _pearson_all(a, b, 100)
        for lag in (-200, -57, 0, 33, 150):
            first, last = max(0, -lag), min(len(a), len(b) - lag)
            direct = np.corrcoef(a[first:last], b[first + lag:last + lag])[0, 1]
            self.assertAlmostEqual(float(r[list(lags).index(lag)]), float(direct), places=9)
        self.assertEqual((int(lags[0]), int(lags[-1])), (-200, 150))

    def test_any_lag_by_envelope_and_drift_from_samples(self):
        pattern = list(np.random.default_rng(8).uniform(0, 9, 4000))
        delayed = [0.0] * 3456 + pattern  # 34.56 s: beyond the old +/-30 s search.
        self.assertEqual(find_lag_ms(pattern, delayed)[0], 34_560)
        self.assertNotEqual(find_lag_ms(pattern, delayed, max_lag_ms=30_000)[0], 34_560)
        rate = 8000
        times = click_times(11, 120)
        burst = np.random.default_rng(99).normal(0, 9000, 16) * np.exp(-np.arange(16) / 4)

        def track(moments, length_s, seed):
            signal = np.random.default_rng(seed).normal(0, 30, length_s * rate)
            for moment in moments:
                index = int(round(moment * rate))
                if 0 <= index < len(signal) - 16:
                    signal[index:index + 16] += burst
            return signal.astype(np.float32)
        reference = track(times[times < 100], 100, 1)
        moved = 12.5 + times * (1 - 0.0003)
        analysis = analyse(reference, track(moved[(moved > 0) & (moved < 110)], 110, 2))
        self.assertLessEqual(abs(analysis.lag_ms - 12_500), 1.0)
        self.assertAlmostEqual(analysis.drift, -0.0003, delta=0.00003)
        self.assertGreater(analysis.precise, 10)


if __name__ == "__main__":
    unittest.main()
