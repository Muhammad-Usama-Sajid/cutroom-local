"""Nudge Clip one frame: exact frame steps at integer and NTSC rates, groups move together,
refusals leave the project unchanged, shortcuts registered."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from project import Clip, Editor, Project, Source


def editor(fps=30):
    project = Project.new()
    project.fps = fps
    project.sources = [Source("s", "C:/x.mp4", "x", "Video", 60_000, True, True, 64, 36, 30)]
    project.clips = [Clip("c", "s", "v1", 1000, 0, 2000), Clip("n", "s", "v1", 3034, 0, 1000)]
    return Editor(project)


class NudgeTests(unittest.TestCase):
    def test_frame_steps_and_refusals(self):
        e = editor()
        depth = len(e._undo)
        self.assertEqual(e.nudge_clip("c", 1), 1033)
        self.assertEqual(len(e._undo), depth + 1)
        self.assertEqual(e.nudge_clip("c", -2), 967)
        with self.assertRaises(ValueError):
            e.nudge_clip("c", 3)  # 1067 + 2000 > 3034: would overlap the next clip.
        before = e.project.to_dict()
        with self.assertRaises(ValueError):
            e.nudge_clip("c", -40)
        with self.assertRaises(ValueError):
            e.nudge_clip("c", 0)
        self.assertEqual(e.project.to_dict(), before)
        ntsc = editor("30000/1001")
        ntsc.project.clips.pop()  # Free space after the clip.
        starts = [ntsc.nudge_clip("c", 1) for _ in range(3)]
        self.assertEqual(starts, [1034, 1068, 1101], "Whole 29.97 frames (33.367 ms) from the nearest frame")

    def test_group_moves_with_children_and_menu(self):
        e = editor()
        e.project.clips.pop()
        group = e.create_layer_group("G", ["c"])
        start = e.nudge_clip(group, 3)
        self.assertEqual(e.project.clip("c").start_ms, start)
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        import main_window
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            window = main_window.MainWindow(data_dir=Path(folder), offer_recovery=False)
            try:
                shortcuts = {a.text(): a.shortcut().toString() for a in window.findChildren(main_window.QAction)}
                self.assertEqual(shortcuts["Nudge Clip Left One Frame"], "Alt+Left")
                self.assertEqual(shortcuts["Nudge Clip Right One Frame"], "Alt+Right")
                window.editor = editor()
                window._selected_clip = lambda: window.editor.project.clip("c")
                window.nudge_selected(1)
                self.assertEqual(window.editor.project.clip("c").start_ms, 1033)
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
