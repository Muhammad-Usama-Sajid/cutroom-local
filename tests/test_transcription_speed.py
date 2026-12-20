"""Fast transcription (owner's request 109): the sound is decoded once, its level is the same as before, Cutroom
cuts it at quiet moments into pieces of at most 30 s and whisper hears one piece per run, at normal priority.

The level, the piece plan and the piece frames are checked with FFmpeg alone; the whisper run needs a model
(test_media/models/ggml-*.bin, as tests/test_transcription.py)."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from speech_cleanup import loudness_windows
import transcription

ROOT = Path(__file__).resolve().parent.parent
HAVE_FFMPEG = bool(shutil.which("ffmpeg"))


def local_model():
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    folder = ROOT / "test_media" / "models"
    candidates = sorted(path for path in folder.glob("ggml-*.bin") if "silero" not in path.name) \
        if folder.is_dir() else []
    return candidates[0] if candidates else None


def ffmpeg(*arguments):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *arguments], check=True, capture_output=True,
                   timeout=120, **engine._process_options())


class PlanTests(unittest.TestCase):
    """plan_pieces: pieces of at most 30 s, cut in the middle of the quietest 400 ms of each piece's last 40 %."""

    def test_short_sound_is_one_piece(self):
        self.assertEqual(transcription.plan_pieces([-30.0] * 3000, 30 * 16000), [])

    def test_cuts_fall_in_the_quiet_moments_and_no_piece_is_longer_than_30_s(self):
        seconds = 95
        levels = [-25.0] * (seconds * 100)
        pauses = [(24_000, 24_600), (51_000, 51_500), (77_300, 77_800)]  # ms: one pause in each search range.
        for start, end in pauses:
            levels[start // 10:end // 10] = [-70.0] * ((end - start) // 10)
        levels[40_000 // 10:40_200 // 10] = [-80.0] * 20  # Quieter, but outside the search range (18-30 s).
        cuts = transcription.plan_pieces(levels, seconds * 16000)
        self.assertEqual(len(cuts), 3)
        for cut, (start, end) in zip(cuts, pauses):
            self.assertTrue(start * 16 <= cut <= end * 16, (cut / 16, start, end))
            self.assertEqual(cut % 16, 0, "Whole milliseconds")
        bounds = [0, *cuts, seconds * 16000]
        for first, last in zip(bounds, bounds[1:]):
            self.assertLessEqual(last - first, 30 * 16000)
        for first, last in zip(bounds[:-2], bounds[1:-1]):
            self.assertGreaterEqual(last - first, 18 * 16000, "At least 18 s, so two pieces never fit one queue")

    def test_steady_sound_is_cut_at_the_end_of_the_range(self):
        cuts = transcription.plan_pieces([-30.0] * 7000, 70 * 16000)
        self.assertTrue(all(cut % 16 == 0 for cut in cuts))
        self.assertEqual(len(cuts), 2)
        self.assertGreater(cuts[0], 29 * 16000, "The latest of equal places: as long a piece as possible")

    def test_missing_levels_still_give_pieces_of_30_s(self):
        self.assertEqual(transcription.plan_pieces([], 75 * 16000), [30 * 16000, 60 * 16000])

    def test_a_line_never_runs_past_the_end_of_the_piece_whisper_heard(self):
        cues = [[1000, 4000, "a"], [26000, 31500, "b"], [30000, 33000, "c"], [52000, 61000, "d"]]
        self.assertEqual(transcription.keep_in_pieces(cues, [30000 * 16, 58000 * 16]),
                         [[1000, 4000, "a"], [26000, 30000, "b"], [30000, 33000, "c"], [52000, 58000, "d"]])
        self.assertEqual(transcription.keep_in_pieces(cues, []), cues)


@unittest.skipUnless(HAVE_FFMPEG, "FFmpeg needed")
class DecodeOnceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-whisper-speed-")
        cls.root = Path(cls.directory.name)
        # A phone-like stereo 44.1 kHz recording: silence, a tone, noise and a quiet tone (and digital silence),
        # as 16-bit WAV and as AAC in an .m4a.
        cls.stereo = cls.root / "stereo.wav"
        ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo:d=0.5",
               "-f", "lavfi", "-i", "sine=f=330:r=44100:d=2",
               "-f", "lavfi", "-i", "anoisesrc=r=44100:a=0.05:d=1.5",
               "-f", "lavfi", "-i", "sine=f=900:r=44100:d=1",
               "-filter_complex", "[1]pan=stereo|c0=c0|c1=0.5*c0[t];[3]volume=0.01,pan=stereo|c0=c0|c1=c0[q];"
               "[2]pan=stereo|c0=c0|c1=c0[n];[0][t][n][q]concat=n=4:v=0:a=1[out]",
               "-map", "[out]", "-c:a", "pcm_s16le", str(cls.stereo))
        cls.aac = cls.root / "stereo.m4a"
        ffmpeg("-i", str(cls.stereo), "-c:a", "aac", "-b:a", "128k", str(cls.aac))
        cls.mono = cls.root / "mono.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=f=220:r=48000:d=3", "-af", "volume=0.3", "-c:a", "pcm_s16le", str(cls.mono))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_the_level_is_exactly_the_one_loudness_windows_measured(self):
        """The hallucination filter and the word edges get the same numbers as before, without a second decode
        (loudness_windows reads 16-bit samples from FFmpeg's astats: a stereo down-mix scaled not to clip)."""
        for media, starts in ((self.stereo, (0, 700)), (self.mono, (0, 700)), (self.aac, (700,))):
            duration = engine.probe_media(media).duration_ms
            for in_ms, span in ((0, duration), (700, 1800)):
                if in_ms not in starts:
                    continue
                with self.subTest(media=media.name, in_ms=in_ms):
                    floats, shorts = self.root / "x.f32", self.root / "x.s16"
                    count = transcription.decode_pcm(media, floats, levels_destination=shorts, in_ms=in_ms,
                                                     duration_ms=None if span == duration else span)
                    self.assertEqual(count, floats.stat().st_size // 4)
                    self.assertAlmostEqual(count / 16000, span / 1000, delta=0.06)
                    self.assertEqual(transcription.pcm_levels(shorts),
                                     loudness_windows(media, in_ms, span, window_ms=10))
                    self.assertEqual(transcription.pcm_levels(shorts, window_ms=50),
                                     loudness_windows(media, in_ms, span, window_ms=50))
                    floats.unlink()
                    shorts.unlink()

    def test_the_floats_are_the_samples_whisper_got_from_the_media(self):
        for media in (self.stereo, self.aac):
            floats = self.root / "w.f32"
            transcription.decode_pcm(media, floats)
            direct = subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), "-vn", "-af",
                                     "aformat=sample_rates=16000:channel_layouts=mono", "-f", "f32le", "-"],
                                    capture_output=True, check=True, timeout=60, **engine._process_options()).stdout
            self.assertEqual(floats.read_bytes(), direct, media.name)
            floats.unlink()

    def test_a_whole_aac_file_keeps_the_time_whisper_hears(self):
        """Whisper read a whole file without a seek; so does the level now. (loudness_windows seeks to 0, which in
        an .m4a made by FFmpeg moves the sound 23 ms early: the tone starting at 0.5 s read as 0.477 s.)"""
        floats, shorts = self.root / "a.f32", self.root / "a.s16"
        transcription.decode_pcm(self.aac, floats, levels_destination=shorts)
        levels = transcription.pcm_levels(shorts)
        self.assertEqual(next(index for index, level in enumerate(levels) if level > -40), 50, "The tone at 0.5 s")
        floats.unlink()
        shorts.unlink()

    def test_a_cancel_stops_the_decode(self):
        import threading
        stop = threading.Event()
        stop.set()
        with self.assertRaises(engine.RenderCancelled):
            transcription.decode_pcm(self.stereo, self.root / "c.f32", cancel_event=stop)

    def test_each_piece_reaches_whisper_as_one_frame_at_its_own_time(self):
        """The filters before whisper: one frame per planned piece, starting at the piece's own sample, so the
        filter runs whisper once per piece and the times stay the file's."""
        cuts = [16000 + 512, 2 * 16000 + 48]
        pcm = self.root / "p.f32"
        samples = transcription.decode_pcm(self.mono, pcm)
        self.assertEqual(samples, 3 * 16000)
        chain = transcription.piece_chain(cuts, samples) + "ashowinfo"
        shown = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-f", "f32le", "-ar", "16000", "-ch_layout",
                                "mono", "-i", str(pcm), "-af", chain, "-f", "null", "-"], capture_output=True,
                               text=True, timeout=60, **engine._process_options()).stderr
        frames = [(round(float(at) * 16000), int(count))
                  for at, count in re.findall(r"pts_time:([\d.]+) .*?nb_samples:(\d+)", shown)]
        self.assertEqual(frames, [(0, cuts[0]), (cuts[0], cuts[1] - cuts[0]), (cuts[1], samples - cuts[1])])
        self.assertEqual(transcription.piece_chain([], samples), "")
        pcm.unlink()


