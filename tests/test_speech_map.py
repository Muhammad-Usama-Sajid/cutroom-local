"""The speech map (speech_map.py): one cached speech / non-speech map per recording, used by Find Pauses, the
Auto Edit planner and Clean Up Speech (plan version 2, section 6.3).

All sound is made here: a "voice" (a gliding pitch with harmonics, four syllables a second), pink noise, a fan
(low rumbling noise), steady music-like tones and digital silence. The old fixed -35 dB silence test fails on each
of these on purpose: it calls noise speech and a soft voice silence."""

import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import audio_meter
import media_engine as engine
import pause_cleanup
import planner
from project import Clip, Project
import speech_cleanup
import speech_map
from speech_map import MUSIC, NOISE, SPEECH

RATE = speech_map.RATE


def db(value: float) -> float:
    return 10 ** (value / 20)


def voice(seconds: float, level_db: float = -20.0, f0: float = 120.0) -> np.ndarray:
    """A voice-like sound: a gliding pitch with 30 harmonics whose colour changes, four syllables a second."""
    count = int(round(seconds * RATE))
    t = np.arange(count) / RATE
    pitch = f0 * (1 + 0.15 * np.sin(2 * np.pi * 0.7 * t) + 0.03 * np.sin(2 * np.pi * 5 * t))
    phase = 2 * np.pi * np.cumsum(pitch) / RATE
    out = np.zeros(count)
    for k in range(1, 30):
        out += np.sin(k * phase) * (1 + 0.8 * np.sin(2 * np.pi * 3.1 * t + k)) / k
    out *= 0.1 + 0.9 * 0.5 * (1 - np.cos(2 * np.pi * 4.0 * t))
    return out / np.sqrt(np.mean(out ** 2)) * db(level_db)


def shaped_noise(seconds: float, level_db: float, shape, seed: int) -> np.ndarray:
    count = int(round(seconds * RATE))
    spectrum = np.fft.rfft(np.random.default_rng(seed).standard_normal(count))
    spectrum *= shape(np.maximum(np.fft.rfftfreq(count, 1 / RATE), 1.0))
    out = np.fft.irfft(spectrum, count)
    return out / np.sqrt(np.mean(out ** 2)) * db(level_db)


def pink(seconds: float, level_db: float, seed: int = 1) -> np.ndarray:
    return shaped_noise(seconds, level_db, lambda f: 1 / np.sqrt(f), seed)


def fan(seconds: float, level_db: float, seed: int = 2) -> np.ndarray:
    return shaped_noise(seconds, level_db, lambda f: 1 / (1 + (f / 600) ** 2), seed)


def chord(seconds: float, level_db: float) -> np.ndarray:
    """A held chord: steady tones, like a sustained music bed."""
    t = np.arange(int(round(seconds * RATE))) / RATE
    out = sum(np.sin(2 * np.pi * f * t) + 0.4 * np.sin(4 * np.pi * f * t) for f in (220.0, 277.2, 329.6))
    return out / np.sqrt(np.mean(out ** 2)) * db(level_db)


def add(signal: np.ndarray, start_s: float, part: np.ndarray) -> np.ndarray:
    first = int(round(start_s * RATE))
    signal[first:first + len(part)] += part[:len(signal) - first]
    return signal


def voice_in_pink() -> np.ndarray:
    """Voice 0.5-2.5 s, 4.0-6.0 s and 7.2-8.6 s over pink noise at -32 dB (never quieter than -35 dB)."""
    signal = pink(9, -32)
    for start, end in ((0.5, 2.5), (4.0, 6.0), (7.2, 8.6)):
        add(signal, start, voice(end - start, -20))
    return signal


def soft_voice_over_fan() -> np.ndarray:
    """A soft voice (-40 dB, quieter than the old -35 dB test) at 1.0-3.5 s and 5.0-7.0 s over a fan at -45 dB."""
    signal = fan(8, -45)
    for start, end in ((1.0, 3.5), (5.0, 7.0)):
        add(signal, start, voice(end - start, -40, 180))
    return signal


