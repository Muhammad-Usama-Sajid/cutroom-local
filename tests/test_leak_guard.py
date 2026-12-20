"""The leak guard (tests/_leak_guard.py) names what a test module leaves behind, in the two kinds it reports.

The cases are the ones that broke the full suite on 13 November: a copy of Qt's exec put back by hand on a dialog
class, a QInputDialog helper put back from getattr instead of the class's own dictionary, an environment variable,
a sys.path entry, a Mock in sys.modules; and the Editor settings a window leaves (reported only on request)."""

import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QInputDialog

from tests import _leak_guard as guard


class Shadowed(QDialog):
    """Stands for one of Cutroom's dialogs (the guard leaves a test file's own classes alone)."""
    __module__ = "cutroom_dialog_stand_in"


class LeakGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_nothing_changed_reports_nothing(self):
        self.assertEqual(guard.leaks(guard.snapshot(), guard.snapshot(), app_state=True), [])

    def test_a_copy_of_qts_exec_left_on_a_dialog_class_is_named(self):
        before = guard.snapshot()
        Shadowed.exec = QDialog.exec  # What tests/test_connections_panel left behind before b257efc.
        try:
            found = guard.leaks(before, guard.snapshot())
        finally:
            del Shadowed.exec
        self.assertIn("cutroom_dialog_stand_in.Shadowed.exec is a copy of QDialog.exec "
                      "(put back by hand from the parent class)", found)
        self.assertEqual(guard.leaks(before, guard.snapshot()), [], "Deleting it is a clean restore")

    def test_a_stand_in_function_from_a_test_is_named(self):
        before = guard.snapshot()
        Shadowed.exec = lambda dialog: 0
        try:
            found = guard.leaks(before, guard.snapshot())
        finally:
            del Shadowed.exec
        # `unittest discover -s tests` imports this module as "test_leak_guard", `-m unittest tests.x` as
        # "tests.test_leak_guard" (suite run 12 failed on the first): either name is this test's own.
        self.assertTrue(any(line.endswith(("is a function from tests.test_leak_guard",
                                           "is a function from test_leak_guard")) and "Shadowed.exec" in line
                            for line in found), found)

    def test_a_qt_helper_put_back_from_getattr_is_named_and_from_the_dictionary_is_not(self):
        stored = vars(QInputDialog)["getItem"]
        before = guard.snapshot()
        original = QInputDialog.getItem  # Not the object the class stores.
        QInputDialog.getItem = staticmethod(lambda *a, **k: ("x", True))
        QInputDialog.getItem = original
        try:
            found = guard.leaks(before, guard.snapshot())
        finally:
            QInputDialog.getItem = stored
        self.assertTrue(any(line.startswith("PySide6.QtWidgets.QInputDialog.getItem changed") for line in found), found)
        self.assertEqual(guard.leaks(before, guard.snapshot()), [])

    def test_environment_path_and_fake_modules_are_named(self):
        before = guard.snapshot()
        with mock.patch.dict(os.environ, {"CUTROOM_LEAK_GUARD_PROBE": "1"}), \
                mock.patch.object(sys, "path", [*sys.path, "C:/nowhere"]), \
                mock.patch.dict(sys.modules, {"leak_guard_fake": mock.Mock()}):
            found = guard.leaks(before, guard.snapshot())
        self.assertIn("os.environ['CUTROOM_LEAK_GUARD_PROBE'] was added ('1')", found)
        self.assertIn("sys.path changed (added ['C:/nowhere'], removed [])", found)
        self.assertIn("sys.modules['leak_guard_fake'] is a Mock", found)
        self.assertEqual(guard.leaks(before, guard.snapshot()), [], "mock.patch puts everything back")

    def test_editor_settings_from_a_window_are_app_state_listed_only_on_request(self):
        import main_window
        from project import Editor
        window = type("StandInWindow", (), {})()  # What an open MainWindow does: it holds the setting.
        before = guard.snapshot()
        main_window.hold_default(window, Editor, "content_gate", staticmethod(print))
        try:
            after = guard.snapshot()
            found, listed = guard.leaks(before, after), guard.leaks(before, after, app_state=True)
        finally:
            main_window.release_defaults(window)
        self.assertEqual(found, [], "A window's own setting is not a test's leak")
        self.assertTrue(any(line.startswith("app state: project.Editor.content_gate changed") for line in listed))
        self.assertEqual(guard.leaks(before, guard.snapshot(), app_state=True), [], "Closing puts it back")

    def test_an_editor_setting_no_window_holds_is_a_test_leak(self):
        """test_content_policy ran cutroom_cli.main (headless.configure) and left its template library on the Editor
        class: later modules' editors had it (suite of 15 Nov 2026). No open window holds it, so a test left it."""
        import headless
        from project import Editor
        before = guard.snapshot()
        saved = headless.snapshot()
        Editor.template_store = object()  # As headless.configure sets it.
        try:
            found = guard.leaks(before, guard.snapshot())
        finally:
            headless.restore(saved)
        self.assertTrue(any(line.startswith("project.Editor.template_store changed") and "no open window" in line
                            for line in found), found)
        self.assertEqual(guard.leaks(before, guard.snapshot()), [], "headless.restore puts it back")

    def test_a_mock_left_on_a_cutroom_class_is_named(self):
        from project import Editor
        before = guard.snapshot()
        with mock.patch.object(Editor, "undo"):
            found = guard.leaks(before, guard.snapshot())
        self.assertTrue(any(line.startswith("project.Editor.undo changed") for line in found), found)
        self.assertTrue(any(line == "project.Editor.undo is a Mock" for line in found), found)


if __name__ == "__main__":
    unittest.main()
