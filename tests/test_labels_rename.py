"""Media colour labels and clip instance names: one undo each, validation, persistence,
Media Bin tint/tooltip/search, timeline colour, split keeps the name."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QInputDialog

from project import MEDIA_LABELS, Clip, Editor, Project, Source


def project(folder="C:/media"):
    p = Project.new()
    p.sources = [Source("s1", f"{folder}/a.mp4", "Interview", "Video", 10000, True, True, 64, 36, 30),
                 Source("s2", f"{folder}/b.mp4", "B-roll", "Video", 10000, True, True, 64, 36, 30)]
    p.clips = [Clip("c1", "s1", "v1", 0, 0, 2000), Clip("c2", "s1", "v1", 2000, 2000, 2000)]
    return p


class LabelRenameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_model_labels_and_clip_names(self):
        editor = Editor(project())
        depth = len(editor._undo)
        editor.set_source_label(["s1", "s2"], "red")
        self.assertEqual(len(editor._undo), depth + 1, "One undo for several media")
        self.assertEqual([s.label for s in editor.project.sources], ["red", "red"])
        editor.undo()
        self.assertEqual([s.label for s in editor.project.sources], ["", ""])
        editor.set_source_label(["s2"], "green")
        for bad in ("pink", "Red"):
            with self.assertRaises(ValueError):
                editor.set_source_label(["s2"], bad)
        editor.rename_clip("c2", "  Answer 2  ")
        self.assertEqual(editor.project.clip("c2").label, "Answer 2")
        self.assertEqual(editor.project.clip("c1").label, "", "Other clips of the same media keep the media name")
        self.assertEqual(editor.project.source("s1").name, "Interview", "The media keeps its name")
        with self.assertRaises(ValueError):
            editor.rename_clip("c2", "two\nlines")
        right = editor.split_clip("c2", 3000)
        self.assertEqual(editor.project.clip(right).label, "Answer 2", "Split pieces keep the clip name")
        reopened = Project.from_dict(editor.project.to_dict())
        self.assertEqual((reopened.source("s2").label, reopened.clip("c2").label), ("green", "Answer 2"))
        old = editor.project.to_dict()
        for record in old["sources"]:
            record.pop("label")
        for record in old["clips"]:
            record.pop("label")
        legacy = Project.from_dict(old)
        self.assertEqual((legacy.source("s2").label, legacy.clip("c2").label), ("", ""), "Older projects load")
        editor.rename_clip("c2", "")
        self.assertEqual(editor.project.clip("c2").label, "")

    def test_media_bin_tint_search_and_timeline_colour(self):
        import main_window
        with tempfile.TemporaryDirectory() as folder:
            window = main_window.MainWindow(data_dir=Path(folder), offer_recovery=False)
            original_item, original_text = vars(QInputDialog)["getItem"], vars(QInputDialog)["getText"]  # As stored
            try:
                for name in ("a.mp4", "b.mp4"):  # Present files: missing media would override the label colour.
                    (Path(folder) / name).write_bytes(b"")
                window.editor = Editor(project(Path(folder).as_posix()))
                window._refresh()
                window.media_table.selectRow(1)
                QInputDialog.getItem = staticmethod(lambda *a, **k: ("Blue", True))
                window.label_selected_media()
                self.assertEqual(window.editor.project.source("s2").label, "blue")
                window._refresh()
                row = next(r for r in range(window.media_table.rowCount())
                           if window.media_table.item(r, 0).data(main_window.Qt.ItemDataRole.UserRole) == "s2")
                item = window.media_table.item(row, 0)
                self.assertIn("Label: Blue", item.toolTip())
                self.assertEqual(item.background().color().name(), QColor(MEDIA_LABELS["blue"]).name())
                window.media_search.setText("blue")
                self.assertFalse(window.media_table.isRowHidden(row))
                self.assertTrue(window.media_table.isRowHidden(1 - row), "Search by label name")
                window.media_search.setText("")
                window.editor.set_source_label(["s1"], "orange")
                window._refresh()
                window._selected_clip = lambda: window.editor.project.clip("c1")
                QInputDialog.getText = staticmethod(lambda *a, **k: ("Opening line", True))
                window.rename_selected_clip()
                self.assertEqual(window.editor.project.clip("c1").label, "Opening line")
                timeline = window.timeline
                timeline.resize(900, 300)
                image = timeline.grab().toImage()
                rect = timeline._clip_rect(window.editor.project.clip("c1"))
                sample = image.pixelColor(round(rect.left() + 12), round(rect.bottom() - 4))
                expected = QColor(MEDIA_LABELS["orange"]).darker(135)
                self.assertLessEqual(max(abs(sample.red() - expected.red()), abs(sample.green() - expected.green()),
                                         abs(sample.blue() - expected.blue())), 12, (sample.name(), expected.name()))
            finally:
                QInputDialog.getItem, QInputDialog.getText = original_item, original_text
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
