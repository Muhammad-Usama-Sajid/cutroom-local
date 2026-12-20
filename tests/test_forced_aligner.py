"""The forced aligner (forced_aligner.py; plan v2 Phase C "Forced aligner"): the DTW engine on a synthetic recording
(tone bursts as syllables with known times and a fake whisper word list with errors) within 60 ms; the CTC Viterbi
on a fake emission matrix (the exact path); the download flow (refused without agreement, checksum verified on a
fake file; every real file's checksum recorded); the command caption.retime_words on the basic fixture. No
network; the real default model's files are checked only when test_media/models/aligner/ holds them."""

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")

import numpy as np

import command_catalog
import command_layer
from command_fixtures import basic
import forced_aligner as fa
from project import clone_data

command_catalog.install_commands()

RATE = 16000
BURST_MS, INNER_GAP_MS, WORD_GAP_MS = 120, 60, 220
# A greeting in six words, with the syllables each one is spoken in.
WORDS = ["salam", "alaikum", "bhai", "kaise", "ho", "aap"]
SYLLABLES = [2, 3, 1, 2, 1, 1]


def synthetic_recording(start_ms: int = 300):
    """(samples at 16 kHz, the known [start, end] of each word, every burst): each syllable a 120 ms harmonic burst,
    60 ms apart inside a word, 220 ms between words, over a faint noise floor (about -60 dBFS)."""
    rng = np.random.default_rng(7)
    truth, bursts, cursor = [], [], start_ms
    for count in SYLLABLES:
        first = cursor
        for syllable in range(count):
            bursts.append([cursor, cursor + BURST_MS])
            cursor += BURST_MS + (INNER_GAP_MS if syllable + 1 < count else 0)
        truth.append([first, cursor])
        cursor += WORD_GAP_MS
    total = cursor + 300
    samples = rng.normal(0, 0.001, int(total * RATE / 1000))
    t = np.arange(int(BURST_MS * RATE / 1000)) / RATE
    tone = sum(np.sin(2 * math.pi * 180 * k * t) / k for k in range(1, 5)) * 0.25
    for first, last in bursts:
        begin = int(first * RATE / 1000)
        samples[begin:begin + len(tone)] += tone
    return samples, truth, bursts


class DtwEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.samples, cls.truth, cls.bursts = synthetic_recording()
        cls.levels = fa.levels_of_samples(cls.samples)
        cls.end = len(cls.samples) * 1000 // RATE

    def assertWithin(self, times, truth, tolerance_ms=60):
        for word, got, want in zip(WORDS, times, truth):
            with self.subTest(word=word):
                self.assertLessEqual(abs(got[0] - want[0]), tolerance_ms, (got, want))
                self.assertLessEqual(abs(got[1] - want[1]), tolerance_ms, (got, want))

    def test_the_syllable_bursts_are_found_from_the_level(self):
        from transcription import quiet_level
        quiet = quiet_level(self.levels)
        found = fa.syllable_bursts(self.levels, fa.FRAME_MS, 0, self.end, quiet=quiet)
        self.assertEqual(len(found), len(self.bursts))
        for got, want in zip(found, self.bursts):
            self.assertLessEqual(abs(got[0] - want[0]), 20)
            self.assertLessEqual(abs(got[1] - want[1]), 20)

    def test_whisper_errors_a_missed_word_a_misspelling_an_extra_word(self):
        heard = [[300, 600, "Salaam"], [820, 1300, "alaikum"], [1500, 1650, "bhaai"],  # "kaise" was not heard.
                 [2200, 2300, "umm"], [2390, 2490, "ho"], [2720, 2840, "app"]]
        times = fa.align_text(WORDS, heard, start_ms=0, end_ms=self.end, levels=self.levels)
        self.assertWithin(times, self.truth)
        self.assertEqual(times[0], [300, 600], "A word whisper heard keeps whisper's own time")
        self.assertEqual(times[3], self.truth[3], "The missed word took its two bursts of sound exactly")

    def test_two_words_whisper_heard_as_one_are_split_by_the_sound(self):
        heard = [[300, 1300, "salamalaikum"], [1520, 1640, "bhai"], [1860, 2160, "kaise"], [2380, 2500, "ho"],
                 [2720, 2840, "aap"]]
        times = fa.align_text(WORDS, heard, start_ms=0, end_ms=self.end, levels=self.levels)
        self.assertWithin(times, self.truth)
        self.assertEqual(times[:2], self.truth[:2])

    def test_without_a_transcript_the_sound_alone_times_the_words(self):
        times = fa.align_text(WORDS, [], start_ms=0, end_ms=self.end, levels=self.levels)
        self.assertWithin(times, self.truth)

    def test_without_sound_or_transcript_the_words_share_the_range_by_letters_in_order(self):
        times = fa.align_text(WORDS, [], start_ms=1000, end_ms=4000)
        self.assertEqual(len(times), len(WORDS))
        self.assertEqual((times[0][0], times[-1][1]), (1000, 4000))
        for earlier, later in zip(times, times[1:]):
            self.assertLessEqual(earlier[1], later[0])
        self.assertGreater(times[1][1] - times[1][0], times[4][1] - times[4][0], "A longer word takes longer")

    def test_a_word_heard_as_two_takes_both_heard_words(self):
        heard = [[300, 600, "salam"], [820, 1000, "alai"], [1000, 1300, "kum"], [1520, 1640, "bhai"],
                 [1860, 2160, "kaise"], [2380, 2500, "ho"], [2720, 2840, "aap"]]
        times = fa.align_text(WORDS, heard, start_ms=0, end_ms=self.end)
        self.assertEqual(times[1], [820, 1300])

    def test_urdu_words_match_across_spelling_variants(self):
        words = ["یہ", "اردو", "میں", "ہے"]
        # Arabic yeh for Urdu yeh, a mark, a different heh: the folded forms match.
        heard = [[100, 300, "يه"], [350, 700, "اُردو"], [750, 900, "مين"], [950, 1100, "ھے"]]
        times = fa.align_text(words, heard, start_ms=0, end_ms=1500)
        self.assertEqual(times, [[100, 300], [350, 700], [750, 900], [950, 1100]])

    def test_the_times_never_run_backwards_and_stay_inside_the_range(self):
        heard = [[900, 1200, "bhai"], [300, 600, "salam"], [5000, 6000, "aap"]]  # Contradicting times.
        times = fa.align_text(WORDS, heard, start_ms=200, end_ms=3200, levels=self.levels)
        previous = 200
        for start, end in times:
            self.assertGreaterEqual(start, previous)
            self.assertGreaterEqual(end, start)
            self.assertLessEqual(end, 3200)
            previous = start

    def test_align_pairs_warps_both_ways(self):
        pairs = fa.align_pairs(["a", "bc", "d"], ["a", "b", "c", "d"])
        self.assertIn((1, 2, "one_to_two"), pairs)
        pairs = fa.align_pairs(["ab", "cd", "ef"], ["abcd", "ef"])
        self.assertIn((1, 0, "two_to_one"), pairs)
        self.assertEqual(fa.align_pairs([], ["a"]), [])

    def test_syllable_estimates(self):
        self.assertEqual([fa.syllables(word) for word in WORDS], SYLLABLES)
        self.assertEqual(fa.syllables("-"), 0)
        self.assertEqual(fa.syllables("नमस्ते"), 3)
        self.assertGreaterEqual(fa.syllables("السلام"), 2)

    def test_a_long_script_aligns_in_reasonable_time(self):
        import time
        words = [f"w{index}" for index in range(1500)]
        heard = [[index * 300, index * 300 + 250, f"w{index}"] for index in range(1500) if index % 7]
        started = time.perf_counter()
        times = fa.align_text(words, heard, start_ms=0, end_ms=1500 * 300)
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual(times[8], [2400, 2650])
        self.assertEqual(times[7], [2050, 2400], "The unheard word w7 fills the gap between its neighbours")
        repeated = ["the"] * 400 + ["end"]  # No unique words: the banded alignment alone, still quick.
        started = time.perf_counter()
        heard = [[k * 300, k * 300 + 200, "the"] for k in range(390)] + [[120000, 120300, "end"]]
        times = fa.align_text(repeated, heard, start_ms=0, end_ms=121000)
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual(times[-1], [120000, 120300])


