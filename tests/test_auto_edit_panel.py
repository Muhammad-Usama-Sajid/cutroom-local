"""The Auto Edit panel grouped by the job (plan v2 B7, section 6.6): folding groups that remember their state, the
buttons' words from ui_command_catalog, an EmptyState while no clip is selected, Make's buttons reaching the
window's methods through the parent chain, Daily Short as a Complete Edit for that goal, and the primary button
visible without scrolling at the size a docked panel has on a 1366 x 768 screen."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

import auto_edit_panel
import ui_kit
from auto_edit_panel import AutoEditPanel, CATALOG_IDS, GROUPS, WINDOW_ACTIONS, catalog_tip
from ui_command_catalog import UI_COMMANDS


class AutoEditPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def panel(self, memory=None) -> AutoEditPanel:
        panel = AutoEditPanel(memory=memory or ui_kit.PanelMemory())
        self.addCleanup(panel.deleteLater)
        return panel

    def test_the_groups_follow_the_job_and_every_button_has_its_catalog_words(self):
        panel = self.panel()
        self.assertEqual(list(panel.groups), ["plan", "clean", "make", "captions", "shorts", "sound", "setup"])
        titles = [group.title for group in panel.groups.values()]
        self.assertEqual(titles[:3], ["Plan with AI", "Clean a talk", "Make"])
        self.assertEqual(titles[-1], "Settings and setup")
        self.assertEqual(set(panel.buttons), set(WINDOW_ACTIONS), "The window's dispatch keys are unchanged")
        for key in ("find_shorts", "assemble_from_script", "daily_short", "settings", "local", "watch", "resume",
                    "queue", "learned", "rules", "complete"):
            self.assertIn(key, panel.plan_buttons, key)
        for key, command_id in CATALOG_IDS.items():
            self.assertIn(command_id, UI_COMMANDS, f"{key}: every button is a catalogued menu command")
            button = panel.buttons.get(key) or panel.plan_buttons[key]
            self.assertEqual(button.toolTip(), catalog_tip(command_id), key)
            self.assertTrue(button.toolTip().startswith(UI_COMMANDS[command_id][0]), key)
        self.assertEqual(panel.plan_buttons["learned"].text(), "Vidu Panel...")
        self.assertIs(panel.complete_button.property("primary"), True)
        for _key, _title, caption, actions in GROUPS:
            self.assertTrue(caption.endswith("."), caption)
            self.assertTrue(actions)

    def test_the_groups_remember_whether_they_are_open(self):
        memory = ui_kit.PanelMemory()
        first = self.panel(memory)
        self.assertTrue(all(group.is_open() for group in first.groups.values()), "Open the first time")
        first.groups["sound"].header.click()
        self.assertFalse(first.groups["sound"].is_open())
        self.assertFalse(first.groups["sound"].body.isVisibleTo(first))
        self.assertEqual(memory.get("auto_edit.sound"), False)
        second = self.panel(memory)
        self.assertFalse(second.groups["sound"].is_open(), "The same memory: still folded")
        self.assertTrue(second.groups["plan"].is_open())
        with tempfile.TemporaryDirectory(prefix="cutroom_panel_memory_") as folder:
            path = Path(folder) / "panels.json"
            memory.attach(path)
            self.assertTrue(path.is_file(), "Attached: the state is written at once")
            third = self.panel(ui_kit.PanelMemory(path))
            self.assertFalse(third.groups["sound"].is_open(), "Read back from the file in a new session")
            third.groups["sound"].set_open(True)
            self.assertTrue(ui_kit.PanelMemory(path).get("auto_edit.sound"))

    def test_the_shared_memory_attaches_to_the_windows_data_folder_at_the_first_show(self):
        memory = ui_kit.PanelMemory()
        with tempfile.TemporaryDirectory(prefix="cutroom_panel_memory_") as folder:
            host = QWidget()
            host.data_dir = Path(folder)
            panel = AutoEditPanel(memory=memory)
            QVBoxLayout(host).addWidget(panel)
            host.show()
            self.app.processEvents()
            try:
                self.assertEqual(memory.path, Path(folder) / "panels.json")
                panel.groups["captions"].header.click()
                self.assertFalse(ui_kit.PanelMemory(memory.path).get("auto_edit.captions"))
            finally:
                host.close()
                host.deleteLater()
                self.app.processEvents()

    def test_an_empty_state_shows_while_no_clip_is_selected(self):
        panel = self.panel()
        self.assertEqual(set(panel.empty_states), {"clean", "captions", "shorts", "sound"},
                         "Only the groups with a clip tool")
        panel.set_clip_selected(False)
        for empty in panel.empty_states.values():
            self.assertTrue(empty.isVisibleTo(panel))
            self.assertEqual(empty.text(), auto_edit_panel.NO_CLIP)
            self.assertFalse(empty.button.isVisibleTo(panel), "Nothing to press: the timeline is the place")
        self.assertTrue(all(button.isEnabled() for button in panel.clip_buttons),
                        "The tools stay usable; their dialogs say what they need")
        panel.set_clip_selected(True)
        self.assertFalse(any(empty.isVisibleTo(panel) for empty in panel.empty_states.values()))

    def test_the_timeline_selection_drives_the_empty_state_when_the_panel_shows(self):
        from PySide6.QtCore import QObject, Signal

        class Timeline(QObject):
            selectionChanged = Signal(str)
            selected_clip_id = ""
        host = QWidget()
        host.timeline = Timeline()
        panel = AutoEditPanel(memory=ui_kit.PanelMemory())
        QVBoxLayout(host).addWidget(panel)
        host.show()
        self.app.processEvents()
        try:
            self.assertTrue(panel.empty_states["clean"].isVisibleTo(panel), "Nothing selected at the first show")
            host.timeline.selectionChanged.emit("clip-1")
            self.assertFalse(panel.empty_states["clean"].isVisibleTo(panel))
            host.timeline.selectionChanged.emit("")
            self.assertTrue(panel.empty_states["clean"].isVisibleTo(panel))
        finally:
            host.close()
            host.deleteLater()
            self.app.processEvents()

    def test_make_and_resume_reach_the_window_through_the_parent_chain(self):
        calls = []

        class Controller:
            def resume_complete_edit(self):
                calls.append("resume")
        host = QWidget()
        host.find_shorts = lambda: calls.append("find_shorts")
        host.assemble_from_script = lambda: calls.append("assemble_from_script")
        host.auto_edit = Controller()
        panel = AutoEditPanel(memory=ui_kit.PanelMemory())
        QVBoxLayout(host).addWidget(panel)
        self.addCleanup(host.deleteLater)
        panel.plan_buttons["find_shorts"].click()
        panel.plan_buttons["assemble_from_script"].click()
        panel.plan_buttons["resume"].click()
        self.assertEqual(calls, ["find_shorts", "assemble_from_script", "resume"])
        alone = self.panel()
        self.assertFalse(alone._call_window("find_shorts"), "No window: nothing happens, no error")

    def test_daily_short_is_a_complete_edit_for_that_goal_and_the_signals_keep_their_keys(self):
        panel = self.panel()
        completed, actions, plain = [], [], []
        panel.completeRequested.connect(completed.append)
        panel.actionRequested.connect(actions.append)
        for name in ("rulesRequested", "modelSettingsRequested", "localSetupRequested", "watchRequested",
                     "queueRequested", "learnedRequested"):
            getattr(panel, name).connect(lambda name=name: plain.append(name))
        panel.plan_buttons["daily_short"].click()
        self.assertEqual(completed, ["daily_short"])
        self.assertEqual(panel.goal.currentData(), "daily_short", "The goal box shows what runs")
        panel.goal.setCurrentIndex(panel.goal.findData("clean_talk"))
        panel.complete_button.click()
        self.assertEqual(completed, ["daily_short", "clean_talk"])
        for key in sorted(WINDOW_ACTIONS):
            panel.buttons[key].click()
        self.assertEqual(actions, sorted(WINDOW_ACTIONS))
        for key in ("rules", "settings", "local", "watch", "queue", "learned"):
            panel.plan_buttons[key].click()
        self.assertEqual(plain, ["rulesRequested", "modelSettingsRequested", "localSetupRequested",
                                 "watchRequested", "queueRequested", "learnedRequested"])
        panel.set_queue_count(2)
        self.assertEqual(panel.queue_button.text(), "Review Queue (2)")
        panel.set_inbox_count(1)
        self.assertEqual(panel.plan_buttons["learned"].text(), "Vidu Panel (1)...")

    def test_the_primary_button_is_visible_without_scrolling_in_a_dock_on_a_1366_by_768_screen(self):
        """A docked panel on the right of a 1366 x 768 window has about 380 x 520 px for its contents."""
        panel = self.panel()
        panel.resize(380, 520)
        panel.show()
        self.app.processEvents()
        viewport = panel.scroll.viewport()
        self.assertEqual(panel.scroll.verticalScrollBar().value(), 0)
        button = panel.complete_button
        self.assertTrue(button.isVisible())
        top_left = button.mapTo(viewport, button.rect().topLeft())
        shown = QRect(top_left, button.size())
        self.assertTrue(viewport.rect().contains(shown), f"Complete Edit at {shown} in {viewport.rect()}")
        # No two controls of a flow row cover each other (the numbered steps and the tool rows wrap instead), and
        # no row is wider than the panel.
        buttons = list(dict.fromkeys([*panel.buttons.values(), *panel.plan_buttons.values()]))
        rects = [QRect(button.mapTo(viewport, button.rect().topLeft()), button.size()) for button in buttons]
        for index, first in enumerate(rects):
            self.assertLessEqual(first.right(), viewport.width(), (buttons[index].text(), first))
            for second in rects[index + 1:]:
                self.assertFalse(first.intersects(second), (buttons[index].text(), first, second))
        self.assertFalse(panel.scroll.horizontalScrollBar().isVisible(), "Nothing to scroll sideways")
        self.assertLessEqual(panel.minimumSizeHint().width(), 400)


if __name__ == "__main__":
    unittest.main()
