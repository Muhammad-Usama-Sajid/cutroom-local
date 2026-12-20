"""The effects browser in Picture and Motion: effects grouped by family, a type-to-search
box (contains-matching) whose Enter adds the matched effect; nothing matching adds nothing."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from effects_panel import EFFECT_FAMILIES, EFFECT_NAMES, EffectsPanel
from project import Clip, Editor, Project, Source


class EffectsBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        project = Project.new()
        project.width, project.height, project.fps = 160, 90, 10
        project.sources = [Source("s", "clip.mp4", "clip.mp4", "Video", 5000, True, True, 160, 90, fps=10)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 2000)]
        self.editor = Editor(project)
        self.panel = EffectsPanel()
        self.panel.editRequested.connect(lambda operation: (operation(self.editor),
                                                            self.panel.set_context(self.editor.project, "c", 0)))
        self.panel.set_context(self.editor.project, "c", 0)

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()

    def test_families_cover_every_effect_and_the_list_is_grouped(self):
        listed = [kind for kinds in EFFECT_FAMILIES.values() for kind in kinds]
        self.assertEqual(len(listed), len(set(listed)), "No effect in two families")
        self.assertEqual(set(listed), set(EFFECT_NAMES), "Every effect has a family")
        combo = self.panel.kind_combo
        self.assertTrue(combo.isEditable())
        self.assertEqual(combo.lineEdit().placeholderText(), "Search effects...")
        kinds = [combo.itemData(i) for i in range(combo.count())]
        separators = kinds.count(None)
        self.assertEqual(separators, len(EFFECT_FAMILIES) - 1)
        self.assertEqual([k for k in kinds if k], listed)
        self.assertEqual(kinds[:len(EFFECT_FAMILIES["Picture"])], EFFECT_FAMILIES["Picture"],
                         "The first family comes first, in order")

    def test_typing_searches_and_enter_adds(self):
        completer = self.panel.kind_completer
        completer.setCompletionPrefix("sepia")
        self.assertEqual(completer.completionCount(), 1)
        self.assertEqual(completer.currentCompletion(), EFFECT_NAMES["stylize"])
        completer.setCompletionPrefix("key")
        self.assertGreaterEqual(completer.completionCount(), 2)
        self.panel.kind_combo.lineEdit().setText("corner")
        self.assertEqual(self.panel.searched_effect_kind(), "corner_pin")
        QTest.keyClick(self.panel.kind_combo.lineEdit(), Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual([e.kind for e in self.editor.project.clip("c").effects], ["corner_pin"])
        self.panel.kind_combo.lineEdit().setText(EFFECT_NAMES["blur"])
        self.panel.add_button.click()
        self.app.processEvents()
        self.assertEqual([e.kind for e in self.editor.project.clip("c").effects], ["corner_pin", "blur"])
        # Ambiguous or unknown text adds nothing and says so.
        for text in ("key", "zzz"):
            self.panel.kind_combo.lineEdit().setText(text)
            self.assertIsNone(self.panel.searched_effect_kind(), text)
            self.panel.add_button.click()
            self.app.processEvents()
            self.assertEqual(len(self.editor.project.clip("c").effects), 2, text)
            self.assertIn("No effect matches", self.panel.feedback_label.text())
        # A chosen item (as the arrow list does) still works through the data.
        self.panel.kind_combo.setCurrentIndex(self.panel.kind_combo.findData("vignette"))
        self.assertEqual(self.panel.searched_effect_kind(), "vignette")


if __name__ == "__main__":
    unittest.main()