class CtcEngineTests(unittest.TestCase):
    TOKENS = ["<blk>", "a", "b", "c", "|"]

    def matrix(self, path, vocabulary=5):
        """Log-probabilities where the token on ``path`` has 0.9 at each frame and the others share 0.1."""
        out = np.full((len(path), vocabulary), math.log(0.1 / (vocabulary - 1)))
        for frame, token in enumerate(path):
            out[frame, token] = math.log(0.9)
        return out

    def test_the_viterbi_path_is_exact(self):
        path = [0, 1, 1, 0, 2, 4, 0, 3, 3, 0, 0, 0]
        spans = fa.viterbi(self.matrix(path), [1, 2, 4, 3], 0)
        self.assertEqual(spans, [(1, 3), (4, 5), (5, 6), (7, 9)])

    def test_two_equal_tokens_need_a_blank_between_them(self):
        spans = fa.viterbi(self.matrix([1, 0, 1, 0, 0]), [1, 1], 0)
        self.assertEqual(spans, [(0, 1), (2, 3)])
        with self.assertRaisesRegex(fa.AlignerError, "too short"):
            fa.viterbi(self.matrix([1, 1]), [1, 1], 0)

    def test_word_times_from_the_fake_model(self):
        path = [0, 1, 1, 0, 2, 4, 0, 3, 3, 0, 0, 0]
        model = fa.FakeCtcModel(self.matrix(path), self.TOKENS, blank=0, separator="|")
        samples = np.zeros(len(path) * 320, dtype=np.float32)  # 20 ms a frame.
        self.assertEqual(fa.ctc_align(model, samples, ["ab", "c"]), [[20, 100], [140, 180]])
        self.assertEqual(fa.ctc_align(model, samples, ["ab", "c"], offset_ms=5000), [[5020, 5100], [5140, 5180]])

    def test_tokenize_falls_back_to_case_and_marks_and_skips_unknown_letters(self):
        ids, owners = fa.tokenize(["Ab", "x", "á"], self.TOKENS, "|")
        self.assertEqual((ids, owners), ([1, 2, 4, 4, 1], [0, 0, -1, -1, 2]))
        self.assertEqual(fa.tokenize(["ab"], self.TOKENS, None), ([1, 2], [0, 0]))

    def test_refinement_runs_window_by_window_and_keeps_rough_times_where_it_fails(self):
        path = [0, 1, 1, 0, 2, 4, 0, 3, 3, 0, 0, 0]
        model = fa.FakeCtcModel(self.matrix(path), self.TOKENS, blank=0, separator="|")
        decoded = []

        def decode(start, end):
            decoded.append((start, end))
            return np.zeros(len(path) * 320, dtype=np.float32)
        rough = [[1000, 1200], [1300, 1500]]
        exact = fa.refine_with_ctc(model, ["ab", "c"], rough, decode)
        self.assertEqual(decoded, [(700, 1800)])
        self.assertEqual(exact, [[720, 800], [840, 880]])
        rough = [[1000, 1200], [1300, 1500], [50000, 50200]]  # The third word is a window of its own.
        exact = fa.refine_with_ctc(model, ["ab", "c", "zzz"], rough, decode)
        self.assertEqual(exact[2], [50000, 50200], "No tokens for zzz: its rough time stays")

    def test_windows_cut_at_a_pause_else_fill_up(self):
        times = [[k * 1000, k * 1000 + 500] for k in range(50)]
        self.assertEqual(fa._windows(times, limit_ms=25000), [(0, 25), (25, 50)], "Even gaps: windows fill up")
        times = [[k * 1000 + (4000 if k >= 30 else 0), k * 1000 + 500 + (4000 if k >= 30 else 0)] for k in range(50)]
        windows = fa._windows(times, limit_ms=25000)
        self.assertIn((25, 30), windows, "The 4.5 s pause before word 30 cuts the window there")
        self.assertEqual(sum(last - first for first, last in windows), 50)

    def test_read_tokens_both_formats(self):
        with tempfile.TemporaryDirectory() as folder:
            text = Path(folder) / "tokens.txt"
            text.write_text("<s> 0\n<pad> 1\n  2\na 3\n", encoding="utf-8")
            self.assertEqual(fa.read_tokens(text), ["<s>", "<pad>", " ", "a"])
            vocab = Path(folder) / "vocab.json"
            vocab.write_text(json.dumps({"<pad>": 0, "|": 4, "a": 1}), encoding="utf-8")
            self.assertEqual(fa.read_tokens(vocab), ["<pad>", "a", "", "", "|"])


FAKE_MODEL = b"not a real model, only bytes for the checksum test" * 100
FAKE_TOKENS = "<s> 0\n<pad> 1\n  2\na 3\nb 4\n"


