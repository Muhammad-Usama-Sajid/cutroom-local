"""Enhance speech (speech_enhance.py; plan v2 Phase C C14): DPDFNet-2 48 kHz / GTCRN 16 kHz on ONNX Runtime.

Without a model (always run): the streaming STFT around a stand-in model that only delays each frame as DPDFNet does
(4 frames) gives the input back exactly - every length, mono and stereo, in blocks and in pieces cleaned at once -
so the WAV is the clip's range exactly, sample for sample (timing never changes); the strength mixes the model's
voice with the original lined up; a cancel stops and leaves no file; the recitation rule (render, command and Sound
panel) and the dialog's tick; the model file's size and SHA-256 are checked (download refused without the owner's
agreement, a wrong file removed); audio.enhance_speech switches the sound in ONE undo and is owner-only.

With the real models in test_media/models/speech_enhance (the files pinned in speech_enhance.MODELS; skipped with
the reason when absent, no network): their checksums match; on a synthetic speech-like voice (pulse trains through
vowel formants, syllables with gaps) in white noise at 5 dB SNR the SI-SDR rises by at least MIN_GAIN_DB at full
strength (measured 14 November 2026: DPDFNet 5.0 -> 12.3 dB, GTCRN 5.0 -> 14.1 dB), Gentle gains less, and the
cleaned voice is not shifted in time (cross-correlation peak at lag 0).
"""

import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import auto_plan
import command_catalog
import command_layer
import media_engine as engine
from project import Editor, Project, Source
from sound_panel import SoundPanel
import speech_enhance as se

ROOT = Path(__file__).resolve().parents[1]
TEST_DATA = ROOT / "test_media"          # <data> for the real models: test_media/models/speech_enhance/<file>.
MIN_GAIN_DB = 4.0
VOWELS = ((730, 1090, 2440), (270, 2290, 3010), (300, 870, 2240), (530, 1840, 2480), (570, 840, 2410))


class Delay:
    """A stand-in model: each frame comes back unchanged ``frames`` frames later (DPDFNet answers 4 frames late)."""

    def __init__(self, frames, bins, scale=1.0):
        self.queue = [np.zeros(bins, complex) for _ in range(frames)]
        self.scale = scale

    def __call__(self, frame):
        self.queue.append(frame * self.scale)
        return self.queue.pop(0)

    def copy(self):
        twin = Delay(0, 0, self.scale)
        twin.queue = [item.copy() for item in self.queue]
        return twin


