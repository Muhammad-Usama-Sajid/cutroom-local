"""Mirror / Flip effect: exact pixel mirroring in the shared graph, listed in the panel,
part of the spatial set used by cached ranges, same filters during live playback."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage

from effects import EFFECT_SPECS, Effect
import media_engine as engine
from project import Clip, Editor, Project
from render_ranges import SPATIAL_EFFECTS


def pixels(path):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    return image, [[image.pixel(x, y) & 0xFFFFFF for x in range(image.width())] for y in range(image.height())]


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class FlipEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-flip-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "gradient.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc2=s=64x36:r=10:d=1", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p",
                        str(cls.source)], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, **params):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.source))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        if params:
            effect_id = editor.add_effect(clip_id, "flip")
            editor.update_effect(clip_id, effect_id, params)
        return editor.project

    def render(self, project, name):
        return engine.render_frame(project, 300, self.root / f"{name}.png", overwrite=True)

    def test_spec_and_filters(self):
        self.assertEqual(EFFECT_SPECS["flip"]["defaults"], {"horizontal": False, "vertical": False})
        self.assertIn("flip", SPATIAL_EFFECTS)
        project = self.project()
        clip = project.clips[0]
        self.assertEqual(engine._effect_filters(Effect("e", "flip", params={}), clip, project, 64, 36), [])
        self.assertEqual(engine._effect_filters(Effect("e", "flip", params={"horizontal": True}), clip, project, 64, 36), ["hflip"])
        self.assertEqual(engine._effect_filters(Effect("e", "flip", params={"vertical": True}), clip, project, 64, 36), ["vflip"])
        with engine.fast_effects():
            self.assertEqual(engine._effect_filters(Effect("e", "flip", params={"horizontal": True, "vertical": True}),
                                                    clip, project, 64, 36), ["hflip", "vflip"])

    def test_mirrored_frames_match_pixel_for_pixel(self):
        _image, plain = pixels(self.render(self.project(), "plain"))
        _image, horizontal = pixels(self.render(self.project(horizontal=True), "horizontal"))
        _image, vertical = pixels(self.render(self.project(vertical=True), "vertical"))
        _image, both = pixels(self.render(self.project(horizontal=True, vertical=True), "both"))
        height, width = len(plain), len(plain[0])
        self.assertNotEqual(plain, horizontal, "The pattern is not symmetric")
        for y in range(height):
            for x in range(width):
                self.assertEqual(horizontal[y][x], plain[y][width - 1 - x])
                self.assertEqual(vertical[y][x], plain[height - 1 - y][x])
                self.assertEqual(both[y][x], plain[height - 1 - y][width - 1 - x])

    def test_panel_lists_the_effect(self):
        from effects_panel import EFFECT_NAMES
        self.assertEqual(EFFECT_NAMES["flip"], "Mirror / Flip")


if __name__ == "__main__":
    unittest.main()
