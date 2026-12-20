"""The real de-esser and Voice denoise (RNNoise) in the clip's cleanup chain (plan v2 B3, section 6.3 row 5).

The de-esser is checked on a sound made here: a low tone all the time and a 5-9 kHz hiss burst (an "s") every other
half second, rendered through the project like any clip. Voice denoise needs an RNNoise model; no model is
downloaded: the test writes a tiny one of the right shape (every weight 0, the band gains fixed by the output
layer's bias), which proves FFmpeg's arnndn runs with the chosen file and that its strength is the mix.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np

import audio_cleanup
from audio_cleanup import (
    LIMITS, MODEL_ENV, NO_MODEL, check_rnnoise_model, deesser, filters, rnnoise_model, set_rnnoise_model, validate,
)
import media_engine as engine
from project import Clip, Editor, Project

RATE = 48000
SHIPPED_FOLDER = audio_cleanup.MODEL_FOLDER  # Read before any test patches it.


def write_model(path, bias=-2560):
    """A tiny rnnoise-nu model FFmpeg accepts: 42 features, 22 bands, every weight 0. The 22 band gains are
    sigmoid(bias / 256): -2560 makes them about 0 (everything removed), +2560 about 1."""
    lines = ["rnnoise-nu model file version 1"]

    def zeros(count):
        return " ".join(["0"] * count)

    def dense(inputs, neurons, activation, value):
        lines.extend([f"{inputs} {neurons} {activation}", zeros(inputs * neurons), " ".join([str(value)] * neurons)])

    def gru(inputs, neurons):
        lines.extend([f"{inputs} {neurons} 1", zeros(inputs * neurons * 3), zeros(neurons * neurons * 3),
                      zeros(neurons * 3)])
    dense(42, 4, 0, 0)
    gru(4, 2)
    gru(48, 2)
    gru(46, 2)
    dense(2, 22, 1, bias)
    dense(2, 1, 1, 0)
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")
    return Path(path)


def samples(path):
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1",
                           "-ar", str(RATE), "-f", "f32le", "-"], capture_output=True, check=True, timeout=60,
                          **engine._process_options()).stdout
    return np.frombuffer(data, dtype=np.float32)


def band_db(signal, start_s, low_hz, high_hz, length_s=0.3):
    piece = signal[int(start_s * RATE):int((start_s + length_s) * RATE)].astype(np.float64)
    power = np.abs(np.fft.rfft(piece)) ** 2
    freqs = np.fft.rfftfreq(len(piece), 1 / RATE)
    return 10 * np.log10(power[(freqs >= low_hz) & (freqs <= high_hz)].sum() + 1e-12)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class VoiceCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-voice-")
        cls.root = Path(cls.directory.name)
        # A 220 Hz tone throughout; a hiss burst (an "s": noise between 5 and 9 kHz) from 0.5 to 1.0 s, 1.5 to 2.0 s
        # and 2.5 to 3.0 s.
        graph = ("sine=f=220:r=48000:d=3,volume=0.25[t];anoisesrc=r=48000:d=3:c=white:a=0.5:seed=4,highpass=f=5000,"
                 "highpass=f=5000,lowpass=f=9000,volume='if(gte(mod(t,1),0.5),1,0)':eval=frame[s];"
                 "[t][s]amix=inputs=2:normalize=0")
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-filter_complex", graph, "-ac", "1",
                        str(cls.root / "ess.wav")], check=True, capture_output=True, timeout=60,
                       **engine._process_options())
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                        "anoisesrc=r=48000:d=2:c=pink:a=0.3:seed=9", "-ac", "1", str(cls.root / "noise.wav")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        # No chosen model and an empty resources folder, whatever the machine has.
        self.saved = os.environ.pop(MODEL_ENV, None)
        self.empty = self.root / f"resources-{os.urandom(3).hex()}"
        self.empty.mkdir()
        patcher = mock.patch.object(audio_cleanup, "MODEL_FOLDER", self.empty)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        os.environ.pop(MODEL_ENV, None)
        if self.saved is not None:
            os.environ[MODEL_ENV] = self.saved

    def editor(self, name):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / name)]
        track = next(t.id for t in project.tracks if t.kind == "Audio")
        project.clips = [Clip("c", project.sources[0].id, track, 0, 0, project.sources[0].duration_ms)]
        return Editor(project)

    def render(self, editor, values):
        editor.set_clip_audio_processing("c", values)
        path = self.root / f"out-{os.urandom(3).hex()}.wav"
        written = engine.render_project(editor.project, path, picture=False, audio_codec="wav")
        return samples(written)

    def test_the_de_esser_turns_down_only_the_s_sounds(self):
        editor = self.editor("ess.wav")
        dry = self.render(editor, {})
        full = self.render(editor, {"deess": 100})
        light = self.render(editor, {"deess": 25})
        bursts = (0.6, 1.6, 2.6)
        between = (0.1, 1.1, 2.1)
        for start in bursts:
            cut = band_db(dry, start, 4500, 10000) - band_db(full, start, 4500, 10000)
            lighter = band_db(dry, start, 4500, 10000) - band_db(light, start, 4500, 10000)
            self.assertGreater(cut, 9, f"100 % takes the hiss down at {start} s")
            self.assertGreater(lighter, 3, f"25 % takes it down too at {start} s")
            self.assertGreater(cut, lighter + 3, "a higher strength takes it down further")
            self.assertLess(abs(band_db(dry, start, 150, 300) - band_db(full, start, 150, 300)), 1.5,
                            "the voice under the s stays")
        for start in between:  # No s: the voice is not touched at all.
            self.assertLess(abs(band_db(dry, start, 150, 300) - band_db(full, start, 150, 300)), 0.5, start)

    def test_values_filters_undo_and_reopen(self):
        self.assertEqual((LIMITS["deess"], LIMITS["voice_denoise"]), ((0, 0, 100), (0, 0, 100)))
        validate({"deess": 100, "voice_denoise": 1})
        for wrong in ({"deess": 101}, {"voice_denoise": -1}, {"deess": "50"}):
            with self.assertRaises(ValueError):
                validate(wrong)
        self.assertEqual(deesser(50), "deesser=i=0.850:m=0.700:f=0.5:s=o")
        chain = filters({"highpass_hz": 80, "mid_db": 3, "deess": 50, "compress": 1})
        self.assertLess(chain.index("equalizer=f=2500:t=q:w=1:g=3"), chain.index(deesser(50)),
                        "after the EQ (a presence boost may sharpen the s)")
        self.assertLess(chain.index(deesser(50)), chain.index("acompressor=threshold=0.125:ratio=3:attack=10:"
                                                              "release=200:makeup=2"))
        editor = self.editor("noise.wav")
        _inputs, before = engine._build_graph(editor.project, 32, 18)
        depth = len(editor._undo)
        editor.set_clip_audio_processing("c", {"deess": 60, "voice_denoise": 80})
        self.assertEqual(len(editor._undo), depth + 1)
        _inputs, after = engine._build_graph(editor.project, 32, 18)
        self.assertIn("deesser=", after)
        self.assertNotIn("arnndn", after, "No model: Voice denoise adds nothing")
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual(reopened.clip("c").audio_processing, {"deess": 60.0, "voice_denoise": 80.0})
        editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 32, 18)[1], before)

    def test_voice_denoise_without_a_model_says_what_is_needed(self):
        self.assertIsNone(rnnoise_model())
        self.assertEqual(filters({"voice_denoise": 100}), [])
        self.assertIn("RNNoise model file (.rnnn)", NO_MODEL)
        self.assertIn("Model File...", NO_MODEL)
        editor = self.editor("noise.wav")
        dry = self.render(editor, {})
        same = self.render(editor, {"voice_denoise": 100})
        self.assertTrue(np.array_equal(dry, same), "Without a model the sound is exactly as before")

    def test_voice_denoise_runs_with_the_chosen_model_and_its_strength_is_the_mix(self):
        folder = self.root / "models one, two"  # Spaces and a comma; the drive's colon must be escaped for FFmpeg.
        folder.mkdir(exist_ok=True)
        model = write_model(folder / "tiny.rnnn")
        self.assertEqual(set_rnnoise_model(model), model.resolve())
        self.assertEqual(os.environ[MODEL_ENV], str(model.resolve()))
        self.assertEqual(rnnoise_model(), model.resolve())
        self.assertEqual(filters({"voice_denoise": 50}),
                         [f"arnndn=m={engine.lut_filter_path(str(model.resolve()))}:mix=0.500"])
        editor = self.editor("noise.wav")
        dry = self.render(editor, {})
        full = self.render(editor, {"voice_denoise": 100})
        half = self.render(editor, {"voice_denoise": 50})

        def level(signal):
            middle = signal[RATE // 4:-RATE // 4].astype(np.float64)
            return 10 * np.log10(np.mean(middle * middle) + 1e-20)
        self.assertLess(level(full), level(dry) - 40, "The model's gains (about 0) are applied")
        self.assertAlmostEqual(level(half), level(dry) - 6.0, delta=1.5, msg="50 % hears half of the original")
        self.assertEqual(set_rnnoise_model(None), None)
        self.assertNotIn(MODEL_ENV, os.environ)

    def test_a_model_in_the_resources_folder_is_found(self):
        model = write_model(self.empty / "std.rnnn")
        self.assertEqual(rnnoise_model(), model)
        self.assertTrue(filters({"voice_denoise": 100})[0].startswith("arnndn=m="))

    def test_cutroom_ships_the_rnnoise_model_and_uses_it_when_none_was_chosen(self):
        """The owner's decision 56 (14 November): Xiph RNNoise's own model std.rnnn (BSD-3-Clause) ships in
        resources/models/rnnoise with its licence; Voice denoise uses it when no model file was chosen."""
        import hashlib
        shipped = Path(audio_cleanup.__file__).resolve().parent / "resources" / "models" / "rnnoise"
        model = shipped / audio_cleanup.SHIPPED_MODEL
        self.assertEqual(hashlib.sha256(model.read_bytes()).hexdigest(), audio_cleanup.SHIPPED_MODEL_SHA256)
        self.assertIn("Xiph.Org Foundation", (shipped / "LICENSE-RNNoise.txt").read_text(encoding="utf-8"))
        self.assertEqual(check_rnnoise_model(model), model, "FFmpeg loads it")
        self.assertEqual(SHIPPED_FOLDER, shipped, "the folder Voice denoise looks in")
        with mock.patch.object(audio_cleanup, "MODEL_FOLDER", SHIPPED_FOLDER):
            self.assertEqual(rnnoise_model(), model)
            self.assertEqual(filters({"voice_denoise": 100}),
                             [f"arnndn=m={engine.lut_filter_path(str(model))}:mix=1.000"])

    def test_wrong_model_files_are_refused_in_plain_words(self):
        with self.assertRaisesRegex(ValueError, "was not found"):
            check_rnnoise_model(self.root / "missing.rnnn")
        other = self.root / "model.txt"
        write_model(other)
        with self.assertRaisesRegex(ValueError, r"ends in \.rnnn"):
            check_rnnoise_model(other)
        text = self.root / "notes.rnnn"
        text.write_text("hello", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "not an RNNoise model"):
            check_rnnoise_model(text)
        broken = self.root / "broken.rnnn"
        broken.write_text("rnnoise-nu model file version 1\n42 4 0\n0 0 0\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "FFmpeg could not load"):
            set_rnnoise_model(broken)
        self.assertNotIn(MODEL_ENV, os.environ, "A refused file is not used")


if __name__ == "__main__":
    unittest.main()