def delay_runner(key, scale=1.0):
    spec = se.MODELS[key]
    return Delay(spec["delay_frames"], spec["n_fft"] // 2 + 1, scale).copy


def write_wav(path, samples, rate):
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
        return (np.frombuffer(frames, "<i2").reshape(-1, handle.getnchannels()).astype(np.float64) / 32768.0,
                handle.getframerate())


def resonator(signal, freq, bandwidth, rate):
    r = np.exp(-np.pi * bandwidth / rate)
    a1, a2, gain = -2 * r * np.cos(2 * np.pi * freq / rate), r * r, 1 - r
    out = np.zeros_like(signal)
    y1 = y2 = 0.0
    for index, value in enumerate(signal):
        y = gain * value - a1 * y1 - a2 * y2
        out[index] = y
        y2, y1 = y1, y
    return out


def speech_like(seconds, rate, seed=5):
    """Syllables of 150-300 ms with 50-120 ms gaps: a gliding pulse train (110-170 Hz) through a vowel's formants."""
    rng = np.random.default_rng(seed)
    out = np.zeros(int(seconds * rate))
    t = 0.2
    while t < seconds - 0.4:
        length = rng.uniform(0.15, 0.3)
        n, start = int(length * rate), int(t * rate)
        f0 = rng.uniform(110, 170) * (1 + 0.15 * np.linspace(0, 1, n) * rng.choice((-1, 1)))
        source = np.diff(np.floor(np.cumsum(f0 / rate)), prepend=0.0) + 0.01 * rng.standard_normal(n)
        vowel = VOWELS[rng.integers(len(VOWELS))]
        voiced = sum(resonator(source, f, 80 + 40 * k, rate) * 0.6 ** k for k, f in enumerate(vowel))
        out[start:start + n] += voiced * np.sin(np.pi * np.arange(n) / n) ** 0.6
        t += length + rng.uniform(0.05, 0.12)
    return 0.1 * out / np.sqrt(np.mean(out ** 2))


def si_sdr(reference, estimate):
    alpha = np.dot(estimate, reference) / np.dot(reference, reference)
    target = alpha * reference
    return 10 * np.log10(np.sum(target ** 2) / np.sum((estimate - target) ** 2))


class FramingTests(unittest.TestCase):
    """The streaming STFT, the model's delay taken back, the strength mix - with a stand-in model."""

    def test_the_sound_comes_back_exactly_at_every_length(self):
        rng = np.random.default_rng(1)
        for key in se.MODELS:
            spec = se.MODELS[key]
            for length in (7, 300, spec["n_fft"] + 1, 48000 * 2 + 17):
                with self.subTest(model=key, length=length):
                    sound = rng.standard_normal(length) * 0.1
                    out = se.enhance_samples(sound, spec, delay_runner(key), 100, block_s=0.37)
                    self.assertEqual(out.shape, sound.shape, "Length identical to the sample")
                    self.assertLess(np.abs(out - sound).max(), 1e-9, "Not shifted, not changed")

    def test_stereo_that_becomes_different_splits_and_stays_exact(self):
        rng = np.random.default_rng(2)
        sound = rng.standard_normal((48000 * 3, 2)) * 0.1
        sound[:70000, 1] = sound[:70000, 0]  # Dual mono first (worked out once), then two different sides.
        out = se.enhance_samples(sound, se.MODELS["dpdfnet2-48k"], delay_runner("dpdfnet2-48k"), 100, block_s=0.5)
        self.assertEqual(out.shape, sound.shape)
        self.assertLess(np.abs(out - sound).max(), 1e-9)

    def test_the_strength_mixes_the_original_back_in_line(self):
        rng = np.random.default_rng(3)
        sound = rng.standard_normal(40000) * 0.1
        spec = se.MODELS["dpdfnet2-48k"]
        silent = delay_runner("dpdfnet2-48k", scale=0.0)  # A model that removes everything.
        for name, share in (("gentle", 0.5), ("normal", 0.15), ("full", 0.0)):
            out = se.enhance_samples(sound, spec, silent, se.strength_value(name))
            self.assertLess(np.abs(out - share * sound).max(), 1e-9, name)
        with self.assertRaises(ValueError):
            se.strength_value(120)
        with self.assertRaises(ValueError):
            se.strength_value("loud")

    def test_a_cancel_stops_between_blocks(self):
        cancel = threading.Event()
        seen = []

        def progress(percent):
            seen.append(percent)
            cancel.set()
        with self.assertRaises(engine.RenderCancelled):
            se.enhance_samples(np.zeros(48000 * 5), se.MODELS["dpdfnet2-48k"], delay_runner("dpdfnet2-48k"),
                               block_s=1.0, cancel_event=cancel, progress=progress)
        self.assertEqual(len(seen), 1, "It stopped after the first block")

    def test_only_a_settling_model_is_cut_into_pieces(self):
        self.assertEqual(se.worker_count(10_000), 1, "A short clip is one piece")
        self.assertGreaterEqual(se.worker_count(3_600_000), 1)
        self.assertLessEqual(se.worker_count(3_600_000), se.MAX_WORKERS)
        self.assertEqual(se.worker_count(3_600_000, "gtcrn-16k"), 1, "GTCRN's state never settles")
        self.assertEqual(se.worker_count(10_000, workers=3), 3)


class ModelFileTests(unittest.TestCase):
    """The model's size and SHA-256 are checked; the download needs the owner's agreement."""

    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="cutroom-enhance-data-"))

    def tearDown(self):
        shutil.rmtree(self.data, ignore_errors=True)

    def test_every_model_is_pinned_with_a_permissive_licence(self):
        for key, entry in se.MODELS.items():
            self.assertEqual(len(entry["sha256"]), 64, key)
            self.assertGreater(entry["size"], 100_000, key)
            self.assertTrue(entry["url"].startswith("https://"), key)
            self.assertTrue(entry["licence"].startswith(("MIT", "Apache-2.0")), key)
        self.assertIn("/resolve/dd6818d00f50c836fed43a6243ebe49116de5964/", se.MODELS["dpdfnet2-48k"]["url"],
                      "The Hugging Face file is pinned to a revision")

    def test_a_missing_or_wrong_file_is_never_used(self):
        self.assertEqual(se.model_status(self.data), "missing")
        with self.assertRaisesRegex(se.EnhanceError, "not on this PC"):
            se.load_runner(self.data) if se.available() else se.check_model(se.model_path(self.data))
        path = se.model_path(self.data)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x" * se.MODELS[se.DEFAULT_MODEL]["size"])  # The right size, the wrong bytes.
        self.assertEqual(se.model_status(self.data), "mismatch")
        with self.assertRaisesRegex(se.EnhanceError, "checksum"):
            se.check_model(path)

    def test_the_download_needs_the_agreement_and_removes_a_wrong_file(self):
        calls = []

        def wrong(url, target, size, sha256, progress=None, cancel_event=None):
            calls.append(url)
            Path(target).write_bytes(b"0" * size)
        with self.assertRaisesRegex(se.EnhanceError, "Download it now"):
            se.download_model(self.data, agreed=False, fetch=wrong)
        self.assertEqual(calls, [], "Nothing is fetched without the owner's agreement")
        with self.assertRaisesRegex(se.EnhanceError, "removed"):
            se.download_model(self.data, agreed=True, fetch=wrong)
        self.assertEqual(calls, [se.MODELS[se.DEFAULT_MODEL]["url"]])
        self.assertFalse(se.model_path(self.data).exists())

    def test_a_download_of_the_real_file_is_ready(self):
        real = se.model_path(TEST_DATA, "gtcrn-16k")
        if not real.is_file():
            self.skipTest(f"The GTCRN model is not in {real.parent} (see docs/research/speech-enhance.md).")

        def copy(url, target, size, sha256, progress=None, cancel_event=None):
            shutil.copyfile(real, target)
        path = se.download_model(self.data, "gtcrn-16k", agreed=True, fetch=copy)
        self.assertEqual(path, se.model_path(self.data, "gtcrn-16k"))
        self.assertEqual(se.model_status(self.data, "gtcrn-16k"), "ready")


