"""Shortcut scope, user presets, and workspace persistence regressions."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QLineEdit, QMainWindow, QSpinBox, QSplitter, QTextEdit,
    QToolBar, QVBoxLayout, QWidget,
)

from commands import CommandManager
from workspace_settings import WorkspaceSettings


class CommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cutroom_commands_")
        self.root = Path(self.temp.name)
        self.window = QMainWindow()
        central = QWidget()
        layout = QVBoxLayout(central)
        self.timeline = QWidget()
        self.timeline.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.timeline.setMinimumSize(200, 100)
        self.line = QLineEdit()
        self.spin = QSpinBox()
        self.text = QTextEdit()
        for widget in (self.timeline, self.line, self.spin, self.text):
            layout.addWidget(widget)
        self.window.setCentralWidget(central)
        self.triggered = []
        self.manager = CommandManager(self.window, self.timeline, self.root / "shortcuts.json")
        self.delete = self._register("delete", "Delete", "timeline")
        self.split = self._register("split", "Ctrl+B", "timeline")
        self.forward = self._register("forward", "L", "timeline")
        self.save = self._register("save", "Ctrl+S", "global")
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def _register(self, command_id, shortcut, scope):
        action = QAction(command_id, self.window)
        action.setShortcut(shortcut)
        action.triggered.connect(lambda _checked=False: self.triggered.append(command_id))
        self.window.addAction(action)
        self.manager.register(command_id, action, scope)
        return action

    def _focus(self, widget):
        widget.setFocus()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), widget)

    def test_timeline_keys_require_panel_focus_and_honor_action_enablement(self):
        self._focus(self.timeline)
        QTest.keyClick(self.timeline, Qt.Key.Key_Delete)
        QTest.keyClick(self.timeline, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(self.timeline, Qt.Key.Key_L)
        self.assertEqual(self.triggered, ["delete", "split", "forward"])
        self.delete.setEnabled(False)
        QTest.keyClick(self.timeline, Qt.Key.Key_Delete)
        self.assertEqual(self.triggered, ["delete", "split", "forward"])
        self._focus(self.line)
        QTest.keyClick(self.line, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.triggered[-1], "save")

    def test_typing_delete_and_modifier_keys_never_edit_timeline(self):
        for widget in (self.line, self.spin, self.text):
            self._focus(widget)
            QTest.keyClick(widget, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(widget, Qt.Key.Key_Delete)
            QTest.keyClick(widget, Qt.Key.Key_L)
        self.assertEqual(self.triggered, [])
        self.line.clear()
        self._focus(self.line)
        QTest.keyClicks(self.line, "local")
        self.assertEqual(self.line.text(), "local")
        self.assertEqual(self.triggered, [])

    def test_conflicts_include_multichord_prefix_and_fail_atomically(self):
        before = self.manager.shortcut("delete")
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.manager.set_shortcut("delete", "Ctrl+S")
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.manager.set_shortcut("delete", "Ctrl+S, Ctrl+A")
        self.assertEqual(self.manager.shortcut("delete"), before)
        with self.assertRaises(ValueError):
            self.manager.set_shortcut("delete", "not a real shortcut")
        self.manager.set_shortcut("delete", "Ctrl+Alt+D")
        self.assertEqual(self.delete.shortcut().toString(), "Ctrl+Alt+D")

    def test_preset_roundtrip_reset_and_new_manager_restart(self):
        self.manager.set_shortcut("split", "Ctrl+Alt+B")
        self.manager.save()
        before = (self.root / "shortcuts.json").read_bytes()
        self.manager.reset_defaults()
        self.assertEqual(self.manager.shortcut("split"), "Ctrl+B")
        self.assertTrue(self.manager.load())
        self.assertEqual(self.manager.shortcut("split"), "Ctrl+Alt+B")
        second_window = QMainWindow()
        second_timeline = QWidget(second_window)
        second_manager = CommandManager(second_window, second_timeline, self.root / "shortcuts.json")
        action = QAction("split", second_window)
        action.setShortcut("Ctrl+B")
        second_manager.register("split", action, "timeline")
        self.assertTrue(second_manager.load())
        self.assertEqual(second_manager.shortcut("split"), "Ctrl+Alt+B")
        self.assertEqual((self.root / "shortcuts.json").read_bytes(), before)
        second_window.deleteLater()
        self.app.processEvents()

    def test_malformed_or_conflicting_presets_preserve_current_bindings(self):
        path = self.root / "invalid.json"
        for data in ({"format": "other"}, {"format": "cutroom-local-shortcuts", "schema_version": 1,
                       "bindings": {"delete": "Ctrl+S", "save": "Ctrl+S"}}):
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.manager.load(path)
            self.assertEqual(self.manager.shortcut("delete"), "Del")
            self.assertEqual(self.manager.shortcut("save"), "Ctrl+S")
        path.write_text('{"format":', encoding="utf-8")
        with self.assertRaises(ValueError):
            self.manager.load(path)
        self.assertFalse(self.manager.load(self.root / "absent.json"))

    def test_workspace_roundtrip_and_bad_state_is_ignored(self):
        splitter = QSplitter()
        splitter.setObjectName("media-preview")
        splitter.addWidget(QWidget())
        splitter.addWidget(QWidget())
        self.window.setCentralWidget(splitter)
        toolbar = QToolBar("Project", self.window)
        toolbar.setObjectName("project-toolbar")
        self.window.addToolBar(toolbar)
        self.window.resize(900, 650)
        splitter.setSizes([250, 650])
        self.app.processEvents()
        settings = WorkspaceSettings(self.root / "workspace.json")
        settings.save(self.window, [splitter])
        state = bytes(splitter.saveState())
        splitter.setSizes([600, 100])
        self.assertTrue(settings.restore(self.window, [splitter]))
        self.assertEqual(bytes(splitter.saveState()), state)
        (self.root / "workspace.json").write_text('{"format":"bad"}', encoding="utf-8")
        self.assertFalse(settings.restore(self.window, [splitter]))


if __name__ == "__main__":
    unittest.main()
