"""Spotlight effect: full brightness inside an elliptical spot, darkened outside (feathered,
animatable position / size); the live stand-in evaluates the same factor on one plane."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage

from effects import EFFECT_SPECS, Effect, Keyframe
from effects_panel import EFFECT_FAMILIES, EFFECT_NAMES
import media_engine as engine
from project import Editor, Project
from render_ranges import SPATIAL_EFFECTS


def pixel(path, x, y):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    value = image.pixel(x, y)
    return (value >> 16) & 255, (value >> 8) & 255, value & 255


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class SpotlightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-spot-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "grey.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xC8C8C8:s=320x180:r=10:d=1",
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", str(cls.source)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, params, keyframes=None):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.source))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        editor.apply_effect_preset(clip_id, "spotlight", params, keyframes or {})
        return editor.project

    def test_spec_names_and_pixels(self):
        self.assertIn("spotlight", SPATIAL_EFFECTS)
        self.assertIn("spotlight", EFFECT_FAMILIES["Looks"])
        self.assertEqual(EFFECT_NAMES["spotlight"], "Spotlight (darken around a spot)")
        self.assertEqual(EFFECT_SPECS["spotlight"]["animatable"], frozenset({"x", "y", "w", "h", "feather", "outside"}))
        # A hard-edged spot on the left: inside unchanged, outside darkened to 35 %.
        project = self.project({"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0, "feather": 0.0, "outside": 0.35})
        frame = engine.render_frame(project, 300, self.root / "spot.png", overwrite=True)
        inside, outside = pixel(frame, 80, 90), pixel(frame, 300, 90)
        self.assertLessEqual(abs(inside[0] - 200), 2, inside)
        self.assertLessEqual(abs(outside[0] - round(200 * 0.35)), 3, outside)
        self.assertEqual(pixel(frame, 10, 10)[0] < 100, True, "Corners are outside the ellipse")
        # The spot moves: at 0.8 s it is on the right.
        moving = self.project({"y": 0.0, "w": 0.5, "h": 1.0, "feather": 0.0, "outside": 0.2},
                              keyframes={"x": [{"time_ms": 0, "value": 0.0}, {"time_ms": 1000, "value": 0.5}]})
        early = engine.render_frame(moving, 0, self.root / "early.png", overwrite=True)
        late = engine.render_frame(moving, 800, self.root / "late.png", overwrite=True)
        self.assertGreater(pixel(early, 80, 90)[0], 190)
        self.assertLess(pixel(late, 80, 90)[0], 90)
        self.assertGreater(pixel(late, 260, 90)[0], 190)

    def test_live_stand_in_matches_the_exact_factor(self):
        project = self.project({"x": 0.2, "y": 0.1, "w": 0.4, "h": 0.6, "feather": 30.0, "outside": 0.3})
        clip = project.clips[0]
        exact = engine._effect_filters(clip.effects[0], clip, project, 320, 180, "t")
        with engine.fast_effects():
            fast = engine._effect_filters(clip.effects[0], clip, project, 320, 180, "t")
        self.assertIn("geq=r='r(X,Y)*", exact[0])
        self.assertIn("trim=end_frame=1,", fast[0])
        self.assertIn("blend=c0_mode=multiply", fast[0])
        reference = engine.render_frame(project, 300, self.root / "exact.png", overwrite=True)
        image = QImage(str(reference)).convertToFormat(QImage.Format.Format_RGB888)
        # Render the fast chain with FFmpeg directly on the same grey source.
        fast_png = self.root / "fast.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(self.source), "-vf",
                        "format=gbrap," + ",".join(fast) + ",format=rgb24", "-frames:v", "1", str(fast_png)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        other = QImage(str(fast_png)).convertToFormat(QImage.Format.Format_RGB888)
        differences = []
        for y in range(0, 180, 3):
            for x in range(0, 320, 3):
                differences.append(abs(((image.pixel(x, y) >> 16) & 255) - ((other.pixel(x, y) >> 16) & 255)))
        self.assertLessEqual(sum(differences) / len(differences), 2.0, "Half-resolution factor stays close")
        self.assertLessEqual(sum(1 for d in differences if d > 24) / len(differences), 0.02)
        animated = self.project({"feather": 30.0}, keyframes={"w": [{"time_ms": 0, "value": 0.3}, {"time_ms": 1000, "value": 0.8}]})
        with engine.fast_effects():
            chain = engine._effect_filters(animated.clips[0].effects[0], animated.clips[0], animated, 320, 180, "t")
        self.assertNotIn("trim=", chain[0], "An animated spot is evaluated every frame")
        self.assertIn("scale=80:45", chain[0], "Quarter resolution per frame")


if __name__ == "__main__":
    unittest.main()