class ClipTests(unittest.TestCase):
    """A clip's range rendered to a WAV next to the media; the recitation rule; the editor command."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-enhance-"))
        cls.media = cls.root / "media"
        cls.media.mkdir()
        rng = np.random.default_rng(4)
        cls.sound = rng.standard_normal((48000 * 7, 2)) * 0.1
        cls.path = write_wav(cls.media / "talk.wav", cls.sound, 48000)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def editor(self, protected=(), profile=None):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source = editor.add_source(engine.probe_media(self.path))
        editor.set_source_sound_type([source], "dialogue")
        if protected:
            editor.set_source_protected_ranges(source, [list(protected)])
        clip_id = editor.add_clip(source, "a1", start_ms=1000, in_ms=500, duration_ms=6100)
        if profile:
            editor.set_clip_audio_processing(clip_id, {"profile": profile})
        return Editor(editor.project), source, clip_id

    def folder(self, name):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        return folder

    def test_the_wav_holds_exactly_the_range_in_one_piece_and_in_pieces(self):
        editor, _source, clip_id = self.editor()
        original = np.round(self.sound * 32767) / 32768
        expected = original[24000:24000 + 6100 * 48]
        for workers in (1, 3):
            with self.subTest(workers=workers):
                path = se.enhance_clip_media(editor.project, clip_id, make_runner=delay_runner("dpdfnet2-48k"),
                                             strength="full", workers=workers)
                self.assertEqual(path.parent, self.media, "Next to the media")
                self.assertIn("enhanced 100", path.name)
                out, rate = read_wav(path)
                self.assertEqual(rate, 48000)
                self.assertEqual(out.shape, (6100 * 48, 2), "Exactly the range's samples, stereo kept")
                self.assertLess(np.abs(out - expected).max(), 2 / 32768, "Sample for sample: timing never changes")
                path.unlink()

    def test_the_fast_model_writes_16_khz(self):
        editor, _source, clip_id = self.editor()
        path = se.enhance_clip_media(editor.project, clip_id, model="gtcrn-16k", folder=self.folder("fast"),
                                     make_runner=delay_runner("gtcrn-16k"), strength="gentle")
        out, rate = read_wav(path)
        self.assertEqual((rate, out.shape[0]), (16000, 6100 * 16))

    def test_a_cancel_leaves_no_file(self):
        editor, _source, clip_id = self.editor()
        for workers in (1, 2):
            folder = self.folder(f"cancelled-{workers}")
            cancel = threading.Event()
            with self.assertRaises(engine.RenderCancelled):
                se.enhance_clip_media(editor.project, clip_id, folder=folder, make_runner=delay_runner("dpdfnet2-48k"),
                                      block_s=0.5, workers=workers, cancel_event=cancel,
                                      progress=lambda _percent: cancel.set())
            self.assertEqual(list(folder.iterdir()), [], f"{workers} piece(s)")

    def test_recitation_is_refused_without_the_owners_choice(self):
        for protected, profile in (((1000, 2000), None), ((), 1)):
            editor, _source, clip_id = self.editor(protected, profile)
            folder = self.folder(f"recitation-{bool(protected)}")
            with self.assertRaisesRegex(ValueError, "recitation"):
                se.enhance_clip_media(editor.project, clip_id, folder=folder, make_runner=delay_runner("dpdfnet2-48k"))
            self.assertEqual(list(folder.iterdir()), [])
            fake = Source("clean", str(self.path), "clean.wav", "Audio", 7000, False, True)
            with self.assertRaisesRegex(ValueError, "recitation"):
                editor.enhance_clip_sound(clip_id, fake)
        editor, _source, clip_id = self.editor((1000, 2000))
        path = se.enhance_clip_media(editor.project, clip_id, folder=self.folder("chosen"), strength="gentle",
                                     make_runner=delay_runner("dpdfnet2-48k"), recitation_choice=True)
        self.assertEqual(read_wav(path)[0].shape[0], 6100 * 48, "Timing never changes, recitation or not")
        clip = editor.project.clip(clip_id)
        timing = (clip.start_ms, clip.duration_ms, clip.speed)
        command_layer.run(editor, "audio.enhance_speech", {"clip_id": clip_id, "new_source": engine.probe_media(path),
                                                           "recitation_choice": True}, source_name="ui")
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.start_ms, clip.duration_ms, clip.speed), timing)

    def test_the_command_switches_an_audio_clip_in_one_undo(self):
        editor, source, clip_id = self.editor()
        path = se.enhance_clip_media(editor.project, clip_id, folder=self.folder("audio"),
                                     make_runner=delay_runner("dpdfnet2-48k"))
        new = engine.probe_media(path)
        steps = len(editor._undo)
        result = command_layer.run(editor, "audio.enhance_speech", {"clip_id": clip_id, "new_source": new},
                                   source_name="ui")
        self.assertEqual(result, clip_id)
        self.assertEqual(len(editor._undo), steps + 1, "One undo step")
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.in_ms, clip.start_ms, clip.duration_ms), (0, 1000, 6100))
        self.assertEqual(editor.project.source(clip.source_id).path, new.path)
        self.assertIn(source, [item.id for item in editor.project.sources], "The original stays in the bin")
        editor.undo()
        clip = editor.project.clip(clip_id)
        self.assertEqual((clip.source_id, clip.in_ms), (source, 500))

    def test_the_command_moves_a_video_clips_sound_to_an_audio_clip(self):
        editor = Editor(Project.new())
        talk = editor.add_source(Source("talk", "C:/fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True, 640,
                                        360, 30.0))
        clip_id = editor.add_clip(talk, "v1", start_ms=2000, in_ms=3000, duration_ms=5000)
        editor = Editor(editor.project)
        with self.assertRaisesRegex(ValueError, "shorter"):
            editor.enhance_clip_sound(clip_id, Source("short", "C:/f/s.wav", "s.wav", "Audio", 3000, False, True))
        new = Source("clean", "C:/fixture/clean.wav", "clean.wav", "Audio", 5000, False, True)
        sound_id = editor.enhance_clip_sound(clip_id, new)
        self.assertEqual(len(editor._undo), 1)
        picture, sound = editor.project.clip(clip_id), editor.project.clip(sound_id)
        self.assertFalse(picture.sound)
        self.assertEqual(editor.project.track(sound.track_id).kind, "Audio")
        self.assertEqual((sound.start_ms, sound.in_ms, sound.duration_ms), (2000, 0, 5000))
        editor.undo()
        self.assertTrue(editor.project.clip(clip_id).sound)

    def test_the_command_is_for_the_owner_only(self):
        spec = command_layer.get("audio.enhance_speech")
        self.assertEqual(spec.goals, (), "No goal tags")
        self.assertIn("recitation_choice", [param.name for param in spec.params])
        self.assertIn("audio.enhance_speech", auto_plan.NOT_FOR_MODELS)
        self.assertIn("audio.enhance_speech", (ROOT / "docs" / "MCP.md").read_text(encoding="utf-8"))


class PanelTests(unittest.TestCase):
    """The Sound panel's entry and the dialog."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-enhance-panel-"))
        cls.path = write_wav(cls.root / "bayan.wav", np.random.default_rng(6).standard_normal(48000 * 4) * 0.1,
                             48000)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        self.speed = dict(se._SPEED)

    def tearDown(self):
        se._SPEED.clear()
        se._SPEED.update(self.speed)

    def editor(self, protected=()):
        editor = Editor(Project.new())
        source = editor.add_source(engine.probe_media(self.path))
        editor.set_source_sound_type([source], "dialogue")
        if protected:
            editor.set_source_protected_ranges(source, [list(protected)])
        clip_id = editor.add_clip(source, "a1", start_ms=0, in_ms=0, duration_ms=3500)
        return Editor(editor.project), clip_id

    def test_the_panel_refuses_recitation_then_renders_with_the_choice(self):
        editor, clip_id = self.editor((1000, 2000))
        panel = SoundPanel()
        panel.enhance_data_dir = self.root  # No model here: the stand-in model below does the work.
        sent = []
        panel.commandRequested.connect(lambda command_id, args: sent.append((command_id, args)))
        try:
            panel.show()
            panel.set_context(editor.project, [clip_id])
            self.assertEqual(panel.enhance_button.text(), se.BUTTON_TEXT)
            self.assertTrue(panel.enhance_note.text().startswith(se.PANEL_LINE))
            runner = delay_runner("dpdfnet2-48k")
            self.assertFalse(se.start(panel, make_runner=runner))
            self.assertIsNone(panel.enhance_job)
            self.assertIn("recitation", panel.message())
            self.assertFalse(se.start(panel, recitation_choice=True), "No model on this PC yet")
            self.assertIn("Download", panel.message())
            self.assertTrue(se.start(panel, strength="gentle", recitation_choice=True, folder=self.root,
                                     make_runner=runner))
            self.assertFalse(panel.enhance_button.isEnabled(), "One render at a time")
            for _turn in range(1500):
                if panel.enhance_job is None:
                    break
                QTest.qWait(20)
            self.assertIsNone(panel.enhance_job)
            self.assertEqual(len(sent), 1, panel.enhance_note.text())
            command_id, args = sent[0]
            self.assertEqual(command_id, "audio.enhance_speech")
            self.assertTrue(args["recitation_choice"])
            command_layer.run(editor, command_id, args, source_name="ui")
            self.assertEqual(editor.project.clip(clip_id).in_ms, 0)
            self.assertIn("Speech enhanced", panel.enhance_note.text())
            self.assertTrue(panel.enhance_button.isEnabled())
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_the_dialog_needs_the_model_and_the_tick_for_a_recitation(self):
        dialog = se.make_dialog(recitation=True, data_dir=self.root)
        try:
            self.assertEqual(dialog.strength(), "gentle", "Gentle by default on a recitation")
            self.assertFalse(dialog.recitation_choice())
            self.assertFalse(dialog.ok_button.isEnabled(), "No model yet")
            if se.available():
                self.assertFalse(dialog.download_button.isHidden())
                self.assertIn("MB", dialog.download_button.text())
                self.assertIn("Download it now", dialog.speed_label.text())
        finally:
            dialog.deleteLater()
        if not se.model_path(TEST_DATA).is_file() or not se.available():
            return
        key = (se.DEFAULT_MODEL, se.worker_count(3_600_000))
        se._SPEED[key] = 0.5  # The speed as if measured: the dialog shows it without measuring again.
        dialog = se.make_dialog(recitation=True, data_dir=TEST_DATA)
        try:
            self.assertTrue(dialog.download_button.isHidden())
            self.assertFalse(dialog.ok_button.isEnabled(), "The recitation needs the owner's tick")
            dialog.recitation_tick.setChecked(True)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertTrue(dialog.recitation_choice())
            self.assertIn("30 s of work per minute", dialog.speed_label.text())
        finally:
            dialog.deleteLater()
        plain = se.make_dialog(recitation=False, data_dir=TEST_DATA)
        try:
            self.assertEqual(plain.strength(), "normal")
            self.assertTrue(plain.ok_button.isEnabled())
            self.assertTrue(plain.recitation_tick.isHidden())
        finally:
            plain.deleteLater()


