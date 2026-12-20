"""Primary buttons use the one property ui_theme styles: QPushButton[primary="true"].

The Complete Edit button set role="primary", which no style rule reads, so it looked like every other button
(found by the 11 November 2026 research, R6). Every primary button in the app now sets primary=True.
"""

import os
from pathlib import Path
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from auto_edit_panel import AutoEditPanel
import ui_theme

ROOT = Path(__file__).resolve().parents[1]


class PrimaryButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_complete_edit_button_is_primary(self):
        panel = AutoEditPanel()
        self.addCleanup(panel.deleteLater)
        self.assertIs(panel.complete_button.property("primary"), True)
        self.assertIn('QPushButton[primary="true"]', ui_theme.stylesheet() if hasattr(ui_theme, "stylesheet")
                      else Path(ui_theme.__file__).read_text(encoding="utf-8"))

    def test_no_code_marks_a_primary_button_with_a_property_the_theme_does_not_read(self):
        unread = re.compile(r'setProperty\(\s*"role"\s*,\s*"primary"\s*\)')
        offenders = []
        for path in list(ROOT.glob("*.py")) + list((ROOT / "extensions").rglob("*.py")):
            if unread.search(path.read_text(encoding="utf-8", errors="replace")):
                offenders.append(path.name)
        self.assertEqual(offenders, [], "Use setProperty('primary', True)")


if __name__ == "__main__":
    unittest.main()
