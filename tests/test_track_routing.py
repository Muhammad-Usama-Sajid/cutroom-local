"""Track routing: audio buses (submixes) between tracks and the master - project model and
validation (schema 10), the shared audio graph (bus fader / pan / mute, graph unchanged without
buses), a rendered level check (-6 dB bus halves the amplitude), and the Audio Mixer strips."""

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import BUS_DEFAULTS, SCHEMA_VERSION, Clip, Editor, Project, Source


def rms(path):
    """RMS of the file's mono audio (float samples via FFmpeg)."""
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-vn", "-f", "f32le", "-ac", "1",
                           "-ar", "48000", "-"], check=True, capture_output=True, timeout=60, **engine._process_options()).stdout
    samples = struct.unpack(f"<{len(data) // 4}f", data)
    return (sum(s * s for s in samples) / max(1, len(samples))) ** 0.5


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class TrackRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-buses-")
        cls.root = Path(cls.directory.name)
        cls.tone = cls.root / "tone.wav"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=48000:duration=1", "-ac", "2", str(cls.tone)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.tone))
        editor.add_clip(source_id, "a1", start_ms=0, in_ms=0, duration_ms=1000)
        editor.add_clip(source_id, "a2", start_ms=0, in_ms=0, duration_ms=1000)
        return editor

    def test_model_validation_and_graph(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 10, "Schema 10 introduced audio buses")
        editor = self.project()
        before = engine._build_graph(editor.project, 64, 36, include_video=False)[1]
        editor.add_audio_bus("Music")
        self.assertEqual(editor.project.audio_buses, {"Music": dict(BUS_DEFAULTS)})
        self.assertEqual(engine._build_graph(editor.project, 64, 36, include_video=False)[1], before,
                         "An unused bus leaves the graph text unchanged")
        editor.set_track_bus("a2", "Music")
        editor.set_bus_state("Music", gain_db=-6.02, pan=0.5)
        graph = engine._build_graph(editor.project, 64, 36, include_video=False)[1]
        self.assertIn("amix=inputs=1:duration=longest:dropout_transition=0:normalize=0,volume=-6.0200dB,"
                      "pan=stereo|c0=0.5000*c0|c1=1.0000*c1[bus0]", graph)
        self.assertIn("[bus0]amix=inputs=", graph.replace("[sound0]", "").replace("[silence]", ""))
        editor.set_track_bus("a1", "Music")
        graph = engine._build_graph(editor.project, 64, 36, include_video=False)[1]
        self.assertIn("amix=inputs=2:duration=longest", graph, "Both tracks sum into the bus")
        editor.set_bus_state("Music", muted=True)
        graph = engine._build_graph(editor.project, 64, 36, include_video=False)[1]
        self.assertIn("anullsink", graph)
        self.assertNotIn("[bus0]", graph, "A muted bus feeds nothing to the master")
        # Round trip, older projects, refusals.
        reloaded = Project.from_dict(editor.project.to_dict())
        self.assertEqual(reloaded.track("a1").bus, "Music")
        self.assertTrue(reloaded.audio_buses["Music"]["muted"])
        old = editor.project.to_dict()
        old["schema_version"] = 9
        old.pop("audio_buses")
        for track in old["tracks"]:
            track.pop("bus")
        self.assertEqual(Project.from_dict(old).audio_buses, {})
        for bad in ("", "   ", "Master", "x" * 41, "Music"):
            with self.assertRaises(ValueError):
                Editor(editor.project).add_audio_bus(bad)
        editor.add_audio_bus("  Effects ")
        self.assertIn("Effects", editor.project.audio_buses, "Names are trimmed")
        editor.remove_audio_bus("Effects")
        with self.assertRaises(ValueError):
            Editor(editor.project).set_track_bus("a1", "Nope")
        with self.assertRaises(ValueError):
            Editor(editor.project).set_bus_state("Music", gain_db=30)
        broken = Project.from_dict(editor.project.to_dict())
        broken.track("a1").bus = "Gone"
        with self.assertRaises(ValueError):
            broken.validate()
        editor.remove_audio_bus("Music")
        self.assertEqual((editor.project.audio_buses, editor.project.track("a1").bus, editor.project.track("a2").bus),
                         ({}, "", ""), "Removing a bus sends its tracks back to the master")
        # Buses belong to a sequence: switching keeps them with their own sequence.
        editor.add_audio_bus("Dialogue")
        editor.set_track_bus("a1", "Dialogue")
        editor.add_sequence("Second")
        editor.switch_sequence("Second")
        self.assertEqual(editor.project.audio_buses, {})
        editor.switch_sequence("Sequence 1")
        self.assertEqual(list(editor.project.audio_buses), ["Dialogue"])
        self.assertEqual(editor.project.track("a1").bus, "Dialogue")

    def test_bus_fader_halves_the_rendered_level(self):
        editor = self.project()
        editor.project.clips = editor.project.clips[:1]  # One tone on A1.
        plain = self.root / "plain.nut"
        engine.render_project(editor.project, plain, intermediate=True)
        editor.add_audio_bus("Music")
        editor.set_track_bus("a1", "Music")
        editor.set_bus_state("Music", gain_db=-6.0206)
        routed = self.root / "routed.nut"
        engine.render_project(editor.project, routed, intermediate=True)
        ratio = rms(routed) / rms(plain)
        self.assertLessEqual(abs(ratio - 0.5), 0.02, ratio)
        editor.set_bus_state("Music", muted=True)
        muted = self.root / "muted.nut"
        engine.render_project(editor.project, muted, intermediate=True)
        self.assertLess(rms(muted), rms(plain) * 0.01)

    def test_mixer_strips_route_and_set_the_bus(self):
        app = QApplication.instance() or QApplication([])
        import main_window
        editor = self.project()
        editor.add_audio_bus("Music")
        window = main_window.MainWindow(data_dir=self.root / "app", offer_recovery=False)
        original = QDialog.exec
        try:
            window.editor = editor

            def operate(dialog):
                _dialog, strips = window._mixer
                depth = len(window.editor._undo)
                strips["a2"]["bus"].setCurrentIndex(strips["a2"]["bus"].findData("Music"))
                self.assertEqual(len(window.editor._undo), depth + 1)
                bus = window._mixer_buses["Music"]
                bus["fader"].setValue(-120)
                bus["pan"].setValue(25)
                bus["commit"]()
                bus["mute"].setChecked(True)
                return QDialog.DialogCode.Accepted
            QDialog.exec = operate
            window.show_audio_mixer()
            project = window.editor.project
            self.assertEqual(project.track("a2").bus, "Music")
            self.assertEqual(project.audio_buses["Music"], {"gain_db": -12.0, "pan": 0.25, "muted": True})
            window.editor.undo()
            self.assertFalse(window.editor.project.audio_buses["Music"]["muted"])
        finally:
            QDialog.exec = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
