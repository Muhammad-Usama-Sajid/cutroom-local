"""Opacity-only native execution must preserve raw RGBA and shared delivery."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor, QImage
from effects import Keyframe, new_effect
import media_engine as engine
from project import Clip, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class OpacityFastPathTests(unittest.TestCase):
    def tool(self, args):
        return subprocess.run([shutil.which("ffmpeg"), "-v", "error", *args],
            capture_output=True, check=True, timeout=30, **engine._process_options()).stdout

    def test_exact_rgba_opacity_clipping_order_and_reference_fallback(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-opacity-lut-") as directory:
            root = Path(directory)
            image = QImage(96, 64, QImage.Format.Format_RGBA8888)
            for y in range(64):
                for x in range(96):
                    image.setPixelColor(x, y, QColor(x*255//95, y*255//63, (x*17+y*23)%256, (x*5+y*7)%256))
            image.save(str(root / "source.png"))
            project = Project.new()
            project.width, project.height = 96, 64
            clip = Clip("c", "s", "v1", 0, 0, 1000)
            blur, mask = new_effect("blur"), new_effect("mask")
            blur.params["radius"] = 3
            mask.params.update(w=.8, feather=4)
            for opacity in (0, .001, .3, .6, .999):
                transform = new_effect("transform")
                transform.params["opacity"] = opacity
                for stack in ([transform], [mask, blur, transform], [transform, mask, blur]):
                    outputs = []
                    for reference in (True, False):
                        with patch("media_engine._native_transform_filters", return_value=None) if reference else __import__('contextlib').nullcontext():
                            filters = [item for effect in stack for item in engine._effect_filters(effect, clip, project, 96, 64)]
                        outputs.append(self.tool(["-i", str(root / "source.png"), "-filter_complex_threads", "4",
                            "-filter_complex", "[0:v]format=gbrap,"+",".join(filters)+"[out]", "-map", "[out]",
                            "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "pipe:1"]))
                    self.assertEqual(outputs[0], outputs[1], "All RGB/alpha/edge bytes and effect order must remain exact")
            transform.params["scale"] = 1.05
            self.assertIn("geq=", ",".join(engine._effect_filters(transform, clip, project, 96, 64)))
            transform.params["scale"] = 1
            transform.keyframes["opacity"] = [Keyframe(0, .2), Keyframe(1000, .8)]
            self.assertIn("geq=", ",".join(engine._effect_filters(transform, clip, project, 96, 64)))

    def test_actual_preview_and_export_equal_reference(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-opacity-delivery-") as directory:
            root = Path(directory)
            source = root / "pattern.mp4"
            self.tool(["-f", "lavfi", "-i", "testsrc2=s=96x64:r=30:d=1", "-c:v", "libx264", "-threads", "1", str(source)])
            project = Project.new()
            project.width, project.height = 96, 64
            project.sources = [engine.probe_media(source)]
            effect = new_effect("transform")
            effect.params["opacity"] = .6
            project.clips = [Clip("c", project.sources[0].id, "v1", 17, 0, 700, [effect])]
            before = deepcopy(project.to_dict())
            outputs = []
            for reference in (True, False):
                with patch("media_engine._native_transform_filters", return_value=None) if reference else __import__('contextlib').nullcontext():
                    png = engine.render_frame(project, 367, root / f"{reference}.png")
                    mp4 = engine.render_project(project, root / f"{reference}.mp4")
                outputs.append([self.tool(["-i", str(path), "-an", "-pix_fmt", "rgba", "-f", "framemd5", "pipe:1"])
                                for path in (png, mp4)])
            self.assertEqual(outputs[0], outputs[1])
            self.assertEqual(project.to_dict(), before)