@unittest.skipUnless(se.available(), "ONNX Runtime is not installed (requirements-optional.txt).")
class RealModelTests(unittest.TestCase):
    """The real models from test_media/models/speech_enhance: checksum, noise reduced, no time shift."""

    def runner(self, key):
        path = se.model_path(TEST_DATA, key)
        if not path.is_file():
            self.skipTest(f"{se.MODELS[key]['title']} is not in {path.parent} (docs/research/speech-enhance.md).")
        self.assertEqual(se.model_status(TEST_DATA, key), "ready", "Its SHA-256 matches the recorded one")
        return se.load_runner(TEST_DATA, key)

    def check_model(self, key):
        runner = self.runner(key)
        spec = se.MODELS[key]
        rate = spec["rate"]
        clean = speech_like(3.0, rate)
        noise = np.random.default_rng(9).standard_normal(len(clean))
        noise *= np.sqrt(np.mean(clean ** 2) / np.mean(noise ** 2)) / 10 ** (5 / 20)
        noisy = clean + noise
        full = se.enhance_samples(noisy, spec, runner.copy, se.strength_value("full"))
        gentle = se.enhance_samples(noisy, spec, runner.copy, se.strength_value("gentle"))
        self.assertEqual(len(full), len(noisy))
        before, after, soft = si_sdr(clean, noisy), si_sdr(clean, full), si_sdr(clean, gentle)
        self.assertGreater(after - before, MIN_GAIN_DB, f"SI-SDR {before:.1f} -> {after:.1f} dB")
        self.assertGreater(soft, before + 1.0, f"Gentle: {before:.1f} -> {soft:.1f} dB")
        self.assertLess(soft, after, "Gentle keeps more of the original")
        middle = slice(rate // 2, len(clean) - rate // 2)
        lags = range(-20, 21)
        scores = [np.dot(np.roll(full, -lag)[middle], clean[middle]) for lag in lags]
        self.assertEqual(lags[int(np.argmax(scores))], 0, "The cleaned voice is not shifted in time")

    def test_dpdfnet_reduces_the_noise(self):
        self.check_model("dpdfnet2-48k")

    def test_gtcrn_reduces_the_noise(self):
        self.check_model("gtcrn-16k")


if __name__ == "__main__":
    unittest.main()
