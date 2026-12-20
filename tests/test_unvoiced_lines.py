"""No invented words on a video without talk (the owner's edit of 1 Dec 2026, IMG_0012: a 28.8 s classroom video).

The speech map heard a voice there for 0.6 s in all (1.98-2.14 s, 3.78-4.06 s, 28.18-28.36 s), yet whisper wrote
"The first step is to the left side of the wall." over the whole video, and the edit built its title and captions
on it. A line is now kept only when a voice is heard under most of its words. The maps below are those measured
runs; the talk map is IMG_7188's first runs (a real talk: 61 % of it is voice)."""

import unittest
from unittest import mock

import speech_map
import transcription

CLASSROOM_VOICE = [(1980, 2140), (3780, 4060), (28180, 28360)]
CLASSROOM_WORDS = [[0, 2210, "The"], [2210, 5890, "first"], [5890, 8840, "step"], [8840, 10320, "is"],
                   [10320, 11800, "to"], [11800, 14400, "the"], [14400, 16960, "left"], [16960, 20000, "side"],
                   [20000, 21800, "of"], [21800, 23600, "the"], [23600, 28800, "wall."]]
TALK_VOICE = [(1240, 2160), (2780, 4300), (5100, 5660), (7360, 9740)]
TALK_WORDS = [[1240, 1500, "If"], [1500, 1800, "you"], [1800, 2160, "want"], [2780, 3200, "to"],
              [3200, 3700, "be"], [3700, 4300, "a"], [5100, 5660, "video"], [7360, 8000, "editor"],
              [8000, 9000, "start"], [9000, 9740, "today"]]


def voice_map(runs, length_ms: int):
    """A speech map with SPEECH in ``runs`` and NOISE everywhere else (a loud room)."""
    frames = length_ms // speech_map.FRAME_MS
    classes = [speech_map.NOISE] * frames
    for start, end in runs:
        for index in range(start // speech_map.FRAME_MS, min(frames, end // speech_map.FRAME_MS)):
            classes[index] = speech_map.SPEECH
    return speech_map.SpeechMap([-30.0] * frames, [1e-3] * frames, classes, -40.0, -20.0)


class UnvoicedLinesTests(unittest.TestCase):
    def test_the_classroom_lines_are_left_out_with_their_words(self):
        heard = voice_map(CLASSROOM_VOICE, 28800)
        lines = transcription.group_words(CLASSROOM_WORDS)
        kept, words, left_out = transcription.unvoiced_lines(lines, CLASSROOM_WORDS, heard)
        self.assertEqual(kept, [], "no line of invented words")
        self.assertEqual(words, [])
        self.assertTrue(left_out)
        self.assertTrue(all(line[3] == transcription.UNVOICED_REASON for line in left_out))
        self.assertEqual(sum(len(line[4]) for line in left_out), len(CLASSROOM_WORDS))

    def test_a_real_talk_keeps_every_line_and_word(self):
        heard = voice_map(TALK_VOICE, 12000)
        lines = transcription.group_words(TALK_WORDS)
        kept, words, left_out = transcription.unvoiced_lines(lines, TALK_WORDS, heard)
        self.assertEqual(left_out, [])
        self.assertEqual(words, TALK_WORDS)
        self.assertEqual(len(kept), len(lines))

    def test_a_line_whose_word_times_drift_into_the_pause_keeps(self):
        # A long talk (tests/test_transcription_speed): whisper put "speak about patience" in the 3.8 s silence
        # after the voice; the line as a whole still has its voice.
        heard = voice_map([(38400, 40900)], 46000)
        words = [[38400, 39370, "Today"], [39370, 40690, "we"], [40690, 40760, "speak"], [40760, 41700, "about"],
                 [41700, 43250, "patience"], [43250, 43830, "and"], [43830, 45040, "thanks."]]
        kept, kept_words, left_out = transcription.unvoiced_lines(
            [[38400, 45040, "Today we speak about patience and thanks."]], words, heard)
        self.assertEqual((len(kept), len(kept_words), left_out), (1, 7, []))

    def test_lines_without_word_times_are_judged_the_same(self):
        heard = voice_map(CLASSROOM_VOICE, 28800)
        kept, _words, left_out = transcription.unvoiced_lines(
            [[0, 14400, "The first step is to the"], [14400, 28800, "left side of the wall."]], None, heard)
        self.assertEqual((kept, len(left_out)), ([], 2))
        talk = voice_map(TALK_VOICE, 12000)
        kept, _words, left_out = transcription.unvoiced_lines([[1240, 4300, "If you want to be a"]], None, talk)
        self.assertEqual((len(kept), left_out), (1, []))

    def test_singing_or_recitation_heard_as_music_counts_as_voice(self):
        frames = 5000 // speech_map.FRAME_MS
        heard = speech_map.SpeechMap([-30.0] * frames, [1e-3] * frames, [speech_map.MUSIC] * frames, -40.0, -20.0)
        line = [[0, 5000, "بسم الله الرحمن الرحيم"]]
        kept, _words, left_out = transcription.unvoiced_lines(line, None, heard)
        self.assertEqual((kept, left_out), (line, []))

    def test_times_of_a_part_of_the_recording_are_read_from_its_start(self):
        heard = voice_map([(10000 + start, 10000 + end) for start, end in TALK_VOICE], 25000)
        lines = transcription.group_words(TALK_WORDS)
        kept, _words, left_out = transcription.unvoiced_lines(lines, TALK_WORDS, heard, in_ms=10000)
        self.assertEqual((len(kept), left_out), (len(lines), []))
        _kept, _words, left_out = transcription.unvoiced_lines(lines, TALK_WORDS, heard, in_ms=0)
        self.assertTrue(left_out, "read from the wrong start, the voice is not under the words")

    def test_without_a_map_nothing_is_left_out(self):
        lines = transcription.group_words(CLASSROOM_WORDS)
        kept, words, left_out = transcription.unvoiced_lines(lines, CLASSROOM_WORDS, None)
        self.assertEqual((len(kept), len(words), left_out), (len(lines), len(CLASSROOM_WORDS), []))

    def test_transcribe_leaves_the_unvoiced_lines_out_and_lists_them(self):
        heard = voice_map(CLASSROOM_VOICE, 28800)
        with mock.patch.object(transcription, "_voice_map", return_value=heard):
            lines, words, left_out = transcription.filter_hallucinations(
                transcription.group_words(CLASSROOM_WORDS), CLASSROOM_WORDS, None)
            self.assertTrue(lines, "the level test alone keeps them (the room was loud)")
            result = transcription.unvoiced_lines(lines, words, transcription._voice_map("x"))
        self.assertEqual(result[0], [])


if __name__ == "__main__":
    unittest.main()
