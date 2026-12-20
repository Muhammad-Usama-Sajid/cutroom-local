"""Constant clip speed: timing, picture, audio length, split mapping, guards."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Clip, Editor, Project


def ffprobe_duration(path, stream):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60,
                         **engine._process_options()).stdout.strip()
    return float(out)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class SpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-speed-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "red-then-blue.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error",
                        "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2", "-f", "lavfi", "-i", "color=c=blue:s=64x36:r=30:d=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                        "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "15", "-c:a", "aac",
                        "-shortest", str(cls.source)], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, duration=4000):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.source)]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("c", project.sources[0].id, track, 0, 0, duration)]
        return Editor(project)

    def color(self, project, position):
        image = QImage(str(engine.render_frame(project, position, self.root / f"f-{os.urandom(3).hex()}.png")))
        pixel = image.pixelColor(32, 18)
        return "red" if pixel.red() > 200 and pixel.blue() < 60 else "blue" if pixel.blue() > 200 and pixel.red() < 60 else str(pixel.getRgb())

    def test_four_times_faster_keeps_source_span_and_maps_time(self):
        editor = self.editor()
        depth = len(editor._undo)
        editor.set_clip_speed("c", 4.0)
        self.assertEqual(len(editor._undo), depth + 1)
        clip = editor.project.clip("c")
        self.assertEqual((clip.duration_ms, clip.out_ms), (1000, 4000))
        for _ in range(2):  # Second pass uses the verified fast-seek path.
            self.assertEqual(self.color(editor.project, 250), "red")    # Source 1.0 s.
            self.assertEqual(self.color(editor.project, 750), "blue")   # Source 3.0 s.
        output = engine.render_project(editor.project, self.root / "fast.mp4")
        self.assertAlmostEqual(ffprobe_duration(output, "v:0"), 1.0, delta=.05)
        self.assertAlmostEqual(ffprobe_duration(output, "a:0"), 1.0, delta=.06)
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual(reopened.clip("c").speed, 4.0)
        editor.undo()
        self.assertEqual((editor.project.clip("c").duration_ms, editor.project.clip("c").speed), (4000, 1.0))

    def test_half_speed_split_mapping_and_guards(self):
        editor = self.editor(duration=1000)  # Source 0-1 s (red).
        editor.set_clip_speed("c", .5)
        self.assertEqual(editor.project.clip("c").duration_ms, 2000)
        self.assertEqual(self.color(editor.project, 1500), "red")
        fast = self.editor()
        fast.set_clip_speed("c", 4.0)
        right = fast.split_clip("c", 600)                       # Timeline 0.6 s = source 2.4 s.
        self.assertEqual(fast.project.clip(right).in_ms, 2400)
        self.assertEqual(fast.project.clip("c").out_ms, 2400)
        self.assertEqual(self.color(fast.project, 600), "blue")
        for operation in (lambda: fast.trim_clip("c", 0, 1000), lambda: fast.slip_clip("c", 100)):
            with self.assertRaisesRegex(ValueError, "speed"):
                operation()
        with self.assertRaises(ValueError):
            fast.set_clip_speed("c", 5.0)

    def test_normal_speed_graph_is_unchanged(self):
        editor = self.editor()
        inputs, graph = engine._build_graph(editor.project, 64, 36)
        self.assertNotIn("atempo", graph)
        self.assertNotIn("setpts=PTS/", graph)
        self.assertIn("4.000", " ".join(inputs))


if __name__ == "__main__":
    unittest.main()
