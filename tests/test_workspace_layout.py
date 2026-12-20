"""Media Bin layouts in the Editing workspace: tabs (default) or the Media Bin panel above Picture and Motion
("side"), switchable from the Settings menu, remembered in preferences, applied at start-up.

Since 2026-11-06 the three are docked panels (owner: "Premiere-style docking"); the old tab-widget checks
became panel checks: "tabs" stacks the Media Bin with Picture and Motion, "side" puts it above."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from main_window import MainWindow
from preferences import load_preferences


class WorkspaceLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_layout_")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def open_window(self):
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = Mock()
        window.show()
        self.app.processEvents()
        return window

    def close_window(self, window):
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def assert_side(self, window):
        project, inspector = window.workspaces.dock("project"), window.workspaces.dock("inspector")
        self.assertNotIn(project, window.tabifiedDockWidgets(inspector), "Side: the Media Bin is not a tab")
        self.assertEqual(window.dockWidgetArea(project), window.dockWidgetArea(inspector))
        self.assertLess(project.geometry().top(), inspector.geometry().top(), "The Media Bin sits above")
        self.assertTrue(window.media_panel.isVisible())

    def test_side_by_side_layout_switches_persists_and_keeps_the_inspector_reachable(self):
        window = self.open_window()
        try:
            self.assertEqual(window.workspace_layout(), "tabs")
            self.assertEqual([window.left_tabs.tabText(i) for i in range(window.left_tabs.count())],
                             ["Media Bin", "Picture and Motion", "History"])
            self.assertIn(window.workspaces.dock("project"), window.tabifiedDockWidgets(window.workspaces.dock("inspector")))
            self.assertFalse(window.side_by_side_action.isChecked())
            window.side_by_side_action.trigger()  # A checkable action toggles itself, then fires.
            self.app.processEvents()
            self.assertEqual(window.workspace_layout(), "side")
            self.assertEqual([window.left_tabs.tabText(i) for i in range(window.left_tabs.count())],
                             ["Picture and Motion", "History"])
            self.assert_side(window)
            self.assertTrue(window.side_by_side_action.isChecked())
            window.left_tabs.setCurrentIndex(1)  # History
            window.show_inspector()
            self.app.processEvents()
            self.assertIs(window.left_tabs.currentWidget(), window.effects_tab)
            self.assertTrue(window.effects_tab.isVisible())
            self.assertEqual(load_preferences(window.preferences_path).workspace_layout, "side")
            window.set_workspace_layout("tabs")
            self.assertEqual(window.left_tabs.tabText(0), "Media Bin")
            self.assertEqual(window.workspace_layout(), "tabs")
            self.assertFalse(window.side_by_side_action.isChecked())
            window.set_workspace_layout("side")
            self.app.processEvents()
        finally:
            self.close_window(window)
        reopened = self.open_window()  # The same data dir: the layout comes back.
        try:
            self.assertEqual(reopened.workspace_layout(), "side")
            self.assertEqual(reopened.left_tabs.count(), 2)
            self.assertTrue(reopened.side_by_side_action.isChecked())
            self.assert_side(reopened)
            reopened.show_inspector()
            self.assertIs(reopened.left_tabs.currentWidget(), reopened.effects_tab)
        finally:
            self.close_window(reopened)


if __name__ == "__main__":
    unittest.main()
