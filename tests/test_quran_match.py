"""Finding recited verses in a transcript (quran_match.py; decision X3).

The transcripts are made from the verified text itself (its words, some dropped or changed, as whisper would get them
wrong) and from a few lines typed in today's spelling. A real recitation is not tested: test_media has no licensed
recitation. The rule checked throughout: a recognition error gives no match or an uncertain one - never a wrong verse
marked certain."""

import random
import unittest

import quran_match
import quran_text
from quran_match import fold_word, match, normalize

QURAN = quran_text.load()


def word_cues(keys, *, drop=0.0, change=0.0, seed=1, start=0, ms=400, pause=800, skip_words=0, take_words=None):
    """One cue per word of the verses ``keys``, some words dropped or replaced by a word that is not in them."""
    rng = random.Random(seed)
    cues, cursor = [], start
    for sura, verse in keys:
        tokens = [token for token in QURAN.verse(sura, verse).split(" ") if fold_word(token)]
        tokens = tokens[skip_words:take_words]
        for token in tokens:
            if rng.random() < drop:
                cursor += ms
                continue
            cues.append([cursor, cursor + ms - 50, "سبحان" if rng.random() < change else token])
            cursor += ms
        cursor += pause
    return cues


def typed(text: str, start: int = 0, ms: int = 400):
    return [[start + index * ms, start + index * ms + ms - 50, word] for index, word in enumerate(text.split())]


class NormalisationTests(unittest.TestCase):
    def test_uthmani_and_todays_spelling_fold_to_the_same_word(self):
        pairs = [
            (QURAN.verse(1, 3).split(" ")[0], "الرحمن"),        # superscript alef, tatweel, alef wasla
            (QURAN.verse(2, 3).split(" ")[4], "الصلاة"),        # waw written for a long a, ta marbuta
            (QURAN.verse(2, 2).split(" ")[1], "الكتاب"),        # superscript alef for a written alef
            (QURAN.verse(1, 7).split(" ")[3], "عليهم"),
            (QURAN.verse(1, 6).split(" ")[0], "إهدنا"),          # alef forms
            (QURAN.verse(2, 3).split(" ")[1], "يؤمنون"),         # hamza on waw
            (QURAN.verse(1, 5).split(" ")[0], "إياك"),
        ]
        for uthmani, modern in pairs:
            with self.subTest(modern=modern):
                self.assertEqual(fold_word(uthmani), fold_word(modern))
                self.assertTrue(fold_word(modern))

    def test_each_folding_rule(self):
        self.assertEqual(fold_word("أإآٱا", keep_alef=True), "ااااا")
        self.assertEqual(fold_word("علىٰ"), fold_word("علي"))                 # alef maqsura / ya
        self.assertEqual(fold_word("رحمة"), fold_word("رحمه"))                 # ta marbuta / ha
        self.assertEqual(fold_word("شيء"), fold_word("شي"))                    # hamza on the line
        self.assertEqual(fold_word("سئل"), fold_word("سيل"))                   # hamza on ya
        self.assertEqual(fold_word("مـــؤمن"), fold_word("مومن"))               # tatweel, hamza on waw
        self.assertEqual(fold_word("بِسْمِ"), "بسم")                           # vowels and sukun
        self.assertEqual(fold_word("ۖ"), "")                                   # a pause sign has no letters
        self.assertEqual(fold_word("قرآن", keep_alef=True), "قران")
        self.assertEqual(normalize("بِسْمِ ٱللَّهِ ۛ 12"), "بسم لله")

    def test_similarity(self):
        self.assertEqual(quran_match.similarity("لرحمن", "لرحمن"), 1.0)
        self.assertGreaterEqual(quran_match.similarity("لرحمن", "لرحمان"), 0.8)
        self.assertLess(quran_match.similarity("قل", "لصمد"), 0.5)


