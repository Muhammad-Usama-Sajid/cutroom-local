"""Speech and caption timing (plan version 2, section 6.2; research R2): lines whisper invents are left out only with
evidence and listed for restoring, word edges move out of the sound, and caption lines get readable timing.

The owner edits Bayans with dhikr, where a phrase is really said many times: a line is never left out just
because it repeats."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unicodedata
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
import subtitles
import transcription
from transcription import filter_hallucinations, quiet_level, snap_word_edges
from transcript_panel import Token, cut_ranges

W = transcription.LEVEL_WINDOW_MS
LOUD, QUIET = -20.0, -60.0


def levels(total_ms, loud_spans, loud=LOUD, quiet=QUIET):
    """dBFS per 10 ms window: ``loud`` inside the spans, ``quiet`` elsewhere."""
    values = [quiet] * (total_ms // W)
    for start, end in loud_spans:
        for index in range(start // W, min(len(values), end // W)):
            values[index] = loud
    return values


class QuietLevelTests(unittest.TestCase):
    def test_quiet_follows_the_recording_and_gives_up_without_contrast(self):
        self.assertEqual(quiet_level(levels(10000, [(0, 5000)])), -50.0, "Background -60 dB: quiet up to -50 dB")
        self.assertIsNone(quiet_level(levels(10000, [(0, 5000)], loud=-25, quiet=-32)), "Steady noise: no verdict")
        self.assertIsNone(quiet_level([]))
        made = levels(10000, [(0, 3000)], loud=-9.0, quiet=float("-inf"))
        self.assertEqual(quiet_level(made), transcription.DIGITAL_SILENCE_DB, "A tone and digital silence")


class HallucinationFilterTests(unittest.TestCase):
    DHIKR = [[index * 1000, index * 1000 + 900, "SubhanAllah"] for index in range(33)]

    def test_dhikr_repeated_33_times_over_speech_is_kept(self):
        sound = levels(43000, [(start, end) for start, end, _text in self.DHIKR])
        kept, _words, left_out = filter_hallucinations(self.DHIKR, None, sound)
        self.assertEqual(kept, self.DHIKR)
        self.assertEqual(left_out, [])

    def test_repeating_alone_never_leaves_a_line_out(self):
        kept, _words, left_out = filter_hallucinations(self.DHIKR, None, None)
        self.assertEqual((len(kept), left_out), (33, []), "No sound level: repeats stay")
        flat = levels(43000, [(0, 43000)], loud=-25, quiet=-25)
        self.assertEqual(len(filter_hallucinations(self.DHIKR, None, flat)[0]), 33, "No contrast: repeats stay")

    def test_a_repeated_line_where_nobody_speaks_is_left_out_and_listed(self):
        sound = levels(43000, [(start, end) for start, end, _text in self.DHIKR[:11]] + [(40000, 43000)])
        kept, _words, left_out = filter_hallucinations(self.DHIKR, None, sound)
        self.assertEqual(kept, self.DHIKR[:11], "The dhikr that was said stays")
        self.assertEqual([entry[:3] for entry in left_out], self.DHIKR[11:])
        self.assertTrue(all(entry[3] == "a repeated line where nobody speaks" for entry in left_out), left_out[0])

    def test_sign_off_lines(self):
        speech = [(0, 4000)]
        thanks = [[0, 4000, "We begin with the name of Allah."], [6000, 8000, "Thank you for watching."]]
        kept, _words, left_out = filter_hallucinations(thanks, None, levels(12000, speech))
        self.assertEqual(kept, thanks[:1])
        self.assertEqual(left_out[0][:4], [6000, 8000, "Thank you for watching.", "nobody speaks there (silence)"])
        said = levels(12000, speech + [(6000, 8000)])
        self.assertEqual(filter_hallucinations(thanks, None, said)[0], thanks, "Said aloud: kept")
        # Sound for 40 % of a line: plenty for a real line, too little for a sign-off.
        kept, _words, left_out = filter_hallucinations(thanks + [[9000, 11000, "Then he read the verse."]], None,
                                                       levels(12000, speech + [(6000, 6800), (9000, 9800)]))
        self.assertEqual([cue[2] for cue in kept], ["We begin with the name of Allah.", "Then he read the verse."])
        self.assertEqual(left_out[0][3], "a sign-off line over little sound")
        self.assertTrue(transcription._is_sign_off("Thank you. Thank you. Please subscribe!"))
        self.assertTrue(transcription._is_sign_off("دیکھنے کا شکریہ"))
        self.assertFalse(transcription._is_sign_off("Thank you for coming to the mosque."))

    def test_sound_tags_and_credits_go_even_without_a_level(self):
        cues = [[0, 900, "[BLANK_AUDIO]"], [1000, 1900, "(music)"], [2000, 2900, "♪ ♪"],
                [3000, 4900, "Subtitles by the Amara.org community"], [5000, 6900, "(بسم اللہ الرحمن الرحیم)"],
                [7000, 8900, "He translated by hand."]]
        kept, _words, left_out = filter_hallucinations(cues, None, None)
        self.assertEqual([cue[2] for cue in kept], ["(بسم اللہ الرحمن الرحیم)", "He translated by hand."])
        self.assertEqual([entry[3] for entry in left_out], ["a sound tag, not words"] * 3 + ["a subtitle credit line"])

    def test_impossible_timing_and_the_words_leave_with_their_line(self):
        words = [[0, 300, "Assalamu"], [300, 700, "alaikum"], [5000, 5010, "and"], [5010, 5020, "then"],
                 [5020, 5030, "we"], [5030, 5040, "go"]]
        lines = [[0, 700, "Assalamu alaikum"], [5000, 6000, "and then we go"], [8000, 8300, "This is far too long."]]
        kept, kept_words, left_out = filter_hallucinations(lines, words, None)
        self.assertEqual(kept, lines[:1])
        self.assertEqual(kept_words, words[:2], "The left-out line's words leave with it")
        self.assertEqual([entry[3] for entry in left_out], ["its words have almost no time",
                                                            "too many words for its time"])
        self.assertEqual(left_out[0][4], words[2:], "Its words are kept for restoring")

    def test_a_short_line_whisper_placed_a_little_late_is_kept(self):
        sound = levels(10000, [(0, 3000), (5000, 5300)])
        kept, _words, _left = filter_hallucinations([[5350, 5600, "Yes."]], None, sound)
        self.assertEqual(kept, [[5350, 5600, "Yes."]], "The sound just before it counts")


class WordEdgeTests(unittest.TestCase):
    def test_edges_move_out_to_the_quiet_point(self):
        sound = levels(6000, [(1000, 1500), (3000, 3500)])
        self.assertEqual(snap_word_edges([[1050, 1450, "word"]], sound), [[1000, 1500, "word"]])
        self.assertEqual(snap_word_edges([[1000, 1500, "word"]], sound), [[1000, 1500, "word"]], "Already quiet")

    def test_an_edge_moves_at_most_the_reach_and_never_into_a_neighbour(self):
        sound = levels(6000, [(700, 1500), (3000, 3500)])
        self.assertEqual(snap_word_edges([[1050, 1450, "word"]], sound)[0][0], 1050, "Loud for 350 ms: stays")
        sound = levels(6000, [(900, 1600)])
        sound[93] = QUIET  # A quiet point inside the word before.
        self.assertEqual(snap_word_edges([[1000, 1550, "two"]], sound), [[940, 1600, "two"]], "Alone: to the quiet")
        words = snap_word_edges([[700, 960, "one"], [1000, 1550, "two"]], sound)
        self.assertEqual(words, [[700, 960, "one"], [1000, 1600, "two"]], "Never into the word before")

    def test_touching_words_share_the_quietest_point_between_them(self):
        sound = levels(6000, [(1000, 2000)])
        sound[1210 // W] = -45.0  # A dip between two words that touch.
        words = snap_word_edges([[1000, 1200, "Bismillah"], [1200, 2000, "ir-Rahman"]], sound)
        self.assertEqual(words, [[1000, 1215, "Bismillah"], [1215, 2000, "ir-Rahman"]])

    def test_without_a_usable_level_nothing_moves(self):
        flat = levels(6000, [(0, 6000)], loud=-25, quiet=-25)
        self.assertEqual(snap_word_edges([[1050, 1450, "word"]], flat), [[1050, 1450, "word"]])

    def test_a_word_stretched_over_a_pause_is_trimmed_to_its_sound(self):
        # IMG_7188 (17 Nov 2026): whisper's "How" ran 0-1155 ms over a second of silence and every word touched the
        # next, so no pause inside a sentence could be cut and captions showed over silence.
        sound = levels(6000, [(1000, 1150), (1160, 1320), (2100, 2500)])
        words = transcription.tighten_word_spans([[0, 1155, "How"], [1155, 1320, "can"], [1320, 2500, "a"]], sound)
        self.assertEqual(words, [[960, 1155, "How"], [1155, 1320, "can"], [2060, 2500, "a"]])
        short = transcription.tighten_word_spans([[850, 1155, "How"]], sound)
        self.assertEqual(short, [[850, 1155, "How"]], "under 200 ms of quiet: kept as whisper heard it")
        silent = transcription.tighten_word_spans([[3000, 3600, "hm"]], sound)
        self.assertEqual(silent, [[3000, 3600, "hm"]], "no sound at all: unchanged (the hallucination filter's job)")
        # IMG_7188's real case: "How" placed wholly in the silence before the voice starts at 1.2 s.
        early = levels(6000, [(1200, 1500), (4000, 4400)])
        self.assertEqual(transcription.tighten_word_spans([[0, 1155, "How"], [1155, 1500, "can"]], early),
                         [[905, 1155, "How"], [1155, 1500, "can"]], "its last 250 ms, next to the voice")
        self.assertEqual(transcription.tighten_word_spans([[4400, 5300, "so"]], early), [[4400, 4650, "so"]],
                         "right after the voice: its first 250 ms")
        flat = levels(6000, [(0, 6000)], loud=-25, quiet=-25)
        self.assertEqual(transcription.tighten_word_spans([[0, 1155, "How"]], flat), [[0, 1155, "How"]])

    def test_a_cut_rounded_to_a_frame_never_reaches_into_a_kept_word(self):
        tokens = [Token("word", "kept", 3000, 4040, "c", "s", 3000), Token("word", "gone", 4045, 4300, "c", "s", 4045),
                  Token("word", "next", 4310, 4600, "c", "s", 4310)]
        self.assertEqual(cut_ranges(tokens, [1], 30), [[4067, 4300]], "Not 4033: 'kept' ends at 4040")
        tokens[1].end_ms, tokens[2].start_ms = 4285, 4290
        self.assertEqual(cut_ranges(tokens, [1], 30), [[4067, 4267]], "Not 4300: 'next' starts at 4290")


class CaptionTimingTests(unittest.TestCase):
    def test_a_short_caption_gets_the_minimum_time(self):
        self.assertEqual(subtitles.tidy_caption_timing([[1000, 1300, "Yes."]], 30), [[1000, 1833, "Yes."]])

    def test_reading_speed_adds_time_but_only_a_little_after_the_words(self):
        line = "This caption has quite a few words in it"  # 40 characters: 2.35 s at 17 a second.
        self.assertEqual(subtitles.tidy_caption_timing([[0, 2000, line]], 30), [[0, 2353, line]])
        self.assertEqual(subtitles.tidy_caption_timing([[0, 1000, line]], 30), [[0, 1600, line]], "0.6 s at most")

    def test_urdu_reads_slower_than_english(self):
        self.assertEqual(subtitles.caption_script("یہ اردو ہے"), "arabic")
        self.assertEqual(subtitles.caption_script("यह हिंदी है"), "devanagari")
        self.assertGreater(subtitles.reading_ms("ا" * 30), subtitles.reading_ms("a" * 30))

    def test_quran_marks_do_not_count_as_letters(self):
        """Question 57: in Arabic script only base letters are read; harakat and Quran marks (about 47 % of the
        Uthmani text) do not make a caption longer."""
        verse = "بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ"
        bare = "".join(character for character in verse if not unicodedata.category(character).startswith("M"))
        self.assertLess(len(bare), len(verse) * 0.8, "The verse really carries many marks")
        self.assertEqual(subtitles.reading_characters(verse), len(bare))
        self.assertEqual(subtitles.reading_ms(verse), subtitles.reading_ms(bare))
        self.assertEqual(subtitles.reading_ms(bare), round(1000 * len(bare) / 13))
        hindi = "नमस्ते दुनिया"  # Hindi vowel signs are marks too, and still count (Netflix's Hindi limit assumes it).
        self.assertEqual(subtitles.reading_characters(hindi), len(hindi))

    def test_reading_speeds_of_the_three_scripts(self):
        self.assertEqual(subtitles.reading_ms("a" * 34), 2000, "English: 17 a second")
        self.assertEqual(subtitles.reading_ms("क" * 34), 2000, "Hindi: 17 a second (was 14)")
        self.assertEqual(subtitles.reading_ms("ب" * 26), 2000, "Urdu / Arabic: 13 a second")
        self.assertEqual(subtitles.TOO_FAST_CPS, {"latin": 20.0, "devanagari": 22.0, "arabic": 20.0})

    def test_too_fast_warns_above_the_published_limits(self):
        english, hindi = "a" * 40, "क" * 44
        self.assertFalse(subtitles.too_fast(english, 2000), "20 a second is still allowed")
        self.assertTrue(subtitles.too_fast(english, 1900))
        self.assertFalse(subtitles.too_fast(hindi, 2000), "Hindi: 22 a second is allowed")
        self.assertTrue(subtitles.too_fast(hindi, 1900))
        verse = "بِسْمِ ٱللَّهِ ٱلرَّحْمَٰنِ ٱلرَّحِيمِ"  # 22 letters and spaces (38 with the marks).
        self.assertEqual(subtitles.reading_characters(verse), 22)
        self.assertFalse(subtitles.too_fast(verse, 1200), "The marks do not make a verse 'too fast'")
        self.assertTrue(subtitles.too_fast(verse, 1000))
        found = subtitles.too_fast_captions([[3000, 3800, verse], [0, 2000, english], [5000, 6900, english]])
        self.assertEqual([item["start_ms"] for item in found], [3000, 5000])
        self.assertIn("too fast", found[0]["message"])
        self.assertEqual(found[1]["limit"], 20.0)
        self.assertEqual(subtitles.sidecar_statistics([(0, 2000, english), (5000, 6900, english)])["too_fast"], 1)

    def test_lines_and_durations_stay(self):
        self.assertEqual((subtitles.CAPTION_MIN_MS, subtitles.CAPTION_MAX_MS, subtitles.CAPTION_GAP_FRAMES),
                         (833, 7000, 2))
        self.assertEqual(subtitles.CAPTION_LINES, 2)
        self.assertEqual(subtitles.caption_line_chars(1920, 1080), 42)
        self.assertEqual(subtitles.caption_line_chars(1080, 1920), 32, "A vertical Short holds about 32")
        self.assertEqual(subtitles.caption_line_chars(1080, 1080), 42)

    def test_two_frames_between_captions_and_never_an_overlap(self):
        cues = [[0, 500, "One."], [600, 1400, "Two"], [1300, 2500, "Three overlaps"], [2500, 2510, "Four"]]
        tidy = subtitles.tidy_caption_timing(cues, 30)
        for first, second in zip(tidy, tidy[1:]):
            self.assertGreaterEqual(second[0] - first[1], 67, (first, second))
        self.assertEqual(tidy[0], [0, 533, "One."], "Ends 2 frames before the next")
        self.assertEqual(tidy[1][0], 600, "Starts never move earlier")
        self.assertEqual(subtitles.tidy_caption_timing([[0, 500, "a"], [600, 900, "b"]], 25)[0][1], 520)
        same = subtitles.tidy_caption_timing([[0, 1000, "a"], [0, 1000, "b"]], 30)
        self.assertLess(same[0][1], same[1][0], "Captions at one time follow each other")

    def test_word_timings_ride_along(self):
        cue = [0, 300, "Hi", [[0, 300, "Hi"]]]
        self.assertEqual(subtitles.tidy_caption_timing([cue], 30), [[0, 833, "Hi", [[0, 300, "Hi"]]]])

    def test_lines_from_words_last_at_most_the_caption_maximum(self):
        words = [[index * 400, index * 400 + 380, "la"] for index in range(40)]  # 16 s without a pause.
        lines = transcription.group_words(words, max_chars=500)
        self.assertGreater(len(lines), 2)
        self.assertTrue(all(end - start <= subtitles.CAPTION_MAX_MS for start, end, _text in lines), lines)


def _tone_then_silence(path: Path) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=16000:duration=1",
                    "-f", "lavfi", "-t", "3", "-i", "anullsrc=r=16000:cl=mono", "-filter_complex",
                    "[0:a]aformat=channel_layouts=mono[a];[a][1:a]concat=n=2:v=0:a=1[out]",
                    "-map", "[out]", str(path)], check=True, capture_output=True, timeout=60,
                   **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class TranscribeCleansTests(unittest.TestCase):
    """transcribe measures the sound and cleans whisper's output (whisper itself is replaced: no model needed)."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-speech-timing-")
        cls.root = Path(cls.directory.name)
        cls.audio = cls.root / "tone-then-silence.wav"
        _tone_then_silence(cls.audio)
        cls.model = cls.root / "ggml-fake.bin"
        cls.model.write_bytes(b"m")

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def run_with(self, lines, **options):
        def fake_render(command, *_args, **_kwargs):
            destination = command[command.index("-af") + 1].split("destination='")[1].split("'")[0]
            Path(destination.replace("\\:", ":")).write_text(
                "\n".join(f'{{"start":{start},"end":{end},"text":" {text}"}}' for start, end, text in lines),
                encoding="utf-8")
        # The stand-in "voice" is a steady tone, which the speech map rightly hears as no voice: the voice check
        # (tests/test_unvoiced_lines.py) is left out here, so these tests judge the level filter alone.
        with patch.dict(os.environ, {"CUTROOM_WHISPER_VAD": ""}), \
                patch.object(engine, "_run_render", side_effect=fake_render), \
                patch.object(transcription, "_voice_map", return_value=None):
            return transcription.transcribe(self.audio, self.model, language="en", **options)

    def test_lines_over_silence_are_left_out_and_returned(self):
        cues = self.run_with([[0, 900, "Hello there"], [1800, 3500, "Thank you for watching."]])
        self.assertEqual(cues, [[0, 900, "Hello there"]])
        self.assertEqual(cues.left_out[0][:4], [1800, 3500, "Thank you for watching.",
                                                "nobody speaks there (silence)"])
        raw = self.run_with([[0, 900, "Hello there"], [1800, 3500, "Thank you for watching."]], clean=False)
        self.assertEqual(len(raw), 2, "clean=False keeps whisper's lines")

    def test_one_word_per_cue_edges_move_out_of_the_tone(self):
        words = self.run_with([[100, 500, "Hello"], [500, 900, "there"], [2000, 2400, "Thanks"]], max_len=1)
        self.assertEqual([word[2] for word in words], ["Hello", "there"])
        self.assertLessEqual(words[0][0], 30, "The start moved back to where the tone begins")
        self.assertGreaterEqual(words[1][1], 990, "The end moved on to where the tone stops")
        self.assertLessEqual(words[1][1], 1010)
        self.assertEqual(words.left_out[0][2], "Thanks")
        self.assertEqual(words.left_out[0][4], [[2000, 2400, "Thanks"]])


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class LeftOutLinesWindowTests(unittest.TestCase):
    """The Transcribe dialog says how many lines were left out and lists them; ticked ones are restored."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_left_out_media_")
        cls.fixture = Path(cls.fixtures.name) / "talk.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5",
                        "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10", "-shortest", "-c:v", "libx264", "-pix_fmt",
                        "yuv420p", "-c:a", "aac", str(cls.fixture)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from PySide6.QtWidgets import QMessageBox
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_left_out_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "talk.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.model = self.root / "ggml-fake.bin"
        self.model.write_bytes(b"0" * 2_000_000)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.env = patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": str(self.model)})
        self.env.start()
        self.window.import_files([self.media])
        self.wait_idle()

    def tearDown(self):
        self.env.stop()
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        dialog = getattr(self.window, "_left_out_dialog", None)
        if dialog:
            dialog[0].close()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self, timeout=60):
        from PySide6.QtTest import QTest
        deadline = time.monotonic() + timeout
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def test_left_out_lines_are_counted_listed_and_restored_with_one_undo(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog
        words = [[100, 400, "Hello"], [400, 700, "world."]]
        lost = [[4200, 4800, "Thank you.", "nobody speaks there (silence)", [[4200, 4500, "Thank"], [4500, 4800, "you."]]]]

        def fake_transcribe(path, model, *, language="auto", cancel_event=None, progress=None, **options):
            return transcription.Cues([list(word) for word in words], lost)
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        with patch.object(transcription, "has_whisper_filter", return_value=True), \
                patch.object(transcription, "transcribe", side_effect=fake_transcribe), \
                patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
            self.window.transcribe_dialog()
            self.wait_idle()
        self.assertIn("1 line(s) were left out", self.window.statusBar().currentMessage())
        source = self.window.editor.project.sources[0]
        self.assertEqual([cue[2] for cue in source.transcript], ["Hello world."])
        dialog, listing, restore = self.window._left_out_dialog
        self.assertTrue(dialog.isVisible(), "The list opens beside the editor")
        self.assertEqual(listing.count(), 1)
        self.assertIn("Thank you.", listing.item(0).text())
        self.assertIn("nobody speaks there", listing.item(0).text())
        restore.click()
        self.assertIn("Tick the lines", self.window.statusBar().currentMessage())
        history = self.window.editor.history()[1]
        listing.item(0).setCheckState(Qt.CheckState.Checked)
        restore.click()
        source = self.window.editor.project.sources[0]
        self.assertEqual([cue[2] for cue in source.transcript], ["Hello world.", "Thank you."])
        self.assertEqual(source.transcript_words[-2:], [[4200, 4500, "Thank"], [4500, 4800, "you."]])
        self.assertEqual(listing.count(), 0)
        self.assertEqual(self.window.editor.history()[1], history + 1, "One undo step")
        self.window.editor.undo()
        self.assertEqual([cue[2] for cue in self.window.editor.project.sources[0].transcript], ["Hello world."])
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
