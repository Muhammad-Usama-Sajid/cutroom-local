"""UI_GAP_LIST row 4: the Home page (a new video by shape, recent projects) and File > Open Recent.

Opening or saving a project puts it at the top of the recent list (once, at most ten, kept in the data folder); the
menu and the Home page open it; a file that is gone is greyed and dropped when chosen. The Home page never blocks,
its three shapes make 1920x1080, 1080x1920 and 1080x1080 projects, and its "show at start" tick is saved.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from main_window import MainWindow
from preferences import load_preferences
from project import Project
from project_store import save_project
from recent_projects import LIMIT, RecentProjects


class RecentStoreTests(unittest.TestCase):
    def test_newest_first_once_each_at_most_ten_and_survives_damage(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RecentProjects(folder)
            self.assertEqual(store.list(), [])
            for number in range(LIMIT + 3):
                store.add(Path(folder) / f"p{number}.cutroom.json", f"Project {number}", when=number)
            names = [entry.name for entry in store.list()]
            self.assertEqual(len(names), LIMIT)
            self.assertEqual(names[0], f"Project {LIMIT + 2}")
            store.add(Path(folder) / "P5.cutroom.json", "Again", when=99)   # Same file, other case on Windows.
            entries = store.list()
            self.assertEqual(entries[0].name, "Again")
            self.assertEqual(sum(1 for entry in entries if entry.path.name.lower() == "p5.cutroom.json"), 1)
            store.remove(entries[0].path)
            self.assertNotIn("Again", [entry.name for entry in RecentProjects(folder).list()])
            store.file.write_text("{ damaged", encoding="utf-8")
            self.assertEqual(store.list(), [], "A damaged list reads as empty")
            store.clear()
            self.assertEqual(store.list(), [])


class HomeRecentWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_home_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window._confirm_unsaved = lambda: True
        self.window.show()

    def tearDown(self):
        page = getattr(self.window, "_home_page", None)
        if page is not None:
            page.close()
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def project_file(self, name):
        path = self.root / f"{name}.cutroom.json"
        project = Project.new(name)
        save_project(project, path)
        return path

    def test_opening_and_saving_fill_open_recent_and_a_gone_file_is_greyed(self):
        first, second = self.project_file("First"), self.project_file("Second")
        self.window._open_project_path(str(first))
        self.window._open_project_path(str(second))
        self.window._fill_recent_menu()
        titles = [action.text() for action in self.window.recent_menu.actions() if action.text()]
        self.assertTrue(titles[0].endswith("Second") and titles[1].endswith("First"), titles)
        second.unlink()
        self.window._fill_recent_menu()
        greyed = [action for action in self.window.recent_menu.actions() if "file not found" in action.text()]
        self.assertEqual(len(greyed), 1)
        self.assertFalse(greyed[0].isEnabled())
        self.window.open_recent_project(str(second))
        self.assertNotIn("Second", [entry.name for entry in self.window.recent_projects.list()],
                         "A file that is gone is dropped when chosen")
        self.window._fill_recent_menu()
        opened = next(action for action in self.window.recent_menu.actions() if action.text().endswith("First"))
        self.window.project_path = None
        opened.trigger()
        self.assertEqual(self.window.project_path, first.resolve())
        target = self.root / "Saved.cutroom.json"
        with patch("main_window.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            self.assertTrue(self.window.save(save_as=True))
        self.assertEqual(self.window.recent_projects.list()[0].path, target.resolve(), "A save goes to the top too")
        self.window._error.assert_not_called()

    def test_the_home_page_makes_each_shape_and_does_not_block(self):
        self.window.show_home()
        page = self.window._home_page
        self.assertTrue(page.isVisible())
        self.assertFalse(page.isModal())
        self.assertTrue(page.empty.isVisibleTo(page), "No recent projects yet: a sentence says so")
        self.assertFalse(page.list.isVisibleTo(page))
        file_menu = self.window.menuBar().actions()[0].menu()
        # Request 133 (1 Dec 2026): the start screen is Just Edit; Home... follows it at the top of the File menu.
        self.assertEqual(file_menu.actions()[:2], [self.window.just_edit_action, self.window.home_action])
        self.assertIn(self.window.recent_menu.menuAction(), file_menu.actions())
        for button, (width, height) in zip(page.shape_buttons, ((1920, 1080), (1080, 1920), (1080, 1080))):
            self.window.show_home()
            button.click()
            project = self.window.editor.project
            self.assertEqual((project.width, project.height), (width, height))
            self.assertEqual(len(self.window.editor._undo), 0, "A new project starts with nothing to undo")
            self.assertFalse(self.window.editor.dirty, "A new project starts saved")
            self.assertFalse(page.isVisible(), "The page closes after a choice")

    def test_at_start_the_start_screen_shows_only_for_an_empty_new_project_and_when_wanted(self):
        # The start screen is Just Edit now (request 133, 1 Dec 2026); when it shows is unchanged.
        self.assertFalse(self.window.preferences.show_home_at_start, "Off by default (owner, 12 November)")
        with patch.object(self.window.recovery, "candidates", return_value=[]):
            self.window._start_screens()
            self.assertIsNone(getattr(self.window, "_just_edit", None), "Nothing asks at start")
            self.window._set_show_home(True)
            self.window._start_screens()
            self.assertTrue(self.window._just_edit.isVisible())
            self.assertIsNone(getattr(self.window, "_home_page", None), "Just Edit, not the old Home page")
            self.window._just_edit.close()
            self.window.project_path = self.project_file("Open")
            self.window._start_screens()
            self.assertFalse(self.window._just_edit.isVisible(), "Not over a project that is already open")
            self.window.project_path = None
            self.window._set_show_home(False)
            self.window._start_screens()
            self.assertFalse(self.window._just_edit.isVisible(), "Not when the owner unticked it")

    def test_the_show_at_start_tick_is_saved(self):
        self.window.show_home()
        self.window._home_page.show_box.setChecked(False)
        self.assertFalse(load_preferences(self.window.preferences_path).show_home_at_start)
        self.window._home_page.show_box.setChecked(True)
        self.assertTrue(load_preferences(self.window.preferences_path).show_home_at_start)


if __name__ == "__main__":
    unittest.main()
