"""Stabilize to new media: jitter of a shaking subject drops strongly, original untouched,
clip switched in one undo (timing kept), refusals, window job."""

import hashlib
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QInputDialog

import media_engine as engine
from project import Clip, Editor, Project
from stabilize import stabilize_clip_media


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class StabilizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-stabilize-")
        cls.root = Path(cls.directory.name)
        # Textured scene shaken by up to +-6 px each frame (camera shake), 3 s.
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=400x260:r=30:d=3",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
                        "-vf", "crop=320:180:40+6*sin(n*1.7):40+6*cos(n*2.3)", "-c:v", "libx264", "-crf", "12",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.root / "shaky.mp4")],
                       check=True, capture_output=True, timeout=120, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def jitter(self, path):
        """Std of the frame-to-frame horizontal shift, found by matching each frame's
        column-brightness profile against the previous one (+-12 px at 160 px wide)."""
        frames = self.root / f"frames-{Path(path).stem}"
        frames.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-ss", "0.5", "-t", "2", "-i", str(path),
                        "-vf", "scale=160:90", str(frames / "f%03d.png")], check=True, capture_output=True,
                       timeout=60, **engine._process_options())
        profiles = []
        for image_path in sorted(frames.glob("f*.png")):
            image = QImage(str(image_path))
            profiles.append([sum(image.pixelColor(x, y).lightness() for y in range(0, 90, 3)) for x in range(160)])
        shifts = []
        for previous, current in zip(profiles, profiles[1:]):
            def cost(shift):
                pairs = [(previous[x], current[x + shift]) for x in range(20, 140)]
                return sum(abs(a - b) for a, b in pairs)
            shifts.append(min(range(-12, 13), key=cost))
        return statistics.pstdev(shifts)

    def test_stabilized_media_and_replace(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 30
        project.sources = [engine.probe_media(self.root / "shaky.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 500, 200, 2600)]
        editor = Editor(project)
        original_hash = hashlib.sha256((self.root / "shaky.mp4").read_bytes()).hexdigest()
        output = stabilize_clip_media(editor.project, "c", self.root / "out", smoothing=30)
        self.assertEqual(output.parent, self.root / "out")
        self.assertEqual([p.name for p in (self.root / "out").iterdir()], [output.name], "No staging left behind")
        self.assertEqual(hashlib.sha256((self.root / "shaky.mp4").read_bytes()).hexdigest(), original_hash)
        before, after = self.jitter(self.root / "shaky.mp4"), self.jitter(output)
        self.assertLess(after, before * 0.5, (before, after))
        new_source = engine.probe_media(output)
        self.assertTrue(new_source.has_audio)
        self.assertAlmostEqual(new_source.duration_ms, 2600, delta=80)
        depth = len(editor._undo)
        editor.replace_clip_media("c", new_source)
        clip = editor.project.clip("c")
        self.assertEqual((clip.start_ms, clip.in_ms, len(editor._undo)), (500, 0, depth + 1))
        self.assertEqual(len(editor.project.sources), 2, "Original media kept in the bin")
        editor.undo()
        self.assertEqual(editor.project.clip("c").source_id, project.sources[0].id)
        with self.assertRaises(ValueError):
            stabilize_clip_media(editor.project, "c", self.root / "out", smoothing=500)

    def test_window_job(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QInputDialog)["getInt"]  # As stored: put back unchanged
        try:
            project = Project.new()
            project.width, project.height, project.fps = 320, 180, 30
            project.sources = [engine.probe_media(self.root / "shaky.mp4")]
            project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 2000)]
            window.editor.project = project
            window._selected_clip = lambda: window.editor.project.clip("c")
            QInputDialog.getInt = staticmethod(lambda *a, **k: (10, True))
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.stabilize_selected()
            new = window.editor.project.source(window.editor.project.clip("c").source_id)
            self.assertIn("stabilized", Path(new.path).name)
            self.assertEqual(Path(new.path).parent, window.data_dir / "stabilized")
        finally:
            QInputDialog.getInt = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
