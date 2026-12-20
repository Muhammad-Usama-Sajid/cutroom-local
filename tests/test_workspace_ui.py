"""Workspace layout behaviour: proportional first-show defaults on small windows.

Since 2026-11-06 the Media Bin, Picture and Motion, History and the timeline are docked panels around the
monitor (owner: "Premiere-style docking"); the proportions checked are the same as with the old splitters:
the timeline about 43 % of the height, the left column about 30 % of the width."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from main_window import MainWindow


class WorkspaceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_workspace_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)

    def tearDown(self):
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_first_show_sizes_panes_proportionally_on_small_windows(self):
        self.assertFalse(self.window._workspace_restored)
        self.window.resize(1280, 720)
        self.window.show()
        self.app.processEvents()
        monitor = self.window.centralWidget()
        timeline, project = self.window.workspaces.dock("timeline"), self.window.workspaces.dock("project")
        for widget in (monitor, timeline, project):
            self.assertGreater(widget.width(), 0)
            self.assertGreater(widget.height(), 0)
        # Panes stay visible and proportional at laptop height; nothing collapses.
        self.assertAlmostEqual(timeline.height() / (timeline.height() + monitor.height()), 0.43, delta=0.06)
        self.assertAlmostEqual(project.width() / self.window.width(), 0.30, delta=0.05)
        self.assertGreater(monitor.width(), project.width())
        # A second show does not reset user adjustments.
        self.window.resizeDocks([project], [460], Qt.Orientation.Horizontal)
        self.app.processEvents()
        first = (project.width(), timeline.height())
        self.window.hide()
        self.window.show()
        self.app.processEvents()
        self.assertEqual((project.width(), timeline.height()), first)

    def test_the_window_fits_a_laptop_screen_at_150_percent_with_the_real_theme(self):
        """Found 2026-11-06: with the app's theme the window needed 762 px of height (and a fixed 720 px minimum), more
        than a 1280 x 720 laptop at 150 % scaling offers (about 650 px inside the window). It must fit, with the
        timeline still about 43 % of the monitor + timeline area and nothing squeezed below its minimum."""
        import ui_theme
        from PySide6.QtGui import QFont, QPalette
        saved = (self.app.style().name(), QFont(self.app.font()), QPalette(self.app.palette()), self.app.styleSheet())
        ui_theme.apply_theme(self.app)
        try:
            window = MainWindow(data_dir=self.root / "themed", offer_recovery=False)
            try:
                self.assertLessEqual(window.minimumSize().height(), 640)
                self.assertLessEqual(window.minimumSizeHint().height(), 640, "Every panel's minimum together")
                window.resize(1280, 649)
                window.show()
                self.app.processEvents()
                monitor, timeline = window.centralWidget(), window.workspaces.dock("timeline")
                self.assertGreaterEqual(monitor.height(), monitor.minimumSizeHint().height(), "The monitor is not squeezed")
                self.assertGreaterEqual(timeline.height(), timeline.minimumSizeHint().height())
                window.resize(1920, 1009)  # A 1080p screen with the taskbar.
                window.workspaces.apply_default()
                self.app.processEvents()
                share = timeline.height() / (timeline.height() + monitor.height())
                self.assertAlmostEqual(share, 0.43, delta=0.03, msg="43 % of the monitor + timeline area")
            finally:
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()
        finally:
            style, font, palette, sheet = saved
            self.app.setStyleSheet(sheet)
            self.app.setStyle(style)
            self.app.setFont(font)
            self.app.setPalette(palette)

    def test_no_panel_forces_the_window_wider_than_a_laptop_screen(self):
        """Rows of buttons wrap instead (measured before: 1927 px minimum width)."""
        self.assertLessEqual(self.window.minimumSizeHint().width(), 1280)
        for name in ("media_panel", "timeline_panel", "monitor_panel", "learn_panel", "auto_edit_panel", "scopes_widget"):
            self.assertLessEqual(getattr(self.window, name).minimumSizeHint().width(), 560, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
