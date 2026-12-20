"""Hierarchical media bins: move media into nested bins (one undo), validation, persistence,
filter shows a bin with its sub-bins, top-level filter, combined with search."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog

from project import Editor, Project, Source


def project(folder):
    p = Project.new()
    p.sources = [Source(f"s{i}", f"{folder}/{name}.mp4", name, "Video", 10000, True, True, 64, 36, 30)
                 for i, name in enumerate(("Ali interview", "Sara interview", "Drone", "Logo bumper"))]
    return p


class MediaBinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_model(self):
        editor = Editor(project("C:/m"))
        depth = len(editor._undo)
        self.assertEqual(editor.move_to_bin(["s0", "s1"], " Interviews / Day 1 "), "Interviews/Day 1")
        self.assertEqual(len(editor._undo), depth + 1)
        editor.move_to_bin(["s2"], "B-roll")
        for bad in ("a/" + "b" * 61, "x:y", "/".join("abcdefg")):
            with self.assertRaises(ValueError):
                editor.move_to_bin(["s3"], bad)
        reopened = Project.from_dict(editor.project.to_dict())
        self.assertEqual([s.bin for s in reopened.sources], ["Interviews/Day 1", "Interviews/Day 1", "B-roll", ""])
        legacy = editor.project.to_dict()
        for record in legacy["sources"]:
            record.pop("bin")
        self.assertEqual(Project.from_dict(legacy).source("s0").bin, "", "Older projects load at the top level")
        editor.undo()
        editor.undo()
        self.assertEqual({s.bin for s in editor.project.sources}, {""})

    def test_filter_and_dialog(self):
        import main_window
        with tempfile.TemporaryDirectory() as folder:
            for name in ("Ali interview", "Sara interview", "Drone", "Logo bumper"):
                (Path(folder) / f"{name}.mp4").write_bytes(b"")
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            original = vars(QInputDialog)["getItem"]  # As stored: put back unchanged
            try:
                window.editor = Editor(project(Path(folder).as_posix()))
                window.editor.move_to_bin(["s0"], "Interviews/Day 1")
                window.editor.move_to_bin(["s1"], "Interviews/Day 2")
                window._refresh()
                window.media_table.clearSelection()
                row_of = {window.media_table.item(r, 0).data(main_window.Qt.ItemDataRole.UserRole): r
                          for r in range(window.media_table.rowCount())}
                window.media_table.selectRow(row_of["s2"])
                QInputDialog.getItem = staticmethod(lambda *a, **k: ("B-roll", True))
                window.move_selected_to_bin()
                self.assertEqual(window.editor.project.source("s2").bin, "B-roll")
                window._refresh()
                entries = [(window.bin_filter.itemText(i), window.bin_filter.itemData(i)) for i in range(window.bin_filter.count())]
                self.assertEqual([data for _text, data in entries],
                                 [None, "", "B-roll", "Interviews", "Interviews/Day 1", "Interviews/Day 2"])
                self.assertEqual(entries[4][0], "    Day 1", "Sub-bins are indented")
                row_of = {window.media_table.item(r, 0).data(main_window.Qt.ItemDataRole.UserRole): r
                          for r in range(window.media_table.rowCount())}

                def visible():
                    return sorted(s for s, r in row_of.items() if not window.media_table.isRowHidden(r))
                window.bin_filter.setCurrentIndex(window.bin_filter.findData("Interviews"))
                self.assertEqual(visible(), ["s0", "s1"], "A bin shows its sub-bins too")
                window.bin_filter.setCurrentIndex(window.bin_filter.findData("Interviews/Day 2"))
                self.assertEqual(visible(), ["s1"])
                window.bin_filter.setCurrentIndex(window.bin_filter.findData(""))
                self.assertEqual(visible(), ["s3"], "Top level only")
                window.bin_filter.setCurrentIndex(window.bin_filter.findData("Interviews"))
                window.media_search.setText("sara")
                self.assertEqual(visible(), ["s1"], "Bin filter and search combine")
                window.media_search.setText("")
                window.bin_filter.setCurrentIndex(0)
                self.assertEqual(visible(), ["s0", "s1", "s2", "s3"])
            finally:
                QInputDialog.getItem = original
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
