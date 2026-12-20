"""Static expression folding must retain legacy pixels and animation fallback."""

from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from effects import Keyframe, new_effect
import media_engine as engine
from project import Clip, Project


def legacy_color_filter(effect):
    """Pre-optimization reference: intermediate color channels are not clipped."""
    values = effect.params
    gain, temperature = 2 ** values["exposure"], values["temperature"]
    contrast, saturation = values["contrast"], values["saturation"]
    prefix = (
        f"st(0,((r(X,Y)-127.5)*{engine._literal(contrast)}+127.5)*{engine._literal(gain*(1+temperature*0.25))});"
        f"st(1,((g(X,Y)-127.5)*{engine._literal(contrast)}+127.5)*{engine._literal(gain)});"
        f"st(2,((b(X,Y)-127.5)*{engine._literal(contrast)}+127.5)*{engine._literal(gain*(1-temperature*0.25))});"
        "st(3,0.2126*ld(0)+0.7152*ld(1)+0.0722*ld(2));"
    )
    channels = [prefix + f"clip(ld(3)+(ld({index})-ld(3))*{engine._literal(saturation)},0,255)"
                for index in range(3)]
    return [engine._geq(red=channels[0], green=channels[1], blue=channels[2])]


class ExpressionStructureTests(unittest.TestCase):
    def test_only_static_geometry_is_folded(self):
        project = Project.new()
        clip = Clip("clip", "source", "v1", 0, 0, 1000)
        transform = new_effect("transform")
        transform.params.update(rotation=3, scale=1.05, x=17)
        graph = "".join(engine._effect_filters(transform, clip, project, 480, 270))
        self.assertNotIn("cos(", graph)
        self.assertNotIn("sin(", graph)
        transform.keyframes["rotation"] = [Keyframe(0, 0), Keyframe(1000, 3)]
        animated = "".join(engine._effect_filters(transform, clip, project, 480, 270))
        self.assertIn("cos(", animated)
        self.assertIn("T*1000", animated)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Existing FFmpeg tools required")
class ExpressionPixelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-expression-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "pattern.mp4"
        cls.run_tool(["-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10:duration=2",
                      "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", str(cls.source)])

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    @classmethod
    def run_tool(cls, args):
        return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *args],
                              capture_output=True, check=True, timeout=60,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0).stdout

    def project(self):
        project = Project.new("Static optimization")
        project.width, project.height, project.fps = 160, 90, 10
        project.sources = [engine.probe_media(self.source)]
        project.clips = [Clip("picture", project.sources[0].id, "v1", 0, 0, 1500)]
        return project

    def pixel_error(self, actual, reference):
        def pixels(path):
            return self.run_tool(["-i", str(path), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
        first, second = pixels(actual), pixels(reference)
        self.assertEqual(len(first), len(second))
        return sum(abs(a-b) for a, b in zip(first, second)) / len(first)

    def test_static_transform_matches_constant_animated_reference(self):
        for index, params in enumerate((
            {"rotation": 3, "scale": 1.05},
            {"rotation": -23, "scale": 0.8, "x": 13, "y": -7, "anchor_x": 0.2},
            {"rotation": 90, "scale": 1.5, "opacity": 0.6},
        )):
            with self.subTest(params=params):
                project = self.project()
                transform = new_effect("transform")
                transform.params.update(params)
                # Partially transparent edges exercise alpha sampling, too.
                mask = new_effect("mask")
                mask.params.update(shape="ellipse", x=0.1, y=0.1, w=0.8, h=0.8, feather=5)
                project.clips[0].effects = [mask, transform]
                actual = engine.render_frame(project, 500, self.root / f"static-{index}.png")
                reference = deepcopy(project)
                held = reference.clips[0].effects[-1]
                held.keyframes = {name: [Keyframe(0, held.params[name]), Keyframe(1000, held.params[name])]
                                  for name in ("rotation", "scale", "x", "y")}
                expected = engine.render_frame(reference, 500, self.root / f"held-{index}.png")
                self.assertLess(self.pixel_error(actual, expected), 0.5)

    def test_color_matches_legacy_unclipped_intermediate_math(self):
        original = engine._effect_filters
        for index, values in enumerate((
            {"exposure": -0.25, "saturation": 0.8},
            {"exposure": 1.5, "contrast": 1.6, "saturation": 0.3, "temperature": 0.7},
            {"exposure": -1, "contrast": 0.5, "saturation": 2.5, "temperature": -0.8},
            {"contrast": 0, "saturation": 0},
        )):
            with self.subTest(values=values):
                project = self.project()
                color, mask = new_effect("color"), new_effect("mask")
                color.params.update(values)
                mask.params.update(x=0.1, y=0.1, w=0.8, h=0.8, feather=4)
                project.clips[0].effects = [mask, color]
                actual = engine.render_frame(project, 500, self.root / f"color-{index}.png")

                def reference(effect, *args, **kwargs):
                    return legacy_color_filter(effect) if effect.kind == "color" else original(effect, *args, **kwargs)

                with patch("media_engine._effect_filters", side_effect=reference):
                    expected = engine.render_frame(project, 500, self.root / f"legacy-{index}.png")
                self.assertLess(self.pixel_error(actual, expected), 0.5)


if __name__ == "__main__":
    unittest.main()
