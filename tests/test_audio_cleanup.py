"""Audio cleanup (noise reduction, rumble filter, gate, EQ, limiter) on rendered audio."""

from array import array
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from audio_cleanup import PRESETS, filters, measure_noise_floor, profile_values, validate
import media_engine as engine
from project import Clip, Editor, Project


def make(path, graph, seconds=2):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", graph, "-t", str(seconds),
                    "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(path)], check=True, capture_output=True,
                   timeout=60, **engine._process_options())


def levels(path):
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1",
                           "-f", "s16le", "-"], capture_output=True, check=True, timeout=60,
                          **engine._process_options()).stdout
    samples = array("h")
    samples.frombytes(data[: len(data) - len(data) % 2])
    middle = samples[9600:-9600]
    rms = math.sqrt(sum(v * v for v in middle) / len(middle)) or 1e-9
    return 20 * math.log10(rms / 32768), 20 * math.log10((max(abs(v) for v in middle) or 1) / 32768)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class AudioCleanupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-cleanup-")
        cls.root = Path(cls.directory.name)
        make(cls.root / "noise.wav", "anoisesrc=color=white:amplitude=0.02:r=48000")
        make(cls.root / "rumble.wav", "sine=frequency=60:sample_rate=48000")
        make(cls.root / "presence.wav", "sine=frequency=2500:sample_rate=48000")
        make(cls.root / "loud.wav", "sine=frequency=440:sample_rate=48000,volume=7")

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, name):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / name)]
        track = next(t.id for t in project.tracks if t.kind == "Audio")
        project.clips = [Clip("c", project.sources[0].id, track, 0, 0, 2000)]
        return Editor(project)

    def rendered(self, editor, values=None, label="x"):
        if values is not None:
            editor.set_clip_audio_processing("c", values)
        return levels(engine.render_project(editor.project, self.root / f"{label}-{os.urandom(3).hex()}.mp4"))

    def test_each_control_measurably_changes_the_render(self):
        noise = self.editor("noise.wav")
        base = self.rendered(noise)[0]
        floor = measure_noise_floor(self.root / "noise.wav", 0, 2000)
        self.assertTrue(-40 < floor < -30, floor)  # White noise amplitude 0.02 measures about -38.7 dBFS RMS.
        self.assertLess(self.rendered(noise, {"denoise_db": 30, "noise_floor_db": floor}, "denoise")[0], base - 6,
                        "Noise reduction with the measured floor")
        self.assertLess(self.rendered(noise, {"gate_db": -20}, "gate")[0], base - 6, "Gate closes on quiet noise")
        rumble = self.editor("rumble.wav")
        self.assertLess(self.rendered(rumble, {"highpass_hz": 400}, "hp")[0], self.rendered(rumble, {}, "hp0")[0] - 10)
        presence = self.editor("presence.wav")
        flat = self.rendered(presence, {}, "flat")[0]
        boosted = self.rendered(presence, {"mid_db": 12}, "mid")[0]
        self.assertAlmostEqual(boosted - flat, 12, delta=3, msg="Presence EQ boost")
        loud = self.editor("loud.wav")
        _rms, peak = self.rendered(loud, {"limit_db": -6}, "limit")
        self.assertLessEqual(peak, -5.0, "Limiter ceiling (AAC overshoot allowance 1 dB)")

    def test_validation_presets_undo_reopen_and_untouched_graph(self):
        for values in PRESETS.values():
            validate(values)
        with self.assertRaises(ValueError):
            validate({"denoise_db": 99})
        with self.assertRaises(ValueError):
            validate({"unknown": 1})
        editor = self.editor("noise.wav")
        _inputs, before = engine._build_graph(editor.project, 32, 18)
        self.assertEqual(filters({}), [])
        depth = len(editor._undo)
        editor.set_clip_audio_processing("c", PRESETS["Voice clarity"])
        self.assertEqual(len(editor._undo), depth + 1)
        _inputs, after = engine._build_graph(editor.project, 32, 18)
        self.assertIn("afftdn", after)
        self.assertNotIn("afftdn", before)
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual(reopened.clip("c").audio_processing, editor.project.clip("c").audio_processing)
        editor.undo()
        self.assertEqual(editor.project.clip("c").audio_processing, {})
        self.assertEqual(engine._build_graph(editor.project, 32, 18)[1], before)

    def test_a_sound_profile_is_kept_saved_and_rendered_with_its_own_limiter(self):
        """Recitation (Phase E rank 6): its values survive the editor, saving and reopening; a loud tone (about
        -4 dBFS) pushed 6 dB stays under the profile's ceiling in a WAV render, where the same push as a clip gain
        goes over it; undo takes it away."""
        def peak_of(label):
            written = engine.render_project(editor.project, self.root / f"{label}-{os.urandom(3).hex()}.wav",
                                            picture=False, audio_codec="wav")
            return levels(written)[1]
        editor = self.editor("loud.wav")
        editor.set_clip_audio("c", gain_db=6.0)
        self.assertGreater(peak_of("gain"), -1.0, "Without the profile the push goes over -1 dBFS")
        editor.set_clip_audio("c", gain_db=0.0)
        values = profile_values("Recitation", noise_floor_db=-60, level_db=6)
        editor.set_clip_audio_processing("c", values)
        self.assertEqual(editor.project.clip("c").audio_processing, values)
        peak = peak_of("recitation")
        self.assertLessEqual(peak, -1.0, "Held under the ceiling")
        self.assertGreater(peak, -3.0, "Held at the ceiling, not squashed below it")
        _inputs, graph = engine._build_graph(editor.project, 32, 18)
        self.assertIn("alimiter", graph)
        self.assertIn("latency=true", graph)
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual(reopened.clip("c").audio_processing, values)
        editor.undo()
        self.assertEqual(editor.project.clip("c").audio_processing, {})


if __name__ == "__main__":
    unittest.main()