class CommandTests(unittest.TestCase):
    """What transcribe hands FFmpeg (the whisper run itself is replaced)."""

    def setUp(self):
        for patcher in (patch.dict(transcription._WHISPER_GPU, clear=True),
                        patch.object(transcription, "_WHISPER_GPU_FAILED", set()),
                        patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "gpu"})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.folder = tempfile.TemporaryDirectory(prefix="cutroom-whisper-cmd-")
        self.addCleanup(self.folder.cleanup)
        self.model = Path(self.folder.name) / "ggml-base.bin"
        self.model.write_bytes(b"m")
        (Path(self.folder.name) / transcription.VAD_FILE).write_bytes(b"v" * transcription.VAD_SIZE)
        self.calls = []

    def run_transcribe(self, seconds, *, gpu=1, levels=None, **options):
        samples = seconds * 16000

        def fake_decode(path, destination, *, levels_destination=None, **_kwargs):
            if destination is not None:
                Path(destination).write_bytes(b"\0" * 8)
            Path(levels_destination).write_bytes(b"\0" * 4)
            return samples if destination is not None else samples

        def fake_render(command, *args, **kwargs):
            if "-/af" in command:
                chain = Path(command[command.index("-/af") + 1]).read_text(encoding="utf-8")
            else:
                chain = command[command.index("-af") + 1]
            self.calls.append((command, kwargs, chain))
            destination = chain.split("destination='")[1].split("'")[0]
            Path(destination.replace("\\:", ":")).write_text('{"start":0,"end":900,"text":" hi"}\n', encoding="utf-8")
        info = type("Info", (), {"has_audio": True, "duration_ms": seconds * 1000})()
        quiet = levels if levels is not None else [-30.0] * (seconds * 100)
        with patch.object(transcription, "decode_pcm", side_effect=fake_decode), \
                patch.object(transcription, "pcm_levels", return_value=quiet), \
                patch.object(transcription, "whisper_gpu", return_value=gpu), \
                patch.object(engine, "_run_render", side_effect=fake_render), \
                patch.object(engine, "probe_media", return_value=info), \
                patch.object(engine, "discover_tools", return_value=("ffmpeg", "ffprobe")):
            return transcription.transcribe("talk.mp4", self.model, language="ur", clean=False, **options)

    def chain(self, number=-1):
        return self.calls[number][2]

    def test_whisper_reads_the_decoded_sound_in_planned_pieces_at_normal_priority(self):
        self.assertEqual(self.run_transcribe(95), [[0, 900, "hi"]])
        command, kwargs, _chain = self.calls[-1]
        chain = self.chain()
        self.assertTrue(kwargs.get("interactive"), "Normal priority, not queued behind an export")
        self.assertIn("f32le", command)
        self.assertNotIn("talk.mp4", command, "The media is not decoded a second time")
        self.assertIn("asegment=samples=", chain)
        self.assertEqual(chain.count("asetnsamples="), 4, "95 s: four pieces")
        self.assertIn("concat=n=4:v=0:a=1,whisper=", chain)
        self.assertNotIn("vad_model=", chain, "The filter's own voice-activity pass is not used: it was the slow part")
        self.assertIn(f"queue={transcription.PIECE_SECONDS}", chain)
        self.assertIn("use_gpu=1:gpu_device=1:threads=1", chain)

    def test_on_the_cpu_whisper_gets_one_thread_per_core(self):
        self.run_transcribe(10, gpu=None)
        self.assertIn(f"use_gpu=0:threads={transcription.CPU_FILTER_THREADS}", self.chain())
        self.assertNotIn("asegment", self.chain(), "10 s is one piece")

    def test_fixed_chunks_still_read_the_media(self):
        self.run_transcribe(95, vad=False)
        command = self.calls[-1][0]
        self.assertIn("talk.mp4", command)
        self.assertIn("queue=20", self.chain())
        self.assertNotIn("asegment", self.chain())

    def test_when_the_sound_cannot_be_decoded_first_whisper_reads_the_media_with_the_voice_activity_model(self):
        with patch.object(transcription, "decode_pcm", side_effect=engine.MediaError("no")):
            def fake_render(command, *args, **kwargs):
                chain = command[command.index("-af") + 1]
                self.calls.append((command, kwargs, chain))
                destination = chain.split("destination='")[1].split("'")[0]
                Path(destination.replace("\\:", ":")).write_text('{"start":0,"end":900,"text":" hi"}\n',
                                                                 encoding="utf-8")
            info = type("Info", (), {"has_audio": True, "duration_ms": 9000})()
            with patch.object(transcription, "whisper_gpu", return_value=1), \
                    patch.object(engine, "_run_render", side_effect=fake_render), \
                    patch.object(engine, "probe_media", return_value=info), \
                    patch.object(engine, "discover_tools", return_value=("ffmpeg", "ffprobe")):
                transcription.transcribe("talk.mp4", self.model, language="ur", clean=False)
        self.assertIn("talk.mp4", self.calls[-1][0])
        self.assertIn("vad_model=", self.chain())
        self.assertIn("threads=1", self.chain(), "The filter's voice-activity pass on one thread (it busy-waits)")

    def test_a_very_long_talk_passes_its_pieces_in_a_file(self):
        """Four hours are about 500 pieces: too long for a Windows command line."""
        self.run_transcribe(4 * 3600)
        command = self.calls[-1][0]
        self.assertIn("-/af", command)
        self.assertLess(engine.command_length(command), engine.MAX_COMMAND_CHARS)
        self.assertGreater(self.chain().count("asetnsamples="), 480)
        self.assertFalse(Path(command[command.index("-/af") + 1]).exists(), "The file is removed afterwards")

    def test_the_device_list_is_read_with_the_smallest_model_beside(self):
        folder = Path(self.folder.name)
        big, small = folder / "ggml-large-v3-turbo-q5_0.bin", folder / "ggml-tiny.bin"
        big.write_bytes(b"b" * 30)
        small.write_bytes(b"t" * 10)
        sizes = {**transcription.MODEL_FILES, "ggml-large-v3-turbo-q5_0.bin": (30, ""), "ggml-tiny.bin": (10, "")}
        with patch.dict(transcription.MODEL_FILES, sizes):
            self.assertEqual(transcription._probe_model(big), small)
            small.write_bytes(b"t" * 11)  # Not complete: not used.
            self.assertEqual(transcription._probe_model(big), big)


