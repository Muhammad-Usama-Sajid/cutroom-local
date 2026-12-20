"""Per-track gain, pan and solo in rendered audio (shared preview/export graph)."""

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

import media_engine as engine
from project import Clip, Editor, Project, Track


def pcm_rms(path):
    """Per-channel RMS of the rendered stereo audio (decoded with FFmpeg)."""
    data = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "2",
                           "-f", "s16le", "-"], capture_output=True, check=True, timeout=60,
                          **engine._process_options()).stdout
    samples = array("h")
    samples.frombytes(data[: len(data) - len(data) % 4])
    left, right = samples[0::2][4800:-4800], samples[1::2][4800:-4800]  # Skip codec edges.
    return (math.sqrt(sum(v * v for v in left) / len(left)), math.sqrt(sum(v * v for v in right) / len(right)))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class TrackMixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-mix-")
        cls.root = Path(cls.directory.name)
        for name, tone in (("low", 300), ("high", 2000)):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={tone}:duration=2",
                            "-ac", "2", "-c:a", "pcm_s16le", str(cls.root / f"{name}.wav")], check=True,
                           capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "low.wav"), engine.probe_media(self.root / "high.wav")]
        audio = [t for t in project.tracks if t.kind == "Audio"]
        if len(audio) < 2:
            project.tracks.append(Track("a-extra", "A2", "Audio"))
            audio = [t for t in project.tracks if t.kind == "Audio"]
        project.clips = [Clip("low", project.sources[0].id, audio[0].id, 0, 0, 2000),
                         Clip("high", project.sources[1].id, audio[1].id, 0, 0, 2000)]
        return Editor(project), audio[0].id, audio[1].id

    def render(self, project, name):
        return pcm_rms(engine.render_project(project, self.root / f"{name}.mp4"))

    def test_gain_pan_solo_change_the_rendered_mix_and_roundtrip(self):
        editor, first, second = self.editor()
        base_left, base_right = self.render(editor.project, "base")
        editor.set_track_state(second, muted=True)
        only_low = self.render(editor.project, "only-low")[0]
        editor.set_track_state(second, muted=False)

        editor.set_track_state(first, gain_db=-6.0)
        editor.set_track_state(second, muted=True)
        quieter = self.render(editor.project, "gain")[0]
        self.assertAlmostEqual(quieter / only_low, 10 ** (-6 / 20), delta=.05, msg="-6 dB track gain")
        editor.set_track_state(first, gain_db=0.0)

        editor.set_track_state(first, pan=-1.0)
        left, right = self.render(editor.project, "pan")
        self.assertGreater(left, 50)
        self.assertLess(right, left * .02, "Full left pan silences the right channel")
        editor.set_track_state(first, pan=0.0)
        editor.set_track_state(second, muted=False)

        editor.set_track_state(second, solo=True)
        solo_left, _ = self.render(editor.project, "solo")
        editor.set_track_state(first, muted=True, solo=False)
        high_only_left, _ = self.render(editor.project, "high-only")
        self.assertAlmostEqual(solo_left, high_only_left, delta=high_only_left * .02, msg="Solo = only that track")
        self.assertLess(solo_left, base_left)

        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertTrue(reopened.track(second).solo)
        with self.assertRaises(ValueError):
            editor.set_track_state(first, pan=2.0)
        old = editor.project.to_dict()
        for track in old["tracks"]:
            for key in ("gain_db", "pan", "solo"):
                track.pop(key)
        legacy = Project.from_dict(old)  # Older files without the new fields still load.
        self.assertEqual((legacy.tracks[0].gain_db, legacy.tracks[0].pan, legacy.tracks[0].solo), (0.0, 0.0, False))


if __name__ == "__main__":
    unittest.main()