class MatchingTests(unittest.TestCase):
    def test_a_clean_recitation_is_certain_with_verse_times(self):
        found = match(word_cues([(1, verse) for verse in range(1, 8)]))
        self.assertEqual(len(found), 1)
        item = found[0]
        self.assertEqual((item.sura, item.first_verse, item.last_verse, item.certain), (1, 1, 7, True))
        self.assertEqual(item.reference, "Al-Fatiha 1:1-7")
        self.assertEqual(len(item.verse_times), 7)
        starts = [start for start, _end in item.verse_times]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(item.start_ms, 0)

    def test_todays_spelling_is_matched(self):
        fatiha = ("بسم الله الرحمن الرحيم الحمد لله رب العالمين الرحمن الرحيم مالك يوم الدين إياك نعبد وإياك "
                  "نستعين اهدنا الصراط المستقيم صراط الذين أنعمت عليهم غير المغضوب عليهم ولا الضالين")
        found = match(typed(fatiha))
        self.assertEqual([(m.sura, m.first_verse, m.last_verse, m.certain) for m in found], [(1, 1, 7, True)])

    def test_missing_and_wrong_words_still_give_the_right_verses(self):
        found = match(word_cues([(2, 255), (2, 256), (2, 257)], drop=0.1, change=0.15, seed=3))
        self.assertEqual([(m.sura, m.first_verse, m.last_verse, m.certain) for m in found], [(2, 255, 257, True)])

    def test_a_certain_match_is_never_a_verse_that_was_not_recited(self):
        rng = random.Random(20261113)
        certain = 0
        for case in range(24):
            sura = rng.randint(1, 114)
            count = QURAN.verse_count(sura)
            first = rng.randint(1, count)
            last = min(count, first + rng.randint(0, 4))
            cues = word_cues([(sura, verse) for verse in range(first, last + 1)], drop=rng.choice((0, .1, .2, .3)),
                             change=rng.choice((0, .1, .25, .4)), seed=case)
            for item in match(cues):
                with self.subTest(case=case, recited=f"{sura}:{first}-{last}", found=item.reference):
                    if item.certain:
                        certain += 1
                        self.assertEqual(item.sura, sura)
                        self.assertGreaterEqual(item.first_verse, first)
                        self.assertLessEqual(item.last_verse, last)
        self.assertGreater(certain, 5, "Most of these recitations are recognised")

    def test_heavy_errors_give_uncertain_matches_not_certain_ones(self):
        found = match(word_cues([(2, verse) for verse in range(1, 21)], drop=0.15, change=0.3, seed=7))
        self.assertTrue(found)
        for item in found:
            self.assertEqual(item.sura, 2)
            self.assertLessEqual(item.last_verse, 20)
        flagged = [item for item in found if not item.certain]
        self.assertTrue(flagged, "Many changed words: the matches need a check")
        self.assertTrue(any("differ" in item.reason for item in flagged))
        self.assertTrue(all(item.reason for item in flagged), "Each uncertain match says why")

    def test_a_verse_recited_in_part_is_partial_and_uncertain(self):
        found = match(word_cues([(2, 255)], skip_words=8, take_words=25))
        self.assertEqual(len(found), 1)
        item = found[0]
        self.assertTrue(item.partial)
        self.assertFalse(item.certain)
        self.assertEqual(item.reference, "Al-Baqarah 2:255 (part)")
        self.assertIn("part", item.reason)
        lettered = [index for index, token in enumerate(QURAN.verse(2, 255).split(" ")) if fold_word(token)]
        self.assertEqual(item.first_word, lettered[8], "The first recited word, as a token of the verified text")
        self.assertEqual(item.last_word, lettered[24])
        self.assertEqual(item.as_command()["first_word"], item.first_word)

    def test_a_verse_found_word_for_word_in_several_places_is_uncertain_until_its_neighbours_decide(self):
        alone = match(word_cues([(55, 13)]))
        self.assertEqual(len(alone), 1)
        self.assertTrue(alone[0].ambiguous)
        self.assertFalse(alone[0].certain)
        run = match(word_cues([(55, verse) for verse in range(10, 17)], change=0.1))
        self.assertEqual([(m.sura, m.first_verse, m.last_verse, m.certain) for m in run], [(55, 10, 16, True)])

    def test_the_basmala_before_a_sura_belongs_to_that_sura(self):
        cues = typed("بسم الله الرحمن الرحيم") + word_cues([(112, verse) for verse in range(1, 5)], start=2000)
        found = match(cues)
        self.assertEqual([(m.sura, m.first_verse, m.last_verse, m.certain) for m in found],
                         [(112, 0, 0, True), (112, 1, 4, True)])
        self.assertEqual(found[0].reference, "Bismillah (Al-Ikhlas)")

    def test_a_skipped_verse_gets_no_caption(self):
        cues = word_cues([(2, 255)]) + word_cues([(2, 257)], start=40000)
        shown = {(m.sura, verse) for m in match(cues) if m.certain
                 for verse in range(m.first_verse, m.last_verse + 1)}
        self.assertNotIn((2, 256), shown)
        self.assertIn((2, 255), shown)

    def test_lines_without_word_times_share_their_time_by_length(self):
        words = [token for verse in range(1, 8) for token in QURAN.verse(1, verse).split(" ")]
        lines = [[0, 6000, " ".join(words[:10])], [6000, 12000, " ".join(words[10:20])],
                 [12000, 18000, " ".join(words[20:])]]
        found = match(lines)
        self.assertEqual([(m.first_verse, m.last_verse, m.certain) for m in found], [(1, 7, True)])
        times = found[0].verse_times
        self.assertTrue(all(0 <= start < end <= 18000 for start, end in times))
        self.assertTrue(all(times[index][1] <= times[index + 1][0] for index in range(6)))

    def test_ordinary_speech_gives_no_certain_match(self):
        urdu = ("آج ہم بات کریں گے کہ اللہ تعالی نے فرمایا ہے کہ نماز قائم کرو اور زکوۃ ادا کرو یہ بہت اہم ہے اور "
                "ہمیں اپنے گھر والوں کا خیال رکھنا چاہیے")
        self.assertEqual([m for m in match(typed(urdu)) if m.certain], [])
        self.assertEqual(match([]), [])

    def test_a_match_for_the_command_holds_numbers_only(self):
        item = match(word_cues([(1, verse) for verse in range(1, 8)]))[0]
        data = item.as_command()
        self.assertEqual(set(data) - {"times"},
                         {"sura", "first", "last", "start_ms", "end_ms", "certain", "confidence"})
        flat = [value for key, value in data.items() if key != "times"] + [n for pair in data["times"] for n in pair]
        self.assertTrue(all(isinstance(value, (int, float, bool)) for value in flat))


if __name__ == "__main__":
    unittest.main()
