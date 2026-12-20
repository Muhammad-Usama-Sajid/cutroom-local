"""Task CRAFT (research r9 section 5): the offline Urdu word check - real words pass (Hunspell ur_PK and wordfreq's
Urdu list, shipped in resources/urdu_words with their licences), invented words are refused and never "corrected",
spellings with Arabic letters and vowel marks are normalised, and the video's own words, the Quran text and the
owner's glossary count as known."""

import hashlib
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import urdu_words
from project import Project, Source

ROOT = Path(__file__).resolve().parent.parent
# Common words (research r9's 13 test words): Allah, mercy, hopeless, am, do, went, prayer, Quran, paradise, talk,
# explained, loves, Pakistan.
COMMON = ("\u0627\u0644\u0644\u06c1 \u0631\u062d\u0645\u062a \u0645\u0627\u06cc\u0648\u0633 \u06c1\u0648\u06ba "
          "\u06a9\u0631\u06cc\u06ba \u06af\u0626\u06d2 \u0646\u0645\u0627\u0632 \u0642\u0631\u0622\u0646 "
          "\u062c\u0646\u062a \u0628\u06cc\u0627\u0646 \u0633\u0645\u062c\u06be\u0627\u06cc\u0627 "
          "\u0645\u062d\u0628\u062a\u0648\u06ba \u067e\u0627\u06a9\u0633\u062a\u0627\u0646")
INVENTED = "\u0632\u0628\u0631\u06a9\u0644\u0627\u0646\u062a\u0648\u0634\u06cc"   # Not a word.
NAME = "\u0632\u0628\u0631\u06a9\u0644\u0627\u0646"                                # An invented "name".
BOOK = "\u06a9\u062a\u0627\u0628"                                                   # kitab, Urdu letters.


class ListTests(unittest.TestCase):
    def test_the_shipped_lists_match_their_checksums_and_licences(self):
        folder = ROOT / "resources" / "urdu_words"
        for name, digest in urdu_words.LIST_SHA256.items():
            self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), digest, name)
        for name in ("README.md", "LICENSE-LGPL-2.1.txt", "LICENSE-CC-BY-SA-4.0.txt"):
            self.assertTrue((folder / name).is_file(), name)
        register = (ROOT / "DEPENDENCIES.md").read_text(encoding="utf-8")
        for digest in urdu_words.LIST_SHA256.values():
            self.assertIn(digest, register, "Each list has its row with its SHA-256")
        sizes = urdu_words.list_sizes()
        self.assertGreater(sizes["hunspell"], 100_000)
        self.assertGreater(sizes["wordfreq"], 20_000)


class CheckTests(unittest.TestCase):
    def test_real_words_pass_and_invented_ones_are_refused_as_written(self):
        self.assertEqual(urdu_words.unknown_words(COMMON), [])
        text = f"{BOOK} {INVENTED}\u06d4"  # Ends with the Urdu full stop.
        self.assertEqual(urdu_words.unknown_words(text), [INVENTED], "Never corrected to a similar word")
        why = urdu_words.why_unknown(text)
        self.assertIn(INVENTED, why)
        self.assertEqual(urdu_words.why_unknown(COMMON), "")
        self.assertEqual(urdu_words.unknown_words(f"Sunday {BOOK} 2026"), [], "Latin words and numbers are not Urdu")

    def test_normalisation_arabic_letters_and_marks(self):
        arabic_spelling = "\u0643\u062a\u0627\u0628"  # kitab with the Arabic kaf.
        self.assertEqual(urdu_words.normalise(arabic_spelling), BOOK)
        self.assertEqual(urdu_words.normalise("\u0631\u064e\u062d\u0652\u0645\u064e\u062a"), "\u0631\u062d\u0645\u062a",
                         "Vowel marks go")
        self.assertEqual(urdu_words.normalise("\u0627\u0644\u0644\u0647"), "\u0627\u0644\u0644\u06c1",
                         "Arabic heh becomes heh goal")
        self.assertEqual(urdu_words.normalise("\u06a9\u062a\u0640\u0627\u200c\u0628"), BOOK, "Tatweel and ZWNJ go")
        self.assertEqual(urdu_words.unknown_words(arabic_spelling), [])

    def test_the_videos_words_the_quran_and_the_owners_glossary(self):
        project = Project()
        talk = Source("t", "C:/x/talk.mp4", "talk", "Video", 1000, True, True)
        talk.transcript_words = [[0, 500, NAME]]
        project.sources.append(talk)
        self.assertEqual(urdu_words.unknown_words(NAME), [NAME])
        self.assertEqual(urdu_words.unknown_words(NAME, project=project), [], "Said in the video: known")
        self.assertEqual(urdu_words.unknown_words(NAME, extra=[NAME]), [])
        with tempfile.TemporaryDirectory(prefix="cutroom-urdu-") as folder:
            self.assertEqual(urdu_words.unknown_words(NAME, data_dir=folder), [NAME])
            urdu_words.add_owner_word(folder, NAME)
            self.assertEqual(urdu_words.unknown_words(NAME, data_dir=folder), [], "The owner's glossary")
        verse_word = "\u0671\u0644\u0652\u062d\u064e\u0645\u0652\u062f\u064f"  # al-hamdu, with Quran marks.
        self.assertEqual(urdu_words.unknown_words(verse_word), [], "Words of the verified Quran text are known")

    def test_speed_after_the_first_load(self):
        import time
        urdu_words.unknown_words(COMMON)
        started = time.perf_counter()
        for _ in range(200):
            urdu_words.unknown_words(COMMON)
        self.assertLess((time.perf_counter() - started) / 200, 0.005, "A title is checked in well under 5 ms")


if __name__ == "__main__":
    unittest.main()
