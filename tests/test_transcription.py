"""Offline transcription through FFmpeg's whisper filter (whisper.cpp).

The parser is checked on every output shape the filter may write. The real
transcription runs only when a model file is available (CUTROOM_WHISPER_MODEL
or test_media/models/ggml-*.bin): synthesized speech must come back as text
with timings inside the clip."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
import transcription

ROOT = Path(__file__).resolve().parent.parent


def local_model():
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    candidates = sorted((ROOT / "test_media" / "models").glob("ggml-*.bin")) if (ROOT / "test_media" / "models").is_dir() else []
    candidates = [path for path in candidates if "silero" not in path.name]  # Not the voice-activity model.
    return candidates[0] if candidates else None


class TranscriptionParserTests(unittest.TestCase):
    def test_parses_arrays_objects_lines_and_time_strings(self):
        array = '[{"start": 0, "end": 1500, "text": " Hello world "}, {"start": 1500, "end": 3000, "text": "again"}]'
        self.assertEqual(transcription.parse_segments(array), [[0, 1500, "Hello world"], [1500, 3000, "again"]])
        wrapped = '{"transcription": [{"timestamps": {"from": "00:00:00,000", "to": "00:00:02,500"}, "text": "hi"}]}'
        self.assertEqual(transcription.parse_segments(wrapped), [[0, 2500, "hi"]])
        offsets = '{"offsets": {"from": 10, "to": 20}, "text": "a"}\n{"offsets": {"from": 20, "to": 30}, "text": "b"}\n'
        self.assertEqual(transcription.parse_segments(offsets), [[10, 20, "a"], [20, 30, "b"]])
        self.assertEqual(transcription.parse_segments('[{"start": 5, "end": 5, "text": "empty"}, {"start": 1, "end": 2, "text": "  "}]'), [])
        self.assertEqual(transcription.parse_segments(""), [])

    def test_whisper_lines_whose_words_broke_the_json_are_kept(self):
        """FFmpeg's whisper filter writes the words unescaped: a quote or a backslash made the line invalid JSON and
        the words were silently dropped."""
        lines = "\n".join([
            r'{"start":0,"end":1500,"text":" He said "wait" now","language":"en"}',
            r'{"start":1500,"end":2600,"text":" path C:\x and \"q\"","language":"en"}',
            r'{"start":2600,"end":3000,"text":" fine","language":"en"}',
            r'{"start":3000,"end":3900,"text":" no language "here""}',
            r'{not a whisper line}',
        ])
        self.assertEqual(transcription.parse_segments(lines),
                         [[0, 1500, 'He said "wait" now'], [1500, 2600, r'path C:\x and \"q\"'],
                          [2600, 3000, "fine"], [3000, 3900, 'no language "here"']])

    def test_models_and_languages_are_described(self):
        self.assertIn("small", transcription.MODELS)
        self.assertIn("ur", transcription.LANGUAGES)
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(transcription.available_models(folder), [])
            (transcription.model_dir(folder)).mkdir(parents=True)
            (transcription.model_dir(folder) / "ggml-tiny.bin").write_bytes(b"x" * 2_000_000)
            self.assertEqual([p.name for p in transcription.available_models(folder)], ["ggml-tiny.bin"])
            # The best first (the owner's IMG_7188 edit, 17 Nov 2026: name order gave "base", the weakest on Urdu).
            for name in ("ggml-base.bin", "ggml-small.bin", "ggml-large-v3-turbo-q5_0.bin", "ggml-medium.bin"):
                (transcription.model_dir(folder) / name).write_bytes(b"x" * 2_000_000)
            self.assertEqual([p.name for p in transcription.available_models(folder)],
                             ["ggml-large-v3-turbo-q5_0.bin", "ggml-medium.bin", "ggml-small.bin", "ggml-base.bin",
                              "ggml-tiny.bin"])


# whisper.cpp's device list as FFmpeg 9.0.2 printed it on the owner's RTX 2060 laptop (14 Nov 2026, -loglevel debug).
DEVICE_LOG = (
    "[Parsed_whisper_0 @ 000002227b8c1800] whisper_init_with_params_no_state: use gpu    = 0\n"
    "[Parsed_whisper_0 @ 000002227b8c1800] ggml_vulkan: Found 2 Vulkan devices:\n"
    "[Parsed_whisper_0 @ 000002227b8c1800] ggml_vulkan: 0 = Intel(R) UHD Graphics 630 (Intel Corporation) | uma: 1 | "
    "fp16: 1 | bf16: 0 | fp4: 0 | warp size: 32 | shared memory: 32768 | int dot: 0 | matrix cores: none\n"
    "[Parsed_whisper_0 @ 000002227b8c1800] ggml_vulkan: 1 = NVIDIA GeForce RTX 2060 (NVIDIA) | uma: 0 | fp16: 1 | "
    "bf16: 0 | fp4: 0 | warp size: 32 | shared memory: 49152 | int dot: 1 | matrix cores: none\n"
    "[Parsed_whisper_0 @ 000002227b8c1800] whisper_backend_init_gpu: no GPU found\n")
BUILT_IN_ONLY = DEVICE_LOG.split("ggml_vulkan: 1 =")[0]


class WhisperGraphicsCardTests(unittest.TestCase):
    """R42: whisper runs on the separate graphics card when allowed, on the CPU otherwise or when the card fails."""

    def setUp(self):
        for patcher in (patch.dict(transcription._WHISPER_GPU, clear=True),
                        patch.object(transcription, "_WHISPER_GPU_FAILED", set()),
                        patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "gpu"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def devices(self, stderr, code=0):
        return patch.object(transcription.proc_guard, "run",
                            return_value=subprocess.CompletedProcess([], code, "", stderr))

    def test_the_device_list_is_read_once_and_the_separate_card_is_chosen(self):
        with self.devices(DEVICE_LOG) as run:
            self.assertEqual(transcription.whisper_devices("ffmpeg", "model.bin"),
                             [(0, "Intel(R) UHD Graphics 630 (Intel Corporation)", True),
                              (1, "NVIDIA GeForce RTX 2060 (NVIDIA)", False)])
            self.assertEqual(transcription.whisper_gpu("ffmpeg", "model.bin"), 1, "The RTX 2060, not the UHD 630")
        run.assert_called_once()
        self.assertIn("use_gpu=0", run.call_args[0][0][run.call_args[0][0].index("-af") + 1],
                      "The list is read without loading the model on a graphics card")
        transcription._WHISPER_GPU.clear()
        with self.devices(BUILT_IN_ONLY):
            self.assertEqual(transcription.whisper_gpu("ffmpeg", "model.bin"), 0, "Only one inside the processor")
        transcription._WHISPER_GPU.clear()
        with self.devices("no vulkan here"):
            self.assertIsNone(transcription.whisper_gpu("ffmpeg", "model.bin"))
        transcription._WHISPER_GPU.clear()
        with self.devices("failed to open 'model.bin'", code=1):
            self.assertIsNone(transcription.whisper_devices("ffmpeg", "model.bin"))
        self.assertNotIn("ffmpeg", transcription._WHISPER_GPU, "A model that did not load is not remembered")

    def test_the_cpu_setting_never_reads_the_list(self):
        with patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "cpu"}), \
                patch.object(transcription.proc_guard, "run", side_effect=AssertionError("not read")):
            self.assertIsNone(transcription.whisper_gpu("ffmpeg", "model.bin"))

    def test_the_option_is_passed_and_a_failure_on_the_card_runs_again_on_the_cpu(self):
        chains = []

        def fake_render(command, *_args, **_kwargs):
            chain = command[command.index("-af") + 1]
            chains.append(chain)
            if "use_gpu=1" in chain:
                raise engine.MediaError("ggml_vulkan: Device memory allocation failed")
            destination = chain.split("destination='")[1].split("'")[0]
            Path(destination.replace("\\:", ":")).write_text('{"start":0,"end":900,"text":" hi"}\n',
                                                             encoding="utf-8")
        info = type("Info", (), {"has_audio": True, "duration_ms": 2000})()
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "ggml-base.bin"
            model.write_bytes(b"m")
            with self.devices(DEVICE_LOG), patch.object(engine, "_run_render", side_effect=fake_render), \
                    patch.object(engine, "probe_media", return_value=info), \
                    patch.object(engine, "discover_tools", return_value=("ffmpeg", "ffprobe")), \
                    self.assertLogs("cutroom", "INFO") as logged:
                cues = transcription.transcribe("talk.mp4", model, language="en", vad=False, clean=False)
                self.assertEqual(cues, [[0, 900, "hi"]])
                self.assertIn("use_gpu=1:gpu_device=1", chains[0])
                self.assertIn("use_gpu=0", chains[1], "Run again on the CPU")
                transcription.transcribe("talk.mp4", model, language="en", vad=False, clean=False)
                self.assertIn("use_gpu=0", chains[2], "The card is not tried again in this process")
                with patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "cpu"}):
                    transcription._WHISPER_GPU_FAILED.clear()
                    transcription.transcribe("talk.mp4", model, language="en", vad=False, clean=False)
                    self.assertIn("use_gpu=0", chains[3], "The CPU-only setting")
        self.assertEqual(len(chains), 4)
        self.assertIn("Whisper failed on the graphics card", logged.output[0])


@unittest.skipUnless(shutil.which("ffmpeg") and local_model(), "FFmpeg with the whisper filter and a model file needed")
class TranscriptionRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not transcription.has_whisper_filter():
            raise unittest.SkipTest("This FFmpeg has no whisper filter.")
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-whisper-")
        cls.root = Path(cls.directory.name)
        cls.speech = cls.root / "speech.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "flite=text='Hello world. This is a test of the local editor.':voice=slt",
                        "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=10", "-shortest",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.speech)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_synthesized_speech_comes_back_as_text_with_timings(self):
        progress = []
        cues = transcription.transcribe(self.speech, local_model(), language="en", progress=progress.append)
        self.assertTrue(cues, "No transcript")
        text = " ".join(line for _start, _end, line in cues).lower()
        self.assertIn("hello", text)
        self.assertIn("test", text)
        duration = engine.probe_media(self.speech).duration_ms
        for start, end, _line in cues:
            self.assertTrue(0 <= start < end <= duration + 1500, (start, end, duration))
        self.assertEqual(cues, sorted(cues))

    def test_with_the_voice_activity_model_speech_around_a_long_tone_is_found_and_the_tone_is_not(self):
        """R2 item 1: whisper.cpp's voice-activity model finds the speech first, so both phrases come back at their
        times and the 18 s tone between them (music-like, no words) is not transcribed."""
        vad = transcription.vad_model_for(local_model())
        if vad is None:
            self.skipTest(f"{transcription.VAD_FILE} is not beside the test model")
        mixed = self.root / "speech-tone-speech.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y",
                        "-f", "lavfi", "-i", "flite=text='Good morning everyone.':voice=slt",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=8000:duration=18",
                        "-f", "lavfi", "-i", "flite=text='Thank you for listening.':voice=slt",
                        "-filter_complex", "[0:a]aresample=16000[a];[1:a]aresample=16000,volume=0.3[b];"
                        "[2:a]aresample=16000[c];[a][b][c]concat=n=3:v=0:a=1[out]", "-map", "[out]", str(mixed)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        cues = transcription.transcribe(mixed, local_model(), language="en")
        text = " ".join(line for _start, _end, line in cues).lower()
        self.assertIn("morning", text)
        self.assertIn("listening", text)
        late = [cue for cue in cues if "listening" in cue[2].lower()]
        self.assertGreater(late[0][0], 15000, "The second phrase keeps its time after the tone")
        inside = [cue for cue in cues if cue[0] > 4000 and cue[1] < 19000]
        self.assertEqual(inside, [], "Nothing is transcribed in the middle of the tone")

    def test_the_voice_activity_model_is_used_only_when_the_sound_cannot_be_decoded_first(self):
        """Request 109 (15 Nov 2026): the filter's own voice-activity pass was the slow part (it read the whole
        waiting sound again every 0.6 s on the CPU and started whisper at almost every pause); Cutroom now decodes
        the sound once and cuts it at quiet moments itself (tests/test_transcription_speed.py). The model is still
        given to the filter when the sound cannot be decoded first."""
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / "ggml-base.bin"
            model.write_bytes(b"m")
            (Path(folder) / transcription.VAD_FILE).write_bytes(b"v" * transcription.VAD_SIZE)
            commands = []

            def fake_render(command, *_args, **_kwargs):
                commands.append(command)
                destination = command[command.index("-af") + 1].split("destination='")[1].split("'")[0]
                Path(destination.replace("\\:", ":")).write_text('{"start":0,"end":900,"text":" hi"}\n',
                                                                 encoding="utf-8")
            with patch.object(engine, "_run_render", side_effect=fake_render):
                cues = transcription.transcribe(self.speech, model, language="en")
                self.assertEqual(cues, [[0, 900, "hi"]])
                chain = commands[-1][commands[-1].index("-af") + 1]
                self.assertNotIn("vad_model=", chain)
                self.assertIn(f"queue={transcription.PIECE_SECONDS}", chain)
                with patch.object(transcription, "decode_pcm", side_effect=engine.MediaError("not decoded")):
                    transcription.transcribe(self.speech, model, language="en")
                chain = commands[-1][commands[-1].index("-af") + 1]
                self.assertIn("vad_model=", chain)
                self.assertIn(f"queue={transcription.VAD_QUEUE_SECONDS}", chain)
                transcription.transcribe(self.speech, model, language="en", vad=False)
                chain = commands[-1][commands[-1].index("-af") + 1]
                self.assertNotIn("vad_model=", chain)
                self.assertIn("queue=20", chain)


if __name__ == "__main__":
    unittest.main()
