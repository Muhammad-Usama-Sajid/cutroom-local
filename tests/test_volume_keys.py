"""Clip volume keyframes: ramps render, survive split, undo exact, validated."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Clip, Editor, Project


def mean_volume(path, start, duration):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-ss", str(start), "-t", str(duration), "-i", str(path),
                             "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True, timeout=60,
                            **engine._process_options())
    return float(re.search(r"mean_volume:\s*(-?[\d.]+) dB", result.stderr).group(1))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class VolumeKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-volkeys-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=30:d=4",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4,volume=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest",
                        str(cls.root / "tone.mov")], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "tone.mov")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("c", project.sources[0].id, video, 0, 0, 4000)]
        return Editor(project)

    def levels(self, project):
        output = engine.render_project(project, self.root / f"v{os.urandom(3).hex()}.mp4")
        return mean_volume(output, 0.3, 0.5), mean_volume(output, 3.3, 0.5)

    def test_ramp_down_renders_survives_split_and_undoes(self):
        editor = self.editor()
        before = editor.project.to_dict()
        flat_start, flat_end = self.levels(editor.project)
        self.assertAlmostEqual(flat_start, flat_end, delta=0.5)
        editor.set_volume_key("c", 0, 0.0)
        editor.set_volume_key("c", 2000, 0.0)
        editor.set_volume_key("c", 3000, -20.0)
        start, end = self.levels(editor.project)
        self.assertAlmostEqual(start, flat_start, delta=0.5, msg="Before the ramp: unchanged")
        self.assertAlmostEqual(end - start, -20.0, delta=1.5, msg="After the last key: -20 dB held")
        editor.split_clip("c", 2500)
        split_start, split_end = self.levels(editor.project)
        self.assertAlmostEqual(split_end, end, delta=0.6, msg="Split keeps the keys on the same sound")
        self.assertAlmostEqual(split_start, start, delta=0.6)
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual([c.volume_keys for c in reopened.clips], [c.volume_keys for c in editor.project.clips])
        for _ in range(4):
            editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_validation_and_clear(self):
        editor = self.editor()
        for bad in ((5000, 0.0), (100, 30.0), (100, float("nan"))):
            with self.assertRaises(ValueError):
                editor.set_volume_key("c", *bad)
        editor.set_volume_key("c", 100, -6.0)
        editor.set_volume_key("c", 100, -3.0)
        self.assertEqual(editor.project.clip("c").volume_keys, [[100, -3.0]], "Same time replaces")
        editor.clear_volume_keys("c")
        self.assertEqual(editor.project.clip("c").volume_keys, [])
        with self.assertRaises(ValueError):
            editor.clear_volume_keys("c")

    def test_window_adds_key_at_playhead(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            window._replace_project(self.editor().project, saved=True)
            window.timeline.set_selected("c")
            window._playhead_ms = 1500
            window.add_volume_key(-6.0)
            self.assertEqual(window.editor.project.clip("c").volume_keys, [[1500, -6.0]])
            window._playhead_ms = 9000
            window.add_volume_key(-6.0)
            self.assertIn("inside the selected clip", window.statusBar().currentMessage())
            window.clear_volume_keys()
            self.assertEqual(window.editor.project.clip("c").volume_keys, [])
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
