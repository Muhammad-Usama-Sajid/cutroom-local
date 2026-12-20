"""Motion path overlay: the selected clip's anchor path from Transform position keyframes is
computed in sequence pixels and drawn on the monitor (display only); none without keys."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from canvas_view import CanvasView
from project import Clip, Editor, Project, Source


class MotionPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self, folder="C:/m"):
        project = Project.new()
        project.width, project.height = 640, 360
        project.sources = [Source("s", f"{folder}/a.mp4", "a", "Video", 5000, True, False, 640, 360, 30)]
        project.clips = [Clip("c", "s", "v1", 1000, 0, 2000)]
        editor = Editor(project)
        transform = editor.add_effect("c", "transform")
        editor.set_keyframe("c", transform, "x", 0, 0.0)
        editor.set_keyframe("c", transform, "x", 2000, 200.0)
        editor.set_keyframe("c", transform, "y", 1000, -100.0)
        return editor

    def test_path_values(self):
        import main_window
        editor = self.editor()
        path, keys = main_window.MainWindow.motion_path(editor.project, editor.project.clip("c"), samples=4)
        self.assertEqual([(round(x), round(y)) for x, y in path],
                         [(320, 80), (370, 80), (420, 80), (470, 80), (520, 80)])
        self.assertEqual([(round(x), round(y)) for x, y in keys], [(320, 80), (420, 80), (520, 80)])
        still = Editor(Project.from_dict(editor.project.to_dict()))
        still.project.clip("c").effects[0].keyframes = {}
        self.assertEqual(main_window.MainWindow.motion_path(still.project, still.project.clip("c")), ([], []))

    def test_canvas_draws_path_and_window_wires_it(self):
        canvas = CanvasView()
        canvas.resize(680, 400)
        canvas.set_zoom(1.0)
        canvas.set_context(640, 360, mode="timeline")
        canvas.set_motion_path([(100, 200), (500, 200)], [(100, 200), (500, 200)])
        canvas.show()
        self.app.processEvents()
        image = canvas.viewport().grab().toImage()
        key = QColor(CanvasView.MOTION_PATH_COLOR)
        def near(point):
            c = image.pixelColor(round(point.x()), round(point.y()))
            return max(abs(c.red() - key.red()), abs(c.green() - key.green()), abs(c.blue() - key.blue())) < 40
        self.assertTrue(near(canvas._point(500, 200)), "Key dot drawn")
        self.assertTrue(any(near(canvas._point(x, 200)) for x in range(240, 260)), "Dashed path drawn")
        canvas.close()
        import main_window
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "a.mp4").write_bytes(b"")
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                window.editor = self.editor(Path(folder).as_posix())
                window._refresh()
                window.timeline.set_selected("c")
                window._update_canvas_context()
                self.assertEqual(len(window.preview.canvas.motion_keys), 3)
                self.assertGreater(len(window.preview.canvas.motion_path), 10)
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
