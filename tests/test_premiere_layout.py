"""Premiere's Editing layout (the owner, 1 Dec 2026: "The UI is so cluttered ... copy the Premiere Pro style").

In the real window: no text toolbar; nothing above a monitor's picture but its tab; ONE slim bar under it (the
time and Fit left, icon buttons centred, the wrench and the duration right) with nothing overlapping and nothing cut
off; what the old rows held is in the wrench menus, the right-click menus and the Sequence / Edit menus; the Media
Bin is a search, a few icons and the list; the timeline has Premiere's tool strip and a slim header; a panel stacked
with others is named once (its tab), and no tab bar of an earlier arrangement is left over the monitor.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QTabBar, QWidget

from command_fixtures import basic
from main_window import MainWindow

TOOLS = ["Selection tool (V)", "Track Select (A)", "Ripple Edit (B)", "Rolling Edit (N)", "Razor tool (C)",
         "Hand (H)", "Zoom (Z)", "Type tool (T)"]


def visible_leaves(container: QWidget) -> list[QWidget]:
    """The visible widgets inside ``container`` that hold no visible widget themselves (buttons, labels, lists)."""
    leaves = []
    for widget in container.findChildren(QWidget):
        if not widget.isVisibleTo(container) or widget.window() is not container.window():
            continue
        if not any(child.isVisibleTo(container) for child in widget.findChildren(QWidget)):
            leaves.append(widget)
    return leaves


class PremiereLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom_premiere_")
        cls.window = MainWindow(data_dir=Path(cls.temporary.name) / "appdata", offer_recovery=False)
        cls.window._error = Mock()
        cls.window.resize(1366, 768)
        cls.window.show()
        editor, cls.refs = basic()
        cls.window._replace_project(editor.project, saved=True)
        cls.settle()

    @classmethod
    def tearDownClass(cls):
        window = cls.window
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        cls.app.processEvents()
        cls.temporary.cleanup()

    @classmethod
    def settle(cls):
        for _round in range(4):
            cls.app.processEvents()

    def resize(self, width, height):
        self.window.resize(width, height)
        self.settle()

    def assert_bar_is_clean(self, bar, name):
        """Every control of the bar inside it, none on top of another."""
        leaves = visible_leaves(bar)
        self.assertTrue(leaves, name)
        rects = []
        for widget in leaves:
            rect = QRect(widget.mapTo(bar, QPoint(0, 0)), widget.size())
            self.assertTrue(bar.rect().contains(rect), f"{name}: {widget.accessibleName() or widget} is cut off")
            rects.append((widget, rect))
        for index, (first, one) in enumerate(rects):
            for second, other in rects[index + 1:]:
                if first.isAncestorOf(second) or second.isAncestorOf(first):
                    continue
                self.assertFalse(one.intersects(other), f"{name}: {first.accessibleName() or first} and "
                                                        f"{second.accessibleName() or second} overlap")

    # ----- the monitors
    def test_nothing_above_the_picture_and_one_slim_bar_under_it(self):
        window = self.window
        for width, height in ((1366, 768), (1920, 1080)):
            self.resize(width, height)
            for preview, name in ((window.preview, "Program"), (window.source_monitor.preview, "Source")):
                self.assertFalse(preview.header_row.isVisible(), f"{name}: no row above the picture")
                self.assertFalse(preview.info_row.isVisible(), f"{name}: the info line is the wrench menu's")
                self.assertTrue(preview.control_bar.isVisible())
                above = [w for w in visible_leaves(preview) if w.mapTo(preview, QPoint(0, 0)).y()
                         < preview.canvas.mapTo(preview, QPoint(0, 0)).y()]
                self.assertEqual(above, [], f"{name}: nothing above the picture")
                self.assertLess(preview.control_bar.height(), preview.height() / 3, f"{name}: the bar is slim")
                self.assert_bar_is_clean(preview.control_bar, f"{name} at {width}")
            self.assertFalse(window.monitor_tools_row.isVisible(), "The Program monitor's old row is gone")
            self.assertTrue(window.program_title.isVisible())
            self.assertIn("Program", window.program_title.text())
        self.assertTrue(window.preview.control_bar.one_line(), "A wide monitor: one line")
        self.assertLess(window.preview.control_bar.height(), 60, "One slim line")
        source = window.source_monitor
        self.assertTrue(all(button.isVisible() for button in (source.mark_in_button, source.insert_button,
                                                               source.overwrite_button, source.drag_handle)))
        self.assertFalse(source.clear_button.isVisible(), "Clear In / Out is in the wrench menu")
        source.preview.control_bar.resize(260, source.preview.control_bar.heightForWidth(260))
        self.assertFalse(source.preview.control_bar.one_line(), "A narrow monitor: the buttons on a second line")
        self.assert_bar_is_clean(source.preview.control_bar, "Source at 260 px")
        self.resize(1366, 768)

    def test_play_stays_usable_after_the_preview_cache_is_cleared(self):
        # The layout has no "Play Timeline" button: after Clear Preview Cache the monitor's Play was grey until the
        # playhead moved (found by the review of 1 Dec 2026).
        window = self.window
        with patch.dict(window.__dict__, {"_mode_value": "timeline"}), \
                patch.object(window.preview, "timeline_mode", True):
            window.clear_cache()
            self.assertTrue(window.preview.play_button.isEnabled())

    def test_the_program_bar_buttons_are_icons_with_their_keys(self):
        buttons = [button for button in self.window.monitor_buttons.findChildren(QWidget)
                   if button.isVisibleTo(self.window.monitor_buttons)]
        self.assertGreaterEqual(len(buttons), 11)
        for button in buttons:
            self.assertFalse(button.icon().isNull(), button.toolTip())
            self.assertRegex(button.toolTip(), r"\(.+\)\.$", "Each tooltip names its key")

    def test_the_wrench_menus_hold_what_the_rows_held(self):
        window = self.window
        menu = window.preview.build_settings_menu()
        texts = [action.text() for action in menu.actions()]
        for text in ("Playback Quality", "Fast Preview (no clip effects)", "Use Proxies", "Render Preview",
                     "Safe Guides", "Volume"):
            self.assertIn(text, texts)
        self.assertIn(window.loop_action, menu.actions())
        actions = {action.text(): action for action in menu.actions()}
        with patch.object(window, "_quality_changed"):
            actions["Fast Preview (no clip effects)"].trigger()
            self.assertTrue(window.fast_preview.isChecked(), "The menu sets the old box")
            actions["Fast Preview (no clip effects)"].trigger()
            self.assertFalse(window.fast_preview.isChecked())
            quality = actions["Playback Quality"].menu()
            quality.actions()[3].trigger()
            self.assertEqual(window.quality_combo.currentIndex(), 3)
            quality.actions()[0].trigger()
        actions["Safe Guides"].trigger()
        self.assertTrue(window.preview.canvas.show_safe_guides)
        actions["Safe Guides"].trigger()
        volume = {action.text(): action for action in actions["Volume"].menu().actions()}
        volume["50 %"].trigger()
        self.assertEqual(window.preview.volume.value(), 50)
        volume["80 %"].trigger()
        menu.deleteLater()
        source = window.source_monitor.preview.build_settings_menu()
        self.assertEqual([a.text() for a in source.actions()][:2], ["Clear In and Out", "Type In and Out..."])
        source.deleteLater()

    # ----- the Media Bin
    def test_the_media_bin_is_a_search_a_few_icons_and_a_right_click_menu(self):
        window = self.window
        self.assertFalse(window.media_buttons.isVisible(), "The eight buttons under the bin are gone")
        for button in (window.add_button, window.relink_button, window.insert_button, window.overwrite_button):
            self.assertFalse(button.isVisible())
        for widget in (window.media_search, window.import_button, window.new_bin_button):
            self.assertTrue(widget.isVisible())
        self.assertFalse(window.import_button.icon().isNull())
        window._media_context_menu(window.media_table.mapToGlobal(QPoint(10, 10)))
        menu = window._context_menu
        texts = [action.text().split("\t")[0] for action in menu.actions() if not action.isSeparator()]
        for text in ("Open in Source Monitor", "Add to Timeline", "Insert at Playhead", "Overwrite at Playhead",
                     "Rename...", "Label...", "Move to Bin...", "Relink...", "Transcript...", "Import Media..."):
            self.assertIn(text, texts)
        menu.close()

    def test_the_media_menu_runs_the_old_buttons_methods(self):
        window = self.window
        window._selected_source = window.editor.project.sources[0].id
        with patch.object(window, "add_selected_media") as add, patch.object(window, "move_selected_to_bin") as move:
            window._media_context_menu(QPoint(0, 0))
            actions = {a.text().split("\t")[0]: a for a in window._context_menu.actions()}
            actions["Add to Timeline"].trigger()
            actions["Move to Bin..."].trigger()
            window._context_menu.close()
        add.assert_called_once_with()
        move.assert_called_once_with()

    # ----- the timeline
    def test_the_timeline_has_a_tool_strip_and_a_slim_header(self):
        window = self.window
        self.assertFalse(window.timeline_rows.isVisible(), "+ Track, In / Out, Render and Split rows are gone")
        strip = window.tool_strip
        self.assertTrue(strip.isVisible())
        self.assertEqual([button.toolTip().split(":")[0] for button in strip.buttons], TOOLS, "Premiere's order")
        self.assertTrue(all(not button.icon().isNull() for button in strip.buttons))
        self.assertTrue(window.playhead_edit.isVisible(), "The playhead's timecode above the tracks")
        self.assertTrue(window.zoom_slider.isVisible())
        self.assertLess(window.playhead_edit.mapTo(window.timeline_panel, QPoint(0, 0)).y(),
                        window.timeline.mapTo(window.timeline_panel, QPoint(0, 0)).y())
        self.assertLess(strip.mapTo(window.timeline_panel, QPoint(0, 0)).x(),
                        window.timeline.mapTo(window.timeline_panel, QPoint(0, 0)).x(), "The strip is left")
        strip.resize(strip.width(), 70)  # A short panel: more columns, every tool still there.
        self.assertGreater(strip.columns(), 1)
        self.assertLessEqual(max(button.geometry().bottom() for button in strip.buttons), 70)
        self.settle()

    def test_snapping_is_an_icon_a_menu_item_and_the_s_key(self):
        window = self.window
        self.assertEqual(window.snap_action.shortcut(), QKeySequence("S"))
        window.snap_button.click()
        self.assertFalse(window.snap_box.isChecked() or window.snap_action.isChecked() or window.timeline._snapping)
        window.snap_action.trigger()
        self.assertTrue(window.snap_box.isChecked() and window.snap_button.isChecked() and window.timeline._snapping)

    def test_the_old_rows_actions_are_in_the_menus(self):
        window = self.window
        sequence = next(menu for menu in window.menuBar().findChildren(type(window.window_menu))
                        if menu.title() == "Sequence")
        for action in (window.render_preview_action, window.add_video_track_action, window.add_audio_track_action,
                       window.type_range_action, window.snap_action, window._range_actions["Render Selected Range"],
                       window._range_actions["Mark Timeline In"], window.loop_action):
            self.assertIn(action, sequence.actions(), action.text())
        tracks = len(window.editor.project.tracks)
        window.add_video_track_action.trigger()
        self.assertEqual(len(window.editor.project.tracks), tracks + 1)
        window.editor.undo()
        window._refresh()
        window._timeline_context_menu("", QPoint(0, 0))  # The empty timeline's right-click menu.
        actions = window._context_menu.actions()
        for action in (window.type_range_action, window.render_preview_action, window.add_video_track_action,
                       window.add_audio_track_action, window._range_actions["Render Selected Range"]):
            self.assertIn(action, actions, action.text())
        window._context_menu.close()
        window._timeline_context_menu(self.refs["v1a"], QPoint(0, 0))  # A clip's right-click menu.
        self.assertIn(window.move_earlier_action, window._context_menu.actions())
        window._context_menu.close()

    # ----- the panels
    def test_no_leftover_tab_bars_and_each_panel_named_once(self):
        window = self.window
        for width, height in ((1366, 768), (1920, 1080), (1366, 768)):
            self.resize(width, height)
            groups = set()
            for key, dock in window.workspaces.docks.items():
                if dock.isHidden():
                    continue
                stacked = [other for other in window.tabifiedDockWidgets(dock) if not other.isHidden()]
                if stacked:
                    groups.add(frozenset([dock.windowTitle(), *(other.windowTitle() for other in stacked)]))
                    title = dock.titleBarWidget()
                    self.assertIsNotNone(title, f"{key}: its tab names it; no second title strip")
                    self.assertLessEqual(title.height(), 1, key)
                else:
                    self.assertIsNone(dock.titleBarWidget(), f"{key} alone keeps its title strip")
            for bar in window.findChildren(QTabBar):
                if bar.parent() is window and bar.isVisible():
                    tabs = frozenset(bar.tabText(index) for index in range(bar.count()))
                    self.assertIn(tabs, groups, f"A leftover tab bar {sorted(tabs)} at {width} px")


if __name__ == "__main__":
    unittest.main()
