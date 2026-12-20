"""Editable reusable curves retain undo/data and shared CPU/render clocks."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from easing import PRESETS, progress, validate_curve
from effects import Keyframe, effect_value, new_effect
from effects_panel import EffectsPanel
from preset_store import PresetStore
from project import Clip, Editor, Project, Source
import media_engine as engine


class EasingCurveTests(unittest.TestCase):
    def project(self, root):
        project = Project.new()
        project.width, project.height = 96, 64
        image = root / "source.png"
        from PySide6.QtGui import QImage
        picture = QImage(96, 64, QImage.Format.Format_RGB32)
        picture.fill(0xff4488cc)
        picture.save(str(image))
        project.sources = [Source("s", str(image), image.name, "Image", 5000, True, False, 96, 64)]
        effect = new_effect("transform")
        effect.keyframes["opacity"] = [Keyframe(0, 0), Keyframe(1000, 1)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 1000, [effect])]
        return project

    def test_curve_controls_presets_undo_and_legacy_roundtrip(self):
        app = QApplication.instance() or QApplication([])
        from curve_editor import CurveDialog
        with tempfile.TemporaryDirectory(prefix="cutroom-curves-") as directory:
            root = Path(directory)
            editor = Editor(self.project(root))
            effect_id = editor.project.clips[0].effects[0].id
            panel = EffectsPanel()
            panel.easing_store = PresetStore(root / "presets")
            panel.editRequested.connect(lambda command: (command(editor), panel.set_context(editor.project, "c", 0)))
            panel.set_context(editor.project, "c", 0)
            panel.stack.setCurrentRow(0)
            self.assertEqual(panel.effect_id, effect_id)
            panel.key_param.setCurrentIndex(panel.key_param.findData("opacity"))
            panel.key_table.selectRow(0)
            def accept(dialog):
                dialog.set_values([.42, 0, .58, 1])
                dialog.accept()
                return dialog.result()
            with patch.object(CurveDialog, "exec", new=accept):
                panel.curve_button.click()
            key = editor.project.clips[0].effects[0].keyframes["opacity"][0]
            self.assertEqual(key.interpolation, "cubic")
            self.assertEqual(key.curve, [.42, 0, .58, 1])
            editor.undo()
            self.assertEqual(editor.project.clips[0].effects[0].keyframes["opacity"][0].interpolation, "linear")
            editor.redo()
            restored = Project.from_dict(editor.project.to_dict())
            self.assertEqual(restored.clips[0].effects[0].keyframes["opacity"][0].curve, key.curve)
            preset = panel.easing_store.save_preset("easing", "My reusable curve", {"curve": key.curve})
            store = PresetStore(root / "presets")
            self.assertEqual(store.load_preset(preset).payload["curve"], key.curve)
            dialog = CurveDialog(PRESETS["Ease"], store)
            dialog.presets.setCurrentIndex(dialog.presets.findText("My reusable curve"))
            self.assertEqual(dialog.values(), key.curve)
            for invalid in ([0, 0, 1], [0, float('nan'), 1, 1], [True, 0, 1, 1], [-1, 0, 1, 1]):
                with self.assertRaises(ValueError):
                    validate_curve(invalid)
            self.assertEqual(progress(.5, PRESETS["Ease In / Out"]), .5)
            self.assertEqual(progress(.314159, PRESETS["Linear"]), .314159)
            panel.close()
            dialog.close()
            app.processEvents()

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_cpu_easing_and_ffmpeg_pixels_use_the_same_curve(self):
        effect = new_effect("transform")
        curve = [.18, .05, .7, .9]
        effect.keyframes["opacity"] = [Keyframe(0, 0, "cubic", curve), Keyframe(1000, 1)]
        expression = engine._animated_expression(effect, "opacity")
        graph = f"color=c=white:s=16x16:r=10:d=1,format=gbrap,geq=r='255*({expression})':g=0:b=0:a=255"
        result = subprocess.run([engine.discover_tools()[0], "-v", "error", "-f", "lavfi", "-i", graph,
            "-pix_fmt", "rgba", "-frames:v", "10", "-f", "rawvideo", "pipe:1"],
            capture_output=True, check=True, timeout=30, **engine._process_options())
        size = 16*16*4
        self.assertEqual(len(result.stdout), 10*size)
        for index in range(10):
            self.assertEqual(result.stdout[index*size], int(255*effect_value(effect, "opacity", index*100)))

    def test_graph_handles_drag_once_and_numeric_precision(self):
        app = QApplication.instance() or QApplication([])
        from curve_editor import CurveDialog
        dialog = CurveDialog(PRESETS["Ease"])
        dialog.show()
        app.processEvents()
        editor = dialog.editor
        emitted = []
        editor.curveChanged.connect(emitted.append)
        start = editor.point(*editor.curve[:2]).toPoint()
        target = editor.point(.4, .3).toPoint()
        QTest.mousePress(editor, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(editor, target)
        QTest.mouseRelease(editor, Qt.MouseButton.LeftButton, pos=target)
        self.assertEqual(len(emitted), 1)
        self.assertAlmostEqual(dialog.values()[0], .4, delta=.01)
        self.assertAlmostEqual(dialog.values()[1], .3, delta=.01)
        dialog.fields[0].setValue(.123456)
        self.assertEqual(dialog.editor.curve[0], .123456)
        dialog.close()

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_cubic_geometry_and_alpha_preview_export_share_global_clocks(self):
        from PySide6.QtGui import QImage
        with tempfile.TemporaryDirectory(prefix="cutroom-curve-pixels-") as directory:
            root = Path(directory)
            project = self.project(root)
            project.width, project.height, project.fps = 16, 16, 10
            effect = project.clips[0].effects[0]
            effect.keyframes["opacity"][0].interpolation = "cubic"
            effect.keyframes["opacity"][0].curve = [.42, 0, .58, 1]
            effect.keyframes["x"] = [Keyframe(0, 0, "cubic", [.2, .1, .8, .9]), Keyframe(1000, 2)]
            project.clips[0].start_ms = 17
            inputs, graph = engine._build_graph(project, 16, 16, include_audio=False)
            raw = subprocess.run([engine.discover_tools()[0], "-v", "error", "-filter_complex_threads", "4",
                *inputs, "-filter_complex", graph, "-map", "[video]", "-pix_fmt", "rgb24",
                "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"], capture_output=True,
                check=True, timeout=40, **engine._process_options()).stdout
            for position in (0, 100, 400, 700):
                png = engine.render_frame(project, position, root / f"{position}.png")
                image = QImage(str(png)).convertToFormat(QImage.Format.Format_RGB888)
                index = round(position/100)
                self.assertEqual(bytes(image.constBits()), raw[index*16*16*3:(index+1)*16*16*3])
