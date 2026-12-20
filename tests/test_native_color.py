"""Native color prototype vs expression reference, including raw alpha/edges."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from effects import Keyframe, new_effect
import media_engine as engine
from native_color import native_color_filters, prototype_color_filters
from project import Clip, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class NativeColorTests(unittest.TestCase):
    def test_animated_layer_sequence_and_mp4_match_expression_fallback(self):
        app = QApplication.instance() or QApplication([])
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with tempfile.TemporaryDirectory(prefix="cutroom-native-sequence-") as directory:
            root = Path(directory)
            source = root / "pattern.mp4"
            def tool(args):
                return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *args],
                    capture_output=True, check=True, timeout=30, creationflags=flags).stdout
            tool(["-f", "lavfi", "-i", "testsrc2=s=96x64:r=10:d=1", "-c:v", "libx264", "-threads", "1", str(source)])
            project = Project.new()
            project.width, project.height, project.fps = 96, 64, 10
            project.sources = [engine.probe_media(source)]
            mask, color, transform = (new_effect(kind) for kind in ("mask", "color", "transform"))
            mask.params.update(w=.8, feather=5)
            color.params.update(exposure=-.25, saturation=1)
            transform.keyframes["rotation"] = [Keyframe(0, 0), Keyframe(1000, 12)]
            project.clips = [Clip("base", project.sources[0].id, "v1", 0, 0, 1000),
                             Clip("overlay", project.sources[0].id, "v2", 0, 0, 1000, [mask, color, transform])]
            for saturation in (1, .8):
                color.params["saturation"] = saturation
                original = deepcopy(project.to_dict())
                for ms in (0, 300, 700):
                    actual = engine.render_frame(project, ms, root / f"native-{ms}.png", overwrite=True)
                    with patch("media_engine._native_color_filters", return_value=None):
                        expected = engine.render_frame(project, ms, root / f"reference-{ms}.png", overwrite=True)
                    a = tool(["-i", str(actual), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
                    b = tool(["-i", str(expected), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
                    self.assertLess(sum(abs(x-y) for x,y in zip(a,b))/len(a), .5)
                actual = engine.render_project(project, root / "native.mp4", overwrite=True)
                with patch("media_engine._native_color_filters", return_value=None):
                    expected = engine.render_project(project, root / "reference.mp4", overwrite=True)
                a = tool(["-i", str(actual), "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
                b = tool(["-i", str(expected), "-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
                self.assertEqual(len(a), len(b))
                self.assertLess(sum(abs(x-y) for x,y in zip(a,b))/len(a), .5)
                self.assertEqual(project.to_dict(), original)
            app.processEvents()

    def test_supported_math_and_fallback(self):
        self.assertIsNone(prototype_color_filters([[3, 0, 0]]*3, [0]*3, engine._literal))
        self.assertIsNone(native_color_filters([[1, -.2, 0]]*3, [10]*3, engine._literal))
        effect = new_effect("color")
        effect.params.update(exposure=-.25, saturation=1)
        project = Project.new()
        clip = Clip("c", "s", "v1", 0, 0, 1000)
        self.assertIn("lutrgb", ",".join(engine._effect_filters(effect, clip, project, 96, 64)))
        effect.params.update(saturation=.8)
        self.assertIn("geq=", ",".join(engine._effect_filters(effect, clip, project, 96, 64)))

    def test_raw_straight_alpha_and_edge_pixels_against_reference(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-native-color-") as directory:
            root = Path(directory)
            image = QImage(96, 64, QImage.Format.Format_RGBA8888)
            from PySide6.QtGui import QColor
            for y in range(64):
                for x in range(96):
                    image.setPixelColor(x, y, QColor(x*255//95, y*255//63, (x*17+y*23)%256, (x*5+y*7)%256))
            image.save(str(root / "rgba.png"))
            project = Project.new()
            project.width, project.height = 96, 64
            clip = Clip("c", "s", "v1", 0, 0, 1000)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            def pixels(filters, bg=None):
                graph = "[0:v]format=gbrap," + ",".join(filters) + "[result]"
                if bg:
                    graph += f";color=c={bg}:s=96x64[bg];[bg][result]overlay=format=auto[out]"
                result = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-i", str(root / "rgba.png"),
                    "-filter_complex_threads", "1", "-filter_complex", graph, "-map", "[out]" if bg else "[result]",
                    "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "pipe:1"],
                    capture_output=True, check=True, timeout=20, creationflags=flags)
                return result.stdout
            for values in ({"exposure": -.25, "saturation": .8},
                           {"exposure": -.4, "temperature": .7, "saturation": .5},
                           {"exposure": .5, "saturation": 1.2},
                           {"exposure": -.7, "contrast": .6, "saturation": .7},
                           {"exposure": -1, "contrast": .6, "temperature": -.8},
                           {"exposure": 3, "contrast": 1.6, "temperature": .7}):
                effect = new_effect("color")
                effect.params.update(values)
                with patch("media_engine._native_color_filters", return_value=None, create=True):
                    reference = engine._effect_filters(effect, clip, project, 96, 64)
                # Pull the exact affine coefficients used by the reference,
                # leaving actual integration to a separate verified milestone.
                v = effect.params
                gain = 2**v["exposure"]
                gains = [gain*(1+v["temperature"]*.25), gain, gain*(1-v["temperature"]*.25)]
                rows = [[((v["saturation"] if i == out else 0)+(1-v["saturation"])*luma)*gains[i]*v["contrast"]
                         for i, luma in enumerate((.2126, .7152, .0722))] for out in range(3)]
                biases = [sum(((v["saturation"] if i == out else 0)+(1-v["saturation"])*luma)*gains[i]*127.5*(1-v["contrast"])
                              for i,luma in enumerate((.2126, .7152, .0722))) for out in range(3)]
                exact = native_color_filters(rows, biases, engine._literal)
                native = exact or prototype_color_filters(rows, biases, engine._literal)
                self.assertIsNotNone(native)
                for bg in (None, "black", "white", "0x3180d0"):
                    actual, expected = pixels(native, bg), pixels(reference, bg)
                    if exact:
                        self.assertEqual(actual, expected, "Independent-channel LUT must be bit exact")
                    self.assertEqual(len(actual), len(expected))
                    self.assertEqual(actual[3::4], expected[3::4], "Alpha must be exact")
                    errors = [abs(a-b) for i, (a,b) in enumerate(zip(actual, expected)) if i%4 != 3]
                    self.assertLess(sum(errors)/len(errors), .5)
                    self.assertLessEqual(max(errors), 2)
                    self.assertLessEqual(sorted(errors)[int(.99*len(errors))], 1)
                    for channel in range(3):
                        channel_errors = [abs(a-b) for a,b in zip(actual[channel::4], expected[channel::4])]
                        self.assertLess(sum(channel_errors)/len(channel_errors), .5)
                    # Localized translucent edges must also obey the bound.
                    edge = [abs(actual[i+c]-expected[i+c]) for i in range(0, len(actual), 4)
                            if 0 < image.pixelColor((i//4)%96, (i//4)//96).alpha() < 255 for c in range(3)]
                    self.assertLess(sum(edge)/len(edge), .5)
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