@unittest.skipUnless(HAVE_FFMPEG and local_model(), "FFmpeg with the whisper filter and a model file needed")
class SpeedRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not transcription.has_whisper_filter():
            raise unittest.SkipTest("This FFmpeg has no whisper filter.")
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-whisper-run-")
        cls.root = Path(cls.directory.name)
        sentences = ["Good morning everyone and welcome to the talk.", "Today we speak about patience and thanks.",
                     "Every morning is a new chance to do good.", "Be kind to your parents and your neighbours.",
                     "Thank you for listening to this short talk."]
        inputs, labels = [], []
        for number, sentence in enumerate(sentences * 2):
            inputs += ["-f", "lavfi", "-i", f"flite=text='{sentence}':voice=slt"]
            inputs += ["-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono:d=3.8"]
            labels += [f"[{2 * number}:a]", f"[{2 * number + 1}:a]"]
        cls.talk = cls.root / "talk.wav"
        ffmpeg(*inputs, "-filter_complex", "".join(labels) + f"concat=n={len(labels)}:v=0:a=1,aresample=16000[out]",
               "-map", "[out]", str(cls.talk))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_a_long_talk_comes_back_in_time_with_no_word_cut_at_a_piece_edge(self):
        duration = engine.probe_media(self.talk).duration_ms
        self.assertGreater(duration, 60_000, "Long enough for at least three pieces")
        words = transcription.transcribe(self.talk, local_model(), language="en", max_len=1)
        text = " ".join(word for _start, _end, word in words).lower()
        for expected in ("morning", "patience", "parents", "listening"):
            self.assertIn(expected, text)
        self.assertEqual(words, sorted(words))
        for start, end, _word in words:
            self.assertTrue(0 <= start < end <= duration + 500, (start, end, duration))
        pcm, shorts = self.root / "t.f32", self.root / "t.s16"
        samples = transcription.decode_pcm(self.talk, pcm, levels_destination=shorts)
        cuts = transcription.plan_pieces(transcription.pcm_levels(shorts), samples)
        self.assertGreaterEqual(len(cuts), 2)
        for cut in cuts:
            cut_ms = cut // 16
            inside = [word for word in words if word[0] + 100 < cut_ms < word[1] - 100]
            self.assertEqual(inside, [], f"A word runs across the cut at {cut_ms} ms")


if __name__ == "__main__":
    unittest.main()
