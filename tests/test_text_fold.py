"""Urdu / Arabic spelling variants are one word when words are compared (11 November 2026 research, R2 item 14).

Whisper writes the same Urdu word with Arabic or Urdu yeh, kaf and heh, with or without harakat, tatweel and
invisible joiners. speech_cleanup.normalize folds them before fillers, repeats and Find compare words - the
transcript's own text is not changed.
"""

import unittest

import speech_cleanup
from speech_cleanup import filler_candidates, filler_words, fold_script, normalize, repeat_candidates

URDU_YANI = "یعنی"        # یعنی with Urdu yeh
ARABIC_YANI = "يعني"      # يعني with Arabic yeh
URDU_KITAB = "کتاب"       # کتاب with Urdu kaf
ARABIC_KITAB = "كتاب"     # كتاب with Arabic kaf


class TextFoldTests(unittest.TestCase):
    def test_lookalike_letters_marks_and_joiners_fold_to_one_form(self):
        self.assertEqual(normalize(ARABIC_YANI), normalize(URDU_YANI))
        self.assertEqual(normalize(ARABIC_KITAB), normalize(URDU_KITAB))
        with_marks = "بِسْمِ"          # بِسْمِ
        self.assertEqual(normalize(with_marks), normalize("بسم"))
        self.assertEqual(normalize("اللــه"), normalize("الله"),
                         "Tatweel (stretching) is not a letter")
        self.assertEqual(normalize("ہو‌گا"), normalize("ہوگا"),
                         "An invisible joiner does not split or change a word")
        self.assertEqual(normalize("هے"), normalize("ہے"), "Arabic heh and Urdu heh")
        self.assertEqual(normalize("٣٥ ۳۵"), "35 35", "Arabic and Urdu digits")

    def test_alef_with_madda_stays_a_different_letter(self):
        self.assertNotEqual(normalize("آپ"), normalize("اپ"))  # آپ is not اپ

    def test_english_and_hindi_are_unchanged(self):
        self.assertEqual(normalize("Hello, World!"), "hello world")
        self.assertEqual(normalize("मतलब"), "मतलब")
        self.assertEqual(fold_script("plain"), "plain")

    def test_a_filler_written_with_arabic_letters_is_found(self):
        fillers = filler_words(("ur",))
        words = [[0, 400, "آج"], [500, 900, ARABIC_YANI], [1000, 1400, URDU_KITAB]]
        found = filler_candidates(words, fillers)
        self.assertEqual([(start, end, kind) for start, end, kind, _word in found], [(500, 900, "filler")])

    def test_a_repeat_is_found_across_spelling_variants(self):
        first = [[0, 300, URDU_KITAB], [350, 700, "میں"], [750, 1100, "لکھا"]]
        again = [[1500, 1800, ARABIC_KITAB], [1850, 2200, "ميں"], [2250, 2600, "لكھا"]]
        found = repeat_candidates(first + again + [[3000, 3400, "ہے"]])
        self.assertTrue(any(kind == "repeat" for _start, _end, kind, _words in found), found)
        self.assertEqual(speech_cleanup.normalize(first[0][2]), speech_cleanup.normalize(again[0][2]))

    def test_find_in_captions_matches_across_variants_and_keeps_the_captions_own_offsets(self):
        from captions_panel import match_spans, replace_in_caption
        caption = f"{ARABIC_KITAB} بِسْمِ {URDU_KITAB}"   # كتاب بِسْمِ کتاب
        spans = match_spans(caption, URDU_KITAB)
        self.assertEqual(spans, [(0, 4), (len(caption) - 4, len(caption))], "Both spellings, at their places")
        marked = match_spans(caption, "بسم")                              # بسم finds بِسْمِ
        self.assertEqual(len(marked), 1)
        start, end = marked[0]
        self.assertEqual(caption[start:end], "بِسْمِ", "With its vowel marks")
        self.assertEqual(match_spans(caption, "بسم", whole_words=True), marked,
                         "A word's own marks do not make it part of a longer word")
        self.assertEqual(match_spans(caption, URDU_KITAB, match_case=True), [(len(caption) - 4, len(caption))],
                         "Match case compares the words exactly as written")
        replaced, count = replace_in_caption(caption, URDU_KITAB, "X")
        self.assertEqual((count, replaced.count("X")), (2, 2))
        self.assertEqual(match_spans("Hello hello", "HELLO"), [(0, 5), (6, 11)], "English as before")
        self.assertEqual(match_spans("a.b", "."), [(1, 2)], "Punctuation is still literal")
        self.assertEqual(match_spans("٣٥ and 35", "35"), [(0, 2), (7, 9)], "Digits in any script")


if __name__ == "__main__":
    unittest.main()
