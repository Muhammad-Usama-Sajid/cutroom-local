"""Push-to-talk voice commands (decision Q22): a short synthetic command is transcribed offline through the whisper
filter from a pipe (no sound on disk, nothing left behind) when the test model is present, skipped with a reason
when not; PushToTalk records only between press and release, refuses a slip of the hand, brings the words back in
the main thread and they run as a quick command; the first-time microphone note; no network anywhere."""

import inspect
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
import quick_commands
import transcription
import voice_commands

ROOT = Path(__file__).resolve().parent.parent


def local_model():
    configured = os.environ.get("CUTROOM_WHISPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    folder = ROOT / "test_media" / "models"
    candidates = sorted(folder.glob("ggml-*.bin")) if folder.is_dir() else []
    candidates = [path for path in candidates if "silero" not in path.name]
    return candidates[0] if candidates else None


def synthetic_pcm(text: str) -> bytes:
    """16 kHz mono 16-bit speech from FFmpeg's flite voice, straight from a pipe (no file)."""
    ffmpeg, _probe = engine.discover_tools()
    result = subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                             f"flite=text='{text}':voice=slt", "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"],
                            capture_output=True, check=True, timeout=60, **engine._process_options())
    return result.stdout


def _wait(app, condition, seconds=60) -> bool:
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class FakeRecorder:
    """Records nothing: it only remembers when it was started and stopped and hands back silence of a length."""

    def __init__(self, seconds: float = 1.0):
        self.seconds, self.recording, self.starts, self.stops = seconds, False, 0, 0
        self.sample_rate, self.channels, self.sample_format = voice_commands.SAMPLE_RATE, 1, "s16le"

    def start(self):
        self.recording = True
        self.starts += 1

    def stop(self) -> bytes:
        self.recording = False
        self.stops += 1
        return bytes(int(self.seconds * voice_commands.SAMPLE_RATE) * 2)


class OfflineTranscriptionTests(unittest.TestCase):
    def setUp(self):
        if not local_model():
            self.skipTest("No whisper model in test_media/models (or CUTROOM_WHISPER_MODEL): the offline "
                          "transcription of a voice command cannot run here.")
        if not transcription.has_whisper_filter():
            self.skipTest("This FFmpeg has no whisper filter.")

    def test_a_synthetic_command_through_a_pipe_comes_back_as_words_and_a_quick_command(self):
        before = set(Path(tempfile.gettempdir()).glob("cutroom-voice-*"))
        pcm = synthetic_pcm("split here")
        self.assertGreater(len(pcm), voice_commands.SAMPLE_RATE)  # more than half a second of sound
        started = time.perf_counter()
        words = voice_commands.transcribe_pcm(pcm, local_model(), language="en")
        took = time.perf_counter() - started
        self.assertIn("split", words.lower(), words)
        understood = quick_commands.understand(words)
        self.assertIsInstance(understood, quick_commands.QuickCommand, getattr(understood, "reason", ""))
        self.assertEqual(understood.intent, "split")
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("cutroom-voice-*")) - before, set(),
                         "nothing is left on disk after transcription")
        self.assertLess(took, 120, "the whisper filter on a one-second command should not take minutes")

    def test_silence_gives_no_words(self):
        self.assertEqual(voice_commands.transcribe_pcm(b"", local_model()), "")


