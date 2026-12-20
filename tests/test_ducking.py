"""Ducking: a music track is lowered while the dialogue track sounds."""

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

import media_engine as engine
from project import Clip, Editor, Project, Track


def band_rms_windows(path, frequency, windows):
    """RMS (dBFS) of one frequency band in [start, end) second windows of the render."""
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1",
                           "-af", f"bandpass=f={frequency}:width_type=q:w=4", "-ar", "8000", "-f", "s16le", "-"],
                          capture_output=True, check=True, timeout=60, **engine._process_options()).stdout
    samples = array("h")
    samples.frombytes(data[: len(data) - len(data) % 2])
    result = []
    for start, end in windows:
        part = samples[int(start * 8000):int(end * 8000)]
        rms = math.sqrt(sum(v * v for v in part) / len(part)) or 1e-9
        result.append(20 * math.log10(rms / 32768))
    return result


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class DuckingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-duck-")
        cls.root = Path(cls.directory.name)
        for name, graph in (("music.wav", "sine=frequency=200:duration=6"),
                            ("voice.wav", "sine=frequency=2000:duration=2,volume=4")):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", graph, "-ac", "2",
                            "-c:a", "pcm_s16le", str(cls.root / name)], check=True, capture_output=True, timeout=60,
                           **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / "music.wav"), engine.probe_media(self.root / "voice.wav")]
        project.tracks.append(Track("music", "Music", "Audio"))
        project.tracks.append(Track("voice", "Dialogue", "Audio"))
        project.clips = [Clip("m", project.sources[0].id, "music", 0, 0, 6000),
                         Clip("v", project.sources[1].id, "voice", 2000, 0, 2000)]  # Dialogue 2-4 s.
        return Editor(project)

    def test_music_dips_under_dialogue_and_recovers(self):
        editor = self.editor()
        _inputs, plain_graph = engine._build_graph(editor.project, 32, 18)
        plain = band_rms_windows(engine.render_project(editor.project, self.root / "plain.mp4"), 200,
                                 [(.5, 1.5), (2.5, 3.5), (5.0, 5.8)])
        editor.set_track_state("music", duck_under="voice", duck_ratio=12.0)
        self.assertIn("sidechaincompress", engine._build_graph(editor.project, 32, 18)[1])
        ducked = band_rms_windows(engine.render_project(editor.project, self.root / "ducked.mp4"), 200,
                                  [(.5, 1.5), (2.5, 3.5), (5.0, 5.8)])
        self.assertLess(ducked[1], plain[1] - 6, "Music is lowered while the dialogue sounds")
        self.assertLess(abs(ducked[0] - plain[0]), 1.5, "No change before the dialogue")
        self.assertLess(abs(ducked[2] - plain[2]), 1.5, "Music recovers after the dialogue")
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual((reopened.track("music").duck_under, reopened.track("music").duck_ratio), ("voice", 12.0))
        editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 32, 18)[1], plain_graph, "Off = identical graph")
        with self.assertRaises(ValueError):
            editor.set_track_state("music", duck_under="music", duck_ratio=6.0)
        with self.assertRaises(ValueError):
            editor.set_track_state("music", duck_under="voice", duck_ratio=50.0)


if __name__ == "__main__":
    unittest.main()
