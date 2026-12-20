"""Mask combine modes (intersect / add / subtract) for adjacent rectangle/ellipse masks:
union, cut-out, order, a lone subtract cuts out of the full picture, animated members,
non-mask effects break a run, default intersect keeps the original graph, adjustment
layers and visual groups, export equals paused preview, validation, panel control."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QComboBox

import media_engine as engine
from effects import new_effect
from project import Clip, Editor, Project

LEFT = {"x": 0.0, "y": 0.0, "w": 0.25, "h": 1.0}       # Columns 0..16
RIGHT = {"x": 0.5, "y": 0.0, "w": 0.25, "h": 1.0}      # Columns 32..48
MIDDLE = {"x": 0.25, "y": 0.0, "w": 0.5, "h": 1.0}     # Columns 16..48
HOLE = {"x": 0.375, "y": 0.0, "w": 0.125, "h": 1.0}    # Columns 24..32


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class MaskCombineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-mask-combine-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(cls.root / "red.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, *masks):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "red.mp4")]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 2000)]
        editor = Editor(project)
        ids = []
        for params in masks:
            ids.append(editor.add_effect("c", "mask"))
            editor.update_effect("c", ids[-1], params)
        return editor, ids

    def columns(self, project, at=500):
        image = QImage(str(engine.render_frame(project, at, self.root / f"x{os.urandom(4).hex()}.png")))
        return {x for x in range(64) if image.pixelColor(x, 18).red() > 128}

    def test_add_subtract_and_default_intersect(self):
        editor, (first, second) = self.editor(LEFT, RIGHT)
        self.assertEqual(self.columns(editor.project), set(), "Default intersect: no overlap, nothing shown")
        plain = engine._build_graph(editor.project, 64, 36)[1]
        self.assertEqual(plain.count("geq="), 2, "All-intersect masks keep their separate original filters")
        editor.update_effect("c", second, {"combine": "intersect"})
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1], plain, "Explicit intersect = original graph")
        editor.update_effect("c", second, {"combine": "add"})
        self.assertEqual(self.columns(editor.project), set(range(0, 17)) | set(range(32, 49)), "Add = union")
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1].count("geq="), 1, "One combined filter")

        editor, (outer, hole) = self.editor(MIDDLE, HOLE)
        editor.update_effect("c", hole, {"combine": "subtract"})
        self.assertEqual(self.columns(editor.project), set(range(16, 24)) | set(range(33, 49)), "Subtract cuts a hole")
        editor.update_effect("c", hole, {"invert": True})
        self.assertEqual(self.columns(editor.project), set(range(24, 33)), "Inverted member is subtracted")

    def test_lone_subtract_order_and_run_breaks(self):
        editor, (only,) = self.editor(HOLE)
        editor.update_effect("c", only, {"combine": "subtract"})
        self.assertEqual(self.columns(editor.project), set(range(64)) - set(range(24, 33)),
                         "First mask subtracting: cut out of the full picture")
        # Order matters: (LEFT + MIDDLE) - HOLE  vs  (LEFT - HOLE) + MIDDLE.
        editor, (a, b, c) = self.editor(LEFT, MIDDLE, HOLE)
        editor.update_effect("c", b, {"combine": "add"})
        editor.update_effect("c", c, {"combine": "subtract"})
        self.assertEqual(self.columns(editor.project), set(range(0, 24)) | set(range(33, 49)))
        editor, (a, b, c) = self.editor(LEFT, HOLE, MIDDLE)
        editor.update_effect("c", b, {"combine": "subtract"})
        editor.update_effect("c", c, {"combine": "add"})
        self.assertEqual(self.columns(editor.project), set(range(0, 49)))
        # A non-mask effect between masks ends the run: the later mask then stands alone.
        masks = [new_effect("mask"), new_effect("color"), new_effect("mask")]
        masks[2].params["combine"] = "add"
        steps = engine.mask_steps(masks)
        self.assertEqual(steps[:2], masks[:2], "Plain mask and colour stay as they are")
        self.assertEqual(steps[2].members, [masks[2]], "The add mask after the colour is its own run")
        self.assertIs(engine.mask_steps(masks[:1])[0], masks[0])

    def test_animated_member_feather_and_export(self):
        editor, (left, moving) = self.editor(LEFT, RIGHT)
        editor.update_effect("c", moving, {"combine": "add"})
        editor.set_keyframe("c", moving, "x", 0, 0.5)
        editor.set_keyframe("c", moving, "x", 1000, 0.75)
        self.assertEqual(self.columns(editor.project, 0), set(range(0, 17)) | set(range(32, 49)))
        self.assertEqual(self.columns(editor.project, 500), set(range(0, 17)) | set(range(40, 57)))
        output = engine.render_project(editor.project, self.root / "combined.mp4", quality="High")
        still = self.root / "combined.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "0.5", "-i", str(output), "-frames:v", "1",
                        str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
        exported = QImage(str(still))
        for x, inside in ((8, True), (24, False), (36, False), (44, True), (60, False)):
            self.assertEqual(exported.pixelColor(x, 18).red() > 128, inside, x)
        # Feathered add: overlapping soft edges are clamped, never brighter than the clip.
        editor.update_effect("c", left, {"feather": 10.0, "w": 0.6})
        image = QImage(str(engine.render_frame(editor.project, 500, self.root / "soft.png", transparent=True)))
        alphas = [image.pixelColor(x, 18).alpha() for x in range(64)]
        self.assertTrue(all(0 <= a <= 255 for a in alphas))
        self.assertEqual(alphas[45], 255, "Inside both masks: fully opaque")
        self.assertTrue(0 < alphas[38] < 255, "Feathered edge of the first mask outside the second")

    def test_adjustment_layer_and_group(self):
        editor, _ = self.editor()
        adjust = editor.add_adjustment_layer(0, 2000)
        editor.update_effect(adjust, editor.add_effect(adjust, "curves"), {"look": "negative"})
        for params, combine in ((LEFT, "intersect"), (RIGHT, "add")):
            mask = editor.add_effect(adjust, "mask")
            editor.update_effect(adjust, mask, dict(params, combine=combine))
        image = QImage(str(engine.render_frame(editor.project, 500, self.root / "adjust.png")))
        inverted = {x for x in range(64) if image.pixelColor(x, 18).red() < 128}
        self.assertEqual(inverted, set(range(0, 17)) | set(range(32, 49)), "Adjustment applies inside the union")

        editor, _ = self.editor()
        group = editor.create_layer_group("Group", ["c"])
        for params, combine in ((MIDDLE, "intersect"), (HOLE, "subtract")):
            mask = editor.add_effect(group, "mask")
            editor.update_effect(group, mask, dict(params, combine=combine))
        self.assertEqual(self.columns(editor.project), set(range(16, 24)) | set(range(33, 49)))

    def test_validation_and_panel_control(self):
        editor, (mask,) = self.editor(LEFT)
        with self.assertRaises(ValueError):
            editor.update_effect("c", mask, {"combine": "xor"})
        from effects_panel import EffectsPanel
        panel = EffectsPanel()
        try:
            panel.set_context(editor.project, "c", 0)
            panel._build_fields(editor.project.clip("c").effects[0])
            boxes = [b for b in panel.findChildren(QComboBox)
                     if [b.itemText(i) for i in range(b.count())] == ["intersect", "add", "subtract"]]
            self.assertEqual(len(boxes), 1)
            self.assertEqual(boxes[0].currentText(), "intersect")
        finally:
            panel.deleteLater()


if __name__ == "__main__":
    unittest.main()
