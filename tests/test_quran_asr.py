"""The second ear for recitation (quran_asr.py, quran_match.second_opinion; wave 2 H2).

Most checks use a made-up emission matrix (no model): the tokenizer, Tanzil's text in the model's spelling, greedy
decoding, forced alignment of the verified words, the pins and the agreement rule (agree -> certain; disagree ->
Possible). One test runs the real model on a real recitation when both are on this PC (the model folder from
CUTROOM_QURAN_ASR_MODEL or test_media/models/quran_asr); it is skipped with the reason otherwise."""

from dataclasses import replace
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

import quran_asr
import quran_match
import quran_text
from quran_match import Match, second_opinion

QURAN = quran_text.load()
ROOT = Path(__file__).resolve().parent.parent
RECITATION = ROOT / "test_media" / "golden" / "quran_islamic" / "commons_al_fatiha_murattal_aaqib_azeez_cc0.mp3"


def real_model_folder() -> Path | None:
    for candidate in (os.environ.get("CUTROOM_QURAN_ASR_MODEL"), ROOT / "test_media" / "models" / "quran_asr"):
        if candidate and all((Path(candidate) / name).is_file() for name in quran_asr.FILES):
            return Path(candidate)
    return None


# ----------------------------------------------------------------------------- a made-up model
def char_vocab(texts) -> list[str]:
    """<unk>, the word start, every character of the texts, and the blank last."""
    characters = sorted({character for text in texts for character in text if not character.isspace()})
    return ["<unk>", "▁", *characters, "<blank>"]


def emission(vocab: list[str], words: list[str], *, frames_per_token: int = 2, gap: int = 1, lead: int = 3,
             sure: float = 0.9):
    """Log probabilities that spell ``words`` (each "▁" + its characters), each token for ``frames_per_token``
    frames with ``gap`` blank frames after it, ``lead`` blank frames first and last."""
    tokenizer = quran_asr.Tokenizer(vocab)
    blank = len(vocab) - 1
    sequence = [blank] * lead
    for word in words:
        for token in tokenizer.encode_word(word):
            sequence += [token] * frames_per_token + [blank] * gap
    sequence += [blank] * lead
    rest = (1.0 - sure) / (len(vocab) - 1)
    matrix = np.full((len(sequence), len(vocab)), np.log(rest), dtype=np.float32)
    for frame, token in enumerate(sequence):
        matrix[frame, token] = np.log(sure)
    return matrix


def heard_from(matrix, vocab, *, frame_ms: float = 80.0, offset_ms: int = 0):
    ear = quran_asr.FakeEar(matrix, vocab)
    samples = np.zeros(int(len(matrix) * frame_ms * 16), dtype=np.float32)
    return ear, quran_asr.listen(ear, samples, offset_ms=offset_ms)


def verse_words(keys):
    return [word for sura, verse in keys for word in QURAN.verse(sura, verse).split(" ") if quran_match.fold_word(word)]


def make(sura, first, last, start, end, *, certain=True, confidence=0.9, partial=False, ambiguous=False, reason=""):
    return Match(sura, first, last, start, end, confidence, certain, partial, ambiguous=ambiguous, reason=reason)


# ----------------------------------------------------------------------------- the tokenizer
class TokenizerTests(unittest.TestCase):
    def test_bpe_merges_the_best_scored_pair_first(self):
        vocab = ["<unk>", "▁", "a", "b", "c", "▁a", "bc", "▁abc", "<blank>"]
        scores = {"▁a": -1.0, "bc": -2.0, "▁abc": -3.0}
        tokenizer = quran_asr.Tokenizer(vocab, scores, "bpe")
        self.assertEqual([vocab[i] for i in tokenizer.encode_word("abc")], ["▁abc"])
        self.assertEqual([vocab[i] for i in tokenizer.encode_word("cab")], ["▁", "c", "a", "b"])
        self.assertEqual(tokenizer.encode_word("xyz"), [], "letters the model has no token for are left out")

    def test_unigram_takes_the_best_scored_segmentation(self):
        vocab = ["<unk>", "▁", "a", "b", "▁ab", "▁a", "<blank>"]
        tokenizer = quran_asr.Tokenizer(vocab, {"▁ab": -1.0, "▁a": -1.0, "b": -1.0, "▁": -3.0, "a": -3.0},
                                        "unigram")
        self.assertEqual([vocab[i] for i in tokenizer.encode_word("ab")], ["▁ab"])

    def test_a_sentencepiece_model_file_is_read_without_the_package(self):
        def field(number, wire, payload):
            key = bytes([number << 3 | wire])
            return key + (bytes([len(payload)]) + payload if wire == 2 else payload)
        pieces = b""
        for piece, score in (("<unk>", 0.0), ("▁ال", -1.5), ("ه", -2.0)):
            body = field(1, 2, piece.encode("utf-8")) + field(2, 5, struct.pack("<f", score)) + field(3, 0, b"\x01")
            pieces += field(1, 2, body)
        data = pieces + field(2, 2, field(3, 0, b"\x02"))
        read, kind = quran_asr.read_sentencepiece(data)
        self.assertEqual(kind, "bpe")
        self.assertEqual([piece for piece, _s, _t in read], ["<unk>", "▁ال", "ه"])
        self.assertAlmostEqual(read[1][1], -1.5)