class DownloadFlowTests(unittest.TestCase):
    def setUp(self):
        self.entry = {
            "title": "Fake aligner", "licence": "Apache-2.0", "size_mb": 1, "languages": "test",
            "source": "the test", "repo": "test/fake", "revision": "main",
            "files": {"model.int8.onnx": {"size": len(FAKE_MODEL), "sha256": hashlib.sha256(FAKE_MODEL).hexdigest()},
                      "tokens.txt": {"size": len(FAKE_TOKENS.encode("utf-8")), "sha256": "", "lines": 5}},
            "model": "model.int8.onnx", "tokens": "tokens.txt", "blank": 0, "separator": " ", "normalize": True}
        self.patcher = patch.dict(fa.CTC_MODELS, {"fake": self.entry})
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.fetched = []

    def fetch(self, payloads):
        def fetch(url, target, size, sha256, progress, cancel_event):
            self.fetched.append((url, sha256))
            Path(target).write_bytes(payloads[Path(target).name])
            if progress:
                progress(size, size)
            return target
        return fetch

    def test_nothing_is_downloaded_without_the_owners_agreement(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(fa.AgreementNeeded) as caught:
                fa.download_model("fake", folder, fetch=self.fetch({}))
            self.assertIn("Download it now?", str(caught.exception))
            self.assertEqual(self.fetched, [])
            self.assertFalse(any(Path(folder).rglob("*")), "Nothing written")
            with self.assertRaises(fa.AgreementNeeded):
                fa.download_model("fake", folder, agreed="yes", fetch=self.fetch({}))  # Only True agrees.
            self.assertIsNone(fa.installed_model(folder))
            self.assertIsNone(fa.load_model(folder))

    def test_a_wrong_checksum_is_removed_and_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            bad = {"model.int8.onnx": FAKE_MODEL[:-1] + b"X", "tokens.txt": FAKE_TOKENS.encode("utf-8")}
            with self.assertRaisesRegex(fa.AlignerError, "SHA-256"):
                fa.download_model("fake", folder, agreed=True, fetch=self.fetch(bad))
            self.assertFalse((fa.model_dir(folder, "fake") / "model.int8.onnx").exists(), "Removed")
            self.assertFalse((fa.model_dir(folder, "fake") / "install.json").exists())
            self.assertIsNone(fa.installed_model(folder, "fake"))
            short = {"model.int8.onnx": FAKE_MODEL[:-10], "tokens.txt": FAKE_TOKENS.encode("utf-8")}
            with self.assertRaisesRegex(fa.AlignerError, "bytes"):
                fa.download_model("fake", folder, agreed=True, fetch=self.fetch(short))
            lines = {"model.int8.onnx": FAKE_MODEL, "tokens.txt": FAKE_TOKENS.replace("\n", " ", 1).encode("utf-8")}
            with self.assertRaisesRegex(fa.AlignerError, "lines"):
                fa.download_model("fake", folder, agreed=True, fetch=self.fetch(lines))

    def test_a_checked_download_is_recorded_and_found(self):
        with tempfile.TemporaryDirectory() as folder:
            good = {"model.int8.onnx": FAKE_MODEL, "tokens.txt": FAKE_TOKENS.encode("utf-8")}
            seen = []
            record = fa.download_model("fake", folder, agreed=True, fetch=self.fetch(good),
                                       progress=lambda name, done, total: seen.append(name))
            self.assertEqual([url for url, _sha in self.fetched],
                             ["https://huggingface.co/test/fake/resolve/main/model.int8.onnx",
                              "https://huggingface.co/test/fake/resolve/main/tokens.txt"])
            self.assertEqual(seen, ["model.int8.onnx", "tokens.txt"])
            self.assertEqual(record["sha256"]["model.int8.onnx"], hashlib.sha256(FAKE_MODEL).hexdigest())
            self.assertEqual(record["licence"], "Apache-2.0")
            self.assertEqual(fa.installed_model(folder)["key"], "fake")
            self.assertEqual(fa.read_tokens(fa.installed_model(folder)["tokens_path"]), ["<s>", "<pad>", " ", "a", "b"])
            fetched = len(self.fetched)
            fa.download_model("fake", folder, agreed=True, fetch=self.fetch(good))
            self.assertEqual(len(self.fetched), fetched, "Checked files are not fetched again")
            self.assertIsNone(fa.load_model(folder), "Bytes that are not an ONNX model never load: DTW works alone")

    def test_the_real_entries_are_pinned(self):
        for key, entry in fa.CTC_MODELS.items():
            if key == "fake":
                continue
            with self.subTest(model=key):
                self.assertEqual(len(entry["files"][entry["model"]]["sha256"]), 64)
                self.assertGreater(entry["files"][entry["model"]]["size"], 100_000_000)
                self.assertIn(entry["licence"], ("Apache-2.0", "MIT"))
                self.assertIn(entry["size_mb"], range(300, 400))
                self.assertIn(" MB", fa.agreement_text(key))
                self.assertIn(entry["licence"], fa.agreement_text(key))
                self.assertTrue(fa.file_url(key, entry["model"]).startswith("https://huggingface.co/"))
        self.assertEqual(fa.DEFAULT_MODEL, "omnilingual-300m-int8")

    def test_every_real_file_has_a_recorded_checksum_and_a_changed_token_table_is_refused(self):
        doc = (Path(__file__).resolve().parents[1] / "docs" / "research" / "forced-aligner.md").read_text(
            encoding="utf-8")
        for key, entry in fa.CTC_MODELS.items():
            if key == "fake":
                continue
            self.assertRegex(entry["revision"], r"^[0-9a-f]{40}$", "A fixed revision, never main")
            for name, spec in entry["files"].items():
                with self.subTest(model=key, file=name):
                    self.assertRegex(spec["sha256"], r"^[0-9a-f]{64}$")
                    self.assertIn(spec["sha256"], doc, "The doc records the same checksum")
        spec = fa.CTC_MODELS[fa.DEFAULT_MODEL]["files"]["tokens.txt"]
        with tempfile.TemporaryDirectory() as folder:
            changed = Path(folder) / "tokens.txt"
            changed.write_bytes(b"x\n" * (spec["size"] // 2) + b"x" * (spec["size"] % 2))  # The right size only.
            with self.assertRaisesRegex(fa.AlignerError, "SHA-256"):
                fa._check_file(changed, spec)
            self.assertFalse(changed.exists(), "A changed file is removed")

    def test_the_real_default_model_files_match_their_checksums(self):
        entry = fa.CTC_MODELS[fa.DEFAULT_MODEL]
        real = Path(__file__).resolve().parents[1] / "test_media" / "models" / "aligner" / fa.DEFAULT_MODEL
        if not all((real / name).is_file() for name in entry["files"]):
            self.skipTest(f"test_media/models/aligner/{fa.DEFAULT_MODEL}/ does not hold the model's files")
        with tempfile.TemporaryDirectory() as folder:
            for name, spec in entry["files"].items():
                with self.subTest(file=name):
                    target = Path(folder) / name
                    try:
                        os.link(real / name, target)  # No copy of 350 MB: the same file.
                    except OSError:
                        shutil.copyfile(real / name, target)
                    self.assertEqual(fa._check_file(target, spec), spec["sha256"])
            self.assertEqual(len(fa.read_tokens(Path(folder) / entry["tokens"])), 9812)


class CommandTests(unittest.TestCase):
    WORDS = [[1000, 1400, "Welcome"], [1500, 1650, "to"], [1700, 1850, "the"], [1900, 2500, "show"]]

    def setUp(self):
        self.editor, self.refs = basic()
        self.editor.set_source_transcript(self.refs["talk"], [[1000, 4000, "Welcome to the show"]], self.WORDS)
        self.caption = self.editor.add_caption(1000, "Welcome to the show", 3000)

    def word_times(self):
        clip = self.editor.project.clip(self.caption)
        return self.editor.project.source(clip.source_id).graphic.word_times

    def test_the_caption_takes_whispers_times_in_its_own_graphic_time_one_undo(self):
        before = clone_data(self.editor.project)
        result = self.editor.retime_caption_words(self.refs["v1a"], self.caption)
        self.assertEqual(result, [[0, 400], [500, 650], [700, 850], [900, 1500]])
        self.assertEqual(self.word_times(), result)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before.to_dict())
        self.editor.redo()
        self.assertEqual(self.word_times(), result)

    def test_measured_words_in_media_time_are_taken_as_given_and_clipped(self):
        words = [[1100, 1300], [1300, 1600], [1600, 1900], [1900, 9000]]
        result = self.editor.retime_caption_words(self.refs["v1a"], self.caption, words)
        self.assertEqual(result, [[100, 300], [300, 600], [600, 900], [900, 3000]])
        with self.assertRaisesRegex(ValueError, "4 words"):
            self.editor.retime_caption_words(self.refs["v1a"], self.caption, words[:3])
        with self.assertRaisesRegex(ValueError, "media time"):
            self.editor.retime_caption_words(self.refs["v1a"], self.caption, [[1, 2], [3, 4], [5, "6"], [7, 8]])

    def test_a_moved_clip_maps_the_times(self):
        self.editor.move_clip(self.refs["v1a"], 30000)  # The talk's 0-10 s now plays at 30-40 s.
        self.editor.move_clip(self.caption, 31000)
        result = self.editor.retime_caption_words(self.refs["v1a"], self.caption)
        self.assertEqual(result, [[0, 400], [500, 650], [700, 850], [900, 1500]])

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "Choose a caption"):
            self.editor.retime_caption_words(self.refs["v1a"], self.refs["title"])
        with self.assertRaisesRegex(ValueError, "recording"):
            self.editor.retime_caption_words(self.refs["title"], self.caption)
        with self.assertRaisesRegex(ValueError, "not over this clip"):
            self.editor.retime_caption_words(self.refs["v1b"], self.caption)
        self.editor.set_source_transcript(self.refs["talk"], [[1000, 4000, "Welcome to the show"]])
        with self.assertRaisesRegex(ValueError, "no transcript with word times"):
            self.editor.retime_caption_words(self.refs["v1a"], self.caption)

    def test_the_command_is_registered_with_its_example(self):
        spec = command_layer.get("caption.retime_words")
        self.assertEqual(spec.method, "retime_caption_words")
        self.assertIn("captions", spec.goals)
        from command_fixtures import prepare
        editor, args = prepare(spec)
        result = getattr(editor, spec.method)(**args)
        self.assertEqual(len(result), 4)
        record = command_layer.run(self.editor, "caption.retime_words",
                                   {"clip_id": self.refs["v1a"], "caption_id": self.caption}, source_name="ui")
        self.assertEqual(len(record), 4)


class TimelineHelperTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()

    @property
    def project(self):
        return self.editor.project  # The editor replaces its project on every change.

    def test_recording_under_a_caption_prefers_a_transcribed_clip(self):
        caption_id = self.editor.add_caption(2000, "Hello", 1000)
        caption = self.project.clip(caption_id)
        found = fa.recording_under(self.project, caption)
        self.assertIsNotNone(found)
        self.assertIn(found.id, (self.refs["v1a"], self.refs["a1clip"]))
        self.editor.set_source_transcript(self.refs["music"], [[0, 5000, "la la"]], [[0, 500, "la"], [600, 900, "la"]])
        self.assertEqual(fa.recording_under(self.project, self.project.clip(caption_id)).id, self.refs["a1clip"])
        far_id = self.editor.add_caption(50000, "Nothing here", 1000)
        self.assertIsNone(fa.recording_under(self.project, self.project.clip(far_id)))

    def test_media_range_and_timeline_time_follow_in_point_and_speed(self):
        clip = self.project.clip(self.refs["v1b"])  # start 10 000, in 20 000, 10 s
        self.assertEqual(fa.media_range(clip, 11000, 12000), (21000, 22000))
        self.assertEqual(fa.media_range(clip, 5000, 12000), (20000, 22000))
        self.assertEqual(fa.timeline_time(clip, 21000), 11000)

    def test_script_cues_keep_the_lines_and_cut_long_ones_between_words(self):
        clip = self.project.clip(self.refs["v1a"])
        lines = fa.script_lines("First line here\n\nA second line that is quite a bit longer than forty two chars\n")
        self.assertEqual([len(line) for line in lines], [3, 13])
        times, cursor = [], 1000
        for line in lines:
            for _word in line:
                times.append([cursor, cursor + 300])
                cursor += 400
        cues = fa.script_cues(lines, times, clip, 30)
        self.assertEqual(cues[0][2], "First line here")
        self.assertEqual(cues[0][3][0][2], "First")
        self.assertTrue(all(len(cue[2]) <= 42 for cue in cues))
        self.assertEqual(" ".join(cue[2] for cue in cues[1:]), " ".join(lines[1]))
        for earlier, later in zip(cues, cues[1:]):
            self.assertLess(earlier[1], later[0])
        self.assertEqual(len(cues[0][3]), 3)
        from motion_templates import default_caption
        created = self.editor.insert_caption_template(default_caption(self.project), cues)
        self.assertEqual(len(created), len(cues))
        first = self.project.source(self.project.clip(created[0]).source_id).graphic
        self.assertEqual(len(first.word_times), 3)


if __name__ == "__main__":
    unittest.main()
