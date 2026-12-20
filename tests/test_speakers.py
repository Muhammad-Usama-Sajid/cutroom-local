"""Speaker detection (plan v2 Phase C; speakers.py): a two-voice recording made here (two harmonic "voices" with
different pitches and formants, alternating with pauses), the turns and the speaker count found from it, short
turns merged, the turns stored on the media (schema 17), transcript paragraphs per speaker, the speakers.* commands
(remove cuts exactly the turns in one undo), multicam.follow_speakers, the model path that refuses without a file
or a recorded checksum (and a file with the wrong one), and the cache. No network; the real CAM++ model is checked
only when test_media/models has it (skipped otherwise)."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import numpy as np

import command_catalog
import command_layer
from command_fixtures import podcast
from project import SCHEMA_VERSION, Editor, Project, Source
import speakers

command_catalog.install_commands()

RATE = 16000
VOWELS = [(730, 1090, 2440), (270, 2290, 3010), (530, 1840, 2480), (570, 840, 2410), (300, 870, 2240)]
LOW_VOICE = (110, 1.0, 1.0)     # pitch (Hz), formant scale, spectral tilt
HIGH_VOICE = (230, 1.25, 0.4)


def voice(duration_ms: int, pitch: float, scale: float, tilt: float, seed: int):
    """A voice-like sound: 200 ms syllables with a random vowel each (formant peaks), a moving pitch and a
    syllable envelope, so the speech map hears speech and not a held note."""
    rng = np.random.default_rng(seed)
    count = duration_ms * RATE // 1000
    out = np.zeros(count)
    step = RATE // 5
    for first in range(0, count, step):
        last = min(count, first + step)
        times = np.arange(first, last) / RATE
        formants = np.array(VOWELS[rng.integers(len(VOWELS))]) * scale
        f0 = pitch * (1 + 0.08 * np.sin(2 * np.pi * 3 * times) + 0.05 * rng.standard_normal())
        phase = 2 * np.pi * np.cumsum(f0) / RATE
        sound = np.zeros(last - first)
        harmonic = 1
        while harmonic * pitch < 4500:
            frequency = harmonic * pitch
            gain = sum(np.exp(-((frequency - formant) / 90.0) ** 2) for formant in formants) + 0.02
            sound += gain * (frequency / 1000.0) ** (-tilt) * np.sin(harmonic * phase)
            harmonic += 1
        out[first:last] = sound * np.sin(np.pi * np.linspace(0, 1, last - first)) ** 0.6
    return out / (np.abs(out).max() + 1e-9) * 0.3


def recording(plan, gap_ms: int = 600, voices=(LOW_VOICE, HIGH_VOICE)):
    """(samples, turns): the plan's (speaker, ms) parts with a quiet gap after each; turns in ms."""
    parts, turns, position = [], [], 0
    for speaker, duration in plan:
        parts.append(voice(duration, *voices[speaker], seed=position))
        turns.append((position, position + duration, speaker))
        position += duration
        parts.append(np.random.default_rng(position).standard_normal(gap_ms * RATE // 1000) * 0.002)
        position += gap_ms
    return np.concatenate(parts), turns


PLAN = [(0, 4000), (1, 4500), (0, 3000), (1, 5000), (0, 3500), (1, 2500)]


class DiarizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples, cls.truth = recording(PLAN)

    def assert_turns(self, found, truth, tolerance=300):
        self.assertEqual(len(found), len(truth), found)
        for (start, end, speaker, confidence), (true_start, true_end, true_speaker) in zip(found, truth):
            self.assertLessEqual(abs(start - true_start), tolerance)
            self.assertLessEqual(abs(end - true_end), tolerance)
            self.assertEqual(speaker, true_speaker)
            self.assertTrue(0.5 <= confidence <= 1.0, confidence)

    def test_two_voices_are_found_with_their_turns_and_count(self):
        found = speakers.diarize(self.samples)  # The speech map finds the segments; the count is automatic.
        self.assert_turns(found, self.truth)
        self.assertEqual(len({turn[2] for turn in found}), 2, "Two speakers found without being told")
        self.assert_turns(speakers.diarize(self.samples, n_speakers=2), self.truth)
        given = [(start, end) for start, end, _speaker in self.truth]
        self.assert_turns(speakers.diarize(self.samples, given), self.truth, tolerance=0)

    def test_one_voice_is_one_speaker_and_the_count_can_be_given(self):
        samples, truth = recording([(0, 4000), (0, 4500), (0, 3000), (0, 5000), (0, 3500), (0, 2500)])
        found = speakers.diarize(samples, [(start, end) for start, end, _ in truth])
        self.assertEqual({turn[2] for turn in found}, {0})
        with self.assertRaises(speakers.SpeakersError):
            speakers.diarize(samples, n_speakers=9)
        with self.assertRaises(speakers.SpeakersError):
            speakers.diarize(np.zeros(RATE * 2), [])

    def test_short_turns_join_their_neighbour(self):
        merged = speakers.merge_short_turns([[0, 3000, 0, 0.9], [3100, 3600, 1, 0.7], [3700, 8000, 0, 0.9]])
        self.assertEqual([turn[:3] for turn in merged], [[0, 8000, 0]], "A 0.5 s blip inside a turn is no turn")
        merged = speakers.merge_short_turns([[0, 3000, 0, 0.9], [3200, 3800, 1, 0.7], [3850, 9000, 2, 0.9]])
        self.assertEqual([turn[:3] for turn in merged], [[0, 3000, 0], [3200, 9000, 2]], "The nearer neighbour")
        lone = speakers.merge_short_turns([[0, 3000, 0, 0.9], [9000, 9500, 1, 0.7]])
        self.assertEqual([turn[:3] for turn in lone], [[0, 3000, 0], [9000, 9500, 1]], "Far from all: it stays")
        self.assertEqual(speakers.renumber([[5000, 6000, 3, 0.8], [0, 1000, 1, 0.9]]),
                         [[0, 1000, 0, 0.9], [5000, 6000, 1, 0.8]], "Numbered by who speaks first")

    def test_windows_cover_each_segment(self):
        windows = speakers.windows_of([(0, 3000), (5000, 5300), (6000, 7000)])
        self.assertEqual(windows, [(0, 1500, 0), (750, 2250, 0), (1500, 3000, 0), (6000, 7000, 2)])


class ModelAndCacheTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-speakers-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_the_model_refuses_without_a_file_or_a_recorded_checksum(self):
        path, why = speakers.model_status(self.folder)
        self.assertIsNone(path)
        self.assertIn("not on this PC", why)
        self.assertIsNone(speakers.load_embedder(self.folder))
        target = speakers.model_path(self.folder)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"not really a model")
        unrecorded = dict(speakers.SPEAKER_MODELS[speakers.DEFAULT_MODEL], sha256="", size=0)
        with patch.dict(speakers.SPEAKER_MODELS, {speakers.DEFAULT_MODEL: unrecorded}):
            path, why = speakers.model_status(self.folder)
            self.assertIsNone(path, "A file of unknown origin is never used")
            self.assertIn("checksum is not recorded", why)
            with self.assertRaises(speakers.SpeakersError) as caught:
                speakers.download_model(self.folder, agreed=True, fetch=lambda *a, **k: self.fail("No download"))
            self.assertIn("not recorded", str(caught.exception))
        path, why = speakers.model_status(self.folder)
        self.assertIsNone(path, "With the real checksum recorded, a wrong file is still not used")
        self.assertIn("does not match its recorded checksum", why)
        self.assertIsNone(speakers.load_embedder(self.folder))
        with self.assertRaises(speakers.AgreementNeeded):
            speakers.download_model(self.folder, fetch=lambda *a, **k: self.fail("No download"))

        def wrong_fetch(_url, destination, _size, _sha, **_kwargs):
            Path(destination).write_bytes(b"a changed file")

        with self.assertRaisesRegex(speakers.SpeakersError, "did not match its recorded checksum"):
            speakers.download_model(self.folder, agreed=True, fetch=wrong_fetch)
        self.assertFalse(target.exists(), "A wrong download is removed")

    def test_the_recorded_model_is_pinned_and_the_real_file_verifies(self):
        entry = speakers.SPEAKER_MODELS[speakers.DEFAULT_MODEL]
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertGreater(entry["size"], 1_000_000)
        self.assertIn("/releases/download/speaker-recongition-models/", entry["url"], "A fixed release tag")
        doc = Path(__file__).resolve().parents[1] / "docs" / "research" / "speakers.md"
        self.assertIn(entry["sha256"], doc.read_text(encoding="utf-8"))
        real = Path(__file__).resolve().parents[1] / "test_media" / "models" / entry["file"]
        if not real.is_file():
            self.skipTest(f"test_media/models/{entry['file']} is not on this PC")
        from checksums import file_sha256
        self.assertEqual(real.stat().st_size, entry["size"])
        self.assertEqual(file_sha256(real), entry["sha256"])
        target = speakers.model_path(self.folder)
        target.parent.mkdir(parents=True)
        shutil.copyfile(real, target)
        self.assertEqual(speakers.model_status(self.folder), (target, ""))
        import onnx_runtime
        if not onnx_runtime.available():
            self.skipTest("ONNX Runtime is not installed")
        embedder = speakers.load_embedder(self.folder)
        self.assertIsInstance(embedder, speakers.ModelEmbedder)
        samples, _truth = recording(PLAN[:1])
        voice_print = embedder(samples[:RATE * 3 // 2])
        self.assertEqual(voice_print.shape, (512,), "CAM++ gives 512 numbers")
        self.assertTrue(np.isfinite(voice_print).all())

    def test_a_checked_model_gives_the_voice_prints_and_the_same_clustering(self):
        target = speakers.model_path(self.folder)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"pretend model bytes")
        from checksums import file_sha256
        entry = dict(speakers.SPEAKER_MODELS[speakers.DEFAULT_MODEL], sha256=file_sha256(target), size=19)

        class Input:
            name = "feats"

        class FakeSession:  # Stands in for ONNX Runtime: a "voice print" from how much each mel band moves.
            def get_inputs(self):
                return [Input()]

            def run(self, _outputs, feeds):
                features = feeds["feats"]
                self.shape = features.shape
                return [features[0].std(axis=0)[None, :]]

        session = FakeSession()
        import onnx_runtime
        with patch.dict(speakers.SPEAKER_MODELS, {speakers.DEFAULT_MODEL: entry}), \
                patch.object(onnx_runtime, "available", return_value=True), \
                patch.object(onnx_runtime, "session", return_value=session):
            embedder = speakers.load_embedder(self.folder)
        self.assertIsInstance(embedder, speakers.ModelEmbedder)
        samples, truth = recording(PLAN[:4])
        given = [(start, end) for start, end, _ in truth]
        found = speakers.diarize(samples, given, 2, embedder=embedder)
        self.assertEqual(session.shape[0], 1)
        self.assertEqual(session.shape[2], speakers.MODEL_MEL_BANDS, "80 log-mel bands")
        self.assertEqual([turn[2] for turn in found], [0, 1, 0, 1])

    def test_a_file_is_listened_to_once_then_read_from_the_cache(self):
        media = self.folder / "talk.wav"
        media.write_bytes(b"RIFF pretend")
        calls = []

        def fake(path, segments, n_speakers, **_kwargs):
            calls.append(path)
            return [(0, 2000, 0, 0.9), (2500, 5000, 1, 0.8)]
        cache = self.folder / "cache" / "speakers"
        with patch.object(speakers, "diarize", side_effect=fake):
            first = speakers.detect_file(media, cache_dir=cache)
            second = speakers.detect_file(media, cache_dir=cache)
            third = speakers.detect_file(media, 2, cache_dir=cache)
        self.assertEqual((first["cached"], second["cached"], third["cached"]), (False, True, False))
        self.assertEqual(second["turns"], first["turns"])
        self.assertEqual((first["count"], first["method"]), (2, "voice prints"))
        self.assertEqual(len(calls), 2, "The same file asked the same way is not listened to again")
        media.write_bytes(b"RIFF changed content")
        with patch.object(speakers, "diarize", side_effect=fake):
            self.assertFalse(speakers.detect_file(media, cache_dir=cache)["cached"], "New content, new result")

    def test_a_real_file_through_ffmpeg(self):
        import media_engine as engine
        try:
            engine.discover_tools()
        except Exception:  # noqa: BLE001
            self.skipTest("FFmpeg is not on this PC")
        samples, truth = recording(PLAN[:4])
        media = self.folder / "two voices.wav"
        with wave.open(str(media), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes((samples * 32767).astype("<i2").tobytes())
        result = speakers.detect_file(media, cache_dir=self.folder / "cache")
        self.assertEqual([turn[2] for turn in result["turns"]], [0, 1, 0, 1])
        for (start, end, _speaker, _confidence), (true_start, true_end, _) in zip(result["turns"], truth):
            self.assertLessEqual(abs(start - true_start), 300)
            self.assertLessEqual(abs(end - true_end), 300)


def _unit(vector):
    return vector / np.linalg.norm(vector)


class ModelRuleTests(unittest.TestCase):
    """The model's voice prints have their own rule for the automatic count (docs/research/speakers.md): a lower
    silhouette is enough, but no two groups may sound alike (their mean prints' cosine at most 0.50)."""

    def test_two_voices_with_a_low_silhouette_count_as_two_with_the_models_rule(self):
        rng = np.random.default_rng(7)
        first, second = _unit(rng.standard_normal(512)), _unit(rng.standard_normal(512))
        prints = np.stack([(first if i % 3 else second) + 0.06 * rng.standard_normal(512) for i in range(40)])
        labels, _confidence, score = speakers.cluster(prints)
        self.assertEqual(labels.max(), 0, "The built-in rule (silhouette 0.50) hears one speaker")
        self.assertLess(score, speakers.MIN_SILHOUETTE)
        labels, _confidence, score = speakers.cluster(prints, min_silhouette=speakers.MODEL_MIN_SILHOUETTE,
                                                      max_similarity=speakers.MODEL_MAX_SIMILARITY)
        self.assertEqual(labels.max(), 1, "The model's rule hears two")
        truth = np.array([0 if i % 3 else 1 for i in range(40)])
        self.assertTrue((labels == truth).all() or (labels == 1 - truth).all())
        self.assertLess(speakers.group_similarity(prints, labels), 0.1)

    def test_one_voice_in_two_moods_stays_one_speaker(self):
        rng = np.random.default_rng(7)
        voice_print, mood = _unit(rng.standard_normal(512)), _unit(rng.standard_normal(512))
        prints = np.stack([voice_print + (0.35 if i % 2 else -0.35) * mood + 0.04 * rng.standard_normal(512)
                           for i in range(40)])
        labels, _confidence, score = speakers.cluster(prints, min_silhouette=speakers.MODEL_MIN_SILHOUETTE)
        self.assertEqual(labels.max(), 1, "The silhouette alone would split it ...")
        self.assertGreaterEqual(score, speakers.MODEL_MIN_SILHOUETTE)
        self.assertGreater(speakers.group_similarity(prints, labels), speakers.MODEL_MAX_SIMILARITY)
        labels, _confidence, _score = speakers.cluster(prints, min_silhouette=speakers.MODEL_MIN_SILHOUETTE,
                                                       max_similarity=speakers.MODEL_MAX_SIMILARITY)
        self.assertEqual(labels.max(), 0, "... but its two halves sound alike: one speaker")
        self.assertEqual(speakers.cluster(prints, 2)[0].max(), 1, "A given count is still obeyed")

    def test_diarize_uses_the_embedders_rule(self):
        rng = np.random.default_rng(3)
        first, second = _unit(rng.standard_normal(64)), _unit(rng.standard_normal(64))
        samples, truth = recording(PLAN[:4])

        class Embedder:  # A "model" whose prints for the low voice and the high voice are noisy fixed points.
            def __init__(self, rule: bool):
                if rule:
                    self.min_silhouette = speakers.MODEL_MIN_SILHOUETTE
                    self.max_similarity = speakers.MODEL_MAX_SIMILARITY

            def __call__(self, window):
                spectrum = np.abs(np.fft.rfft(window))
                centre = (spectrum * np.fft.rfftfreq(len(window), 1 / RATE)).sum() / spectrum.sum()
                return (first if centre < 1400 else second) + 0.17 * rng.standard_normal(64)  # ~1000 / ~1800 Hz

        given = [(start, end) for start, end, _ in truth]
        self.assertEqual({turn[2] for turn in speakers.diarize(samples, given, embedder=Embedder(False))}, {0})
        found = speakers.diarize(samples, given, embedder=Embedder(True))
        self.assertEqual([turn[2] for turn in found], [0, 1, 0, 1])
        self.assertEqual((speakers.ModelEmbedder.min_silhouette, speakers.ModelEmbedder.max_similarity),
                         (speakers.MODEL_MIN_SILHOUETTE, speakers.MODEL_MAX_SIMILARITY))


GOLDEN = Path(__file__).resolve().parents[1] / "test_media" / "golden"


class RealModelCountTests(unittest.TestCase):
    """With the real CAM++ file (test_media/models) and the golden recordings: the automatic count is right on a
    two-man interview (the captions name each speaker) and one person speaking stays one speaker."""

    @classmethod
    def setUpClass(cls):
        entry = speakers.SPEAKER_MODELS[speakers.DEFAULT_MODEL]
        model = Path(__file__).resolve().parents[1] / "test_media" / "models" / entry["file"]
        if not model.is_file():
            raise unittest.SkipTest(f"test_media/models/{entry['file']} is not on this PC")
        import onnx_runtime
        if not onnx_runtime.available():
            raise unittest.SkipTest("ONNX Runtime is not installed")
        import media_engine as engine
        try:
            engine.discover_tools()
        except Exception:  # noqa: BLE001
            raise unittest.SkipTest("FFmpeg is not on this PC")
        cls.embedder = speakers.ModelEmbedder(onnx_runtime.session(model))

    def test_the_interview_has_two_speakers_found_automatically(self):
        media = GOLDEN / "conversation" / "nasa_ksc_beutel_interviews_dutton_450p.mp4"
        if not media.is_file():
            self.skipTest("The golden interview is not on this PC")
        import re
        truth, current = [], None
        for block in media.with_suffix(".vtt").read_text(encoding="utf-8").split("\n\n"):
            lines = [line for line in block.strip().splitlines() if line.strip()]
            for number, line in enumerate(lines):
                if "-->" not in line:
                    continue
                start, end = (sum(float(part) * 60 ** (2 - index) for index, part in
                                  enumerate(side.strip().split()[0].split(":"))) * 1000 for side in line.split("-->"))
                name = re.match(r"([A-Z][A-Z .]+):", " ".join(lines[number + 1:]))
                if name:
                    current = "B" if "BEUTEL" in name.group(1) else "D"
                if current and end > start:
                    truth.append((start, end, current))
        turns = speakers.diarize(media, embedder=self.embedder)
        self.assertEqual(len({turn[2] for turn in turns}), 2, "Two speakers without being told")
        grid = np.arange(0, truth[-1][1], 100)
        want = np.array([next((who for start, end, who in truth if start <= t < end), "") for t in grid])
        got = np.array([next((turn[2] for turn in turns if turn[0] <= t < turn[1]), -1) for t in grid])
        keep = (want != "") & (got >= 0)
        agreement = max(np.mean([mapping.get(int(g)) == w for g, w in zip(got[keep], want[keep])])
                        for mapping in ({0: "B", 1: "D"}, {0: "D", 1: "B"}))
        self.assertGreaterEqual(agreement, 0.9, "Measured 0.97 on 14 November 2026")

    def test_one_woman_talking_stays_one_speaker(self):
        media = GOLDEN / "talking_head" / "nasa_60_seconds_janet_lane_1080p.mp4"
        if not media.is_file():
            self.skipTest("The golden talking head is not on this PC")
        turns = speakers.diarize(media, embedder=self.embedder)
        self.assertEqual({turn[2] for turn in turns}, {0})


TURNS = [[0, 3000, 0, 0.9], [3000, 6000, 1, 0.8], [6000, 10000, 0, 0.9], [20000, 25000, 1, 0.8]]


def talk_project():
    editor = Editor(Project.new("Speakers"))
    editor.set_sequence_settings(width=1920, height=1080, fps=25)
    talk = editor.add_source(Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True,
                                    True, 1920, 1080, 25.0))
    first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
    second = editor.add_clip(talk, "v1", start_ms=10000, in_ms=20000, duration_ms=10000)
    return Editor(editor.project), talk, first, second


class CommandTests(unittest.TestCase):
    def test_detect_stores_turns_on_the_media_and_they_survive_saving(self):
        editor, talk, first, _second = talk_project()
        self.assertEqual(command_layer.run(editor, "speakers.detect", {"clip_id": first, "turns": TURNS}), 2)
        record = editor.project.source(talk).speakers
        self.assertEqual(record["names"], ["Speaker 1", "Speaker 2"])
        self.assertEqual(record["turns"][1], [3000, 6000, 1, 0.8])
        data = editor.project.to_dict()
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        self.assertGreaterEqual(SCHEMA_VERSION, 17, "Schema 17 introduced Source.speakers")
        self.assertEqual(Project.from_dict(data).source(talk).speakers, record)
        old = json.loads(json.dumps(data))
        old["schema_version"] = 16
        for source in old["sources"]:
            source.pop("speakers")
        self.assertEqual(Project.from_dict(old).source(talk).speakers, {}, "Older projects open without turns")
        bad = json.loads(json.dumps(data))
        bad["sources"][0]["speakers"]["turns"].append([5000, 4000, 0, 0.5])
        with self.assertRaises(ValueError):
            Project.from_dict(bad)
        editor.undo()
        self.assertEqual(editor.project.source(talk).speakers, {}, "One undo")
        with self.assertRaises(ValueError):
            editor.detect_speakers(first, turns=[[0, 1000, -1, 0.5]])

    def test_rename_and_select(self):
        editor, talk, first, _second = talk_project()
        editor.detect_speakers(first, turns=TURNS)
        command_layer.run(editor, "speakers.rename", {"clip_id": first, "speaker": 2, "name": "  Mufti   Sahib "})
        self.assertEqual(editor.project.source(talk).speakers["names"], ["Speaker 1", "Mufti Sahib"])
        with self.assertRaises(ValueError):
            editor.rename_speaker(first, 1, "Mufti Sahib")
        with self.assertRaises(ValueError):
            editor.rename_speaker(first, 3, "Nobody")
        editor.detect_speakers(first, turns=TURNS)
        self.assertEqual(editor.project.source(talk).speakers["names"][1], "Mufti Sahib", "Names stay on re-detect")
        # Speaker 2 speaks 3-6 s of the media (timeline 3-6 s) and 20-25 s (the second clip, timeline 10-15 s).
        self.assertEqual(command_layer.run(editor, "speakers.select", {"clip_id": first, "speaker": 2}),
                         [[3000, 6000], [10000, 15000]])
        self.assertEqual(editor.select_speaker(first, 1), [[0, 3000], [6000, 10000]])

    def test_remove_cuts_exactly_the_turns_in_one_undo(self):
        editor, talk, first, _second = talk_project()
        editor.detect_speakers(first, turns=TURNS)
        before = editor.project.to_dict()
        removed = command_layer.run(editor, "speakers.remove", {"clip_id": first, "speaker": 2})
        self.assertEqual(removed, 8000)
        pieces = sorted((clip.start_ms, clip.in_ms, clip.duration_ms) for clip in editor.project.clips)
        self.assertEqual(pieces, [(0, 0, 3000), (3000, 6000, 4000), (7000, 25000, 5000)],
                         "Only speaker 1's media is left, closed up")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before, "One undo puts every turn back")
        editor.redo()
        editor.undo()
        editor.set_source_protected_ranges(talk, [[3500, 4000]])
        with self.assertRaises(ValueError) as caught:
            editor.remove_speaker(first, 2)
        self.assertIn("protected", str(caught.exception))

    def test_captions_show_the_speakers(self):
        editor, talk, first, _second = talk_project()
        editor.detect_speakers(first, turns=TURNS)
        editor.rename_speaker(first, 2, "Guest")
        one = editor.add_caption(500, "Welcome to the show", 2000)
        two = editor.add_caption(3500, "Thank you", 2000)
        editor.retime_caption_words(first, two, [[3500, 3900], [3900, 4600]])
        text = lambda clip_id: editor.project.source(editor.project.clip(clip_id).source_id).graphic  # noqa: E731
        self.assertEqual(command_layer.run(editor, "speakers.label_captions", {"style": "names"}), 2)
        self.assertEqual((text(one).text, text(two).text), ("Speaker 1: Welcome to the show", "Guest: Thank you"))
        self.assertEqual(text(two).word_times, [[0, 0], [0, 400], [400, 1100]], "Word times stay with their words")
        from subtitles import speaker_of
        self.assertEqual(speaker_of(text(two).text), ("Guest", "Thank you"))
        editor.label_speaker_captions("plain")
        self.assertEqual((text(one).text, text(two).text), ("Welcome to the show", "Thank you"))
        self.assertEqual(text(two).word_times, [[0, 400], [400, 1100]])
        editor.label_speaker_captions("colors", ["#112233", "#445566"])
        self.assertEqual((text(one).color, text(two).color), ("#112233", "#445566"))
        with self.assertRaises(ValueError):
            editor.label_speaker_captions("colors", ["red"])
        self.assertEqual(speakers.speaker_colors({"colors": {"text": "#FAFAFA", "accent": "#ffd400"}})[:3],
                         ["#fafafa", "#ffd400", "#ffffff"])


class FollowSpeakersTests(unittest.TestCase):
    TURNS = [[0, 7500, 0, 0.9], [8000, 20000, 1, 0.9], [20500, 21500, 0, 0.8], [22000, 26000, 1, 0.9],
             [26500, 40500, 0, 0.9], [40000, 45000, 1, 0.6]]

    def showing(self, project, at):
        """The video tracks with an enabled clip at ``at``."""
        return {clip.track_id for clip in project.clips if clip.enabled and clip.start_ms <= at < clip.end_ms
                and project.track(clip.track_id).kind == "Video"}

    def test_cuts_at_turn_starts_with_the_minimum_shot_in_one_undo(self):
        editor, refs = podcast()
        editor.detect_speakers(refs["host_audio"], turns=self.TURNS)
        before = editor.project.to_dict()
        angles = {"1": refs["host_track"], "2": refs["guest_track"]}
        cuts = command_layer.run(editor, "multicam.follow_speakers", {
            "clip_id": refs["host_audio"], "angles": angles, "wide_track_id": refs["wide_track"],
            "min_shot_ms": 2000})
        # Cuts at the turn starts; the guest's turn at 22 s comes 1.5 s after the cut at 20.5 s, so it waits until
        # the host's shot has lasted 2 s (22.5 s); at 40 s the two overlap: the wide shot.
        self.assertEqual(cuts, [0, 8000, 20500, 22500, 26500, 40000])
        project = editor.project
        expected = {1000: refs["host_track"], 9000: refs["guest_track"], 21000: refs["host_track"],
                    22400: refs["host_track"], 23000: refs["guest_track"], 30000: refs["host_track"],
                    41000: refs["wide_track"]}
        for at, track in expected.items():
            self.assertEqual(self.showing(project, at), {track}, at)
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before, "One undo")
        self.assertEqual(speakers.follow_cuts([[0, 5000, 0, 1], [5000, 9000, 1, 1]], {0: "a", 1: "b"}, "", 0),
                         [(0, "a"), (5000, "b")])
        self.assertEqual(speakers.follow_cuts([[0, 1000, 0, 1], [1000, 1800, 1, 1], [1800, 5000, 0, 1]],
                                              {0: "a", 1: "b"}), [(0, "a")], "A turn over before 2 s: no cut")
        with self.assertRaises(ValueError):
            editor.follow_speakers(refs["host_audio"], {"3": refs["host_track"]})


class TranscriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def project(self):
        editor, talk, first, _second = talk_project()
        words = [[200, 600, "Welcome"], [600, 1000, "back."], [3200, 3600, "Thank"], [3600, 4000, "you."],
                 [6200, 6600, "So"], [6600, 7000, "tell"], [7000, 7400, "me."]]
        editor.set_source_transcript(talk, [[200, 7400, "Welcome back. Thank you. So tell me."]], words)
        editor.detect_speakers(first, turns=TURNS)
        editor.rename_speaker(first, 2, "Guest")
        return editor, first

    def test_paragraphs_follow_the_speaker_turns(self):
        from transcript_panel import build_transcript, caption_cues
        editor, _first = self.project()
        transcript = build_transcript(editor.project)
        paragraphs = [(paragraph.speaker, " ".join(token.text for token in transcript.tokens[paragraph.first:
                                                                                             paragraph.last]
                                                   if token.kind == "word"))
                      for paragraph in transcript.paragraphs]
        self.assertEqual(paragraphs, [("Speaker 1", "Welcome back."), ("Guest", "Thank you."),
                                      ("Speaker 1", "So tell me.")])
        cues = caption_cues(editor.project, [[0, 10000]])
        self.assertEqual([cue[2] for cue in cues], ["Welcome back.", "Thank you.", "So tell me."],
                         "One transcript line split at the speaker turns")

    def test_the_panel_renames_the_speaker_through_one_command(self):
        from transcript_panel import TranscriptPanel
        editor, first = self.project()
        panel = TranscriptPanel()
        self.addCleanup(panel.deleteLater)
        asked = []
        panel.commandRequested.connect(lambda command_id, args: asked.append((command_id, args)))
        panel.set_context(editor.project, 0, 25)
        self.assertFalse(panel.rename_speaker_button.isHidden())
        panel.select([next(index for index, token in enumerate(panel.tokens()) if token.text == "Thank")])
        self.assertTrue(panel.rename_speaker("Mufti Sahib"))
        self.assertEqual(asked, [("speakers.rename", {"clip_id": first, "speaker": 2, "name": "Mufti Sahib"})])
        command_layer.run(editor, asked[0][0], asked[0][1])
        panel.set_context(editor.project, 0, 25)
        self.assertEqual([paragraph.speaker for paragraph in panel.paragraphs()],
                         ["Speaker 1", "Mufti Sahib", "Speaker 1"])
        plain = Editor(Project.new("Plain"))
        panel.set_context(plain.project, 0, 25)
        self.assertTrue(panel.rename_speaker_button.isHidden(), "No detected speakers: no button")


if __name__ == "__main__":
    unittest.main()
