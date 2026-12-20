"""The speech-model benchmark (asr_bench.py; wave 2 J): word error rate with Urdu / Arabic spelling folding, the
references beside the clips (plain or timed), the times, and the report - with fake transcripts (no model, no
FFmpeg)."""

import json
from pathlib import Path
import tempfile
import unittest

import asr_bench
import transcription


class WerTests(unittest.TestCase):
    def test_the_same_words_score_zero_even_in_another_spelling(self):
        self.assertEqual(asr_bench.wer("the cat sat", "The cat, sat."), 0.0)
        # Arabic ya / kaf / ha against the Urdu letters, and harakat: the same words to a reader.
        self.assertEqual(asr_bench.wer("کیا یہ ٹھیک ہے", "كيا يه ٹھيك ہے"), 0.0)
        self.assertEqual(asr_bench.wer("بِسْمِ اللَّهِ", "بسم الله"), 0.0)

    def test_substitutions_deletions_and_insertions_count(self):
        self.assertAlmostEqual(asr_bench.wer("a b c d", "a x c d"), 0.25)
        self.assertAlmostEqual(asr_bench.wer("a b c d", "a c d"), 0.25)
        self.assertAlmostEqual(asr_bench.wer("a b c d", "a b c d e f"), 0.5)
        self.assertAlmostEqual(asr_bench.wer("a b", ""), 1.0)
        self.assertIsNone(asr_bench.wer("", "anything"), "no reference words: no score")


class RunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))
        for name in ("a_bayan.mp3", "b_lecture.mp4", "c_unknown.wav"):
            (self.folder / name).write_bytes(b"not really media")
        (self.folder / "notes.docx").write_bytes(b"not a clip")
        (self.folder / "a_bayan.ref.txt").write_text("یہ ایک بیان ہے", encoding="utf-8")
        (self.folder / "b_lecture.srt").write_text(
            "1\n00:00:00,000 --> 00:00:04,000\nfirst line here\n\n"
            "2\n00:00:30,000 --> 00:00:34,000\nlater words\n", encoding="utf-8")
        self.texts = {
            ("a_bayan.mp3", "good.bin"): "یہ ایک بیان ہے",
            ("a_bayan.mp3", "rough.bin"): "یہ ایک مکان",
            ("b_lecture.mp4", "good.bin"): "first line here later words",
            ("b_lecture.mp4", "rough.bin"): "first lime here",
            ("c_unknown.wav", "good.bin"): "some words",
            ("c_unknown.wav", "rough.bin"): "same words",
        }
        self.calls = []

    def transcribe(self, clip, model, language, limit_ms):
        self.calls.append((clip.name, model.name, language, limit_ms))
        if model.name == "broken.bin":
            raise RuntimeError("the model file is damaged")
        return [[0, 1000, self.texts[(clip.name, model.name)]]]

    def test_every_clip_with_every_model_and_the_scores(self):
        rows = asr_bench.run(self.folder, [Path("good.bin"), Path("rough.bin")], language="ur",
                             transcribe=self.transcribe, duration=lambda clip: 40.0)
        self.assertEqual(len(rows), 6, "three clips (not the .docx) x two models")
        by = {(row.clip, row.model): row for row in rows}
        self.assertEqual(by[("a_bayan.mp3", "good.bin")].wer, 0.0)
        self.assertAlmostEqual(by[("a_bayan.mp3", "rough.bin")].wer, 0.5)
        self.assertEqual(by[("b_lecture.mp4", "good.bin")].wer, 0.0, "the timed reference's text is used")
        self.assertIsNone(by[("c_unknown.wav", "good.bin")].wer, "no reference: no score, only the text")
        self.assertEqual(by[("a_bayan.mp3", "good.bin")].reference_words, 4)
        self.assertTrue(all(call[2] == "ur" and call[3] is None for call in self.calls))
        self.assertTrue(all(row.audio_s == 40.0 and row.time_s >= 0 for row in rows))

    def test_a_part_of_each_clip_scores_only_against_a_timed_reference(self):
        rows = asr_bench.run(self.folder, [Path("rough.bin")], seconds=10, transcribe=self.transcribe,
                             duration=lambda clip: 40.0)
        by = {row.clip: row for row in rows}
        self.assertIsNone(by["a_bayan.mp3"].wer, "a plain reference covers the whole clip, not its first 10 s")
        self.assertAlmostEqual(by["b_lecture.mp4"].wer, 1 / 3, msg="the SRT is cut to the first 10 s")
        self.assertTrue(all(call[3] == 10000 for call in self.calls))
        self.assertTrue(all(row.audio_s == 10.0 for row in rows))

    def test_a_failing_model_is_a_row_not_the_end_of_the_run(self):
        rows = asr_bench.run(self.folder, [Path("broken.bin"), Path("good.bin")], transcribe=self.transcribe,
                             duration=lambda clip: 5.0)
        broken = [row for row in rows if row.model == "broken.bin"]
        self.assertEqual(len(broken), 3)
        self.assertTrue(all("damaged" in row.error and row.wer is None for row in broken))
        self.assertEqual(len([row for row in rows if row.model == "good.bin"]), 3)

    def test_the_report_has_the_table_and_the_texts_side_by_side(self):
        rows = asr_bench.run(self.folder, [Path("good.bin"), Path("rough.bin")], transcribe=self.transcribe,
                             duration=lambda clip: 20.0)
        text = asr_bench.table(rows)
        self.assertIn("| good.bin | 3 | 0.0 % | 2 |", text)
        self.assertIn("The texts side by side", text)
        self.assertIn("یہ ایک مکان", text)
        out = self.folder / "report"
        json_path, md_path = asr_bench.write_report(rows, out)
        self.assertEqual(len(json.loads(json_path.read_text(encoding="utf-8"))), 6)
        self.assertEqual(md_path.read_text(encoding="utf-8"), text)

    def test_models_are_named_by_their_pinned_name_or_file(self):
        with tempfile.TemporaryDirectory() as data_dir:
            folder = transcription.model_dir(data_dir)
            folder.mkdir(parents=True)
            for name in ("ggml-small.bin", "ggml-large-v3-turbo-q5_0.bin"):
                (folder / name).write_bytes(b"m" * 2_000_000)
            self.assertEqual([path.name for path in asr_bench.model_files(data_dir)],
                             ["ggml-large-v3-turbo-q5_0.bin", "ggml-small.bin"])
            chosen = asr_bench.model_files(data_dir, ["large-v3-turbo-q5_0", "ggml-small.bin"])
            self.assertEqual([path.name for path in chosen], ["ggml-large-v3-turbo-q5_0.bin", "ggml-small.bin"])
            with self.assertRaises(SystemExit):
                asr_bench.model_files(data_dir, ["medium"])


class AccurateModeTests(unittest.TestCase):
    def test_accurate_is_the_pinned_turbo_model(self):
        name = transcription.MODES["accurate"]
        file_name = transcription.MODELS[name][0]
        self.assertEqual(file_name, "ggml-large-v3-turbo-q5_0.bin")
        size, sha = transcription.MODEL_FILES[file_name]
        self.assertEqual((size, sha[:12]), (574041195, "394221709cd5"))
        self.assertIn("turbo", transcription.MODE_WORDS["accurate"])


if __name__ == "__main__":
    unittest.main()
