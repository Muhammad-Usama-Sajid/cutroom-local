"""Reverse to new media: frames play backwards across chunk joins, sound reversed, duration
kept, original untouched, one-undo replace, split works normally, window job."""

import hashlib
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
from reverse_media import reverse_clip_media

TONE_FIRST_SECOND = "aevalsrc=if(lt(t\\,1)\\,0.5*sin(2*PI*300*t)\\,0):s=48000:d=4"


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ReverseMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-reverse-")
        cls.root = Path(cls.directory.name)
        # Red = 60 x source seconds (0..240 over 4 s); a tone only in the first second.
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=32x18:r=30:d=4",
                        "-f", "lavfi", "-i", TONE_FIRST_SECOND,
                        "-vf", "format=gbrp,geq=r='clip(60*T,0,255)':g='0':b='0'", "-c:v", "libx264", "-pix_fmt",
                        "yuv444p", "-qp", "0", "-c:a", "pcm_s16le", str(cls.root / "clock.mov")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def red_at(self, path, seconds):
        still = self.root / f"r{os.urandom(4).hex()}.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", f"{seconds:.3f}", "-i", str(path),
                        "-frames:v", "1", str(still)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())
        return QImage(str(still)).pixelColor(16, 9).red()

    def mean_db(self, path, start, length):
        text = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-ss", str(start), "-t", str(length), "-i", str(path),
                               "-vn", "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True,
                              timeout=60, **engine._process_options()).stderr
        return float(text.split("mean_volume:")[1].split("dB")[0])

    def editor(self, in_ms=500, duration_ms=3000):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / "clock.mov")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, in_ms, duration_ms)]
        return Editor(project)

    def test_frames_backwards_across_chunks_and_replace(self):
        editor = self.editor()  # Source 0.5 .. 3.5 s
        original_hash = hashlib.sha256((self.root / "clock.mov").read_bytes()).hexdigest()
        output = reverse_clip_media(editor.project, "c", self.root / "out", chunk_ms=1000)
        self.assertEqual([p.name for p in (self.root / "out").iterdir()], [output.name], "No staging left behind")
        self.assertEqual(hashlib.sha256((self.root / "clock.mov").read_bytes()).hexdigest(), original_hash)
        source = engine.probe_media(output)
        self.assertAlmostEqual(source.duration_ms, 3000, delta=70)
        for t in (0.05, 0.95, 1.05, 1.5, 2.95):  # 1.0 and 2.0 are chunk joins.
            expected_source = 3.5 - t - 1 / 30   # Output frame at t shows the source frame ending at (end - t).
            self.assertLessEqual(abs(self.red_at(output, t) - 60 * expected_source), 4, t)
        depth = len(editor._undo)
        editor.replace_clip_media("c", source)
        self.assertEqual(len(editor._undo), depth + 1)
        right = editor.split_clip("c", 1500)
        self.assertEqual(editor.project.clip(right).in_ms, 1500, "Reversed media splits like any clip")
        editor.undo()
        editor.undo()
        self.assertEqual(editor.project.clip("c").in_ms, 500)
        with self.assertRaises(ValueError):
            reverse_clip_media(editor.project, "c", self.root / "out", chunk_ms=100)

    def test_sound_is_reversed(self):
        editor = self.editor(0, 4000)
        output = reverse_clip_media(editor.project, "c", self.root / "sound", chunk_ms=1500)
        self.assertGreater(self.mean_db(output, 3.1, 0.8), -20, "The first-second tone is now at the end")
        self.assertLess(self.mean_db(output, 0.2, 2.5), -60, "The start is silent (was the silent end)")

    def test_window_job(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            window.editor.project = self.editor().project
            window._selected_clip = lambda: window.editor.project.clip("c")
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.reverse_selected()
            new = window.editor.project.source(window.editor.project.clip("c").source_id)
            self.assertIn("reversed", Path(new.path).name)
            self.assertEqual(Path(new.path).parent, window.data_dir / "reversed")
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
