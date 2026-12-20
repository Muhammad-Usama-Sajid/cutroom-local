"""Caption burn-in: caption-track text is drawn into paused frames AND the export,
only during each cue (English and Urdu).

Under QT_QPA_PLATFORM=offscreen Qt lists no Windows fonts; Cutroom's own fonts
(fonts.py) are registered, so the English words are drawn in Noto Sans and the
Urdu ones in Noto Nastaliq Urdu. This test proves placement/timing, not glyph
shapes. Native-platform renders of the same frames are in
screenshots/smoke/caption-burn-*.png."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import fonts
import media_engine as engine
from motion_templates import default_caption
from project import Clip, Editor, Project


def bright_pixels(path):
    image = QImage(str(path))
    return sum(1 for y in range(0, image.height(), 2) for x in range(0, image.width(), 2)
               if image.pixelColor(x, y).lightness() > 60)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class CaptionBurnInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fonts_before = fonts.state()
        fonts.register()  # Cutroom's own fonts, as in the window: paused frames and the export draw real letters.
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-burn-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=30:d=3",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.root / "black.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()
        fonts.restore(cls.fonts_before)

    def test_captions_burn_into_paused_frames_and_export_only_during_cues(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 30
        project.sources = [engine.probe_media(self.root / "black.mp4")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("bg", project.sources[0].id, video, 0, 0, 3000)]
        editor = Editor(project)
        # The Urdu cue is drawn in Noto Nastaliq Urdu, a real font (the owner's decision 43, 14 Nov), not glyph
        # boxes: at the default 10 px its thin strokes under a 1 px outline leave almost no bright pixels in this
        # tiny frame, so the captions are 20 px in a taller box (placement and timing are what this test proves).
        payload = default_caption(editor.project)
        payload["graphic"].update(font_size=20, y=100, height=70)
        editor.insert_caption_template(payload, [(0, 1000, "HELLO WORLD"), (2000, 3000, "سلام دنیا")])
        paused = {at: bright_pixels(engine.render_frame(editor.project, at, self.root / f"p{at}.png"))
                  for at in (500, 1500, 2500)}
        self.assertGreaterEqual(paused[500], 5, paused)
        self.assertGreaterEqual(paused[2500], 5, paused)
        self.assertEqual(paused[1500], 0, "No caption between cues")
        output = engine.render_project(editor.project, self.root / "burned.mp4")
        for at, expected in ((500, True), (1500, False), (2500, True)):
            still = self.root / f"e{at}.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", f"{at/1000}", "-i", str(output),
                            "-frames:v", "1", str(still)], check=True, capture_output=True, timeout=60,
                           **engine._process_options())
            count = bright_pixels(still)
            if expected:
                self.assertGreater(count, paused[at] // 2, (at, count, paused[at]))
            else:
                self.assertEqual(count, 0, at)


if __name__ == "__main__":
    unittest.main()
