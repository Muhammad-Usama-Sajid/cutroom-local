"""User-facing groups, static-world/local choices and shared global rendering."""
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
from PySide6.QtWidgets import QApplication, QDialog
from effects import Graphic, Keyframe
from frame_identity import visual_frame_identity
from graphics_renderer import render_graphic
import media_engine as engine
from project import Clip, Editor, Project, Source


class LayerGroupTests(unittest.TestCase):
    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 32, 24, 10
        project.sources = [Source("a", "", "Red", "Graphic", 5000, True, False, 32, 24,
            graphic=Graphic(kind="rectangle", text="", x=3, y=3, width=8, height=8, color="#ff0000")),
            Source("b", "", "Blue", "Graphic", 5000, True, False, 32, 24,
            graphic=Graphic(kind="ellipse", text="", x=16, y=7, width=8, height=8, color="#0000ff"))]
        project.clips = [Clip("a", "a", "v1", 0, 0, 1000), Clip("b", "b", "v2", 17, 0, 1000)]
        return project

    def test_parenting_pose_cycles_locks_moves_and_undo_roundtrip(self):
        editor = Editor(self.project())
        first = editor.create_layer_group("First", ["a"])
        second = editor.create_layer_group("Second", ["b"])
        editor.set_layer_parent(first, second)
        before = editor.project.to_dict()
        with self.assertRaises(ValueError):
            editor.set_layer_parent(second, first)
        self.assertEqual(editor.project.to_dict(), before)
        track = editor.project.clip(second).track_id
        editor.set_track_state(track, locked=True)
        with self.assertRaises(ValueError):
            editor.move_clip("a", 30)
        editor.set_track_state(track, locked=False)
        positions = {clip.id: clip.start_ms for clip in editor.project.clips}
        editor.move_clip(second, 200)
        for clip in editor.project.clips:
            self.assertEqual(clip.start_ms, positions[clip.id]+200)
        editor.undo()
        self.assertEqual({clip.id: clip.start_ms for clip in editor.project.clips}, positions)
        editor.redo()
        restored = Project.from_dict(editor.project.to_dict())
        self.assertEqual(restored.clip(first).parent_id, second)
        editor.ungroup_layer(first)
        self.assertEqual(editor.project.clip("a").parent_id, second)
        editor.undo()
        self.assertEqual(editor.project.clip("a").parent_id, first)
        effect = editor.project.clip(first).effects[0]
        editor.set_effect_values(first, effect.id, {"x": 4})
        editor.set_layer_parent("a", "", keep_world=True)
        self.assertAlmostEqual(editor.project.clip("a").effects[-1].params["x"], 4)
        self.assertEqual(editor.project.clip("a").parent_id, "")

    def test_a_window_places_a_still_that_starts_between_frames_on_its_own_grid(self):
        """_window_seeks (render parts, paused frames of composition projects): the one frame of a still is placed
        at the clip's last frame at or before the window, not at the window itself - placed between the clip's
        frames, the CFR step snapped it to the next slot and the window's frame showed nothing of the clip."""
        from fractions import Fraction
        project = self.project()  # Blue starts at 17 ms; 10 fps.
        _seeks, offsets = engine._window_seeks(project, 7)  # The window starts at 700 ms.
        self.assertEqual(offsets["a"], Fraction(700))
        self.assertEqual(offsets["b"], Fraction(600), "683 ms into Blue is its frame at 600 ms (shown at 617 ms)")
        self.assertEqual(engine._window_seeks(project, 0), ({}, {}))

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_nested_group_curves_match_full_graph_and_audio_independent_pixels(self):
        app = QApplication.instance() or QApplication([])
        editor = Editor(self.project())
        first = editor.create_layer_group("Shapes", ["a", "b"])
        outer = editor.create_layer_group("Animated parent", [first])
        effect = editor.project.clip(outer).effects[0]
        editor.set_keyframe(outer, effect.id, "x", 0, 0, "cubic", curve=[.42, 0, .58, 1])
        editor.set_keyframe(outer, effect.id, "x", 1000, 3)
        editor.set_keyframe(outer, effect.id, "anchor_x", 0, .5)
        editor.set_keyframe(outer, effect.id, "anchor_x", 1000, .3)
        inner_effect = editor.project.clip(first).effects[0]
        editor.set_effect_values(first, inner_effect.id, {"opacity": .7})
        project = editor.project
        with tempfile.TemporaryDirectory(prefix="cutroom-group-graph-") as directory:
            root = Path(directory)
            paths = {}
            for source in project.sources:
                if source.graphic.kind != "null":
                    paths[source.id] = str(render_graphic(source.graphic, 32, 24, root / f"{source.id}.png"))
            inputs, graph = engine._build_graph(project, 32, 24, source_paths=paths, include_audio=False)
            raw = subprocess.run([engine.discover_tools()[0], "-v", "error", "-filter_complex_threads", "4",
                *inputs, "-filter_complex", graph, "-map", "[video]", "-pix_fmt", "rgb24", "-fps_mode", "passthrough",
                "-f", "rawvideo", "pipe:1"], capture_output=True, check=True, timeout=40, **engine._process_options()).stdout
            for position in (0, 100, 367, 700, 1000):
                png = engine.render_frame(project, position, root / f"{position}.png")
                image = QImage(str(png)).convertToFormat(QImage.Format.Format_RGB888)
                index = round(position/100)
                self.assertEqual(bytes(image.constBits()), raw[index*32*24*3:(index+1)*32*24*3])
            key = visual_frame_identity(project, 367)[0]
            changed = deepcopy(project)
            changed.clip("a").audio_gain_db = -6.0
            self.assertEqual(visual_frame_identity(changed, 367)[0], key)
            changed.clip(outer).effects[0].keyframes["x"][0].curve = [.2, 0, .8, 1]
            self.assertNotEqual(visual_frame_identity(changed, 367)[0], key)
            hidden = deepcopy(project)
            hidden.track(hidden.clip(outer).track_id).hidden = True
            png = engine.render_frame(hidden, 367, root / "hidden.png")
            image = QImage(str(png)).convertToFormat(QImage.Format.Format_RGB888)
            self.assertEqual(max(bytes(image.constBits())), 0)
            app.processEvents()

    def test_create_and_parent_dialogs_use_existing_transform_inspector(self):
        app = QApplication.instance() or QApplication([])
        from main_window import MainWindow
        from layer_dialogs import GroupDialog, ParentDialog
        with tempfile.TemporaryDirectory(prefix="cutroom-group-ui-") as directory:
            window = MainWindow(data_dir=Path(directory), offer_recovery=False)
            window.editor.reset(self.project())
            window._refresh()
            window.timeline.set_selected("a")
            def accept(dialog):
                dialog.name.setText("My shapes")
                dialog.accept()
                return dialog.result()
            try:
                with patch.object(GroupDialog, "exec", new=accept):
                    window.create_visual_group()
                group = window.editor.project.clip(window.timeline.selected_clip_id)
                self.assertTrue(group.is_group)
                self.assertEqual(window.effects_panel.clip_id, group.id)
                self.assertGreaterEqual(window.effects_panel.key_param.findData("anchor_x"), 0)
                self.assertGreaterEqual(window.effects_panel.key_param.findData("anchor_y"), 0)
                window.timeline.set_selected("b")
                def parent(dialog):
                    dialog.parent_combo.setCurrentIndex(dialog.parent_combo.findData(group.id))
                    dialog.accept()
                    return dialog.result()
                with patch.object(ParentDialog, "exec", new=parent):
                    window.set_visual_parent()
                self.assertEqual(window.editor.project.clip("b").parent_id, group.id)
                window.editor.undo()
                self.assertEqual(window.editor.project.clip("b").parent_id, "")
            finally:
                window.editor.mark_saved()
                window.close()
                app.processEvents()
