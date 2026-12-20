"""3D LUT (.cube) effect: validation, exact shared-graph pixels, cache identity."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import new_effect, validate_effect
from frame_identity import playback_cache_key, visual_frame_identity
import media_engine as engine
from project import Clip, Project


def write_cube(path, invert=True):
    lines = ["TITLE \"test\"", "LUT_3D_SIZE 2"]
    for b in (0, 1):
        for g in (0, 1):
            for r in (0, 1):
                lines.append(f"{1 - r} {1 - g} {1 - b}" if invert else f"{r} {g} {b}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class LutEffectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-lut-")
        cls.root = Path(cls.directory.name) / "folder with space ü"
        cls.root.mkdir()
        cls.source = cls.root / "red.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=96x64:r=30:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.source)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        cls.cube = cls.root / "invert lut.cube"
        write_cube(cls.cube)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, path):
        project = Project.new()
        project.width, project.height, project.fps = 96, 64, 30
        project.sources = [engine.probe_media(self.source)]
        effect = new_effect("lut")
        effect.params["path"] = str(path)
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 2000, [effect])]
        return project

    def test_validation(self):
        effect = new_effect("lut")
        validate_effect(effect)  # Empty path = no LUT applied.
        for bad in ("C:/x/look.png", "C:/x/it's.cube", 5):
            effect.params["path"] = bad
            with self.assertRaises(ValueError):
                validate_effect(effect)

    def test_paused_and_export_pixels_and_roundtrip(self):
        project = self.project(self.cube)
        reopened = Project.from_dict(json.loads(json.dumps(project.to_dict())))
        self.assertEqual(reopened.to_dict(), project.to_dict())
        frame = engine.render_frame(project, 500, self.root / "paused.png")
        color = QImage(str(frame)).pixelColor(48, 32)
        self.assertLessEqual(color.red(), 3)
        self.assertGreaterEqual(min(color.green(), color.blue()), 252, "Red inverted to cyan")
        output = engine.render_project(project, self.root / "export.mp4")
        still = self.root / "export.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1", str(still)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still)).pixelColor(48, 32)
        self.assertLessEqual(abs(exported.green() - color.green()) + abs(exported.red() - color.red()), 8)

    def test_editing_the_cube_file_invalidates_caches(self):
        project = self.project(self.cube)
        key, _ = visual_frame_identity(project, 500)
        playback = playback_cache_key(project)
        time.sleep(.05)
        write_cube(self.cube, invert=False)
        write_cube(self.cube, invert=True)  # Same bytes, new mtime: conservative invalidation.
        self.root.joinpath("touch").write_text("x")
        os.utime(self.cube, ns=(time.time_ns(), time.time_ns()))
        self.assertNotEqual(visual_frame_identity(project, 500)[0], key)
        self.assertNotEqual(playback_cache_key(project), playback)
        bypassed, _ = visual_frame_identity(project, 500, bypass_effects=True)
        self.assertEqual(bypassed, visual_frame_identity(project, 500, bypass_effects=True)[0])


if __name__ == "__main__":
    unittest.main()
