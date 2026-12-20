"""The panels on a 1366 x 768 laptop screen (plan v2 B7, section 6.6): in the real window at that size the Auto
Edit panel's primary button (Complete Edit) and the Learn panel's first group ("Learn a style") are visible without
scrolling, nothing in their rows overlaps, and the folded state of a group is kept in the data folder's panels.json
(the shared ui_kit.PanelMemory, attached when a panel first shows)."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

import ui_kit
from main_window import MainWindow

LAPTOP = (1366, 768)


def shown_rect(widget, inside) -> QRect:
    return QRect(widget.mapTo(inside, widget.rect().topLeft()), widget.size())


class PanelsAt1366Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_panels_1366_")
        self.root = Path(self.temporary.name)
        memory = ui_kit.panel_memory()
        self.memory_was = (memory.path, dict(memory.values), set(memory._changed))
        memory.path = None                         # Each window attaches its own data folder.
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(*LAPTOP)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        window = self.window
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()
        memory = ui_kit.panel_memory()
        memory.path, values, changed = self.memory_was
        memory.values.clear()
        memory.values.update(values)
        memory._changed = changed
        self.temporary.cleanup()

    def test_complete_edit_is_visible_without_scrolling_in_the_auto_edit_workspace(self):
        """Vidu and Auto Edit are one panel (the owner, 17 Nov 2026): in the Auto Edit workspace on the laptop the
        Vidu chat's box and Send - the one way to start a Complete Edit - show without scrolling, and Auto Edit's
        tools (its Tools tab) neither overlap nor run off the side."""
        window = self.window
        window.workspaces.switch("Auto Edit")
        window.vidu.show("tools")
        self.app.processEvents()
        vidu = window.vidu.panel
        self.assertLessEqual(window.width(), LAPTOP[0])
        self.assertLessEqual(window.height(), LAPTOP[1])
        viewport = vidu.scroll.viewport()
        self.assertEqual(vidu.scroll.verticalScrollBar().value(), 0, "Not scrolled")
        for widget in (vidu.chat.input, vidu.chat.send_button):
            self.assertTrue(widget.isVisible())
            shown = shown_rect(widget, viewport)
            self.assertTrue(viewport.rect().contains(shown), f"{widget.objectName() or widget} at {shown}")
        self.assertFalse(vidu.scroll.horizontalScrollBar().isVisible(), "Nothing to scroll sideways")
        panel = window.auto_edit_panel
        self.assertIs(vidu.tools, panel)
        self.assertFalse(panel.groups["plan"].isVisible(), "The chat starts an edit: no second way")
        tools_view = panel.scroll.viewport()
        self.assertFalse(panel.scroll.horizontalScrollBar().isVisible(), "Nothing to scroll sideways")
        buttons = [button for button in dict.fromkeys([*panel.buttons.values(), *panel.plan_buttons.values()])
                   if button.isVisibleTo(panel)]
        rects = [shown_rect(button, tools_view) for button in buttons]
        for index, first in enumerate(rects):
            self.assertLessEqual(first.right(), tools_view.width(), (buttons[index].text(), first))
            for second in rects[index + 1:]:
                self.assertFalse(first.intersects(second), (buttons[index].text(), first, second))
        # The shared memory now writes to this window's data folder.
        panel.groups["sound"].header.click()
        self.app.processEvents()
        remembered = json.loads((self.root / "appdata" / "panels.json").read_text(encoding="utf-8"))
        self.assertIs(remembered["auto_edit.sound"], False)

    def test_learn_a_style_is_visible_without_scrolling_in_the_learn_workspace(self):
        window = self.window
        window.workspaces.switch("Learn")
        self.app.processEvents()
        panel = window.learn_panel
        self.app.processEvents()
        learn = panel.groups["learn"]
        self.assertTrue(learn.isVisible())
        self.assertTrue(learn.body.isVisible())
        group_rect = shown_rect(learn, panel)
        self.assertTrue(panel.rect().contains(group_rect), f"Learn a style at {group_rect} in {panel.rect()}")
        buttons = [panel.references_button, panel.video_button, panel.timeline_button, panel.folder_button]
        rects = [shown_rect(button, panel) for button in buttons]
        for index, first in enumerate(rects):
            self.assertTrue(panel.rect().contains(first), (buttons[index].text(), first))
            for second in rects[index + 1:]:
                self.assertFalse(first.intersects(second), (buttons[index].text(), first, second))
        self.assertTrue(panel.empty_hint.isVisible(), "No styles yet: the empty state and its one button")


if __name__ == "__main__":
    unittest.main()
