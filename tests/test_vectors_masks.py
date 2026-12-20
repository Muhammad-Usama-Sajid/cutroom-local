"""Editable vectors/text and mask animation survive model/UI/render workflows."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QTableWidgetItem
from effects import Graphic, Keyframe, new_effect, validate_graphic
from effects_panel import GraphicDialog, EffectsPanel
from graphics_renderer import render_graphic
import media_engine as engine
from project import Editor, Project


class VectorMaskTests(unittest.TestCase):
    def test_editable_bezier_nodes_text_styles_undo_and_roundtrip(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-vector-controls-") as directory:
            root = Path(directory)
            dialog = GraphicDialog(Graphic(kind="rectangle", x=4, y=4, width=40, height=32))
            dialog.kind.setCurrentText("path")
            self.assertEqual(dialog.path_table.rowCount(), 4)
            dialog.path_table.setItem(0, 4, QTableWidgetItem("0.4"))
            dialog.path_table.setItem(0, 5, QTableWidgetItem("-0.2"))
            dialog.numbers["stroke_width"].setValue(2)
            dialog.stroke_color.setText("#00ff00")
            graphic = dialog.graphic()
            validate_graphic(graphic)
            project = Project.new()
            project.width, project.height = 96, 64
            editor = Editor(project)
            clip_id = editor.add_graphic(graphic, "v1", duration_ms=1000, name="My vector")
            changed = deepcopy(graphic)
            changed.path_points[1][0] = .8
            editor.update_graphic(clip_id, changed)
            editor.undo()
            source = editor.project.source(editor.project.clip(clip_id).source_id)
            self.assertEqual(source.graphic.path_points, graphic.path_points)
            editor.redo()
            loaded = Project.from_dict(editor.project.to_dict())
            self.assertEqual(loaded.source(loaded.clip(clip_id).source_id).graphic.path_points[1][0], .8)
            path = render_graphic(changed, 96, 64, root / "path.png")
            image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGBA8888)
            self.assertGreater(max(bytes(image.constBits())[3::4]), 0)
            styled = Graphic(text="سلام Test", x=2, y=2, width=90, height=58, font_size=14,
                             italic=True, underline=True, letter_spacing=.5, stroke_width=1, stroke_color="#000000")
            render_graphic(styled, 96, 64, root / "styled.png")
            self.assertFalse(QImage(str(root / "styled.png")).isNull())
            invalid = deepcopy(changed)
            invalid.path_points[0][0] = float("nan")
            with self.assertRaises(ValueError):
                validate_graphic(invalid)
            dialog.close()
            app.processEvents()

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_animated_mask_curves_preview_match_full_graph_and_persist(self):
        app = QApplication.instance() or QApplication([])
        project = Project.new()
        project.width, project.height, project.fps = 32, 24, 10
        editor = Editor(project)
        clip_id = editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=32, height=24),
                                     "v1", start_ms=17, duration_ms=1000)
        effect_id = editor.add_effect(clip_id, "mask")
        editor.set_keyframe(clip_id, effect_id, "x", 0, -.2, "cubic", curve=[.42, 0, .58, 1])
        editor.set_keyframe(clip_id, effect_id, "x", 1000, .4)
        editor.set_keyframe(clip_id, effect_id, "w", 0, .5)
        editor.set_keyframe(clip_id, effect_id, "w", 1000, .8)
        editor.set_keyframe(clip_id, effect_id, "feather", 0, 0, "cubic", curve=[.2, .1, .8, .9])
        editor.set_keyframe(clip_id, effect_id, "feather", 1000, 4)
        panel = EffectsPanel()
        panel.set_context(editor.project, clip_id, 400)
        self.assertEqual(panel.fields["x"].suffix(), "")
        self.assertIn("x", panel.animation_buttons)
        project = Project.from_dict(editor.project.to_dict())
        self.assertEqual(project.clip(clip_id).effects[0].keyframes["x"][0].curve, [.42, 0, .58, 1])
        with tempfile.TemporaryDirectory(prefix="cutroom-mask-animation-") as directory:
            root = Path(directory)
            source = project.sources[0]
            png = render_graphic(source.graphic, 32, 24, root / "source.png")
            for shape in ("rectangle", "ellipse"):
                project.clip(clip_id).effects[0].params["shape"] = shape
                inputs, graph = engine._build_graph(project, 32, 24, source_paths={source.id: str(png)}, include_audio=False)
                raw = subprocess.run([engine.discover_tools()[0], "-v", "error", "-filter_complex_threads", "4", *inputs,
                    "-filter_complex", graph, "-map", "[video]", "-pix_fmt", "rgb24", "-fps_mode", "passthrough",
                    "-f", "rawvideo", "pipe:1"], capture_output=True, check=True, timeout=30, **engine._process_options()).stdout
                for position in (0, 100, 400, 700):
                    actual = engine.render_frame(project, position, root / f"{shape}-{position}.png")
                    image = QImage(str(actual)).convertToFormat(QImage.Format.Format_RGB888)
                    index = round(position/100)
                    self.assertEqual(bytes(image.constBits()), raw[index*32*24*3:(index+1)*32*24*3])
            panel.close()
            app.processEvents()
