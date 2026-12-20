"""Unverified planning commands must not modify a project or start a job. Protected Source Ranges is switched on
(owner, 12 November 2026); with nothing selected it changes nothing either."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QAction

from main_window import MainWindow


class UnfinishedAutoEditTests(unittest.TestCase):
    def test_commands_are_disabled_and_direct_calls_are_safe(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom_auto_guard_") as directory:
            window = MainWindow(data_dir=Path(directory), offer_recovery=False)
            try:
                actions = {action.text(): action for action in window.findChildren(QAction)}
                for title in ("Analyze Selected Source Activity...", "Draft a Short from Selected Source..."):
                    self.assertFalse(actions[title].isEnabled())
                # Switched on by the owner's decision of 12 November 2026 (X1); its sign-offs stay pending.
                self.assertTrue(actions["Protected Source Ranges..."].isEnabled())
                before = window.editor.project.to_dict()
                window._start_job = Mock()
                window.analyze_source_activity()
                window.draft_short()
                window.manage_source_protection()
                window._start_job.assert_not_called()
                self.assertEqual(window.editor.project.to_dict(), before)
            finally:
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
