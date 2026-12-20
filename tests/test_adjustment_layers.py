"""Adjustment layers: effects change every layer below only while the clip lasts; layers
above untouched; masks limit the area; clip-local animation; groups; export = paused;
undo/reopen; no media input."""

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
from effects import Graphic
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class AdjustmentLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-adjust-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=0x404040:s=64x36:r=30:d=2",
                        "-vf", "drawbox=x=32:y=0:w=32:h=36:color=0xE0E0E0:t=fill",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "steps.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "steps.mp4")]
        project.clips = [Clip("base", project.sources[0].id, "v1", 0, 0, 2000)]
        return Editor(project)

    def frame(self, project, at):
        return QImage(str(engine.render_frame(project, at, self.root / f"a{os.urandom(4).hex()}.png")))

    def grey(self, image, x, y=18):
        return image.pixelColor(x, y).green()

    def test_inverts_below_only_during_the_clip_and_matches_export(self):
        editor = self.editor()
        plain_graph = engine._build_graph(editor.project, 64, 36)
        adjust = editor.add_adjustment_layer(500, 1000)
        track = editor.project.track(editor.project.clip(adjust).track_id)
        self.assertEqual(track.name, "Adjustment 1")
        self.assertEqual([t.kind for t in editor.project.tracks].index("Audio"),
                         editor.project.tracks.index(track) + 1, "Top-most video track")
        arguments, graph = engine._build_graph(editor.project, 64, 36)
        self.assertEqual(arguments.count("-i"), plain_graph[0].count("-i"), "No media input for an adjustment")
        self.assertNotIn("split", graph, "Without effects it adds nothing but a pass-through")
        self.assertEqual(self.grey(self.frame(editor.project, 1000), 8), 64)
        curves = editor.add_effect(adjust, "curves")
        editor.update_effect(adjust, curves, {"look": "negative"})
        for at, dark, bright in ((250, 64, 224), (1000, 191, 31), (1750, 64, 224)):
            image = self.frame(editor.project, at)
            self.assertLessEqual(abs(self.grey(image, 8) - dark), 3, (at, self.grey(image, 8)))
            self.assertLessEqual(abs(self.grey(image, 48) - bright), 3, (at, self.grey(image, 48)))
        output = engine.render_project(editor.project, self.root / "adjusted.mp4", quality="High")
        for at, dark in (("0.25", 64), ("1.0", 191), ("1.75", 64)):
            still = self.root / f"adjusted-{at}.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", at, "-i", str(output), "-frames:v", "1",
                            str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
            self.assertLessEqual(abs(self.grey(QImage(str(still)), 8) - dark), 6, at)
        editor.undo()
        editor.undo()
        editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 64, 36), plain_graph, "Undo restores track and graph")
        self.assertFalse(any(t.name.startswith("Adjustment") for t in editor.project.tracks))

    def test_layers_above_mask_animation_bypass_and_reopen(self):
        editor = self.editor()
        adjust = editor.add_adjustment_layer(0, 2000)
        editor.update_effect(adjust, editor.add_effect(adjust, "curves"), {"look": "negative"})
        top = editor.project.tracks[[t.kind for t in editor.project.tracks].index("Audio") - 1]
        editor.project.tracks.insert(editor.project.tracks.index(top) + 1, type(top)("v-top", "Top", "Video"))
        editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=16, height=8, color="#ff0000"),
                           "v-top", 0, 2000, "Red box")
        image = self.frame(editor.project, 1000)
        self.assertGreater(image.pixelColor(4, 4).red(), 240, "Layer above the adjustment is not inverted")
        self.assertLess(image.pixelColor(4, 4).green(), 20)
        self.assertLessEqual(abs(self.grey(image, 8) - 191), 3, "Below is inverted")
        mask = editor.add_effect(adjust, "mask")
        editor.update_effect(adjust, mask, {"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0})
        image = self.frame(editor.project, 1000)
        self.assertLessEqual(abs(self.grey(image, 8) - 191), 3, "Inside the mask: adjusted")
        self.assertLessEqual(abs(self.grey(image, 48) - 224), 3, "Outside the mask: untouched")
        editor.remove_effect(adjust, mask)
        transform = editor.add_effect(adjust, "transform")
        editor.set_keyframe(adjust, transform, "opacity", 0, 0.0)
        editor.set_keyframe(adjust, transform, "opacity", 1000, 1.0)
        self.assertLessEqual(abs(self.grey(self.frame(editor.project, 500), 8) - round(64 + (191 - 64) / 2)), 4,
                             "Animation runs on the adjustment clip's own clock")
        reopened = Project.from_dict(editor.project.to_dict())
        reopened.validate()
        self.assertEqual(reopened.source(reopened.clip(adjust).source_id).graphic.kind, "adjustment")
        bypassed = engine._build_graph(reopened, 64, 36, bypass_effects=True)[1]
        self.assertNotIn("curves", bypassed, "Fast Preview bypass also bypasses adjustment effects")

    def test_late_animated_adjustment_paused_equals_export(self):
        editor = self.editor()
        adjust = editor.add_adjustment_layer(500, 1000)
        editor.update_effect(adjust, editor.add_effect(adjust, "curves"), {"look": "negative"})
        transform = editor.add_effect(adjust, "transform")
        editor.set_keyframe(adjust, transform, "opacity", 0, 0.0)
        editor.set_keyframe(adjust, transform, "opacity", 1000, 1.0)
        output = engine.render_project(editor.project, self.root / "late.mp4", quality="High")
        for at in (600, 1000, 1400):
            paused = self.grey(self.frame(editor.project, at), 8)
            expected = 64 + (191 - 64) * (at - 500) / 1000
            self.assertLessEqual(abs(paused - expected), 6, (at, paused, expected))
            still = self.root / f"late-{at}.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", str(at / 1000), "-i", str(output),
                            "-frames:v", "1", str(still)], check=True, capture_output=True, timeout=60,
                           **engine._process_options())
            self.assertLessEqual(abs(self.grey(QImage(str(still)), 8) - paused), 6, at)

    def test_adjustment_with_visual_groups_and_refusals(self):
        editor = self.editor()
        other = Clip("base2", editor.project.sources[0].id, "v2", 0, 0, 2000)
        editor.project.clips.append(other)
        editor.create_layer_group("Group", ["base", "base2"])
        adjust = editor.add_adjustment_layer(0, 2000)
        editor.update_effect(adjust, editor.add_effect(adjust, "curves"), {"look": "negative"})
        self.assertLessEqual(abs(self.grey(self.frame(editor.project, 1000), 8) - 191), 3,
                             "Top-level adjustment over a visual group")
        with self.assertRaises(ValueError):
            editor.add_adjustment_layer(0, 0)
        with self.assertRaises(ValueError):
            editor.add_graphic(Graphic(kind="adjustment", text="oops"), "v1", 3000, 1000)


if __name__ == "__main__":
    unittest.main()
