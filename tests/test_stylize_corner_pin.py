"""Stylize (invert / sepia / posterize / edges / solarize) and Corner Pin (perspective) effects
in the shared graph: exact pixel expectations, alpha kept, panel names, spatial set."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage

from effects import EFFECT_SPECS, Effect, Keyframe
import media_engine as engine
from project import Clip, Editor, Project
from render_ranges import SPATIAL_EFFECTS


def pixel(path, x, y):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    value = image.pixel(x, y)
    return (value >> 16) & 255, (value >> 8) & 255, value & 255


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class StylizeCornerPinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-stylize-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "patches.mp4"
        graph = ("color=c=0xc83c28:s=32x24:r=10:d=1[a];color=c=0x3c78c8:s=32x24:r=10:d=1[b];[a][b]hstack=2,format=yuv420p")
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", graph, "-c:v", "libx264",
                        "-qp", "0", "-pix_fmt", "yuv444p", str(cls.source)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, kind, params, keyframes=None):
        project = Project.new()
        project.width, project.height, project.fps = 64, 24, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.source))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        if kind:
            effect_id = editor.apply_effect_preset(clip_id, kind, params, keyframes or {})
            self.assertTrue(effect_id)
        return editor.project

    def render(self, project, name, position=300):
        return engine.render_frame(project, position, self.root / f"{name}.png", overwrite=True)

    def test_specs_and_panel_names(self):
        from effects_panel import EFFECT_NAMES, PARAM_NAMES
        self.assertEqual(EFFECT_SPECS["stylize"]["choices"]["look"], ("invert", "sepia", "posterize", "edges", "solarize"))
        self.assertIn("amount", EFFECT_SPECS["stylize"]["animatable"])
        self.assertEqual(set(EFFECT_SPECS["corner_pin"]["defaults"]), {"x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"})
        self.assertEqual(EFFECT_SPECS["corner_pin"]["animatable"], frozenset({"x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3"}))
        self.assertEqual(EFFECT_NAMES["stylize"], "Stylize (invert / sepia / posterize / edges)")
        self.assertEqual(EFFECT_NAMES["corner_pin"], "Corner Pin (perspective)")
        self.assertIn("x0", PARAM_NAMES)
        self.assertTrue({"stylize", "corner_pin"} <= SPATIAL_EFFECTS)
        # The panel builds a look chooser and numeric corner controls.
        from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox
        from effects_panel import EffectsPanel
        QApplication.instance() or QApplication([])
        project = self.project("stylize", {"look": "sepia"})
        editor = Editor(project)
        clip_id = project.clips[0].id
        editor.apply_effect_preset(clip_id, "corner_pin", {"x0": 0.25}, {})
        panel = EffectsPanel()
        try:
            panel.set_context(editor.project, clip_id, 0)
            panel._build_fields(editor.project.clip(clip_id).effects[0])
            looks = [box for box in panel.findChildren(QComboBox)
                     if [box.itemText(i) for i in range(box.count())] == ["invert", "sepia", "posterize", "edges", "solarize"]]
            self.assertEqual(len(looks), 1)
            self.assertEqual(looks[0].currentText(), "sepia")
            panel._build_fields(editor.project.clip(clip_id).effects[1])
            self.assertGreaterEqual(len(panel.findChildren(QAbstractSpinBox)), 8)
        finally:
            panel.deleteLater()

    def plain_patches(self):
        """The two patch colours as the shared graph delivers them (the YUV round trip may shift a value by 1)."""
        rendered = self.render(self.project(None, {}), "plain")
        left, right = pixel(rendered, 16, 12), pixel(rendered, 48, 12)
        for got, want in zip(left + right, (200, 60, 40) + (60, 120, 200)):
            self.assertLessEqual(abs(got - want), 1, (left, right))
        return left, right

    def test_stylize_looks_are_exact(self):
        plain, blue = self.plain_patches()
        inverted = pixel(self.render(self.project("stylize", {"look": "invert"}), "invert"), 16, 12)
        self.assertEqual(inverted, tuple(255 - c for c in plain))
        sepia = pixel(self.render(self.project("stylize", {"look": "sepia"}), "sepia"), 16, 12)
        r, g, b = plain
        expected = (min(255, round(.393 * r + .769 * g + .189 * b)), round(.349 * r + .686 * g + .168 * b),
                    round(.272 * r + .534 * g + .131 * b))
        for got, want in zip(sepia, expected):
            self.assertLessEqual(abs(got - want), 2, (sepia, expected))
        posterized = pixel(self.render(self.project("stylize", {"look": "posterize", "levels": 4}), "posterize"), 16, 12)
        self.assertEqual(posterized, tuple(round(c / 85) * 85 for c in plain))  # 4 levels: 0, 85, 170, 255 (nearest).
        self.assertEqual(posterized, (170, 85, 0))
        solar = pixel(self.render(self.project("stylize", {"look": "solarize"}), "solarize"), 16, 12)
        self.assertEqual(solar, tuple(255 - c if c > 128 else c for c in plain))  # Only values above 128 flip.
        quarter = pixel(self.render(self.project("stylize", {"look": "invert", "amount": 0.25}), "quarter"), 16, 12)
        for got, a, b in zip(quarter, plain, inverted):
            self.assertLessEqual(abs(got - round(0.75 * a + 0.25 * b)), 2, (quarter, plain, inverted))
        animated = self.project("stylize", {"look": "invert"},
                                keyframes={"amount": [{"time_ms": 0, "value": 0.0}, {"time_ms": 1000, "value": 1.0}]})
        for position, weight in ((0, 0.0), (500, 0.5)):
            got = pixel(self.render(animated, f"animated{position}", position=position), 16, 12)
            for channel, a, b in zip(got, plain, inverted):
                self.assertLessEqual(abs(channel - round((1 - weight) * a + weight * b)), 2, (position, got))
        edges = self.render(self.project("stylize", {"look": "edges"}), "edges")
        self.assertEqual(pixel(edges, 16, 12), (0, 0, 0), "Flat colour has no edges")
        self.assertNotEqual(pixel(edges, 32, 12), (0, 0, 0), "The patch boundary is an edge")
        # Alpha survives: with a mask, the stylized area is still masked.
        project = self.project("stylize", {"look": "invert"})
        editor = Editor(project)
        clip_id = project.clips[0].id
        editor.apply_effect_preset(clip_id, "mask", {"x": 0.5, "y": 0.0, "w": 0.5, "h": 1.0}, {})
        masked = self.render(editor.project, "masked")
        self.assertEqual(pixel(masked, 8, 12), (0, 0, 0), "Masked-out area is empty (black canvas)")
        self.assertEqual(pixel(masked, 48, 12), tuple(255 - c for c in blue))

    def test_corner_pin_moves_corners_and_animates(self):
        plain, blue = self.plain_patches()
        # Pin the picture into the right half: the left half becomes empty.
        pinned = self.render(self.project("corner_pin", {"x0": 0.5, "y0": 0.0, "x1": 1.0, "y1": 0.0,
                                                          "x2": 0.5, "y2": 1.0, "x3": 1.0, "y3": 1.0}), "pinned")
        self.assertEqual(pixel(pinned, 8, 12), (0, 0, 0))
        self.assertEqual(pixel(pinned, 40, 12), plain, "Left patch now sits in the right half's left part")
        self.assertEqual(pixel(pinned, 56, 12), blue)
        keys = {"x0": [Keyframe(0, 0.0), Keyframe(1000, 0.5)], "x2": [Keyframe(0, 0.0), Keyframe(1000, 0.5)]}
        project = self.project("corner_pin", {}, keyframes={k: [{"time_ms": f.time_ms, "value": f.value} for f in v] for k, v in keys.items()})
        early = pixel(self.render(project, "early", position=0), 8, 12)
        late = pixel(self.render(project, "late", position=900), 8, 12)
        self.assertEqual(early, plain, "At the start the pin is the identity")
        self.assertEqual(late, (0, 0, 0), "Near the end the left edge has moved right")
        # The same animation in a continuous render (the frame-number clock), against a plain render
        # through the same intermediate: frame 0 is the identity, frame 9 is pinned.
        frames = {}
        for name, movie_project in (("plain", self.project(None, {})), ("pinned", project)):
            movie = self.root / f"{name}.nut"
            engine.render_project(movie_project, movie, intermediate=True)
            for number in (0, 9):
                png = self.root / f"{name}{number}.png"
                subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf",
                                f"select=eq(n\\,{number})", "-frames:v", "1", str(png)], check=True,
                               capture_output=True, timeout=60, **engine._process_options())
                frames[name, number] = [pixel(png, x, 12) for x in (8, 16, 24, 40, 56)]
        self.assertEqual(frames["pinned", 0], frames["plain", 0], "Frame 0 is the identity pin")
        self.assertEqual(frames["pinned", 9][0], (0, 0, 0), "Frame 9: the left edge has moved right")
        self.assertEqual(frames["pinned", 9][4], frames["plain", 9][4], "Frame 9: the right patch is still there")


if __name__ == "__main__":
    unittest.main()
