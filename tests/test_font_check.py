"""Missing fonts: detected (incl. nested compositions), replaced in one undo."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from effects import Graphic
from font_check import missing_fonts
from project import Editor


class FontCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self):
        editor = Editor()
        track = next(t.id for t in editor.project.tracks if t.kind == "Video")
        first = editor.add_graphic(Graphic(text="Title", font_family="No Such Font 123"), track, 0, 2000, "Title")
        upper = editor.add_track("Video")
        upper = editor.project.tracks[-1].id if not isinstance(upper, str) else upper
        second = editor.add_graphic(Graphic(text="سلام", font_family="no such font 123"), upper, 0, 2000, "Urdu")
        editor.add_graphic(Graphic(text="Fine", font_family="Arial"), upper, 3000, 1000, "Installed")
        editor.nest_layers("Nested", [second])
        return editor

    def test_detects_missing_including_nested_and_replaces_in_one_undo(self):
        editor = self.editor()
        missing = missing_fonts(editor.project, installed={"Arial", "Segoe UI"})
        self.assertTrue(missing and all(family.casefold() == "no such font 123" for family in missing), missing)
        self.assertIn("Title", sum(missing.values(), []))
        self.assertIn("Urdu", sum(missing.values(), []), "Nested composition text is checked")
        self.assertNotIn("Installed", sum(missing.values(), []))
        before = editor.project.to_dict()
        depth = len(editor._undo)
        changed = editor.replace_font("No Such Font 123", "Arial")
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertEqual(missing_fonts(editor.project, installed={"Arial"}), {})
        self.assertGreaterEqual(changed, 2, "Case-insensitive match, top-level and nested")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)
        with self.assertRaises(ValueError):
            editor.replace_font("Unused Family", "Arial")

    def test_window_warns_on_open(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-fonts-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                window._replace_project(self.editor().project, saved=True)
                self.assertIn("Missing fonts on this PC", window.statusBar().currentMessage())
                self.assertIn("No Such Font 123", window.statusBar().currentMessage())
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
