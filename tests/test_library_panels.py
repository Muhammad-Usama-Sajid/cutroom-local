"""Templates, Recipes, Skills and Memory panels (owner's order of work, step 6) and recipes (Continue Build
Instructions, section 2: a recipe is a saved command chain, run as one undo step)."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import command_catalog
from command_fixtures import basic
from project import clone_data
from recipes import RecipeError, RecipeStore, apply_steps, preview_steps, steps_from_history

command_catalog.install_commands()


class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-recipes-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_latest_changes_become_a_recipe_that_replays_as_one_undo_step(self):
        editor, refs = basic()
        start = clone_data(editor.project)  # Steps that name a clip fit the project they came from.
        editor.add_marker(1000, "Intro")
        editor.rename_clip(refs["v1a"], "Opening")
        editor.undo()
        editor.redo()  # History actions are recorded but are not recipe steps.
        steps = steps_from_history(editor.command_history, 5)
        self.assertEqual([step["cmd"] for step in steps], ["marker.add", "clip.rename"])
        store = RecipeStore(self.root / "recipes")
        store.save("Intro marks", "marker then rename", steps)
        self.assertEqual(store.names(), ["Intro marks"])
        from project import Editor
        fresh = Editor(start)
        before = clone_data(fresh.project)
        depth = len(fresh._undo)
        changes = preview_steps(fresh.project, store.load("Intro marks")["steps"])
        self.assertEqual(fresh.project, before, "A preview changes nothing")
        self.assertTrue(any("marker" in line.lower() for line in changes), changes)
        apply_steps(fresh, store.load("Intro marks")["steps"], label="Recipe: Intro marks")
        self.assertEqual(len(fresh._undo), depth + 1, "One undo step for the whole recipe")
        self.assertEqual(fresh.history()[0][-1], "Recipe: Intro marks")
        self.assertEqual(fresh.project.clip(refs["v1a"]).label, "Opening")
        fresh.undo()
        self.assertEqual(fresh.project, before)

    def test_a_refused_step_leaves_the_project_unchanged(self):
        editor, refs = basic()
        before = clone_data(editor.project)
        steps = [{"cmd": "marker.add", "args": {"position_ms": 500, "name": "Kept?"}},
                 {"cmd": "clip.rename", "args": {"clip_id": "no-such-clip", "name": "x"}}]
        with self.assertRaisesRegex(RecipeError, "Step 2"):
            apply_steps(editor, steps)
        self.assertEqual(editor.project, before, "Everything the recipe did is undone")
        self.assertFalse(editor.can_redo, "The undone part is not one Redo away")

    def test_a_refused_recipe_leaves_nothing_on_redo_with_a_full_history_either(self):
        """With the history full (HISTORY_LIMIT) the rollback must still find the recipe's step (the newest, by
        revision, not by depth) and drop it, so Redo cannot bring the partial recipe back."""
        from project import Editor
        editor, _refs = basic()
        for index in range(Editor.HISTORY_LIMIT + 2):
            editor.add_marker(100 + index, f"m{index}")
        before = clone_data(editor.project)
        steps = [{"cmd": "marker.add", "args": {"position_ms": 500, "name": "Kept?"}},
                 {"cmd": "clip.rename", "args": {"clip_id": "no-such-clip", "name": "x"}}]
        with self.assertRaisesRegex(RecipeError, "Step 2"):
            apply_steps(editor, steps)
        self.assertEqual(editor.project, before)
        self.assertFalse(editor.can_redo)
        self.assertEqual(editor.history()[1], len(editor._undo), "History shows no undone future")

    def test_a_recipe_is_refused_inside_an_open_group(self):
        """Inside an open group the recipe's steps would join that group, and the rollback undid the group's own
        work. Refused before anything runs."""
        editor, _refs = basic()
        steps = [{"cmd": "marker.add", "args": {"position_ms": 500, "name": "Kept?"}},
                 {"cmd": "clip.rename", "args": {"clip_id": "no-such-clip", "name": "x"}}]
        editor.begin_group("Outer")
        try:
            editor.add_marker(1000, "Outer's own")
            with self.assertRaisesRegex(RecipeError, "inside another undo group"):
                apply_steps(editor, steps)
        finally:
            editor.end_group()
        self.assertEqual([m.name for m in editor.project.markers if m.name in ("Outer's own", "Kept?")], ["Outer's own"])

    def test_import_export_delete_and_bad_files(self):
        store = RecipeStore(self.root / "recipes")
        store.save("Shared", "", [{"cmd": "marker.add", "args": {"position_ms": 0, "name": "A"}}])
        exported = store.export_file("Shared", self.root / "out")
        self.assertTrue(exported.name.endswith(".cutroom-recipe.json"))
        other = RecipeStore(self.root / "other")
        self.assertEqual(other.import_file(exported), "Shared")
        self.assertEqual(other.names(), ["Shared"])
        other.delete("Shared")
        self.assertEqual(other.names(), [])
        bad = self.root / "bad.cutroom-recipe.json"
        bad.write_text(json.dumps({"format": "something else"}))
        with self.assertRaises(RecipeError):
            store.load(bad)
        with self.assertRaises(RecipeError):
            store.save("  ", "", [{"cmd": "marker.add", "args": {}}])


class LibraryPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_templates_panel_lists_library_templates_with_their_requests(self):
        """Step 11: a "Library templates" group (name, use_when tooltip, preview thumbnail) whose Insert at
        Playhead, Export, Import and Delete are requests the window answers."""
        from PySide6.QtGui import QColor, QImage
        from library_panels import TemplatesPanel
        with tempfile.TemporaryDirectory(prefix="cutroom-templates-panel-") as folder:
            preview = Path(folder) / "preview.png"
            image = QImage(96, 54, QImage.Format.Format_ARGB32)
            image.fill(QColor("#2358a8"))
            self.assertTrue(image.save(str(preview)))
            summaries = [{"id": "tpl-5c1e7a2b9d04", "name": "Lower third", "use_when": "Naming a speaker.",
                          "preview": str(preview)},
                         {"id": "tpl-9a4d2e7c1b38", "name": "Numbered steps", "use_when": "Steps on a line.", "preview": ""}]
            panel = TemplatesPanel()
            panel.set_presets([])
            self.assertEqual([panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())],
                             ["Starter titles"], "No group without library templates")
            panel.set_presets([], templates=summaries)
            titles = [panel.tree.topLevelItem(i).text(0) for i in range(panel.tree.topLevelItemCount())]
            self.assertEqual(titles, ["Starter titles", "Library templates"])
            group = panel.tree.topLevelItem(1)
            self.assertEqual([group.child(i).text(0) for i in range(group.childCount())], ["Lower third", "Numbered steps"])
            self.assertEqual(group.child(0).toolTip(0), "Naming a speaker.")
            self.assertFalse(group.child(0).icon(0).isNull(), "The preview is the thumbnail")
            self.assertTrue(group.child(1).icon(0).isNull())
            self.assertFalse(panel.buttons["export"].isEnabled())
            self.assertFalse(panel.buttons["delete"].isEnabled())
            self.assertTrue(panel.buttons["import"].isEnabled())
            used, exported, imported, deleted = [], [], [], []
            panel.useRequested.connect(lambda kind, ident: used.append((kind, ident)))
            panel.exportTemplateRequested.connect(exported.append)
            panel.importTemplateRequested.connect(lambda: imported.append(True))
            panel.deleteTemplateRequested.connect(deleted.append)
            group.child(0).setSelected(True)
            self.assertEqual(panel.use_button.text(), "Insert at Playhead")
            self.assertTrue(panel.buttons["export"].isEnabled())
            self.assertTrue(panel.buttons["delete"].isEnabled())
            panel.use_button.click()
            panel.buttons["export"].click()
            panel.buttons["import"].click()
            panel.buttons["delete"].click()
            self.assertEqual(used, [("template", "tpl-5c1e7a2b9d04")])
            self.assertEqual(exported, ["tpl-5c1e7a2b9d04"])
            self.assertEqual(imported, [True])
            self.assertEqual(deleted, ["tpl-5c1e7a2b9d04"])
            panel.tree.clearSelection()
            panel.tree.topLevelItem(0).child(0).setSelected(True)
            self.assertFalse(panel.buttons["export"].isEnabled(), "Starters are not library templates")
            panel.buttons["export"].click()
            self.assertEqual(exported, ["tpl-5c1e7a2b9d04"])
            panel.deleteLater()
            self.app.processEvents()

    def test_panels_dock_into_their_workspaces_and_work(self):
        import main_window
        from command_fixtures import basic as fixture
        with tempfile.TemporaryDirectory(prefix="cutroom-library-") as folder:
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                manager = window.workspaces
                for key in ("templates", "recipes", "skills", "vidu"):
                    self.assertIn(key, manager.docks)
                manager.switch("Auto Edit")
                self.app.processEvents()
                for key in ("recipes", "skills", "vidu"):
                    self.assertFalse(manager.dock(key).isHidden(), key)
                # Vidu and Auto Edit are one panel (the owner, 17 Nov 2026): Auto Edit's tools are Vidu's Tools tab.
                self.assertTrue(manager.dock("auto_edit").isHidden())
                panel = manager.build("vidu")
                self.assertIn("tools", panel.tab_names)
                self.assertTrue(panel.isAncestorOf(panel.tools))
                manager.switch("Graphics")
                self.app.processEvents()
                self.assertFalse(manager.dock("templates").isHidden())
                # Templates: the starter titles are there and one inserts a title at the playhead.
                window._refresh_library_panels()
                tree = window.templates_panel.tree
                starters = tree.topLevelItem(0)
                self.assertEqual(starters.text(0), "Starter titles")
                editor, _refs = fixture()
                window.editor.reset(editor.project, saved=True)
                clips = len(window.editor.project.clips)
                window._fill_template = lambda payload: payload  # The fill-in dialog, answered as it is.
                window._use_template("starter", "Lower Third")
                self.assertGreater(len(window.editor.project.clips), clips, "The starter title was inserted")
                # Recipes: save the latest change, then run it on the project as one undo step.
                window.editor.add_marker(4321, "Recipe marker")
                with mock.patch.object(main_window.QInputDialog, "getInt", return_value=(1, True)), \
                        mock.patch.object(main_window.QInputDialog, "getText", return_value=("Mark it", True)):
                    window.save_recipe_from_history()
                self.assertEqual(window.recipes_panel.list.count(), 1)
                depth = len(window.editor._undo)
                window.run_recipe("Mark it")
                self.assertEqual(len(window.editor._undo), depth + 1)
                self.assertEqual(sum(1 for m in window.editor.project.markers if m.name == "Recipe marker"), 2)
            finally:
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


class SkillsPanelTests(unittest.TestCase):
    """Step 15 (docs/PHASE_C_SKILLS.md section 5): the Skills panel replaces the placeholder - the installed skills
    with name, description, goals, languages, Cutroom's own marked, an on / off box, and Install... (a folder or a
    .zip), Export..., Remove and Open SKILL.md as requests the window answers."""

    SKILLS = [{"id": "bayan-etiquette", "name": "Bayan etiquette", "description": "Respect for recitation.",
               "goals": ["clean_talk", "polish"], "languages": ["ur", "hi"], "version": "1.0.0", "enabled": True,
               "first_party": True},
              {"id": "my-vlog", "name": "My vlog style", "description": "", "goals": [], "languages": [],
               "version": "", "author": "Haider", "enabled": False, "first_party": False}]

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self):
        from library_panels import SkillsPanel
        panel = SkillsPanel()
        self.addCleanup(panel.deleteLater)
        return panel

    def test_the_skills_are_listed_with_their_mark_their_box_and_their_details(self):
        from PySide6.QtCore import Qt
        panel = self.make()
        self.assertIn("No skill is installed", panel.details.text())
        panel.set_skills(self.SKILLS)
        self.assertEqual([panel.list.item(i).text() for i in range(panel.list.count())],
                         ["Bayan etiquette  (Cutroom)", "My vlog style"], "Cutroom's own are marked")
        self.assertEqual(panel.list.item(0).checkState(), Qt.CheckState.Checked)
        self.assertEqual(panel.list.item(1).checkState(), Qt.CheckState.Unchecked)
        self.assertTrue(panel.is_enabled("bayan-etiquette"))
        self.assertFalse(panel.is_enabled("my-vlog"))
        self.assertFalse(panel.is_enabled("not-listed"))
        self.assertEqual(panel.list.item(0).toolTip(), "Respect for recitation.")
        for key in ("export", "remove", "open"):
            self.assertFalse(panel.buttons[key].isEnabled(), f"{key} needs a selected skill")
        self.assertTrue(panel.buttons["install"].isEnabled())
        panel.select("bayan-etiquette")
        details = panel.details.text()
        for words in ("Respect for recitation.", "Goals: clean_talk, polish.", "Languages: ur, hi.",
                      "Shipped with Cutroom", "version 1.0.0", "on."):
            self.assertIn(words, details)
        panel.select("my-vlog")
        details = panel.details.text()
        for words in ("No description.", "Goals: any.", "Languages: any.", "Installed by you (made by Haider)",
                      "version -", "off."):
            self.assertIn(words, details)
        for key in ("export", "remove", "open"):
            self.assertTrue(panel.buttons[key].isEnabled())
        panel.set_skills(self.SKILLS[1:] + self.SKILLS[:1])  # A refresh keeps the selection by id.
        self.assertEqual(panel.selected(), "my-vlog")
        panel.set_skills(self.SKILLS[:1])
        self.assertEqual(panel.selected(), "", "A skill that went is no longer selected")
        self.assertFalse(panel.buttons["remove"].isEnabled())

    def test_the_box_and_the_buttons_are_requests_for_the_window(self):
        from PySide6.QtCore import Qt
        panel = self.make()
        switched, installs, exports, removals, opened = [], [], [], [], []
        panel.enabledChanged.connect(lambda ident, on: switched.append((ident, on)))
        panel.installRequested.connect(installs.append)
        panel.exportRequested.connect(exports.append)
        panel.removeRequested.connect(removals.append)
        panel.openRequested.connect(opened.append)
        panel.set_skills(self.SKILLS)
        self.assertEqual(switched, [], "Filling the list is not a switch")
        panel.list.item(0).setCheckState(Qt.CheckState.Unchecked)
        panel.list.item(1).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(switched, [("bayan-etiquette", False), ("my-vlog", True)])
        panel.list.item(1).setText("My vlog style (renamed)")  # Another change of the row is not a switch.
        self.assertEqual(len(switched), 2)
        panel.select("bayan-etiquette")
        self.assertIn("off.", panel.details.text(), "The details follow the box")
        for key in ("export", "remove", "open"):
            panel.buttons[key].click()
        self.assertEqual((exports, removals, opened), (["bayan-etiquette"], ["bayan-etiquette"], ["bayan-etiquette"]))
        self.assertIsNotNone(panel.buttons["install"].menu(), "Install... offers a folder or a .zip")
        panel.install_actions["folder"].trigger()
        panel.install_actions["zip"].trigger()
        self.assertEqual(installs, ["folder", "zip"])


if __name__ == "__main__":
    unittest.main()