class GraphicsCardTests(unittest.TestCase):
    """R42: a voice command runs whisper on the graphics card Transcribe chooses (not whisper's own first device, the
    Intel chip on the owner's laptop), and on the CPU when the setting says so or the card fails."""

    def setUp(self):
        for patcher in (mock.patch.object(transcription, "_WHISPER_GPU_FAILED", set()),
                        mock.patch.object(engine, "discover_tools", return_value=("ffmpeg", "ffprobe"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = Path(folder.name) / "ggml-base.bin"
        self.model.write_bytes(b"m")
        self.chains = []

    def fake_ffmpeg(self, fail_on_card=False):
        def run(command, **_kwargs):
            chain = command[command.index("-af") + 1]
            self.chains.append(chain)
            if fail_on_card and "use_gpu=1" in chain:
                return subprocess.CompletedProcess(command, 1, b"", b"ggml_vulkan: Device memory allocation failed")
            destination = chain.split("destination='")[1].split("'")[0].replace("\\:", ":")
            Path(destination).write_text('{"start":0,"end":900,"text":" split here"}\n', encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, b"", b"")
        return mock.patch.object(voice_commands.proc_guard, "run", side_effect=run)

    def test_the_separate_card_is_used(self):
        with mock.patch.object(transcription, "whisper_gpu", return_value=1) as choice, self.fake_ffmpeg():
            self.assertEqual(voice_commands.transcribe_pcm(b"\0\0" * 8000, self.model, language="en"), "split here")
        choice.assert_called_once_with("ffmpeg", self.model)
        self.assertEqual(len(self.chains), 1)
        self.assertIn(":use_gpu=1:gpu_device=1:", self.chains[0])

    def test_the_cpu_setting_turns_the_card_off(self):
        with mock.patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "cpu"}), self.fake_ffmpeg():
            self.assertEqual(voice_commands.transcribe_pcm(b"\0\0" * 8000, self.model, language="en"), "split here")
        self.assertEqual(len(self.chains), 1, "The device list is not read on the CPU setting")
        self.assertIn(":use_gpu=0:", self.chains[0], "whisper's own default (the first card) is not left on")

    def test_a_failure_on_the_card_runs_again_on_the_cpu_and_the_card_is_not_tried_again(self):
        before = set(Path(tempfile.gettempdir()).glob("cutroom-voice-*"))
        with mock.patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "gpu"}), \
                mock.patch.object(transcription, "whisper_devices", return_value=[(1, "RTX 2060", False)]), \
                self.fake_ffmpeg(fail_on_card=True), self.assertLogs("cutroom", "INFO") as logged:
            self.assertEqual(voice_commands.transcribe_pcm(b"\0\0" * 8000, self.model, language="en"), "split here")
            self.assertEqual(voice_commands.transcribe_pcm(b"\0\0" * 8000, self.model, language="en"), "split here")
        self.assertEqual(len(self.chains), 3)
        self.assertIn("use_gpu=1:gpu_device=1", self.chains[0])
        self.assertIn("use_gpu=0", self.chains[1], "Run again on the CPU")
        self.assertIn("use_gpu=0", self.chains[2], "The card is not tried again in this process")
        self.assertIn("Whisper failed on the graphics card", logged.output[0])
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("cutroom-voice-*")) - before, set(),
                         "No words file left behind")


class PushToTalkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _talk(self, recorder, words="split here", error=None):
        def transcribe(pcm, model, **_options):
            self.assertIsInstance(pcm, bytes)
            self.assertGreater(len(pcm), 0)
            if error:
                raise engine.MediaError(error)
            return words
        talk = voice_commands.PushToTalk(Path("fake-model.bin"), recorder=recorder, transcribe=transcribe)
        heard, failed, states = [], [], []
        talk.heard.connect(heard.append)
        talk.failed.connect(failed.append)
        talk.state.connect(states.append)
        return talk, heard, failed, states

    def test_records_only_between_press_and_release_and_brings_the_words_back(self):
        recorder = FakeRecorder(seconds=1.2)
        talk, heard, failed, states = self._talk(recorder)
        self.assertFalse(recorder.recording)
        talk.release()  # Without a press: nothing happens.
        self.assertEqual((recorder.starts, recorder.stops), (0, 0))
        talk.press()
        self.assertTrue(recorder.recording)
        self.assertEqual(states, ["recording"])
        talk.press()  # Pressed again while recording: one recording, not two.
        self.assertEqual(recorder.starts, 1)
        talk.release()
        self.assertFalse(recorder.recording, "nothing is recorded after the button is let go")
        self.assertTrue(_wait(self.app, lambda: heard or failed), "the words never came back")
        self.assertEqual(heard, ["split here"])
        self.assertEqual(failed, [])
        self.assertEqual(states, ["recording", "transcribing", "idle"])
        self.assertAlmostEqual(talk.last_seconds, 1.2, places=2)
        self.assertEqual(quick_commands.understand(heard[0]).intent, "split")

    def test_a_slip_of_the_hand_and_an_error_are_said_in_plain_words(self):
        talk, heard, failed, _states = self._talk(FakeRecorder(seconds=0.1))
        talk.press()
        talk.release()
        self.assertEqual(failed, ["Hold the button while you speak, then let go."])
        self.assertEqual(heard, [])
        talk, heard, failed, _states = self._talk(FakeRecorder(), error="the model file is damaged")
        talk.press()
        talk.release()
        self.assertTrue(_wait(self.app, lambda: failed))
        self.assertIn("could not be made out", failed[0])
        self.assertIn("damaged", failed[0])
        talk, heard, failed, _states = self._talk(FakeRecorder(), words="")
        talk.press()
        talk.release()
        self.assertTrue(_wait(self.app, lambda: failed))
        self.assertIn("No words were heard", failed[0])

    def test_without_a_model_the_press_says_so_and_records_nothing(self):
        recorder = FakeRecorder()
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": ""}):
            talk = voice_commands.PushToTalk(None, data_dir=folder, recorder=recorder)
            failed = []
            talk.failed.connect(failed.append)
            talk.press()
        self.assertEqual(recorder.starts, 0)
        self.assertEqual(len(failed), 1)
        self.assertIn("No speech model is installed", failed[0])

    def test_availability_model_choice_and_the_first_time_note(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": ""}):
            self.assertIsNone(voice_commands.model_path(folder))
            models = transcription.model_dir(folder)
            models.mkdir(parents=True)
            for name in ("ggml-tiny.bin", "ggml-small.bin", "ggml-base.bin"):
                (models / name).write_bytes(b"x" * 2_000_000)
            self.assertEqual(voice_commands.model_path(folder).name, "ggml-base.bin", "the fastest that hears Urdu")
            (models / "ggml-base.bin").unlink()
            self.assertEqual(voice_commands.model_path(folder).name, "ggml-small.bin")
            with mock.patch.object(transcription, "has_whisper_filter", return_value=True):
                found = voice_commands.availability(folder, microphone=False)
            self.assertTrue(found["ok"], found["reason"])
            with mock.patch.object(transcription, "has_whisper_filter", return_value=False):
                found = voice_commands.availability(folder, microphone=False)
            self.assertFalse(found["ok"])
            self.assertIn("whisper filter", found["reason"])
            self.assertFalse(voice_commands.note_shown(folder))
            voice_commands.mark_note_shown(folder)
            self.assertTrue(voice_commands.note_shown(folder))
            self.assertIn(voice_commands.MICROPHONE_NOTE, (Path(folder) / voice_commands.NOTE_FILE).read_text("utf-8"))
        self.assertIn("only while you hold", voice_commands.MICROPHONE_NOTE)
        self.assertIn("not kept", voice_commands.MICROPHONE_NOTE)
        self.assertFalse(voice_commands.note_shown(None))

    def test_words_of_drops_sound_tags(self):
        cues = [[0, 500, " [BLANK_AUDIO] "], [500, 1500, "Split  here"], [1500, 2000, "(music)"]]
        self.assertEqual(voice_commands.words_of(cues), "Split here")

    def test_no_network_in_the_voice_path(self):
        """The module imports nothing that talks to a network and calls nothing that downloads; prose (docstrings,
        messages that point the owner to the Transcribe dialog) may say the word."""
        import ast
        tree = ast.parse(inspect.getsource(voice_commands))
        banned = ("urllib", "requests", "http", "socket", "httpx", "aiohttp", "ftplib")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            elif isinstance(node, ast.Call):
                target = node.func
                name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
                self.assertNotIn("download", name.lower(), f"a download call at line {node.lineno}")
                self.assertNotIn("urlopen", name.lower(), f"a network call at line {node.lineno}")
                continue
            else:
                continue
            for name in names:
                self.assertFalse(any(name == b or name.startswith(b + ".") for b in banned),
                                 f"a network import at line {node.lineno}: {name}")


if __name__ == "__main__":
    unittest.main()