class SpellingTests(unittest.TestCase):
    def test_the_uthmani_text_becomes_todays_spelling_for_the_model(self):
        cases = {
            "ٱلرَّحْمَـٰنِ": "الرَّحْمَنِ",  # the superscript alef stays unwritten in al-Rahman
            "ٱلْعَـٰلَمِينَ": "الْعَالَمِينَ",     # ... and becomes an alef elsewhere
            "ٱلصَّلَوٰةَ": "الصَّلَاةَ",           # the waw that only seats it becomes alef
            "ذَٰلِكَ": "ذَلِكَ",
            "فِى": "فِي",                          # a ya written as alef maqsura
            "عَلَىٰ": "عَلَى",
            "بِهِۦ": "بِهِ",                        # the small waw of a long vowel
        }
        for uthmani, today in cases.items():
            self.assertEqual(quran_asr.model_word(uthmani), today, uthmani)
        self.assertEqual(quran_asr.model_word("ۛ"), "", "a pause mark has no letters")
        self.assertEqual(quran_asr.bare_word("ٱلْحَمْدُ"), "الحمد")


# ----------------------------------------------------------------------------- decoding and alignment (no model)
class EmissionTests(unittest.TestCase):
    def test_greedy_decoding_gives_words_with_their_times(self):
        words = ["بسم", "الله"]
        vocab = char_vocab(words)
        matrix = emission(vocab, words)
        _ear, heard = heard_from(matrix, vocab, offset_ms=1000)
        self.assertEqual([item[2] for item in heard.words], words)
        first, second = heard.words
        self.assertEqual(first[0], 1000 + 3 * 80, "the first word starts after the three blank frames")
        self.assertLessEqual(first[1], second[0])
        self.assertGreater(first[3], 0.85)
        self.assertEqual(heard.cues[0][:2], first[:2])

    def test_verified_words_are_force_aligned_to_the_frames(self):
        keys = [(1, 2)]
        verified = verse_words(keys)
        spoken = [quran_asr.model_word(word) for word in verified]
        vocab = char_vocab(spoken)
        ear, heard = heard_from(emission(vocab, spoken), vocab)
        times, fit = quran_asr.align_words(heard, ear, verified, 0, int(heard.frame_start[-1]) + 80)
        self.assertEqual([item[2] for item in times], verified)
        self.assertGreater(fit, 0.8)
        greedy = [item[:2] for item in heard.words]
        for (start, end, _word), (g_start, g_end) in zip(times, greedy):
            self.assertLessEqual(abs(start - g_start), 80)
            self.assertLessEqual(abs(end - g_end), 80)
        self.assertEqual(times, sorted(times))

    def test_the_wrong_words_fit_the_frames_badly(self):
        spoken = [quran_asr.model_word(word) for word in verse_words([(1, 2)])]
        other = verse_words([(112, 1)])
        vocab = char_vocab(spoken + [quran_asr.model_word(word) for word in other])
        ear, heard = heard_from(emission(vocab, spoken), vocab)
        _times, right = quran_asr.align_words(heard, ear, verse_words([(1, 2)]), 0, 10000)
        _times, wrong = quran_asr.align_words(heard, ear, other, 0, 10000)
        self.assertLess(wrong, quran_asr.STRONG_ALIGN)
        self.assertGreater(right, quran_asr.STRONG_ALIGN)

    def test_long_sound_is_cut_at_a_quiet_point_into_chunks(self):
        rate = quran_asr.RATE
        rng = np.random.default_rng(1)
        samples = (rng.standard_normal(rate * 50) * 0.3).astype(np.float32)
        quiet = slice(int(rate * 22.0), int(rate * 22.6))
        samples[quiet] = 0.0
        cuts = quran_asr._cut_points(samples)
        self.assertEqual(cuts[0], 0)
        self.assertEqual(cuts[-1], len(samples))
        self.assertTrue(rate * 22.0 <= cuts[1] <= rate * 22.6, cuts)
        self.assertTrue(all(b - a <= quran_asr.CHUNK_MAX_MS * rate // 1000 for a, b in zip(cuts, cuts[1:])))
        ear = quran_asr.FakeEar(np.zeros((5, 3), dtype=np.float32), ["<unk>", "▁", "<blank>"])
        heard = quran_asr.listen(ear, samples)
        self.assertEqual(ear.calls, len(cuts) - 1)
        self.assertEqual(len(heard.frame_start), 5 * (len(cuts) - 1))
        self.assertTrue(np.all(np.diff(heard.frame_start) > 0), "frame times never run backwards")


# ----------------------------------------------------------------------------- the agreement rule
class AgreementTests(unittest.TestCase):
    def test_both_ears_on_the_same_verses_stay_certain(self):
        result = second_opinion([make(1, 1, 7, 0, 30000)], [make(1, 1, 3, 0, 12000), make(1, 4, 7, 12500, 30000)])
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0].certain)
        self.assertEqual(result[0].second, "agrees")

    def test_a_different_verse_makes_a_certain_match_possible_only(self):
        whisper = [make(1, 1, 7, 0, 30000)]
        result = second_opinion(whisper, [make(112, 1, 4, 0, 29000)])
        mine = [item for item in result if item.sura == 1][0]
        self.assertFalse(mine.certain)
        self.assertIn(quran_match.REASON_DIFFERS, mine.reason)
        self.assertEqual(mine.second, "differs")
        self.assertTrue(whisper[0].certain, "the input is not changed")
        self.assertFalse(any(item.certain for item in result), "two ears that disagree: nothing is certain")

    def test_a_verse_the_recitation_model_did_not_hear_is_possible_only(self):
        result = second_opinion([make(1, 1, 7, 0, 30000)], [make(2, 1, 5, 60000, 80000)])
        self.assertFalse(result[0].certain)
        self.assertEqual(result[0].second, "missing")

    def test_a_strong_recitation_model_settles_whisper_s_wrong_words(self):
        unsure = make(1, 1, 7, 0, 30000, certain=False, confidence=0.5,
                      reason="the recognised words differ from the verse")
        strong = make(1, 1, 7, 100, 29800, confidence=0.95)
        result = second_opinion([unsure], [strong])
        self.assertTrue(result[0].certain)
        self.assertEqual(result[0].reason, "")
        weak = make(1, 1, 7, 100, 29800, confidence=0.75)
        self.assertFalse(second_opinion([unsure], [weak])[0].certain, "agreement with a weak ear is not enough")

    def test_ambiguous_partial_short_and_basmala_matches_never_become_certain(self):
        strong = make(55, 13, 13, 0, 5000, confidence=0.99)
        cases = [
            make(55, 13, 13, 0, 5000, certain=False, ambiguous=True, reason="the same words are in more than one "
                 "place in the Quran"),
            make(2, 255, 255, 0, 5000, certain=False, partial=True, reason="only part of the verse was recited"),
            make(112, 1, 1, 0, 5000, certain=False, reason="too few words to be sure"),
            make(2, 0, 0, 0, 5000, certain=False, reason="the Basmala before a verse that needs a check"),
        ]
        for unsure in cases:
            ear = make(unsure.sura, unsure.first_verse, unsure.last_verse, 0, 5000, confidence=0.99)
            self.assertFalse(second_opinion([unsure], [ear], strong=lambda _item: True)[0].certain, unsure.reason)
        self.assertTrue(quran_match.ear_is_strong(strong))
        self.assertFalse(quran_match.ear_is_strong(make(55, 13, 13, 0, 5000, ambiguous=True, confidence=0.99)))

    def test_a_verse_only_the_recitation_model_heard(self):
        whisper = [make(1, 1, 7, 0, 30000)]
        alone_strong = make(112, 1, 4, 40000, 52000, confidence=0.95)
        alone_weak = make(113, 1, 5, 60000, 75000, confidence=0.72)
        result = second_opinion(whisper, [make(1, 1, 7, 0, 30000), alone_strong, alone_weak])
        by_sura = {item.sura: item for item in result}
        self.assertTrue(by_sura[112].certain)
        self.assertEqual(by_sura[112].second, "alone")
        self.assertFalse(by_sura[113].certain)
        self.assertIn(quran_match.REASON_ALONE, by_sura[113].reason)
        self.assertEqual([item.start_ms for item in result], sorted(item.start_ms for item in result))

    def test_verses_only_the_recitation_model_heard_inside_an_agreeing_match_are_added(self):
        whisper = [make(12, 3, 3, 20000, 30000, certain=False, confidence=0.73,
                        reason="the recognised words differ from the verse")]
        ear = make(12, 1, 3, 0, 30000, confidence=0.95)
        ear.verse_times = [[0, 9000], [9500, 19500], [20000, 30000]]
        result = second_opinion(whisper, [ear])
        self.assertEqual([(item.first_verse, item.last_verse, item.second) for item in result],
                         [(1, 2, "alone"), (3, 3, "agrees")])
        self.assertEqual((result[0].start_ms, result[0].end_ms), (0, 19500))
        self.assertTrue(all(item.certain for item in result), "the model's match is strong")
        weak = replace(ear, confidence=0.75)
        self.assertFalse(second_opinion(whisper, [weak])[0].certain)

    def test_where_the_two_ears_disagree_both_passages_are_shown_as_possible(self):
        result = second_opinion([make(1, 1, 7, 0, 30000)], [make(112, 1, 4, 0, 29000, confidence=0.99)])
        self.assertEqual(sorted((item.sura, item.second) for item in result), [(1, "differs"), (112, "differs")])
        self.assertFalse(any(item.certain for item in result))
        self.assertIn(quran_match.REASON_WHISPER_DIFFERS, [item for item in result if item.sura == 112][0].reason)

    def test_a_sura_s_basmala_stays_certain_when_the_model_heard_its_first_verse_right_after(self):
        basmala, verses = make(99, 0, 0, 0, 6000), make(99, 1, 8, 7600, 70000)
        result = second_opinion([basmala, verses], [make(99, 1, 8, 7700, 70000, confidence=0.99)])
        self.assertTrue(all(item.certain for item in result), result)
        late = second_opinion([basmala, verses], [make(99, 1, 8, 12000, 70000, confidence=0.99)])
        self.assertFalse(late[0].certain, "verse 1 heard too long after the Basmala: no help")
        unsure = replace(basmala, certain=False, reason="the Basmala before a verse that needs a check")
        self.assertFalse(second_opinion([unsure], [make(99, 1, 8, 7700, 70000)])[0].certain)

    def test_the_command_arguments_do_not_change(self):
        item = second_opinion([make(1, 1, 7, 0, 30000)], [make(1, 1, 7, 0, 30000)])[0]
        self.assertEqual(set(item.as_command()), {"sura", "first", "last", "start_ms", "end_ms", "certain",
                                                  "confidence"})


