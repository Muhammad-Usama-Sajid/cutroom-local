"""Speech cleanup candidates (speech_cleanup.py): fillers, repeated takes and noise
bursts are found for review from word timings; nothing changes until ticked.

Detectors are checked on fixed word lists (deterministic). The whisper word-level
pass and the loudness windows run on synthesized speech when a model is present."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from project import Clip, Editor, Project
import speech_cleanup as cleanup

ROOT = Path(__file__).resolve().parent.parent


def local_model():
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    folder = ROOT / "test_media" / "models"
    candidates = sorted(folder.glob("ggml-*.bin")) if folder.is_dir() else []
    candidates = [path for path in candidates if "silero" not in path.name]  # Not the voice-activity model.
    return candidates[0] if candidates else None


class DetectorTests(unittest.TestCase):
    def words(self, text, step=400):
        return [(i * step, i * step + 300, word) for i, word in enumerate(text.split())]

    def test_fillers_single_and_two_word_any_language(self):
        words = self.words("so um I think uh-huh this is یعنی fine Hmm")
        found = cleanup.filler_candidates(words, cleanup.filler_words())
        self.assertEqual([(text, start) for start, _end, _kind, text in found],
                         [("um", 400), ("uh-huh", 1600), ("یعنی", 2800), ("hmm", 3600)])
        self.assertTrue(all(kind == "filler" for _s, _e, kind, _t in found))
        custom = cleanup.filler_candidates(self.words("well basically it works"), cleanup.filler_words(extra=["basically"]))
        self.assertEqual([t for _s, _e, _k, t in custom], ["basically"])

    def test_repeated_takes_and_stutters(self):
        words = self.words("I want to I want to say that the the plan is good")
        found = cleanup.repeat_candidates(words)
        self.assertEqual([(text, start, end) for start, end, _kind, text in found],
                         [("i want to", 0, 1100), ("the", 3200, 3500)])
        self.assertEqual(cleanup.repeat_candidates(self.words("a a b b")), [], "Tiny tokens are not stutters")
        self.assertEqual(cleanup.repeat_candidates(self.words("we go now")), [])
        # A near-identical restart counts (one word differs out of four).
        close = self.words("so we will start so we will begin today")
        self.assertEqual([t for _s, _e, _k, t in cleanup.repeat_candidates(close)], ["so we will start"])

    def test_noise_bursts_outside_words_with_length_limits(self):
        quiet, loud = -40.0, -10.0
        levels = [quiet] * 4 + [loud] * 4 + [quiet] * 10 + [loud] * 2 + [quiet] * 4 + [loud] * 30 + [quiet]
        words = [(0, 150, "hi"), (1200, 1400, "there")]
        found = cleanup.burst_candidates(levels, words)
        # "hi" (+100 ms) covers the first loud window, so the first burst starts at 250 ms; the
        # 100 ms burst at 900 ms stands alone; the 1.5 s burst from 1200 ms is partly spoken and
        # then too long to be a cough.
        self.assertEqual(found, [(250, 400, "noise", ""), (900, 1000, "noise", "")], found)

    def test_timeline_mapping_pads_and_clips(self):
        clip = Clip("c", "s", "v1", 10_000, 500, 2000)
        ranges = cleanup.to_timeline(clip, [(100, 400, "filler", "um"), (1900, 2600, "noise", ""), (0, 50, "repeat", "x")])
        self.assertEqual(ranges, [(10_140, 10_360, "filler", "um"), (11_940, 12_000, "noise", "")])


@unittest.skipUnless(shutil.which("ffmpeg") and local_model(), "FFmpeg with the whisper filter and a model file needed")
class WordPassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import transcription
        if not transcription.has_whisper_filter():
            raise unittest.SkipTest("This FFmpeg has no whisper filter.")
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-cleanup-")
        cls.root = Path(cls.directory.name)
        cls.speech = cls.root / "speech.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "flite=text='We will start now. We will start the meeting now.':voice=slt",
                        "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.speech)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_word_level_pass_and_loudness_windows(self):
        project = Project.new()
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.speech))
        duration = editor.project.source(source_id).duration_ms
        clip_id = editor.add_clip(source_id, "v1", start_ms=5000, in_ms=0, duration_ms=duration)
        words = cleanup.clip_words(editor.project, clip_id, local_model(), language="en")
        self.assertGreaterEqual(len(words), 6, words)
        self.assertEqual([w[0] for w in words], sorted(w[0] for w in words))
        self.assertTrue(all(0 <= start < end <= duration + 1500 for start, end, _t in words), words)
        text = " ".join(t for _s, _e, t in words).lower()
        self.assertIn("start", text)
        levels = cleanup.loudness_windows(self.speech, 0, duration)
        self.assertGreaterEqual(len(levels), 40, "At least two seconds of 50 ms windows")  # The sound may end before the picture.
        self.assertLessEqual(len(levels), duration // cleanup.BURST_WINDOW_MS + 2)
        self.assertTrue(any(level > -30 for level in levels), "Speech is audible in the windows")
        candidates = cleanup.find_candidates(editor.project, clip_id, local_model(), language="en")
        for start, end, kind, _text in candidates:
            self.assertTrue(5000 <= start < end <= 5000 + duration, (start, end, kind))
            self.assertIn(kind, ("filler", "repeat", "noise", "voiced"))  # voiced: heard, no word (speech map)


if __name__ == "__main__":
    unittest.main()
