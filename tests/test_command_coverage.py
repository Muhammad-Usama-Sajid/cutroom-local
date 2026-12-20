"""Coverage of the command layer (owner: "a coverage test fails the build if any menu item, button, shortcut or
extension action is not a registered command, or if a command is missing these fields").

Every menu action (shortcuts live on menu actions) is either registered with the shortcut manager or carries a
command id (panel toggles, the extensions menu), every id is documented in ui_command_catalog (description, "use
when", test example), the catalog has no stale entries, and every Editor change is a registered project command
(tests/test_command_roundtrip.py checks the project commands' fields and examples)."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from ui_command_catalog import UI_COMMANDS, describe


def menu_actions(menu_bar):
    def walk(menu):
        for action in menu.actions():
            if action.isSeparator():
                continue
            if action.menu():
                yield from walk(action.menu())
            else:
                yield action
    for top in menu_bar.actions():
        if top.menu():
            yield from walk(top.menu())


class CommandCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-coverage-")
        from main_window import MainWindow
        cls.window = MainWindow(data_dir=Path(cls.temporary.name) / "data", offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        cls.window.editor.mark_saved()
        cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.temporary.cleanup()

    def command_id(self, action):
        registered = {command.action: command.id for command in self.window.commands.commands}
        return registered.get(action) or action.property("cutroom_command")

    def test_every_menu_action_is_a_documented_command(self):
        missing, undocumented = [], []
        for action in menu_actions(self.window.menuBar()):
            command_id = self.command_id(action)
            if not command_id:
                missing.append(action.text())
            elif not command_id.startswith("extension:") and command_id not in UI_COMMANDS:
                undocumented.append(command_id)
        self.assertEqual(missing, [], "Menu actions that are not registered commands")
        self.assertEqual(undocumented, [], "Registered commands without a description and use-when line")

    def test_the_catalog_has_no_stale_entries_and_every_entry_is_complete(self):
        live = {self.command_id(action) for action in menu_actions(self.window.menuBar())}
        live |= {command.id for command in self.window.commands.commands}
        self.assertEqual(sorted(set(UI_COMMANDS) - live), [], "Documented commands that no longer exist")
        for command_id in UI_COMMANDS:
            entry = describe(command_id)
            with self.subTest(command=command_id):
                self.assertGreater(len(entry["description"]), 8)
                self.assertGreater(len(entry["use_when"]), 5)
                self.assertEqual(entry["example"]["expect"], "no-crash")

    def test_every_shortcut_belongs_to_a_registered_command(self):
        registered = {command.action for command in self.window.commands.commands}
        for action in menu_actions(self.window.menuBar()):
            if not action.shortcut().isEmpty() and not (action.property("cutroom_command") or "").startswith("extension:"):
                self.assertIn(action, registered, f"{action.text()} has a shortcut but is not registered")


if __name__ == "__main__":
    unittest.main()