class SecondOpinionTests(unittest.TestCase):
    """quran_asr.second_opinion: the recitation model's own words matched, its strength judged by the fit of Tanzil's
    words, and the verified words' times on every match."""

    def run_ear(self, ear_keys, whisper_keys):
        spoken = [quran_asr.model_word(word) for word in verse_words(ear_keys)]
        vocab = char_vocab(spoken)
        ear, heard = heard_from(emission(vocab, spoken, frames_per_token=3), vocab)
        timed = heard.words
        verified = verse_words(whisper_keys)
        step = (timed[-1][1] - timed[0][0]) / max(1, len(verified))
        cues = [[int(timed[0][0] + k * step), int(timed[0][0] + (k + 1) * step) - 10, word]
                for k, word in enumerate(verified)]
        return quran_asr.second_opinion(quran_match.match(cues), heard, ear), heard

    def test_agreeing_ears_give_a_certain_match_with_word_times(self):
        keys = [(1, 2), (1, 3), (1, 4), (1, 5)]
        result, heard = self.run_ear(keys, keys)
        self.assertTrue(result and all(item.certain for item in result), result)
        self.assertTrue(all(item.second == "agrees" for item in result))
        words = [word for item in result for word in item.word_times]
        self.assertEqual([word[2] for word in words], verse_words(keys))
        self.assertGreater(min(item.ear_fit for item in result), quran_asr.STRONG_ALIGN)
        self.assertLessEqual(words[-1][1], heard.frame_start[-1] + 2 * heard.frame_ms)

    def test_disagreeing_ears_give_possible_matches_only(self):
        result, _heard = self.run_ear([(2, 3), (2, 4)], [(1, 2), (1, 3), (1, 4), (1, 5)])
        self.assertTrue(result)
        self.assertFalse(any(item.certain for item in result), result)


