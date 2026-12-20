"""Remove Background Music (vocal_separator.py; the owner's decision 60, R38): UVR-MDX-NET-Voc_FT on ONNX Runtime.

Without the model (always run): the framing around the model (a centred STFT of 6 144 points every 1 024 samples,
chunks of 255 hops with half a window kept off each side) gives the input back through a stand-in model that returns
its input - every length, in many chunks - so the WAV is the clip's range exactly (timing never changes); a protected
recitation range is written as the original, the voice fading to it outside the range; a clip that is protected from
start to end is refused (render, command, the list of clips); a cancel leaves no file; the model file's size and
SHA-256 are checked (download refused without the owner's agreement, a wrong file removed); audio.remove_music
switches the sound in ONE undo; music under speech (the speech map's steady music-like frames) is suggested only in
an Islamic video; the menu's job renders the ticked clips and applies them as one undo.
With the real model in test_media/models/vocal_separator (skipped with the reason when it is absent, ONNX Runtime is
missing or the PC has under 1.5 GB free; no network): its checksum and metadata match, and one chunk runs.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow  # noqa: E402

import command_catalog  # noqa: E402
import command_layer  # noqa: E402
import media_engine as engine  # noqa: E402
from project import Editor, Project, Source  # noqa: E402
import speech_map  # noqa: E402
import vocal_separator as vs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEST_DATA = ROOT / "test_media"     # <data> for the real model: test_media/models/vocal_separator/<file>.
RATE = vs.MODEL["rate"]


def same(batch):
    """A stand-in model: the spectrum comes back as it went in."""
    return batch


def silent(batch):
    """A stand-in model that hears no voice at all."""
    return np.zeros_like(batch)


def tones(seconds: float, rate: int = RATE):
    """Stereo test sound: different tones on each side (nothing at the top bin the model leaves out)."""
    t = np.arange(int(seconds * rate)) / rate
    return np.stack([0.3 * np.sin(2 * np.pi * 220 * t) + 0.1 * np.sin(2 * np.pi * 3100 * t),
                     0.2 * np.sin(2 * np.pi * 440 * t + 1.0)], axis=1)


def write_wav(path, samples, rate=RATE):
    data = samples if samples.ndim == 2 else samples[:, None]
    with wave.open(str(path), "wb") as output:
        output.setnchannels(data.shape[1])
        output.setsampwidth(2)
        output.setframerate(rate)
        output.writeframes(np.clip(np.round(data * 32767), -32768, 32767).astype("<i2").tobytes())
    return Path(path)


def read_wav(path):
    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
        data = np.frombuffer(frames, "<i2").reshape(-1, handle.getnchannels()).astype(np.float64) / 32767.0
        return data, handle.getframerate()


class FramingTests(unittest.TestCase):
    def test_the_sizes_come_from_the_model(self):
        self.assertEqual(vs.chunk_sizes(), (1024 * 255, 3072, 1024 * 255 - 6144))
        piece = tones(6.0)[:vs.chunk_sizes()[0]].T
        spectrum = vs.to_spectrum(piece)
        self.assertEqual(spectrum.shape, (1, 4, 3072, 256))
        self.assertEqual(spectrum.dtype, np.float32)

    def test_a_model_that_changes_nothing_gives_the_input_back(self):
        for seconds in (0.2, 5.7, 13.3):  # Shorter than one chunk, about one, several.
            signal = tones(seconds)
            out = vs.separate_samples(signal, same)
            self.assertEqual(out.shape, signal.shape, seconds)
            self.assertLess(np.abs(out - signal).max(), 1e-4, f"{seconds} s: the chunks join without a seam")

    def test_progress_and_cancel(self):
        seen = []
        vs.separate_samples(tones(13.3), same, progress=seen.append)
        self.assertEqual(seen, sorted(seen))
        self.assertGreaterEqual(len(seen), 3)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(engine.RenderCancelled):
            vs.separate_samples(tones(1.0), same, cancel_event=stop)

    def test_a_protected_range_keeps_the_original(self):
        signal, fade = tones(9.0), vs.FADE_MS * RATE // 1000
        keep = [(2 * RATE, 4 * RATE)]
        out = vs.separate_samples(signal, silent, keep=keep, fade=fade)
        self.assertTrue(np.array_equal(out[2 * RATE:4 * RATE], signal[2 * RATE:4 * RATE]), "Exactly as it was")
        self.assertEqual(np.abs(out[:2 * RATE - fade]).max(), 0.0, "The model's sound before the range")
        self.assertEqual(np.abs(out[4 * RATE + fade:]).max(), 0.0, "... and after it")
        edge = out[2 * RATE - fade:2 * RATE, 0] / np.where(signal[2 * RATE - fade:2 * RATE, 0] == 0, 1,
                                                             signal[2 * RATE - fade:2 * RATE, 0])
        self.assertTrue(0.0 < float(np.median(edge)) < 1.0, "A short fade into the range")

    def test_a_chunk_all_protected_does_not_run_the_model(self):
        calls = []

        def counted(batch):
            calls.append(1)
            return batch
        signal = tones(3.0)
        out = vs.separate_samples(signal, counted, keep=[(0, len(signal))])
        self.assertEqual(calls, [])
        self.assertTrue(np.array_equal(out, signal))

    def test_voice_weight(self):
        weight = vs.voice_weight(0, 20, [(5, 10)], 3)
        self.assertEqual(list(weight[5:10]), [0.0] * 5)
        self.assertEqual(list(np.round(weight[2:5], 3)), [1.0, 0.667, 0.333])
        self.assertEqual(list(np.round(weight[10:14], 3)), [0.333, 0.667, 1.0, 1.0])


class ModelFileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-separator-model-"))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_status_download_and_checksum(self):
        self.assertEqual(vs.model_status(self.root), "missing")
        with self.assertRaisesRegex(vs.SeparatorError, "Download it now"):
            vs.download_model(self.root)
        self.assertIn("UVR", vs.agreement_text())
        fetched = []

        def wrong(url, target, size, sha256, progress=None, cancel_event=None):
            fetched.append((url, size, sha256))
            Path(target).write_bytes(b"not the model")
        with self.assertRaisesRegex(vs.SeparatorError, "removed"):
            vs.download_model(self.root, agreed=True, fetch=wrong)
        self.assertEqual(fetched, [(vs.MODEL["url"], 66762795, vs.MODEL["sha256"])])
        self.assertFalse(vs.model_path(self.root).exists(), "A wrong file is removed")
        vs.model_path(self.root).parent.mkdir(parents=True, exist_ok=True)
        vs.model_path(self.root).write_bytes(b"x" * 10)
        self.assertEqual(vs.model_status(self.root), "mismatch")
        with self.assertRaisesRegex(vs.SeparatorError, "checksum"):
            vs.check_model(vs.model_path(self.root))
        self.assertEqual(vs.model_path(self.root), self.root / "models" / "vocal_separator" / vs.MODEL["file"])


def talk_editor(path, protected=(), kind="dialogue", duration_ms=3000):
    editor = Editor(Project.new())
    source = editor.add_source(engine.probe_media(path))
    editor.set_source_sound_type([source], kind)
    if protected:
        editor.set_source_protected_ranges(source, [list(item) for item in protected])
    clip_id = editor.add_clip(source, "a1", start_ms=0, in_ms=0, duration_ms=duration_ms)
    return Editor(editor.project), clip_id


class ClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-separator-clip-"))
        cls.stereo = write_wav(cls.root / "old bayan.wav", tones(3.0))
        cls.mono = write_wav(cls.root / "mono talk.wav", tones(2.0)[:, 0])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_protected_ranges_are_merged_and_clipped(self):
        editor = Editor(Project.new())
        source_id = editor.add_source(Source("s", "C:/f/a.wav", "a.wav", "Audio", 60000, False, True))
        editor.set_source_protected_ranges(source_id, [[9000, 12000], [1000, 2000], [1500, 3000], [20000, 25000]])
        clip_id = editor.add_clip(source_id, "a1", start_ms=0, in_ms=1800, duration_ms=8000)
        clip = editor.project.clip(clip_id)
        source = editor.project.source(source_id)
        self.assertEqual(vs.protected_ranges(source, clip), [(0, 1200), (7200, 8000)])
        self.assertFalse(vs.all_protected(source, clip))
        source.protected_ranges = [[0, 60000]]
        self.assertTrue(vs.all_protected(source, clip))

    def test_the_wav_keeps_the_range_and_the_recitation(self):
        editor, clip_id = talk_editor(self.stereo, protected=[(1000, 2000)])
        seen = []
        path = vs.remove_music_media(editor.project, clip_id, folder=self.root, run=silent, progress=seen.append)
        try:
            self.assertTrue(path.name.startswith("old bayan voice only "))
            self.assertEqual(seen[-1], 100)
            out, rate = read_wav(path)
            original, _rate = read_wav(self.stereo)
            self.assertEqual((rate, out.shape), (RATE, (3 * RATE, 2)), "Exactly the clip's length")
            fade = vs.FADE_MS * RATE // 1000
            inside = slice(RATE, 2 * RATE)
            self.assertLess(np.abs(out[inside] - original[inside]).max(), 2.5 / 32767, "The recitation as recorded")
            self.assertEqual(np.abs(out[:RATE - fade]).max(), 0.0, "The rest went through the model")
            self.assertEqual(np.abs(out[2 * RATE + fade:]).max(), 0.0)
        finally:
            path.unlink(missing_ok=True)

    def test_a_mono_recording_stays_mono(self):
        editor, clip_id = talk_editor(self.mono, duration_ms=2000)
        path = vs.remove_music_media(editor.project, clip_id, folder=self.root, run=same)
        try:
            out, _rate = read_wav(path)
            original, _rate = read_wav(self.mono)
            self.assertEqual(out.shape, (2 * RATE, 1))
            self.assertLess(np.abs(out - original).max(), 3 / 32767)
        finally:
            path.unlink(missing_ok=True)

    def test_all_recitation_is_refused_and_a_cancel_leaves_nothing(self):
        editor, clip_id = talk_editor(self.stereo, protected=[(0, 3000)])
        with self.assertRaisesRegex(ValueError, "kept as recorded"):
            vs.remove_music_media(editor.project, clip_id, folder=self.root, run=same)
        self.assertEqual(vs.talk_clips(editor.project), [], "Not offered either")
        editor, clip_id = talk_editor(self.stereo)
        before = sorted(self.root.iterdir())
        stop = threading.Event()
        stop.set()
        with self.assertRaises(engine.RenderCancelled):
            vs.remove_music_media(editor.project, clip_id, folder=self.root, run=same, cancel_event=stop)
        self.assertEqual(sorted(self.root.iterdir()), before, "No part file is left")
        with self.assertRaisesRegex(ValueError, "data folder"):
            vs.remove_music_media(editor.project, clip_id, folder=self.root)

    def test_only_talk_clips_are_offered(self):
        editor, clip_id = talk_editor(self.stereo, kind="music")
        self.assertEqual(vs.talk_clips(editor.project), [], "Music itself is not a talk")
        editor, clip_id = talk_editor(self.stereo)
        self.assertEqual([clip.id for clip in vs.talk_clips(editor.project)], [clip_id])


class CommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()

    def test_the_sound_is_switched_in_one_undo(self):
        editor = Editor(Project.new())
        talk = editor.add_source(Source("talk", "C:/fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 640,
                                        360, 30.0))
        clip_id = editor.add_clip(talk, "v1", start_ms=2000, in_ms=3000, duration_ms=5000)
        editor = Editor(editor.project)
        with self.assertRaisesRegex(ValueError, "shorter"):
            editor.remove_clip_music(clip_id, Source("short", "C:/f/s.wav", "s.wav", "Audio", 3000, False, True))
        voice = Source("voice", "C:/fixture/voice.wav", "voice.wav", "Audio", 5000, False, True)
        sound_id = command_layer.run(editor, "audio.remove_music", {"clip_id": clip_id, "new_source": voice})
        self.assertEqual(len(editor._undo), 1)
        picture, sound = editor.project.clip(clip_id), editor.project.clip(sound_id)
        self.assertFalse(picture.sound)
        self.assertEqual(editor.project.track(sound.track_id).kind, "Audio")
        self.assertEqual((sound.start_ms, sound.in_ms, sound.duration_ms), (2000, 0, 5000))
        editor.undo()
        self.assertTrue(editor.project.clip(clip_id).sound)
        self.assertEqual(len(editor.project.sources), 1)

    def test_a_sound_clip_plays_the_new_file_and_recitation_is_refused(self):
        editor = Editor(Project.new())
        talk = editor.add_source(Source("talk", "C:/fixture/talk.wav", "talk.wav", "Audio", 60000, False, True))
        clip_id = editor.add_clip(talk, "a1", start_ms=0, in_ms=4000, duration_ms=5000)
        voice = Source("voice", "C:/fixture/voice.wav", "voice.wav", "Audio", 5000, False, True)
        editor.remove_clip_music(clip_id, voice)
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.source_id, clip.in_ms), ("voice", 0))
        editor.undo()
        editor.set_source_protected_ranges("talk", [[0, 60000]])
        with self.assertRaisesRegex(ValueError, "protected Quran recitation"):
            editor.remove_clip_music(clip_id, voice)

    def test_the_catalog_entry(self):
        spec = command_layer.get("audio.remove_music")
        self.assertEqual(spec.goals, (), "No goal tags: the file comes from the separator")
        self.assertEqual([param.name for param in spec.params], ["clip_id", "new_source"])
        self.assertIn("recitation", spec.description)


def a_map(classes):
    """A speech map of 20 ms frames with these classes (levels are not looked at here)."""
    classes = np.asarray(classes, dtype=np.uint8)
    return speech_map.SpeechMap(np.full(len(classes), -30.0), np.full(len(classes), 1e-3), classes, -60.0, -25.0)


class MusicUnderSpeechTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-separator-music-"))
        cls.path = write_wav(cls.root / "bayan with music.wav", tones(6.0))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def test_steady_music_beside_the_speech_is_found(self):
        S, M, N, Q = speech_map.SPEECH, speech_map.MUSIC, speech_map.NOISE, speech_map.QUIET
        talk_with_music = [S] * 500 + [M] * 250 + [S] * 500 + [Q] * 100
        verdict = vs.music_under_speech(a_map(talk_with_music))
        self.assertEqual(verdict, {"found": True, "music_ms": 5000, "speech_ms": 20000})
        self.assertFalse(vs.music_under_speech(a_map([S] * 1000 + [N] * 500 + [M] * 50))["found"], "Mostly noise")
        self.assertFalse(vs.music_under_speech(a_map([M] * 1000))["found"], "No voice: not a talk")
        self.assertFalse(vs.music_under_speech(a_map(talk_with_music), 0, 9000)["found"], "Only in the clip's range")

    def test_suggested_only_in_an_islamic_video(self):
        S, M = speech_map.SPEECH, speech_map.MUSIC
        maps = {str(self.path): a_map([S] * 50 + [M] * 250)}
        calls = []

        def get_map(path, cancel_event=None):
            calls.append(path)
            return maps.get(str(path))
        editor, clip_id = talk_editor(self.path, duration_ms=6000)
        editor.project.islamic_video = "off"
        self.assertEqual(vs.suggestions(editor.project, get_map), [])
        self.assertIsNone(vs.complete_edit_step(editor.project, get_map))
        self.assertEqual(calls, [], "An ordinary video is not even listened to")
        editor.project.islamic_video = "on"
        self.assertEqual(vs.suggestions(editor.project, get_map),
                         [{"clip_id": clip_id, "name": "bayan with music.wav", "music_ms": 5000}])
        step = vs.complete_edit_step(editor.project, get_map)
        self.assertEqual((step["id"], step["ticked"]), ("audio.remove_music", True))
        self.assertIn("(1 clip)", step["title"])
        editor.set_source_protected_ranges(editor.project.clip(clip_id).source_id, [[0, 6000]])
        self.assertEqual(vs.suggestions(editor.project, get_map), [], "Never on protected recitation")


class FakeWindow(QMainWindow):
    """What the menu's job needs from the window: the editor, the data folder, the selection, the status bar and
    _run_panel_commands (several commands as one undo step, as MainWindow does)."""

    def __init__(self, editor, data_dir):
        super().__init__()
        self.editor, self.data_dir, self.selected = editor, data_dir, []

    def _selected_clip_ids(self):
        return list(self.selected)

    def _run_panel_commands(self, label, commands):
        with command_layer.group(self.editor, label):
            for command_id, args in commands:
                command_layer.run(self.editor, command_id, dict(args), source_name="ui")


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-separator-window-"))
        cls.first = write_wav(cls.root / "part one.wav", tones(2.0))
        cls.second = write_wav(cls.root / "part two.wav", tones(2.0))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def two_clips(self):
        editor = Editor(Project.new())
        ids = []
        for start, path in ((0, self.first), (2000, self.second)):
            source = editor.add_source(engine.probe_media(path))
            editor.set_source_sound_type([source], "dialogue")
            ids.append(editor.add_clip(source, "a1", start_ms=start, in_ms=0, duration_ms=2000))
        return Editor(editor.project), ids

    def wait(self, window):
        for _turn in range(1500):
            if not vs.running(window):
                break
            QTest.qWait(20)
        self.assertFalse(vs.running(window))

    def test_the_job_renders_the_ticked_clips_as_one_undo(self):
        editor, ids = self.two_clips()
        window = FakeWindow(editor, self.root / "data")
        try:
            self.assertFalse(vs.start(window, []), "Nothing ticked")
            self.assertEqual(window.statusBar().currentMessage(), vs.NONE_TICKED)
            self.assertFalse(vs.start(window, ids), "No model on this PC")
            self.assertTrue(vs.start(window, ids, folder=self.root, run=silent))
            self.assertFalse(vs.start(window, ids, run=silent), "One job at a time")
            self.wait(window)
            self.assertIn("from 2 clip(s)", window.statusBar().currentMessage())
            self.assertEqual(len(editor._undo), 1, "Both clips in one undo")
            names = [editor.project.source(editor.project.clip(ident).source_id).name for ident in ids]
            self.assertTrue(all(" voice only " in name for name in names), names)
            editor.undo()
            self.assertEqual([editor.project.source(editor.project.clip(ident).source_id).name for ident in ids],
                             ["part one.wav", "part two.wav"])
        finally:
            for item in self.root.glob("* voice only *.wav"):
                item.unlink(missing_ok=True)
            window.close()
            window.deleteLater()

    def test_a_clip_changed_meanwhile_is_left_alone(self):
        editor, ids = self.two_clips()
        window = FakeWindow(editor, None)
        gate = threading.Event()

        def slow(batch):
            gate.wait(10)
            return batch
        try:
            self.assertTrue(vs.start(window, ids[1:], folder=self.root, run=slow))
            editor.move_clip(ids[1], 2500)
            gate.set()
            self.wait(window)
            self.assertIn("changed while its music was being removed", window.statusBar().currentMessage())
            self.assertEqual(editor.project.source(editor.project.clip(ids[1]).source_id).name, "part two.wav")
        finally:
            gate.set()
            for item in self.root.glob("* voice only *.wav"):
                item.unlink(missing_ok=True)
            window.close()
            window.deleteLater()

    def test_the_dialog_ticks_and_waits_for_the_model(self):
        editor, ids = self.two_clips()
        clips = vs.talk_clips(editor.project)
        dialog = vs.make_dialog(editor.project, clips, [ids[1]], self.root / "no data")
        try:
            self.assertEqual(dialog.ticked(), [ids[1]], "The selected clip starts ticked")
            self.assertFalse(dialog.ok_button.isEnabled(), "No model yet")
            self.assertIn(vs.CREDIT, [label.text() for label in dialog.findChildren(QLabel)], "The credit shows")
            dialog.clip_list.item(0).setCheckState(Qt.CheckState.Checked)
            self.assertEqual(dialog.ticked(), ids)
            if vs.available():
                self.assertFalse(dialog.download_button.isHidden(), "Download is offered")
                self.assertIn("Download it now", dialog.status_label.text())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_no_clips_says_so(self):
        window = FakeWindow(Editor(Project.new()), None)
        try:
            vs.open_dialog(window)
            self.assertEqual(window.statusBar().currentMessage(), vs.NO_CLIPS)
        finally:
            window.close()
            window.deleteLater()


@unittest.skipUnless(vs.available(), "ONNX Runtime is not installed (requirements-optional.txt).")
class RealModelTests(unittest.TestCase):
    """The real model from test_media/models/vocal_separator: checksum, metadata, one chunk."""

    def test_the_model_runs_on_one_chunk(self):
        path = vs.model_path(TEST_DATA)
        if not path.is_file():
            self.skipTest(f"The model is not in {path.parent} (docs/research/vocal-separator.md).")
        from system_profile import memory_gb
        _total, free = memory_gb()
        if free and free < 1.5:
            self.skipTest(f"Only {free:.1f} GB free; the model needs about 1.5 GB (the 8 GB laptop rule).")
        self.assertEqual(vs.model_status(TEST_DATA), "ready", "Its SHA-256 matches the recorded one")
        run = vs.load_runner(TEST_DATA)
        signal = tones(4.0)
        out = vs.separate_samples(signal, run)
        self.assertEqual(out.shape, signal.shape)
        self.assertTrue(np.isfinite(out).all())


if __name__ == "__main__":
    unittest.main()
