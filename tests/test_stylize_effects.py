"""Sharpen, Vignette, Film Grain, Glow and Drop Shadow: exact maths where defined,
strength 0 = no filter, alpha/compositing kept straight, preview = export, grain is
frame-deterministic and split-safe, undo exact."""

import math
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
from project import Clip, Editor, Project, Track


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class StylizeEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-stylize-")
        cls.root = Path(cls.directory.name)
        run = lambda *args: subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *args], check=True,
                                           capture_output=True, timeout=60, **engine._process_options())
        lossless = ("-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0")
        run("-f", "lavfi", "-i", "color=c=0x404040:s=64x36:r=30:d=2",
            "-vf", "drawbox=x=32:y=0:w=32:h=36:color=0xE0E0E0:t=fill", *lossless, str(cls.root / "steps.mp4"))
        run("-f", "lavfi", "-i", "color=c=0x808080:s=64x36:r=30:d=2", *lossless, str(cls.root / "grey.mp4"))
        run("-f", "lavfi", "-i", "color=c=white:s=64x36:r=30:d=2", *lossless, str(cls.root / "white.mp4"))
        run("-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2", *lossless, str(cls.root / "red.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, name="steps"):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / f"{name}.mp4")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("c", project.sources[0].id, video, 0, 0, 2000)]
        return Editor(project)

    def image(self, project, at=500):
        return QImage(str(engine.render_frame(project, at, self.root / f"s{os.urandom(4).hex()}.png")))

    def rgb(self, image, x, y):
        return image.pixelColor(x, y).getRgb()[:3]

    def exported(self, project, name, at="0.5"):
        output = engine.render_project(project, self.root / f"{name}.mp4", quality="High")
        still = self.root / f"{name}.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", at, "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        return QImage(str(still))

    def test_strength_zero_adds_no_filter_and_undo_restores_graph(self):
        for kind, off in (("sharpen", {"amount": 0.0}), ("vignette", {"amount": 0.0}), ("grain", {"amount": 0.0}),
                          ("glow", {"intensity": 0.0}), ("drop_shadow", {"opacity": 0.0})):
            with self.subTest(kind):
                editor = self.editor()
                plain = engine._build_graph(editor.project, 64, 36)[1]
                effect = editor.add_effect("c", kind)
                self.assertNotEqual(engine._build_graph(editor.project, 64, 36)[1], plain, "Defaults are visible")
                editor.update_effect("c", effect, off)
                self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain)
                editor.undo()
                editor.undo()
                self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain)
                self.assertEqual(editor.project.clips[0].effects, [])

    def test_sharpen_raises_edge_contrast_only_at_the_edge(self):
        editor = self.editor()
        before = self.image(editor.project)
        editor.update_effect("c", editor.add_effect("c", "sharpen"), {"amount": 1.0})
        after = self.image(editor.project)
        self.assertLess(self.rgb(after, 31, 18)[0], self.rgb(before, 31, 18)[0] - 4, "Dark side of the edge darker")
        self.assertGreater(self.rgb(after, 32, 18)[0], self.rgb(before, 32, 18)[0] + 4, "Bright side brighter")
        for x in (4, 60):
            self.assertLessEqual(abs(self.rgb(after, x, 18)[0] - self.rgb(before, x, 18)[0]), 2, "Flat areas untouched")
        with self.assertRaises(ValueError):
            editor.update_effect("c", editor.project.clips[0].effects[0].id, {"amount": 1.5})

    def test_vignette_follows_the_falloff_formula_and_matches_export(self):
        editor = self.editor("grey")
        editor.update_effect("c", editor.add_effect("c", "vignette"), {"amount": 0.8, "size": 0.3, "softness": 0.5})
        paused = self.image(editor.project)
        base = 128
        for x, y in ((32, 18), (0, 0), (63, 35), (48, 9)):
            distance = math.hypot((x + .5 - 32) / 32, (y + .5 - 18) / 18) / math.sqrt(2)
            ramp = min(1, max(0, (distance - .3) / .5))
            want = base * (1 - .8 * ramp * ramp * (3 - 2 * ramp))
            self.assertLessEqual(abs(self.rgb(paused, x, y)[1] - want), 4, (x, y, self.rgb(paused, x, y), want))
        export = self.exported(editor.project, "vignette")
        for x, y in ((32, 18), (2, 2), (48, 9)):
            self.assertLessEqual(abs(self.rgb(export, x, y)[1] - self.rgb(paused, x, y)[1]), 5, (x, y))

    def test_grain_is_frame_deterministic_split_safe_and_mean_preserving(self):
        editor = self.editor("grey")
        grain = editor.add_effect("c", "grain")
        editor.update_effect("c", grain, {"amount": 0.2})
        first, again = self.image(editor.project, 1000), self.image(editor.project, 1000)
        values = lambda image: [self.rgb(image, x, y)[1] for y in range(0, 36, 3) for x in range(0, 64, 3)]
        self.assertEqual(values(first), values(again), "Same frame, same grain (no running random state)")
        self.assertNotEqual(values(first), values(self.image(editor.project, 1033)), "Grain moves frame to frame")
        samples = values(first)
        self.assertGreater(max(samples) - min(samples), 30, "Grain is visible")
        self.assertLessEqual(abs(sum(samples) / len(samples) - 128), 6, "Average brightness kept")
        pixel = self.rgb(first, 10, 10)
        self.assertEqual(pixel[0], pixel[1], "Monochrome grain")
        self.assertEqual(pixel[1], pixel[2])
        editor.split_clip("c", 500)
        self.assertEqual(values(self.image(editor.project, 1000)), samples, "Split keeps the grain clock")

    def test_glow_spreads_brights_into_darks_and_matches_export(self):
        editor = self.editor()
        before = self.image(editor.project)
        editor.update_effect("c", editor.add_effect("c", "glow"), {"threshold": 0.5, "radius": 4.0, "intensity": 1.0})
        after = self.image(editor.project)
        self.assertGreater(self.rgb(after, 30, 18)[0], self.rgb(before, 30, 18)[0] + 20, "Glow bleeds past the edge")
        self.assertLessEqual(abs(self.rgb(after, 2, 18)[0] - self.rgb(before, 2, 18)[0]), 2, "Far darks untouched")
        self.assertGreaterEqual(self.rgb(after, 60, 18)[0], self.rgb(before, 60, 18)[0], "Screen never darkens")
        export = self.exported(editor.project, "glow")
        for x in (2, 30, 60):
            self.assertLessEqual(abs(self.rgb(export, x, 18)[0] - self.rgb(after, x, 18)[0]), 5, x)

    def test_drop_shadow_falls_under_a_scaled_layer_with_exact_compositing(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "white.mp4"), engine.probe_media(self.root / "red.mp4")]
        lower = next(t.id for t in project.tracks if t.kind == "Video")
        project.tracks.insert(1, Track("v-top", "V2", "Video"))
        project.clips = [Clip("plate", project.sources[0].id, lower, 0, 0, 2000),
                         Clip("fg", project.sources[1].id, "v-top", 0, 0, 2000)]
        editor = Editor(project)
        editor.update_effect("fg", editor.add_effect("fg", "transform"), {"scale": 0.5})
        plain = self.image(editor.project)
        shadow = editor.add_effect("fg", "drop_shadow")
        editor.update_effect("fg", shadow, {"distance": 6.0, "angle": 45.0, "blur": 0.0, "opacity": 0.6})
        shaded = self.image(editor.project)
        self.assertEqual(self.rgb(shaded, 32, 18), self.rgb(plain, 32, 18), "Layer itself unchanged")
        under = self.rgb(shaded, 49, 28)  # outside the 16..47 x 9..26 picture, inside the offset shadow
        self.assertEqual(self.rgb(plain, 49, 28), (255, 255, 255))
        for channel in under:
            self.assertLessEqual(abs(channel - round(255 * 0.4)), 3, under)
        self.assertEqual(self.rgb(shaded, 12, 5), (255, 255, 255), "Nothing on the opposite side")
        self.assertEqual(self.rgb(shaded, 60, 33), (255, 255, 255), "No edge smear past the shadow")
        editor.update_effect("fg", shadow, {"blur": 3.0})
        soft = self.image(editor.project)
        self.assertGreater(self.rgb(soft, 51, 31)[0], 102, "Blur softens the shadow edge")
        self.assertLess(self.rgb(soft, 51, 31)[0], 255)
        export = self.exported(editor.project, "shadow")
        for x, y in ((32, 18), (49, 28), (51, 31), (12, 5)):
            got, want = self.rgb(export, x, y), self.rgb(soft, x, y)
            self.assertLessEqual(sum(abs(a - b) for a, b in zip(got, want)), 15, (x, y, got, want))

    def test_two_clips_with_subgraph_effects_get_unique_labels(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "steps.mp4")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("a", project.sources[0].id, video, 0, 0, 1000),
                         Clip("b", project.sources[0].id, video, 1000, 0, 1000)]
        editor = Editor(project)
        for clip in ("a", "b"):
            editor.add_effect(clip, "glow")
            editor.add_effect(clip, "drop_shadow")
        self.assertEqual(self.image(editor.project, 1500).width(), 64, "Graph with four split sub-graphs renders")
        self.assertGreater(self.exported(editor.project, "pair", "1.5").width(), 0)


if __name__ == "__main__":
    unittest.main()
