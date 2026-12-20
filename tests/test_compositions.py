"""Embedded data, phase-preserving nesting and shared visual/audio rendering."""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from effects import Graphic
from project import Editor, Project
from composition_data import checked_project, iter_sources
from composition_rendering import rasterize
from frame_identity import visual_frame_identity
import media_engine as engine


class CompositionTests(unittest.TestCase):
    def editor(self, fps=30):
        project = Project.new("Sequence")
        project.width, project.height, project.fps = 32, 24, fps
        editor = Editor(project)
        a = editor.add_graphic(Graphic(kind="rectangle", text="", x=2, y=3,
            width=12, height=10, color="#ff0000"), "v1", start_ms=117, duration_ms=700, name="Red")
        b = editor.add_graphic(Graphic(kind="ellipse", text="", x=10, y=8,
            width=12, height=10, color="#0000ff"), "v2", start_ms=217, duration_ms=600, name="Blue")
        effect = editor.add_effect(a, "transform")
        editor.set_keyframe(a, effect, "x", 0, 0, "cubic", curve=[.42, 0, .58, 1])
        editor.set_keyframe(a, effect, "x", 700, 4)
        return editor, a, b

    def test_model_one_undo_edit_reopen_recursion_and_phase(self):
        for fps in (30, "30000/1001", "24000/1001"):
            editor, a, b = self.editor(fps)
            original = editor.project.to_dict()
            cid = editor.nest_layers("Nested", [a, b])
            source = editor.project.source(editor.project.clip(cid).source_id)
            self.assertTrue(source.is_composition)
            self.assertFalse(source.is_still)
            self.assertEqual((editor.project.clip(cid).start_ms*editor.project.frame_rate/1000).denominator, 1)
            child = checked_project(source.graphic.composition)
            self.assertEqual(len(child.clips), 2)
            self.assertEqual(len(list(iter_sources(editor.project))), 5)
            restored = Project.from_dict(editor.project.to_dict())
            self.assertEqual(restored.to_dict(), editor.project.to_dict())
            editor.undo()
            self.assertEqual(editor.project.to_dict(), original)
            editor.redo()
            child.name = "Changed child"
            editor.update_composition(source.id, child)
            self.assertEqual(editor.project.source(source.id).name, child.name)
            child.id = editor.project.id
            before = editor.project.to_dict()
            with self.assertRaises(ValueError):
                editor.update_composition(source.id, child)
            self.assertEqual(editor.project.to_dict(), before)

    def raw(self, project, root, audio=False):
        temporary = []
        paths = rasterize(project, root, temporary, None)
        inputs, graph = engine._build_graph(project, 32, 24, source_paths=paths, include_audio=audio)
        command = [engine.discover_tools()[0], "-v", "error", "-filter_complex_threads", "4", *inputs,
            "-filter_complex", graph, "-map", "[audio]" if audio else "[video]"]
        if audio:
            command += ["-map", "[video]", "-f", "null", "NUL", "-map", "[audio]"]
        command += (["-f", "f32le"] if audio else ["-pix_fmt", "rgb24", "-fps_mode", "passthrough", "-f", "rawvideo"])+["pipe:1"]
        return subprocess.run(command, capture_output=True, check=True, timeout=35, **engine._process_options()).stdout

    def test_inline_alpha_and_paused_match_global_reference(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-composition-") as directory:
            root = Path(directory)
            for fps in (30, "30000/1001", "24000/1001"):
                editor, a, b = self.editor(fps)
                flat = self.raw(editor.project, root)
                cid = editor.nest_layers("Nested", [a, b])
                nested = self.raw(editor.project, root)
                self.assertEqual(len(nested), len(flat))
                # A transparent 8-bit child is a real compositing boundary:
                # partially covered edges undergo a second alpha rounding.
                # The authoritative nested graph, below, must match paused
                # pixels byte-for-byte; opaque nesting must also match flat.
                opaque, oa, _ob = self.editor(fps)
                opaque.project.clips = [opaque.project.clip(oa)]
                opaque_flat = self.raw(opaque.project, root)
                opaque.nest_layers("Opaque", [oa])
                self.assertEqual(self.raw(opaque.project, root), opaque_flat)
                for position in (117, 217, 367, 700):
                    path = root / f"{str(fps).replace('/', '-')}-{position}.png"
                    engine.render_frame(editor.project, position, path)
                    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
                    index = round(engine.sequence_frame_stamp(editor.project, position)*editor.project.frame_rate/1000)
                    self.assertEqual(bytes(image.constBits()), nested[index*32*24*3:(index+1)*32*24*3])
                key = visual_frame_identity(editor.project, 367)[0]
                child_source = editor.project.source(editor.project.clip(cid).source_id)
                child = checked_project(child_source.graphic.composition)
                child.clip(a).audio_gain_db = -6.0
                editor.update_composition(child_source.id, child)
                self.assertEqual(visual_frame_identity(editor.project, 367)[0], key)
            app.processEvents()

    def test_a_paused_frame_solves_the_easing_once_per_frame_not_per_pixel(self):
        """A paused frame of an animated effect carries the keyframed values as constants (no cubic solve inside
        geq), in a plain project and inside a nested composition, where only the frames the parent can show are
        built; the pixels stay those of the export (test_inline_alpha_and_paused_match_global_reference)."""
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-paused-constants-") as directory:
            root = Path(directory)
            editor, a, b = self.editor(30)
            flat = self.raw(editor.project, root)

            def paused_graph(project, position):
                snapshot, _position, frame_duration, preroll = engine.visual_frame_snapshot(
                    project, position, optimize_seek=True)
                temporary = []
                paths = rasterize(snapshot, root, temporary, None)
                return engine._build_graph(snapshot, 32, 24, source_paths=paths, include_audio=False,
                                           duration_ms=frame_duration, frame_selection=preroll,
                                           early_selection=True)[1]
            plain = paused_graph(editor.project, 367)
            self.assertNotIn("while(", plain, "The plain project's paused frame samples the keyframes in Python")
            self.assertIn("geq=", plain)

            def same_as_export(export, position):
                path = root / f"constants-{len(editor.project.sources)}-{position}.png"
                engine.render_frame(editor.project, position, path)
                image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
                index = round(engine.sequence_frame_stamp(editor.project, position) * 30 / 1000)
                self.assertEqual(bytes(image.constBits()), export[index*32*24*3:(index+1)*32*24*3], position)
            for position in (117, 367, 700):
                same_as_export(flat, position)
            editor.nest_layers("Nested", [a, b])
            nested_export = self.raw(editor.project, root)  # The nested graph is the reference of nested pixels.
            nested = paused_graph(editor.project, 367)
            self.assertNotIn("while(", nested, "Inside the composition too")
            self.assertGreaterEqual(nested.count("enable='eq(floor(t*(30)+0.5),"), 2, "One filter per shown frame")
            self.assertLessEqual(nested.count("geq="), 8)
            for position in (117, 367, 700):
                same_as_export(nested_export, position)
            # A window wider than the limit keeps the animated expression (an export part, a motion-blur window).
            self.assertIn("while(", engine._build_graph(editor.project, 32, 24, include_audio=False,
                                                        effect_window=(0, 12))[1])
            app.processEvents()

    def test_a_child_graph_renames_pads_and_instances_but_not_quoted_values(self):
        """15 Nov: the composition's renaming also turned sendcmd's "[expr]" flag inside c='...' into
        "[comp1_expr]", so FFmpeg refused the graph of every faded layer inside a composition."""
        from composition_rendering import rename_child_graph

        def rename(match):
            label = match.group(1)
            return "[2:v:0]" if label == "0:v:0" else f"[comp1_{label}]"
        graph = ("[0:v:0]sendcmd=c='0-1000000000 [expr] colorchannelmixer@fx0_0 aa 0.5',colorchannelmixer@fx0_0=aa=1"
                 "[fx0_0c];color=c=black@0.5[x];[x]drawtext=text='a [b] c@d':x=1\\,2[t]")
        self.assertEqual(rename_child_graph(graph, rename, "comp1_"),
                         "[2:v:0]sendcmd=c='0-1000000000 [expr] colorchannelmixer@comp1_fx0_0 aa 0.5',"
                         "colorchannelmixer@comp1_fx0_0=aa=1[comp1_fx0_0c];color=c=black@0.5[comp1_x];"
                         "[comp1_x]drawtext=text='a [b] c@d':x=1\\,2[comp1_t]")

    def test_a_faded_layer_inside_a_composition_renders_on_the_fast_path(self):
        """The fast export path fades with sendcmd; inside a composition the graph used to fail ("Unknown flag
        'comp1_expr]'"). Now it renders and the fade reaches the child's own colour mixer."""
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-composition-fade-") as directory:
            root = Path(directory)
            editor, a, b = self.editor(30)
            effect = editor.project.clip(a).effects[0].id
            editor.set_keyframe(a, effect, "opacity", 0, 0)
            editor.set_keyframe(a, effect, "opacity", 700, 1)
            editor.nest_layers("Nested", [a, b])
            with engine.fast_effects():
                frames = self.raw(editor.project, root)

            def red(frame):  # (12, 5): only the red rectangle (moving from x 2 to 6) covers it, over black.
                return frames[(frame*32*24 + 5*32 + 12)*3]
            self.assertTrue(30 < red(10) < 200, f"Mid-fade: {red(10)}")
            self.assertGreater(red(24), 220)
            app.processEvents()

    def test_workspace_apply_undo_recovery_and_embedded_audio(self):
        app = QApplication.instance() or QApplication([])
        from main_window import MainWindow
        from project import Clip
        from project_store import load_project
        with tempfile.TemporaryDirectory(prefix="cutroom-child-workspace-") as directory:
            root = Path(directory)
            media = root / "sound.wav"
            subprocess.run([engine.discover_tools()[0], "-v", "error", "-f", "lavfi", "-i",
                "sine=frequency=431:sample_rate=48000:duration=1", "-c:a", "pcm_f32le", str(media)], check=True,
                capture_output=True, timeout=20, **engine._process_options())
            editor, a, b = self.editor()
            sid = editor.add_source(engine.probe_media(media))
            audio_id = editor.add_clip(sid, "a1", start_ms=117, in_ms=83, duration_ms=700)
            def pcm(project):
                args, graph = engine._build_graph(project, 32, 24, include_video=False)
                return subprocess.run([engine.discover_tools()[0], "-v", "error", "-filter_complex_threads", "4",
                    *args, "-filter_complex", graph, "-map", "[audio]", "-f", "f32le", "pipe:1"],
                    capture_output=True, check=True, timeout=30, **engine._process_options()).stdout
            flat = pcm(editor.project)
            cid = editor.nest_layers("With sound", [a, b, audio_id])
            self.assertEqual(pcm(editor.project), flat)
            window = MainWindow(data_dir=root / "app", offer_recovery=False)
            window.editor = editor
            window.project_path = root / "project.cutroom.json"
            window._refresh()
            window.timeline.set_selected(cid)
            window.open_selected_composition()
            workspace = window._composition_workspace
            child_source = workspace.editor.project.source(workspace.editor.project.clip(a).source_id)
            changed = deepcopy(child_source.graphic)
            changed.color = "#ffff00"
            workspace.editor.update_graphic(a, changed)
            workspace.autosave()
            candidates = window.recovery.candidates()
            self.assertTrue(candidates)
            recovered, _original_path = window.recovery.load_snapshot(candidates[0].path)
            self.assertTrue(any(s.is_composition for s in recovered.sources))
            self.assertTrue(workspace.apply())
            window.editor.undo()
            source = window.editor.project.source(window.editor.project.clip(cid).source_id)
            self.assertEqual(checked_project(source.graphic.composition).source(child_source.id).graphic.color, "#ff0000")
            window.editor.redo()
            self.assertTrue(workspace.save())
            self.assertEqual(load_project(window.project_path).to_dict(), window.editor.project.to_dict())
            workspace.discard_and_return()
            self.assertIsNone(window._composition_workspace)
            window.editor.mark_saved()
            window.close()
            app.processEvents()
