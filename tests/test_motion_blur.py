"""Temporal samples retain clocks, handles, audio and exact reference pixels."""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from composition_rendering import rasterize
from effects import Graphic
from project import Editor, Project
from frame_identity import visual_frame_identity
from render_ranges import FrameRange, prepare_range
import media_engine as engine


class MotionBlurTests(unittest.TestCase):
    def test_samples_undo_reopen_and_reference_ranges(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-motion-shutter-") as directory:
            root = Path(directory)
            for rate in (30, "30000/1001", "24000/1001"):
                project = Project.new()
                project.width, project.height, project.fps = 32, 24, rate
                editor = Editor(project)
                cid = editor.add_graphic(Graphic(kind="rectangle", text="", x=2, y=3, width=5, height=8),
                    "v1", start_ms=17, duration_ms=700)
                eid = editor.add_effect(cid, "transform")
                editor.set_keyframe(cid, eid, "x", 0, 0)
                editor.set_keyframe(cid, eid, "x", 700, 20)
                key = visual_frame_identity(editor.project, 367)[0]
                editor.set_motion_blur(4, 180)
                editor.undo()
                self.assertEqual(editor.project.motion_blur_samples, 1)
                editor.redo()
                self.assertEqual(Project.from_dict(editor.project.to_dict()).motion_blur_samples, 4)
                self.assertNotEqual(key, visual_frame_identity(editor.project, 367)[0])
                for samples in (2, 4, 8):
                    editor.set_motion_blur(samples, 180)
                    paths = rasterize(editor.project, root, [], None)
                    def raw(window=None):
                        inputs, graph = engine._build_graph(editor.project, 32, 24, source_paths=paths,
                            include_audio=False, render_window=window)
                        return subprocess.run([engine.discover_tools()[0], "-v", "error", "-filter_complex_threads", "4",
                            *inputs, "-filter_complex", graph, "-map", "[video]", "-pix_fmt", "rgb24", "-fps_mode", "passthrough",
                            "-f", "rawvideo", "pipe:1"], capture_output=True, check=True, timeout=40, **engine._process_options()).stdout
                    full = raw()
                    window = FrameRange.from_ms(editor.project, 217, 561)
                    self.assertEqual(raw((window.first, window.stop)), full[window.first*2304:window.stop*2304])
                    for ms in (0, 17, 217, 367):
                        path = root / f"{str(rate).replace('/', '-')}-{samples}-{ms}.png"
                        engine.render_frame(editor.project, ms, path)
                        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
                        frame = round(engine.sequence_frame_stamp(editor.project, ms)*editor.project.frame_rate/1000)
                        self.assertEqual(bytes(image.constBits()), full[frame*2304:(frame+1)*2304])
                result = prepare_range(editor.project, window, root / "cache")
                self.assertEqual(result.rendered_segments, 0)  # Explicit temporal fallback.
                self.assertTrue(prepare_range(editor.project, window, root / "cache").cache_hit)
            app.processEvents()