# ----------------------------------------------------------------------------- the files (pins, download, load)
class PinTests(unittest.TestCase):
    def test_the_files_are_pinned_to_one_release_with_sizes_and_checksums(self):
        self.assertIn("/releases/download/v0.2.0/", quran_asr.RELEASE)
        self.assertNotIn("latest", quran_asr.RELEASE)
        for name, (size, sha) in quran_asr.FILES.items():
            self.assertGreater(size, 1000, name)
            self.assertRegex(sha, r"^[0-9a-f]{64}$")
        self.assertIn("CC BY 4.0", quran_asr.ATTRIBUTION)
        self.assertIn("NVIDIA", quran_asr.ATTRIBUTION)

    def fake_files(self, folder: Path) -> dict:
        pins = {}
        for index, name in enumerate(quran_asr.FILES):
            data = bytes([65 + index]) * (100 + index)
            (folder / name).write_bytes(data)
            import hashlib
            pins[name] = (len(data), hashlib.sha256(data).hexdigest())
        return pins

    def test_a_changed_file_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            pins = self.fake_files(folder)
            with patch.dict(quran_asr.FILES, pins, clear=True):
                quran_asr.verify(folder)
                name = quran_asr.MODEL_FILE
                data = (folder / name).read_bytes()
                (folder / name).write_bytes(bytes([data[0] + 1]) * len(data))
                # verify remembers a file by its size and modification time: a same-size rewrite inside the same
                # timestamp tick (it happened in a module run) must still look changed, as a real replaced file does.
                stat = (folder / name).stat()
                os.utime(folder / name, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
                with self.assertRaises(quran_asr.QuranAsrError):
                    quran_asr.verify(folder)

    def test_download_needs_agreement_and_checks_every_file(self):
        with tempfile.TemporaryDirectory() as data_dir:
            with self.assertRaises(quran_asr.AgreementNeeded):
                quran_asr.download_model(data_dir)
            source = Path(data_dir) / "source"
            source.mkdir()
            pins = self.fake_files(source)
            fetched = []

            def fetch(url, target, size, sha256, _progress, _cancel):
                fetched.append(url)
                shutil.copyfile(source / Path(url).name, target)
            with patch.dict(quran_asr.FILES, pins, clear=True):
                self.assertIsNone(quran_asr.installed(data_dir))
                folder = quran_asr.download_model(data_dir, agreed=True, fetch=fetch)
                self.assertEqual(quran_asr.installed(data_dir), folder)
                self.assertTrue(all(url.startswith(quran_asr.RELEASE) for url in fetched))
                self.assertTrue((folder / "install.json").is_file())

                def bad_fetch(url, target, size, sha256, _progress, _cancel):
                    Path(target).write_bytes(b"x" * size)
                (folder / quran_asr.VOCAB_FILE).unlink()
                with self.assertRaises(quran_asr.QuranAsrError):
                    quran_asr.download_model(data_dir, agreed=True, fetch=bad_fetch)
                self.assertFalse((folder / quran_asr.VOCAB_FILE).exists(), "a wrong file is removed")

    def test_without_the_model_whisper_s_matches_come_back_unchanged(self):
        with tempfile.TemporaryDirectory() as data_dir:
            self.assertIsNone(quran_asr.load(data_dir))
            cues = [[k * 400, k * 400 + 350, word] for k, word in enumerate(verse_words([(1, 2), (1, 3), (1, 4)]))]
            self.assertEqual(quran_asr.match_recitation("unused.mp3", cues, data_dir), quran_match.match(cues))


@unittest.skipUnless(real_model_folder(), "the recitation model is not on this PC (set CUTROOM_QURAN_ASR_MODEL to "
                     "its folder or copy it to test_media/models/quran_asr)")
@unittest.skipUnless(RECITATION.is_file(), "test_media has no recitation (commons_al_fatiha_murattal_aaqib_azeez_cc0)")
class RealModelTests(unittest.TestCase):
    def test_the_model_hears_the_basmala_and_times_its_words(self):
        ear = quran_asr.SecondEar(real_model_folder())
        heard = quran_asr.listen_to(RECITATION, ear, start_ms=0, end_ms=14000)
        folded = quran_match.normalize(" ".join(cue[2] for cue in heard.cues)).split()
        for word in ("بسم", "لله", "لرحمن", "لرحيم"):
            self.assertIn(word, folded, folded)
        basmala = QURAN.verse(1, 1).split(" ")
        times, fit = quran_asr.align_words(heard, ear, basmala, 0, 14000)
        self.assertEqual(len(times), 4)
        self.assertEqual(times, sorted(times))
        self.assertGreater(fit, quran_asr.STRONG_ALIGN)
        self.assertTrue(all(0 <= start <= end <= 14500 for start, end, _word in times))


if __name__ == "__main__":
    unittest.main()
