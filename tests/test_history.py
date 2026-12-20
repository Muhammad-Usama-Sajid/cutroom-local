"""History panel: readable step names, jump back/forward to any step."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from project import Editor, Source


class HistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self):
        editor = Editor()
        editor.add_source(Source(id="s", path="C:/x/a.mp4", name="a", media_type="Video", duration_ms=60000,
                                 has_video=True, has_audio=True, width=320, height=180, fps=30))
        track = next(t.id for t in editor.project.tracks if t.kind == "Video")
        clip = editor.add_clip("s", track, 0, 0, 4000)
        editor.add_marker(1000, "Beat")
        editor.set_clip_speed(clip, 2.0)
        return editor, clip

    def test_labels_jumps_and_branching(self):
        editor, clip = self.editor()
        labels, current = editor.history()
        self.assertEqual(labels, ["Start of history", "Add source", "Add clip", "Add marker", "Set clip speed"])
        self.assertEqual(current, 4)
        snapshots = []
        for index in range(5):
            editor.go_to_history(index)
            snapshots.append(editor.project.to_dict())
            self.assertEqual(editor.history()[1], index)
        self.assertEqual(len(editor.project.markers), 1)
        editor.go_to_history(2)  # Back to "Add clip": marker and speed are undone, still listed.
        self.assertEqual((len(editor.project.markers), editor.project.clip(clip).speed), (0, 1.0))
        self.assertEqual(len(editor.history()[0]), 5)
        editor.go_to_history(4)
        self.assertEqual(editor.project.to_dict(), snapshots[4])
        editor.go_to_history(1)
        editor.add_marker(500, "New branch")  # A new change drops the undone future.
        labels, current = editor.history()
        self.assertEqual(labels[-1], "Add marker")
        self.assertEqual((len(labels), current), (3, 2))
        with self.assertRaises(ValueError):
            editor.go_to_history(9)

    def test_a_private_helper_between_the_method_and_the_change_is_not_the_label(self):
        """The History names the method that was called, not a private helper it used (review item C7)."""
        class Helped(Editor):
            def tidy_markers(self):
                return self._tidy()

            def _tidy(self):
                return self._change(lambda project: project.markers.clear())

        editor = Helped()
        editor.add_marker(100, "m")
        editor.tidy_markers()
        self.assertEqual(editor.history()[0][-2:], ["Add marker", "Tidy markers"])

    def test_history_is_bounded_like_undo(self):
        editor = Editor()
        for index in range(120):
            editor.add_marker(index * 10, f"m{index}")
        labels, current = editor.history()
        self.assertEqual((len(labels), current), (101, 100))

    def test_window_history_panel_click_jumps(self):
        from main_window import MainWindow
        editor, _clip = self.editor()
        with tempfile.TemporaryDirectory(prefix="cutroom-history-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                window.editor = editor
                window._refresh()
                self.assertEqual(window.history_list.count(), 5)
                self.assertEqual(window.history_list.currentRow(), 4)
                window._history_clicked(window.history_list.item(2))
                self.assertEqual(window.editor.history()[1], 2)
                self.assertEqual(window.history_list.currentRow(), 2)
                self.assertEqual(len(window.editor.project.markers), 0)
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