def write_wav(path: Path, signal: np.ndarray) -> Path:
    samples = np.clip(np.round(signal * 32767), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(samples.tobytes())
    return path


def near(test, spans, expected, tolerance=150):
    """Each span's start and end within ``tolerance`` ms of the expected ones."""
    test.assertEqual(len(spans), len(expected), spans)
    for span, (start, end) in zip(spans, expected):
        test.assertLessEqual(abs(span[0] - start), tolerance, spans)
        test.assertLessEqual(abs(span[1] - end), tolerance, spans)


def share(speech_map_, cls: int, start_s: float, end_s: float) -> float:
    first, last = int(start_s * 1000) // speech_map.FRAME_MS, int(end_s * 1000) // speech_map.FRAME_MS
    return float((speech_map_.classes[first:last] == cls).mean())


class MapTests(unittest.TestCase):
    """The detector on sound made in memory (no FFmpeg)."""

    def test_pauses_found_under_pink_noise(self):
        found = speech_map.analyse_samples(voice_in_pink())
        spans, method = speech_map.pause_spans(found, 0, found.duration_ms, 600)
        self.assertEqual(method, "speech map")
        self.assertEqual(len(spans), 2, spans)
        for (start, end, why), (gap_start, gap_end) in zip(spans, ((2500, 4000), (6000, 7200))):
            self.assertLessEqual(abs(start - gap_start), 150, spans)
            self.assertLessEqual(abs(end - gap_end), 150, spans)
            self.assertIn("No voice for", why)
        self.assertGreater(share(found, SPEECH, 0.6, 2.4), 0.95, "The voice is speech")
        self.assertEqual(share(found, SPEECH, 2.8, 3.8), 0.0, "The noise between is not")
        # The old test: nothing here is quieter than -35 dB for 0.6 s, so it found no pause at all.
        self.assertFalse([run for run in found.quiet_runs(0, None, -35.0) if run[1] - run[0] >= 600])
        self.assertAlmostEqual(found.noise_floor_db, -33, delta=3, msg="The floor is measured, not fixed")

    def test_soft_speech_over_a_fan_is_kept(self):
        found = speech_map.analyse_samples(soft_voice_over_fan())
        for start, end in ((1.1, 3.4), (5.1, 6.9)):
            self.assertGreater(share(found, SPEECH, start, end), 0.9, (start, end))
            first, last = int(start * 1000) // 20, int(end * 1000) // 20
            self.assertLess(float(np.median(found.levels[first:last])), -35.0,
                            "The old -35 dB test called this soft voice silence")
        spans, method = speech_map.pause_spans(found, 0, found.duration_ms, 600)
        self.assertEqual(method, "speech map")
        near(self, spans, [(0, 1000), (3500, 5000), (7000, 8000)])
        self.assertTrue(all("background" in why for _a, _b, why in spans), spans)

    def test_music_like_steady_tones_are_not_speech(self):
        signal = np.concatenate([voice(2, -20), chord(3, -20), voice(2, -20)]) + pink(7, -60)
        found = speech_map.analyse_samples(signal)
        self.assertGreater(share(found, MUSIC, 2.3, 4.7), 0.9)
        self.assertEqual(share(found, SPEECH, 2.3, 4.7), 0.0)
        spans, _method = speech_map.pause_spans(found, 0, found.duration_ms, 600)
        self.assertEqual(len(spans), 1, spans)
        start, end, why = spans[0]
        self.assertLessEqual(abs(start - 2000), 200, spans)
        self.assertLessEqual(abs(end - 5000), 200, spans)
        self.assertIn("music", why)

    def test_noise_alone_has_no_voice(self):
        for signal in (pink(5, -25), fan(5, -30)):
            found = speech_map.analyse_samples(signal)
            self.assertEqual(int((found.classes == SPEECH).sum()), 0)
            self.assertFalse(found.has_voice())
        # A crowd: noise that swells and fades, with a voice in the middle.
        crowd = pink(8, -30) * (1 + 0.5 * np.sin(2 * np.pi * 0.5 * np.arange(8 * RATE) / RATE))
        found = speech_map.analyse_samples(add(crowd, 2.0, voice(2.0, -24, 150)))
        spans, _method = speech_map.pause_spans(found, 0, found.duration_ms, 600)
        near(self, spans, [(0, 2000), (4000, 8000)])
        self.assertIn("noise", spans[0][2])

    def test_tone_without_a_voice_uses_the_measured_quiet_level(self):
        signal = np.concatenate([chord(1, -10), np.zeros(RATE), chord(1, -10)])
        found = speech_map.analyse_samples(signal)
        spans, method = speech_map.pause_spans(found, 0, found.duration_ms, 600)
        self.assertEqual(method, "loudness")
        self.assertEqual([(a, b) for a, b, _w in spans], [(1000, 2000)])
        self.assertIn("Digital silence", spans[0][2])

    def test_ranges_are_relative_to_the_clip(self):
        found = speech_map.analyse_samples(voice_in_pink())
        spans, _method = speech_map.pause_spans(found, 2000, 3000, 600)  # 2.0 - 5.0 s of the recording.
        self.assertEqual(len(spans), 1, spans)
        self.assertLessEqual(abs(spans[0][0] - 500), 150)
        self.assertLessEqual(abs(spans[0][1] - 2000), 150)
        runs = found.speech_runs(2000, 3000)
        self.assertEqual(runs[0][0], 0, "Speech already running at the clip start")
        self.assertEqual(runs[-1][1], 3000, "Clipped to the clip end")

    def test_stored_map_reads_back(self):
        found = speech_map.analyse_samples(soft_voice_over_fan())
        again = speech_map.SpeechMap.from_dict(found.to_dict())
        self.assertTrue(np.array_equal(again.classes, found.classes))
        self.assertLessEqual(float(np.max(np.abs(again.levels - np.maximum(found.levels, -127.5)))), 0.26)
        ratio = again.powers[found.powers > 1e-12] / found.powers[found.powers > 1e-12]
        self.assertLess(float(np.max(np.abs(10 * np.log10(ratio)))), 0.26)
        self.assertEqual(again.noise_floor_db, found.noise_floor_db)
        with self.assertRaises(ValueError):
            speech_map.SpeechMap.from_dict(dict(found.to_dict(), version=0))


class LoudnessTests(unittest.TestCase):
    def test_gated_loudness(self):
        self.assertEqual(audio_meter.gated_loudness([], 20), audio_meter.SILENT)
        self.assertEqual(audio_meter.gated_loudness([0.0] * 100, 20), audio_meter.SILENT)
        self.assertAlmostEqual(audio_meter.gated_loudness([0.01] * 100, 20), audio_meter.loudness_of(0.01), places=6)
        # Quiet blocks more than 10 LU under the rest are left out (the relative gate).
        self.assertAlmostEqual(audio_meter.gated_loudness([0.01] * 100 + [1e-5] * 100, 20),
                               audio_meter.loudness_of(0.01), delta=0.5)
        self.assertLess(audio_meter.loudness_of(0.01 * 100 / 200 + 1e-5 / 2),
                        audio_meter.loudness_of(0.01) - 2.5, "Without the gate it would read 3 dB lower")

    def test_loudness_matched_on_speech_only(self):
        talk = np.concatenate([voice(3, -20), chord(4, -30), voice(3, -20)]) + pink(10, -70)
        found = speech_map.analyse_samples(talk)
        result = found.loudness()
        alone = speech_map.analyse_samples(np.concatenate([voice(3, -20), voice(3, -20)]) + pink(6, -70))
        speech_alone = audio_meter.gated_loudness(alone.powers, speech_map.FRAME_MS)
        self.assertAlmostEqual(result["speech_lufs"], speech_alone, delta=1.0,
                               msg="The music between the parts does not pull the speech's loudness down")
        self.assertGreater(result["offset_db"], 1.0, result)
        self.assertAlmostEqual(result["offset_db"], result["speech_lufs"] - result["all_lufs"], places=6)
        self.assertAlmostEqual(result["speech_seconds"], 6.0, delta=0.5)
        silent = speech_map.analyse_samples(np.zeros(RATE)).loudness()
        self.assertIsNone(silent["offset_db"])


class CleanupDetectorTests(unittest.TestCase):
    def test_voiced_gaps_with_no_word_are_offered(self):
        runs = [(0, 3000), (5000, 5300), (6000, 9000)]
        words = [(100, 600, "we"), (700, 1200, "will"), (1700, 2900, "start"), (6000, 8800, "now")]
        found = speech_cleanup.voiced_candidates(runs, words)
        # 1280-1620 (between "will" and "start", the 80 ms margins taken off) and the lone 300 ms sound at 5 s; the
        # 20 ms before "we" and the 120 ms after "now" are too short to be an "um".
        self.assertEqual(found, [(1280, 1620, "voiced", ""), (5000, 5300, "voiced", "")])
        self.assertEqual(speech_cleanup.voiced_candidates([(0, 3000)], []), [], "3 s with no word: missed speech")
        # The owner's decision 62 (14 November): a filler heard starts ticked (it started unticked before).
        self.assertTrue(speech_cleanup.STARTS_TICKED["voiced"])
        self.assertTrue(speech_cleanup.STARTS_TICKED["filler"])
        self.assertFalse(speech_cleanup.STARTS_TICKED["noise"], "a noise burst is only removed when ticked")

    def test_nothing_inside_a_protected_range_is_offered(self):
        # Clip-local ms; the clip starts at 10 s of the media; the recitation is 11.0-12.0 s of the media.
        candidates = [(200, 600, "voiced", ""), (900, 1100, "filler", "um"), (1500, 1800, "voiced", ""),
                      (1990, 2300, "repeat", "we we"), (2400, 2700, "noise", "")]
        kept = speech_cleanup.outside_protected(candidates, [[11000, 12000]], 10000)
        self.assertEqual(kept, [(200, 600, "voiced", ""), (2400, 2700, "noise", "")])
        self.assertEqual(speech_cleanup.outside_protected(candidates, [], 10000), candidates)
        self.assertEqual(speech_cleanup.outside_protected(candidates, None, 0), candidates)

    def test_noise_bursts_are_judged_against_the_speech(self):
        words = [(0, 1000, "salaam"), (2000, 3000, "dunya")]

        def levels(speech, cough, background):
            out = [background] * 80
            out[0:20] = out[40:60] = [speech] * 20
            out[25:29] = [cough] * 4      # 1250-1450 ms: a cough between the words.
            return out
        quiet = levels(-38.0, -27.0, -60.0)
        self.assertEqual(speech_cleanup.burst_candidates(quiet, words), [(1250, 1450, "noise", "")],
                         "A quiet recording's cough is found")
        self.assertEqual(speech_cleanup.burst_candidates(quiet, words, level_db=speech_cleanup.BURST_LEVEL_DB), [],
                         "The old fixed -18 dB missed it")
        loud = levels(-8.0, -17.0, -50.0)  # A breath 9 dB under loud speech.
        self.assertEqual(speech_cleanup.burst_candidates(loud, words), [], "A loud recording's breath is not a burst")
        self.assertEqual(len(speech_cleanup.burst_candidates(loud, words, level_db=-18.0)), 1,
                         "The old test flagged it")
        self.assertEqual(speech_cleanup.burst_level(quiet, []), speech_cleanup.BURST_LEVEL_DB, "No words: as before")


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class RecordingTests(unittest.TestCase):
    """The map of real files: cached by path, size and time; used by Find Pauses, the planner and Clean Up
    Speech; the old silence test when the map cannot be made."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-speech-map-")
        cls.root = Path(cls.directory.name)
        cls.pink = write_wav(cls.root / "voice-in-pink.wav", voice_in_pink())
        cls.tone = write_wav(cls.root / "tone-gaps.wav",
                             np.concatenate([chord(1, -10), np.zeros(RATE), chord(1.5, -10)]))
        talk = pink(6, -45)
        add(talk, 0.5, voice(1.5, -22))       # "We will"
        add(talk, 2.4, voice(0.4, -24, 110))  # an "um" whisper never writes
        add(talk, 3.2, voice(2.0, -22))       # "start now"
        cls.talk = write_wav(cls.root / "talk-with-um.wav", talk)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        self.cache = tempfile.TemporaryDirectory(prefix="cutroom-speech-cache-")
        self.cache_patch = patch.object(speech_map, "CACHE_DIR", Path(self.cache.name) / "speech")
        self.cache_patch.start()
        speech_map.forget()

    def tearDown(self):
        self.cache_patch.stop()
        speech_map.forget()
        self.cache.cleanup()

    def project(self, path: Path, *, start_ms: int = 0, in_ms: int = 0, duration_ms: int | None = None):
        project = Project.new()
        project.sources = [engine.probe_media(path)]
        duration = duration_ms or project.sources[0].duration_ms - in_ms
        project.clips = [Clip("talk", project.sources[0].id, "a1", start_ms, in_ms, duration)]
        return project

    def test_one_cached_map_per_recording(self):
        real = speech_map.decode_and_analyse
        with patch.object(speech_map, "decode_and_analyse", wraps=real) as decode:
            first = speech_map.get_map(self.pink)
            self.assertIs(speech_map.get_map(self.pink), first, "From memory")
            speech_map.forget()
            again = speech_map.get_map(self.pink)
            self.assertEqual(decode.call_count, 1, "Read back from the cache folder, not decoded again")
            self.assertTrue(np.array_equal(again.classes, first.classes))
            files = list(Path(speech_map.CACHE_DIR).glob("*.json"))
            self.assertEqual(len(files), 1)
            os.utime(self.pink, ns=(self.pink.stat().st_atime_ns, self.pink.stat().st_mtime_ns + 5_000_000_000))
            speech_map.get_map(self.pink)
            self.assertEqual(decode.call_count, 2, "A changed file gets a new map")
        with patch.object(speech_map, "CACHE_DIR", None):
            speech_map.forget()
            self.assertIsNotNone(speech_map.get_map(self.tone))
        self.assertEqual(len(list(Path(self.cache.name).rglob("*.json"))), 2, "No cache folder: memory only")
        self.assertIsNone(speech_map.get_map(self.root / "missing.wav"))
        cancelled = threading.Event()
        cancelled.set()
        speech_map.forget()
        with self.assertRaises(engine.RenderCancelled):
            speech_map.get_map(self.talk, cancelled)

    def test_find_pauses_uses_the_map_with_asymmetric_padding(self):
        project = self.project(self.pink, start_ms=1000)
        before = project.to_dict()
        pauses = pause_cleanup.find_pauses(project, "talk")
        self.assertEqual(project.to_dict(), before, "Finding pauses changes nothing")
        self.assertEqual(pauses.method, "speech map")
        self.assertEqual(len(pauses), 2, pauses)
        after, before_speech = pause_cleanup.KEEP_AFTER_SPEECH_MS, pause_cleanup.KEEP_BEFORE_SPEECH_MS
        self.assertLess(after, before_speech, "A little more is kept before speech than after it")
        for (start, end), (gap_start, gap_end) in zip(pauses, ((2500, 4000), (6000, 7200))):
            self.assertLessEqual(abs(start - (1000 + gap_start + after)), 150, pauses)
            self.assertLessEqual(abs(end - (1000 + gap_end - before_speech)), 150, pauses)
        self.assertEqual(len(pauses.why), 2)
        self.assertTrue(all(why.startswith("No voice for") for why in pauses.why), pauses.why)
        old = pause_cleanup.find_pauses(project, "talk", threshold_db=-35.0)
        self.assertEqual((list(old), old.method), ([], "silence test"), "The old -35 dB test found nothing")
        same = pause_cleanup.find_pauses(project, "talk", keep_ms=150)  # keep_ms: the same on both sides.
        self.assertEqual([(a - c, d - b) for (a, b), (c, d) in zip(pauses, same)],
                         [(after - 150, before_speech - 150)] * 2)

    def test_fallback_to_the_silence_test_when_the_map_cannot_be_made(self):
        project = self.project(self.tone)
        with patch.object(speech_map, "decode_and_analyse", side_effect=speech_map.SpeechMapError("no map")):
            pauses = pause_cleanup.find_pauses(project, "talk")
        self.assertEqual(pauses.method, "silence test")
        self.assertEqual(len(pauses), 1, pauses)
        self.assertLessEqual(abs(pauses[0][0] - (1000 + pause_cleanup.KEEP_AFTER_SPEECH_MS)), 40, pauses)
        self.assertLessEqual(abs(pauses[0][1] - (2000 - pause_cleanup.KEEP_BEFORE_SPEECH_MS)), 40, pauses)
        self.assertIn("-35 dB", pauses.why[0])
        self.assertIn("could not be made", pauses.why[0])
        loud = pause_cleanup.find_pauses(project, "talk")  # The map can be made: a tone has no voice.
        self.assertEqual(loud.method, "loudness")
        near(self, loud, list(pauses), 40)

    def test_planner_speech_comes_from_the_map(self):
        speech = planner.speech_segments(self.pink)
        self.assertEqual(len(speech), 3, speech)
        # The last voice ends at 8.6 s; the 0.4 s of noise after it is shorter than a pause, so speech runs to 9 s.
        for (start, end), (voice_start, voice_end) in zip(speech, ((500, 2500), (4000, 6000), (7200, 9000))):
            self.assertLessEqual(abs(start - voice_start), 200, speech)
            self.assertLessEqual(abs(end - voice_end), 200, speech)
        old = planner.speech_segments(self.pink, threshold_dB=-35.0)
        self.assertEqual(len(old), 1, "The old test took the noise for speech: one span over everything")
        with patch.object(speech_map, "get_map", return_value=None):
            self.assertEqual(len(planner.speech_segments(self.pink)), 1, "No map: the old test")

    def test_clean_up_speech_offers_the_unwritten_um(self):
        project = self.project(self.talk, start_ms=10_000)
        words = [(550, 900, "we"), (1000, 1950, "will"), (3250, 4000, "start"), (4100, 5150, "now")]
        with patch.object(speech_cleanup, "clip_words", return_value=words):
            candidates = speech_cleanup.find_candidates(project, "talk", model=None)
        voiced = [(start, end) for start, end, kind, _text in candidates if kind == "voiced"]
        self.assertEqual(len(voiced), 1, candidates)
        start, end = voiced[0]
        self.assertLessEqual(abs(start - (10_000 + 2400 + speech_cleanup.PAD_MS)), 120, voiced)
        self.assertLessEqual(abs(end - (10_000 + 2800 - speech_cleanup.PAD_MS)), 120, voiced)
        self.assertFalse([c for c in candidates if c[2] == "noise" and c[0] < end and start < c[1]],
                         "The um is a filler, not a noise burst")


if __name__ == "__main__":
    unittest.main()
