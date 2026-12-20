"""A window's settings belong to its own Editor, not to the Editor class (found by tests/_leak_guard.py, 14 Nov).

Before, a MainWindow set its data folder's content gate, template / effect package / nasheed / skill libraries and
the sound envelope reader on the Editor CLASS, pointed ai_local and the cache folders at its data folder, and left
the command journal's id makers wrapped - and kept all of it after it closed. A second window, a headless job, the
MCP server or the next test module in the same process then ran with the first window's libraries and folders.

Now each window gives the settings to its own editor (instance attributes), sets the class and module values only as
the process default while it is open, and puts back what was there before it when it closes (or the values of the
window opened later that is still open)."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ai_local
import command_journal
import effects
import main_window
import media_engine
import project
from project import Editor, Project
import speech_map
import subject_isolation
import watch_pass

MISSING = object()
FOLDERS = ((ai_local, "_FOLDER"), (media_engine, "RASTER_CACHE_DIR"), (speech_map, "CACHE_DIR"),
           (watch_pass, "DATA_DIR"), (subject_isolation, "MASK_DIR"))


def class_settings() -> dict:
    return {name: Editor.__dict__.get(name, MISSING) for name in main_window.EDITOR_SETTINGS}


def module_state() -> dict:
    return {(module.__name__, name): getattr(module, name) for module, name in FOLDERS} | {
        "new_id": project.new_id, "uuid4": effects.uuid4, "ids installed": command_journal._IDS_INSTALLED}


class WindowStateIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-window-state-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.classes_before = class_settings()
        self.modules_before = module_state()

    def window(self, name: str):
        window = main_window.MainWindow(data_dir=self.root / name, offer_recovery=False)
        self.addCleanup(self.close, window)
        return window

    def close(self, window) -> None:
        if getattr(window, "_closed_by_test", False):
            return
        window._closed_by_test = True
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def assert_uses(self, window, folder: Path) -> None:
        """``window``'s editor has the libraries and the gate of ``folder``."""
        editor = window.editor
        self.assertEqual(editor.template_store.root, folder / "templates")
        self.assertEqual(editor.effect_package_store.folder, folder / "effect_packages")
        self.assertEqual(editor.nasheed_library.root, folder / "nasheeds")
        self.assertEqual(editor.skill_store.root, folder / "skills")
        self.assertEqual(editor.content_gate, window.content_policy.gate)
        self.assertIsNotNone(editor.audio_envelope_reader)
        for name in main_window.EDITOR_SETTINGS:
            self.assertIn(name, vars(editor), f"{name} is the editor's own")

    def assert_nothing_left(self) -> None:
        self.assertEqual(class_settings(), self.classes_before, "The Editor class carries no window's settings")
        self.assertEqual(module_state(), self.modules_before,
                         "ai_local, the cache folders and the id makers are as before the window")

    def test_a_closed_window_leaves_nothing_and_the_next_window_uses_its_own_data_folder(self):
        first = self.window("x")
        x = self.root / "x"
        self.assert_uses(first, x)
        self.assertEqual(ai_local._FOLDER, x / "ai")
        self.assertEqual(media_engine.RASTER_CACHE_DIR, x / "cache" / "rasters")
        self.assertIs(Editor.template_store, first.editor.template_store, "Editors made without it find it too")
        self.assertIs(project.new_id, command_journal._new_id, "The journal records the ids a command makes")
        self.close(first)
        self.assert_nothing_left()
        for name in main_window.EDITOR_SETTINGS:
            self.assertNotIn(name, vars(first.editor), f"The closed window's editor keeps no {name}")

        headless = Editor(Project.new("Headless"))  # A headless job after the window: the defaults, nothing of X.
        for name in ("content_gate", "template_store", "effect_package_store", "nasheed_library", "skill_store"):
            expected = self.classes_before[name]
            expected = expected.__func__ if isinstance(expected, staticmethod) else expected
            self.assertEqual(getattr(headless, name, MISSING), expected, name)
            if expected is None:
                self.assertIsNone(getattr(headless, name))

        second = self.window("y")
        y = self.root / "y"
        self.assert_uses(second, y)
        self.assertEqual(ai_local._FOLDER, y / "ai")
        self.assertEqual(speech_map.CACHE_DIR, y / "cache" / "speech")
        self.close(second)
        self.assert_nothing_left()

    def test_two_open_windows_keep_their_own_and_close_in_any_order(self):
        x, y = self.root / "x", self.root / "y"
        first, second = self.window("x"), self.window("y")
        self.assert_uses(first, x)
        self.assert_uses(second, y)
        self.assertIs(Editor.skill_store, second.editor.skill_store, "The latest window is the process default")
        self.close(first)
        self.assertIs(Editor.skill_store, second.editor.skill_store, "Closing the first keeps the second's")
        self.assertEqual(ai_local._FOLDER, y / "ai")
        self.assert_uses(second, y)
        self.close(second)
        self.assert_nothing_left()

        first, second = self.window("x"), self.window("y")
        self.close(second)
        self.assertIs(Editor.template_store, first.editor.template_store, "The first window's again")
        self.assertEqual(Editor.content_gate, first.content_policy.gate)
        self.assertEqual(watch_pass.DATA_DIR, x)
        self.assertIs(project.new_id, command_journal._new_id, "The open window's journal still records ids")
        self.close(first)
        self.assert_nothing_left()

    def test_the_window_reads_its_own_editor_even_when_the_class_changes_while_it_is_open(self):
        window = self.window("x")
        own = window.editor.template_store
        own_gate = window.editor.content_gate
        # A headless run or the MCP server in the same process sets the class while the window is open.
        with mock.patch.object(Editor, "template_store", None), mock.patch.object(Editor, "content_gate", None):
            self.assertIs(window.editor.template_store, own)
            self.assertEqual(window.editor.content_gate, own_gate)
            self.assertTrue(window._library_templates(), "The Templates panel lists the window's library")
            scratch = window._scratch_editor(window.editor.project)
            self.assertIs(scratch.template_store, own, "A preview / extension edit copy has the window's settings")
            self.assertEqual(scratch.content_gate, own_gate)
        self.close(window)
        self.assert_nothing_left()

    def test_a_value_someone_else_set_while_the_window_was_open_stays(self):
        window = self.window("x")
        theirs = object()
        Editor.nasheed_library = theirs  # As headless.configure or a test might.
        self.addCleanup(setattr, Editor, "nasheed_library", self.classes_before["nasheed_library"])
        self.close(window)
        self.assertIs(Editor.nasheed_library, theirs, "Not the window's to put back")
        self.assertIs(Editor.template_store, self.classes_before["template_store"])


class JournalIdMakerTests(unittest.TestCase):
    def test_the_id_makers_are_wrapped_only_while_a_journal_watches(self):
        before = (project.new_id, effects.uuid4)
        with tempfile.TemporaryDirectory(prefix="cutroom-journal-ids-") as folder:
            one = command_journal.CommandJournal(Path(folder) / "a", fsync=False)
            two = command_journal.CommandJournal(Path(folder) / "b", fsync=False)
            one.watch(Editor(Project.new("One")))
            one.watch(Editor(Project.new("Again")))  # Watching another editor holds nothing more.
            two.watch(Editor(Project.new("Two")))
            self.assertIs(project.new_id, command_journal._new_id)
            one.stop()
            self.assertIs(project.new_id, command_journal._new_id, "The other journal still records ids")
            self.assertEqual(len(project.new_id()), 32)
            two.stop()
            two.stop()  # A second stop releases nothing twice.
        self.assertEqual((project.new_id, effects.uuid4), before)
        self.assertFalse(command_journal._IDS_INSTALLED)
        self.assertIsNone(command_journal._ORIGINAL_NEW_ID)
        self.assertEqual(len(command_journal._new_id()), 32, "A copy of the wrapper taken earlier still works")


if __name__ == "__main__":
    unittest.main()
