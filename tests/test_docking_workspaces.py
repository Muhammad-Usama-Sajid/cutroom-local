"""Docking panels and workspaces (owner, 2026-11-06: "every tool opens its own panel"; answer: "Premiere-style
docking"). Every tool is a panel around the monitor; workspace tabs switch arrangements; each workspace keeps
the user's changes until Reset; everything persists between sessions; rows wrap so panels can be narrow."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from flow_layout import FlowLayout
from main_window import MainWindow
from workspaces import WORKSPACES

# Panels each workspace must show (beside the monitor in the middle).
EXPECTED = {"Editing": {"timeline", "project"}, "Color": {"timeline", "scopes", "inspector"},
            "Effects": {"timeline", "inspector"}, "Audio": {"timeline", "inspector"},
            "Graphics": {"timeline", "inspector"}, "Captions": {"timeline", "inspector"},
            # Vidu and Auto Edit are one panel (the owner, 17 Nov 2026): the Auto Edit workspace shows Vidu.
            "Auto Edit": {"timeline", "vidu"}, "Learn": {"timeline", "learn"}}


def placed(window):
    """Panels docked and not closed in the current workspace."""
    return {key for key, dock in window.workspaces.docks.items() if not dock.isHidden() and not dock.isFloating()}


class DockingWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_docking_")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def open_window(self):
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = Mock()
        window.resize(1400, 860)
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

    def test_every_workspace_arranges_its_panels_around_the_monitor(self):
        window = self.open_window()
        try:
            self.assertEqual(window.workspaces.current, "Editing")
            self.assertEqual([window.workspaces.tab_bar.tabText(i) for i in range(window.workspaces.tab_bar.count())],
                             list(WORKSPACES))
            for name in WORKSPACES:
                window.workspaces.tab_bar.setCurrentIndex(WORKSPACES.index(name))  # Clicking a workspace tab.
                self.app.processEvents()
                self.assertEqual(window.workspaces.current, name)
                self.assertTrue(EXPECTED[name] <= placed(window), (name, placed(window)))
                self.assertIs(window.centralWidget(), window.monitor_panel)
                self.assertTrue(window.monitor_panel.isVisible(), name)
                self.assertTrue(window._workspace_actions[name].isChecked(), "Window > Workspaces follows")
            self.assertEqual(window.dockWidgetArea(window.workspaces.dock("timeline")).name, "BottomDockWidgetArea")
            timeline = window.workspaces.dock("timeline")
            self.assertGreaterEqual(timeline.width(), window.width() - 20, "The timeline spans the window")
        finally:
            self.close_window(window)

    def test_a_workspace_keeps_your_changes_until_reset(self):
        window = self.open_window()
        try:
            window.switch_workspace("Color")
            self.app.processEvents()
            window.workspaces.dock("scopes").close()  # The user closes Scopes in Color.
            self.app.processEvents()
            window.switch_workspace("Editing")
            self.app.processEvents()
            window.switch_workspace("Color")
            self.app.processEvents()
            self.assertNotIn("scopes", placed(window), "Color remembers its own arrangement")
            window.reset_workspace()
            self.app.processEvents()
            self.assertIn("scopes", placed(window), "Reset brings the designed arrangement back")
            window.switch_workspace("Editing")
            window.workspaces.dock("history").close()
            window.reset_workspace(everything=True)
            self.app.processEvents()
            self.assertTrue(EXPECTED["Editing"] <= placed(window))
        finally:
            self.close_window(window)

    def test_arrangements_and_the_current_workspace_persist_between_sessions(self):
        window = self.open_window()
        try:
            window.switch_workspace("Learn")
            self.app.processEvents()
            window.workspaces.dock("project").close()
            self.app.processEvents()
        finally:
            self.close_window(window)
        reopened = self.open_window()
        try:
            self.assertTrue(reopened._workspace_restored)
            self.assertEqual(reopened.workspaces.current, "Learn")
            self.assertEqual(reopened.workspaces.tab_bar.currentIndex(), WORKSPACES.index("Learn"))
            self.assertNotIn("project", placed(reopened), "The change in Learn came back")
            self.assertIn("learn", placed(reopened))
            reopened.switch_workspace("Editing")
            self.app.processEvents()
            self.assertIn("project", placed(reopened), "Other workspaces are untouched")
        finally:
            self.close_window(reopened)

    def test_a_workspace_shows_only_its_own_panels_after_visiting_others(self):
        # Found 2026-11-07: Qt's saved arrangement brought back the panels another workspace had opened, so after a
        # visit to Auto Edit the Editing workspace showed Auto Edit's panels too, and every switch added more.
        window = self.open_window()
        try:
            editing = placed(window)
            for name in WORKSPACES[1:]:
                window.switch_workspace(name)
                self.app.processEvents()
            window.switch_workspace("Editing")
            self.app.processEvents()
            self.assertEqual(placed(window), editing, "Editing shows its own panels, no more")
            window.switch_workspace("Auto Edit")
            self.app.processEvents()
            auto_edit = placed(window)
            self.assertNotIn("inspector", auto_edit)
        finally:
            self.close_window(window)
        reopened = self.open_window()  # The lists of panels are kept between sessions too.
        try:
            self.assertEqual(reopened.workspaces.current, "Auto Edit")
            self.assertEqual(placed(reopened), auto_edit)
            reopened.switch_workspace("Editing")
            self.app.processEvents()
            self.assertEqual(placed(reopened), editing)
        finally:
            self.close_window(reopened)

    def test_window_menu_lists_every_panel_and_switches_workspaces(self):
        window = self.open_window()
        try:
            menu = window.window_menu
            texts = [action.text() for action in menu.actions() if not action.isSeparator()]
            for title in ("Media Bin", "Picture and Motion", "History", "Timeline", "Scopes", "Vidu", "Learn"):
                self.assertIn(title, texts)
            self.assertNotIn("Auto Edit", texts, "Auto Edit's tools are Vidu's Tools tab: no panel of their own")
            color = window._workspace_actions["Color"]
            self.assertEqual(color.shortcut().toString(), "Alt+Shift+2")
            color.trigger()
            self.app.processEvents()
            self.assertEqual(window.workspaces.current, "Color")
            scopes_toggle = window.workspaces.dock("scopes").toggleViewAction()
            scopes_toggle.trigger()  # Window > Scopes hides it...
            self.app.processEvents()
            self.assertNotIn("scopes", placed(window))
            scopes_toggle.trigger()  # ...and shows it again.
            self.app.processEvents()
            self.assertIn("scopes", placed(window))
        finally:
            self.close_window(window)

    def test_scopes_panel_follows_the_monitor_and_reflows(self):
        window = self.open_window()
        try:
            image = QImage(64, 36, QImage.Format.Format_RGB888)
            image.fill(QColor(200, 40, 40))
            window.preview.canvas.image = image
            window.show_scopes()  # Picture and Motion > Scopes... now opens the docked panel.
            self.app.processEvents()
            self.assertIn("scopes", placed(window))
            self.assertIsNotNone(window.scopes_widget.result, "The scopes analysed the monitor's frame")
        finally:
            self.close_window(window)
        from scopes import ScopesWidget
        scopes = ScopesWidget()  # On its own, so its width is exactly what is set.
        scopes.show()
        for width, columns in ((1000, 4), (400, 2), (200, 1)):
            scopes.resize(width, 400)
            self.app.processEvents()
            self.assertEqual(scopes._columns, columns, width)
        scopes.close()

    def test_scopes_behind_another_panels_tab_are_not_analysed(self):
        """A dock behind another panel's tab is still isVisible() to Qt, so every paused frame paid about 70 ms of
        per-pixel analysis for a panel nobody could see. Nothing is analysed until its tab is in front."""
        window = self.open_window()
        try:
            window.switch_workspace("Color")
            self.app.processEvents()
            scopes_dock, inspector = window.workspaces.dock("scopes"), window.workspaces.dock("inspector")
            window.tabifyDockWidget(inspector, scopes_dock)
            inspector.raise_()
            self.app.processEvents()
            scopes = window.scopes_widget
            scopes.update_image = Mock()
            image = QImage(64, 36, QImage.Format.Format_RGB888)
            image.fill(QColor(40, 200, 40))
            window.preview.canvas.image = image
            self.assertTrue(scopes.isVisible(), "Qt counts the panel behind the tab as visible")
            window._update_scopes("Paused frame")  # What a paused frame's arrival does.
            scopes.update_image.assert_not_called()
            scopes_dock.raise_()
            self.app.processEvents()
            window._update_scopes("Paused frame")
            scopes.update_image.assert_called()
        finally:
            self.close_window(window)

    def test_no_text_toolbar_the_actions_stay_in_the_menus_and_their_tooltips_say_more_than_the_name(self):
        """Premiere's layout (owner, 1 Dec 2026): no "New Project, Open Project, ... Self-Test" text toolbar; the
        workspace tabs alone, centred. The actions stay in File / Edit / Help with their keys, and the Self-Test
        tooltip is not overwritten by the plain name."""
        from PySide6.QtWidgets import QToolBar
        window = self.open_window()
        try:
            bars = [bar for bar in window.findChildren(QToolBar) if not bar.isHidden()]
            self.assertEqual([bar.objectName() for bar in bars], ["WorkspaceToolbar"])
            tabs = window.workspaces.tab_bar
            middle = tabs.mapTo(window, tabs.rect().center()).x()
            self.assertLess(abs(middle - window.width() / 2), 40, "The workspace tabs are centred")
            menus = [action for menu in window.menuBar().findChildren(type(window.window_menu))
                     for action in menu.actions()]
            for action in (window.new_action, window.open_action, window.save_action, window.import_action,
                           window.export_action, window.undo_action, window.redo_action, window.self_test_action):
                self.assertTrue(any(item is action for item in menus), f"{action.text()} is still in a menu")
            self.assertIn("MP3", window.export_action.toolTip(), "The formats moved to the tooltip")
            self.assertIn("Ctrl+E", window.export_action.toolTip())
            self.assertIn("a few minutes", window.self_test_action.toolTip())
            self.assertNotIn("10 minutes", window.self_test_action.toolTip())
        finally:
            self.close_window(window)

    def test_learn_panel_lists_styles_and_their_measurements(self):
        window = self.open_window()
        try:
            store = window._style_store()
            profile = {"kind": "reference_video", "source": "talk.mp4", "duration_ms": 60000, "cuts_per_minute": 12.0,
                       "shots": {"count": 13, "mean_ms": 4600, "median_ms": 4000, "p10_ms": 1500, "p90_ms": 9000,
                                 "spread": 0.6}, "shot_lengths_ms": [500, 1500, 2500, 4000, 4000, 6000, 9000, 14000]}
            store.learn("Bayan", profile, note="first")
            store.learn("Bayan", dict(profile, cuts_per_minute=15.0), note="second")
            panel = window.learn_panel
            panel.refresh()
            self.assertEqual(panel.selected(), "Bayan")
            rows = {panel.details.itemAt(i, panel.details.ItemRole.LabelRole).widget().text():
                    panel.details.itemAt(i, panel.details.ItemRole.FieldRole).widget().text()
                    for i in range(panel.details.rowCount())}
            self.assertEqual(rows["Cuts per minute"], "15.0")
            self.assertIn("4.0 s", rows["Typical shot"])
            self.assertEqual(panel.chart.counts, [1, 1, 1, 2, 1, 1, 1], "Shot-length buckets")
            self.assertEqual(panel.version_combo.count(), 2)
            panel.version_combo.setCurrentIndex(panel.version_combo.findData(1))
            panel.activate_button.click()
            self.assertEqual(store.active("Bayan")["number"], 1, "Use This Version switched the active version")
            panel.notes.setPlainText("Jump cut every sentence.")
            panel.save_notes_button.click()
            self.assertEqual(store.notes("Bayan"), "Jump cut every sentence.")
            window._report = Mock()
            panel.compare_button.click()  # Compares the open timeline with the selected style directly.
            self.assertTrue(window._report.called)
            self.assertIn("Bayan", window._report.call_args.args[0])
        finally:
            self.close_window(window)

    def test_auto_edit_panel_buttons_run_the_menu_commands(self):
        window = self.open_window()
        try:
            names = {"pauses": "find_pauses_dialog", "speech_cleanup": "speech_cleanup_dialog",
                     "transcript_cut": "cut_by_transcript_dialog", "auto_captions": "auto_captions_dialog",
                     "transcribe": "transcribe_dialog", "captions_from_transcript": "captions_from_transcript",
                     "reframe": "reframe_dialog", "isolate": "isolate_subject_dialog", "loudness": "normalize_loudness",
                     "ducking": "audio_ducking", "audio_cleanup": "audio_cleanup_selected"}
            self.assertEqual(set(window.auto_edit_panel.buttons), set(names))
            for key, method in names.items():
                mock = Mock()
                setattr(window, method, mock)
                window.auto_edit_panel.buttons[key].click()
                self.assertTrue(mock.called, key)
        finally:
            self.close_window(window)


class FlowLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_new_title_does_not_rewrap_the_header_or_resize_the_picture(self):
        """5e23f6a gave the title its text width in the row, so "Program - the sequence (double-click ...)" took a
        row of its own and "Timeline - live playback" did not: after the first edit the header lost a row and
        the monitor's picture grew (the canvas tools' drags measured with the old zoom, full suite runs 7 and 8).
        The title now wraps by its minimum and only fills spare room."""
        from PySide6.QtWidgets import QCheckBox, QLabel, QSizePolicy
        host = QWidget()
        layout = FlowLayout(host)
        title = QLabel("Program - the sequence (double-click a Media Bin item to see it in Source)")
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setMinimumWidth(60)
        guides = QCheckBox("Safe Guides")
        for widget in (QLabel("TIMELINE"), title, guides, QLabel("Viewer Zoom")):
            layout.addWidget(widget)
        width = (sum(layout.itemAt(index).sizeHint().width() for index in (0, 2, 3)) + 60 + 3 * 6 + 40)
        host.resize(width, layout.heightForWidth(width))
        host.show()
        self.app.processEvents()
        long_height, long_guides = layout.heightForWidth(width), guides.geometry()
        title.setText("Timeline - live playback")
        layout.setGeometry(host.rect())
        self.app.processEvents()
        self.assertEqual(layout.heightForWidth(width), long_height, "The header keeps its rows")
        self.assertEqual(guides.geometry(), long_guides, "The controls after the title stay where they were")
        self.assertGreaterEqual(title.width(), 60)
        self.assertLessEqual(title.geometry().right(), guides.geometry().left(), "Still not covered")
        host.close()
        host.deleteLater()

    def test_a_title_that_may_shrink_is_not_covered_by_the_next_control(self):
        """The monitor's header: a clip title with an Ignored width (minimum 60) and then "Safe Guides" were drawn
        on top of each other (the owner's screenshot, 13 November)."""
        from PySide6.QtWidgets import QCheckBox, QLabel, QSizePolicy
        for width in (900, 300, 120):
            host = QWidget()
            layout = FlowLayout(host)
            title = QLabel("Timeline - sample_video.mp4")
            title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            title.setMinimumWidth(60)
            guides = QCheckBox("Safe Guides")
            for widget in (QLabel("TIMELINE"), title, guides, QLabel("Viewer Zoom")):
                layout.addWidget(widget)
            host.resize(width, layout.heightForWidth(width))
            host.show()
            self.app.processEvents()
            widgets = [layout.itemAt(index).widget() for index in range(layout.count())]
            for first, second in zip(widgets, widgets[1:]):
                self.assertFalse(first.geometry().intersects(second.geometry()),
                                 f"{first.text()!r} and {second.text()!r} overlap at {width} px")
            self.assertGreaterEqual(title.width(), 60)
            self.assertLessEqual(title.width(), host.width(), "Never wider than the row")
            host.close()
            host.deleteLater()

    def test_a_row_wraps_when_narrow_and_keeps_every_control(self):
        host = QWidget()
        layout = FlowLayout(host)
        buttons = [QPushButton(f"Button number {n}") for n in range(6)]
        for button in buttons:
            layout.addWidget(button)
        one_line = layout.sizeHint().height()
        self.assertLessEqual(layout.minimumSize().width(), max(b.sizeHint().width() for b in buttons),
                             "As narrow as the widest control")
        self.assertGreater(layout.heightForWidth(200), 2 * one_line, "Wraps onto several lines when narrow")
        self.assertEqual(layout.heightForWidth(5000), one_line, "One line when there is room")
        host.resize(260, layout.heightForWidth(260))
        host.show()
        self.app.processEvents()
        tops = sorted({button.geometry().top() for button in buttons})
        self.assertGreater(len(tops), 1)
        self.assertTrue(all(button.geometry().right() <= 260 for button in buttons), "Nothing is cut off")
        host.close()


if __name__ == "__main__":
    unittest.main()
