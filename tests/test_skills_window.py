"""Skills in the window (order of work step 15, docs/PHASE_C_SKILLS.md sections 1 and 5): Cutroom's own skills are
installed on the first start (an edited copy kept, a removed one not brought back); the Skills panel lists the
library and its on / off box, Install... (a folder or a .zip, the store's checks shown), Export..., Open SKILL.md and
Remove work on the data folder's store; Learn > Export Style as Skill... turns a style profile into a skill; an
extension's api.skills reaches the same library and the panel shows what it added."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import uuid
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

import skills
from project import Editor

YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No


def make_skill(root, ident="probe-skill", text="", **manifest):
    """A small valid skill folder: one documentary example plan on the basic fixture."""
    data = {"id": ident, "name": "Probe skill", "description": "Marks the hook of a documentary.",
            "goals": ["documentary"], "languages": ["en"], "version": "1.0", "cutroom_versions": ">=0.1",
            "requires": ["marker.add"], "use_when": "Testing the Skills panel.", "author": "Tests"} | manifest
    example = {"goal": "documentary", "summary": "Mark the hook.", "fixture": "basic",
               "steps": [{"cmd": "marker.add", "args": {"position_ms": 1000, "name": "Hook"}, "reason": "The hook."}]}
    text = text or "# Probe\n\n## When to use\nTests.\n\n## Instructions\nMark the hook.\n"
    return skills.write_skill(Path(root) / ident, data, text, examples=[example])


def zip_of(folder, archive):
    """A .zip of a skill folder with its one wrapping folder, as Export... writes it."""
    folder = Path(folder)
    with zipfile.ZipFile(archive, "w") as bundle:
        for item in sorted(folder.rglob("*")):
            if item.is_file():
                bundle.write(item, f"{folder.name}/{item.relative_to(folder).as_posix()}")
    return Path(archive)


class SkillsWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-skills-window-")
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
        self.addCleanup(setattr, Editor, "skill_store", None)  # A closed window's store is no one's after the test.

    def window(self, data_dir=None):
        import main_window
        window = main_window.MainWindow(data_dir=data_dir or self.root / f"appdata-{uuid.uuid4().hex[:8]}",
                                        offer_recovery=False)
        self.addCleanup(self._close, window)
        return window

    def _close(self, window):
        if getattr(window, "_closed_by_test", False):
            return
        window._closed_by_test = True
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    @staticmethod
    def listed(panel) -> list[str]:
        return [panel.list.item(row).text() for row in range(panel.list.count())]

    def test_cutroom_s_own_skills_come_on_the_first_start_and_an_edited_copy_is_kept(self):
        bundled = self.root / "bundled"
        make_skill(bundled, "cutroom-a", name="Alpha skill")
        make_skill(bundled, "cutroom-b", name="Beta skill")
        data = self.root / "appdata"
        with mock.patch.object(skills, "bundled_dir", return_value=bundled):
            window = self.window(data)
            store = window.skill_store()
            self.assertIs(Editor.skill_store, store, "The skill.* commands reach the window's library")
            self.assertEqual(store.root, data / "skills")
            self.assertEqual([(skill.id, skill.enabled, skill.first_party) for skill in store.list()],
                             [("cutroom-a", True, True), ("cutroom-b", True, True)])
            panel = window.skills_panel
            self.assertEqual(self.listed(panel), ["Alpha skill  (Cutroom)", "Beta skill  (Cutroom)"])
            self.assertTrue(panel.is_enabled("cutroom-a") and panel.is_enabled("cutroom-b"))
            # The owner edits one; an update of Cutroom changes both; the owner removes... nothing yet.
            edited = store.get("cutroom-a").folder / "SKILL.md"
            edited.write_text("# Alpha, the owner's way\n\nMy own instructions.\n", encoding="utf-8")
            for ident in ("cutroom-a", "cutroom-b"):
                manifest = bundled / ident / "skill.json"
                manifest.write_text(json.dumps(json.loads(manifest.read_text(encoding="utf-8")) | {"version": "2.0"}),
                                    encoding="utf-8")
            self._close(window)
            self.assertIsNone(Editor.skill_store, "A closed window's library is no one's")
            again = self.window(data)
            store = again.skill_store()
            self.assertIn("the owner's way", store.get("cutroom-a").text, "An edited copy is never overwritten")
            self.assertEqual(store.get("cutroom-a").version, "1.0")
            self.assertEqual(store.get("cutroom-b").version, "2.0", "An untouched copy follows the update")
            with mock.patch("main_window.QMessageBox.question", return_value=YES) as asked:
                again.remove_skill("cutroom-b")
            self.assertIn("ships with Cutroom", asked.call_args.args[2], "Switching off is offered instead")
            self._close(again)
            third = self.window(data)
            self.assertEqual([skill.id for skill in third.skill_store().list()], ["cutroom-a"],
                             "A removed skill of Cutroom's stays removed")

    def test_the_panel_switches_installs_exports_opens_and_removes_on_the_store(self):
        window = self.window()
        store = window.skill_store()
        panel = window.skills_panel
        source = make_skill(self.root / "skills")
        with mock.patch("main_window.QFileDialog.getExistingDirectory", return_value=str(source)):
            panel.install_actions["folder"].trigger()
        self.assertIn("Probe skill", self.listed(panel))
        self.assertEqual(panel.selected(), "probe-skill", "The new skill is selected")
        self.assertTrue(store.get("probe-skill").enabled)
        self.assertIn("installed, on", window.statusBar().currentMessage())
        # The box is the owner's choice, kept in state.json.
        row = next(row for row in range(panel.list.count()) if panel.list.item(row).text() == "Probe skill")
        panel.list.item(row).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(store.get("probe-skill").enabled)
        self.assertFalse(skills.SkillStore(window.data_dir).get("probe-skill").enabled, "Kept on disk")
        self.assertIn("no longer reads", window.statusBar().currentMessage())
        # A skill with code is refused with the store's reason; nothing is installed.
        coded = make_skill(self.root / "bad", "coded-skill")
        (coded / "run.py").write_text("print('no')\n", encoding="utf-8")
        archive = zip_of(coded, self.root / "coded.zip")
        with mock.patch("main_window.QFileDialog.getOpenFileName", return_value=(str(archive), "")), \
                mock.patch("main_window.QMessageBox.warning") as warned:
            panel.install_actions["zip"].trigger()
        self.assertIn("a skill holds no code", warned.call_args.args[2])
        self.assertNotIn("coded-skill", [skill.id for skill in store.list()])
        # The same skill again: replaced only when the owner says so, its "off" kept.
        newer = make_skill(self.root / "newer", version="1.1")
        with mock.patch("main_window.QFileDialog.getExistingDirectory", return_value=str(newer)), \
                mock.patch("main_window.QMessageBox.question", return_value=NO) as asked:
            window.install_skill("folder")
        self.assertIn("installed already", asked.call_args.args[2])
        self.assertEqual(store.get("probe-skill").version, "1.0")
        with mock.patch("main_window.QFileDialog.getExistingDirectory", return_value=str(newer)), \
                mock.patch("main_window.QMessageBox.question", return_value=YES):
            window.install_skill("folder")
        self.assertEqual((store.get("probe-skill").version, store.get("probe-skill").enabled), ("1.1", False))
        self.assertFalse(panel.is_enabled("probe-skill"))
        # Export... writes one .zip that installs elsewhere.
        panel.select("probe-skill")
        target = self.root / "out" / "shared"
        with mock.patch("main_window.QFileDialog.getSaveFileName", return_value=(str(target), "")):
            panel.buttons["export"].click()
        written = target.with_name("shared.zip")
        self.assertTrue(written.is_file())
        self.assertIn("probe-skill/skill.json", zipfile.ZipFile(written).namelist())
        other = skills.SkillStore(self.root / "other-pc")
        self.assertEqual(other.install(written).version, "1.1")
        # Open SKILL.md opens the installed text.
        with mock.patch("main_window.QDesktopServices.openUrl", return_value=True) as opened:
            panel.buttons["open"].click()
        self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), store.get("probe-skill").folder / "SKILL.md")
        # Remove asks first.
        with mock.patch("main_window.QMessageBox.question", return_value=NO):
            panel.buttons["remove"].click()
        self.assertIn("probe-skill", [skill.id for skill in store.list()])
        with mock.patch("main_window.QMessageBox.question", return_value=YES) as asked:
            panel.buttons["remove"].click()
        self.assertIn("cannot be undone", asked.call_args.args[2])
        self.assertNotIn("probe-skill", [skill.id for skill in store.list()])
        self.assertNotIn("Probe skill", self.listed(panel))

    def test_learn_exports_a_style_profile_as_a_skill(self):
        from command_fixtures import basic
        from style_profiles import profile_from_project
        window = self.window()
        action = next(action for menu in window.menuBar().actions() if menu.text() == "Learn"
                      for action in menu.menu().actions() if action.text() == "Export Style as Skill...")
        action.trigger()  # No style yet.
        self.assertIn("Learn a style first", window.statusBar().currentMessage())
        editor, _refs = basic()
        styles = window._style_store()
        styles.learn("Fast cuts", profile_from_project(editor.project), note="timeline")
        styles.set_notes("Fast cuts", "Jump cut every sentence.")
        with mock.patch("main_window.QInputDialog.getItem", return_value=("Fast cuts", True)):
            action.trigger()
        store = window.skill_store()
        skill = store.get("style-fast-cuts")
        self.assertEqual(skill.name, "Fast cuts style")
        self.assertIn("Jump cut every sentence.", skill.text, "The owner's notes travel with the style")
        self.assertTrue(skill.enabled)
        self.assertIn("Fast cuts style", self.listed(window.skills_panel))
        self.assertIn("is now the skill 'Fast cuts style'", window.statusBar().currentMessage())
        self.assertEqual(list(Path(tempfile.gettempdir()).glob("cutroom-style-skill-*/skill")), [],
                         "The scratch copy is gone")
        # Again, after the style changed: replaced only after a question, the owner's "off" kept.
        store.set_enabled("style-fast-cuts", False)
        styles.set_notes("Fast cuts", "Zoom on punchlines.")
        with mock.patch("main_window.QMessageBox.question", return_value=NO):
            window.export_style_as_skill("Fast cuts")
        self.assertIn("Jump cut", store.get("style-fast-cuts").text)
        with mock.patch("main_window.QMessageBox.question", return_value=YES):
            window.export_style_as_skill("Fast cuts")
        self.assertIn("Zoom on punchlines.", store.get("style-fast-cuts").text)
        self.assertFalse(store.get("style-fast-cuts").enabled)

    def test_learn_menu_saves_my_last_edit_as_a_skill(self):
        """Learn > Save My Last Edit as a Skill... opens the review dialog for this window (skill_capture_dialog,
        batch N); without a skill library it says so instead."""
        window = self.window()
        action = next(action for menu in window.menuBar().actions() if menu.text() == "Learn"
                      for action in menu.menu().actions() if action.text() == "Save My Last Edit as a Skill...")
        with mock.patch("skill_capture_dialog.open_for_window", return_value=None) as opened:
            action.trigger()
        opened.assert_called_once_with(window)
        with mock.patch.object(window, "skill_store", return_value=None), \
                mock.patch.object(window, "_error") as error, \
                mock.patch("skill_capture_dialog.open_for_window") as opened:
            action.trigger()
        opened.assert_not_called()
        self.assertIn("Skills are not available", error.call_args.args[1])
        self.assertIn("save_my_last_edit_as_a_skill", [ident for ident, _action, _scope in window._command_actions])

    def test_an_extension_s_skills_reach_the_library_and_the_panel_shows_them(self):
        window = self.window()
        panel = window.skills_panel
        package = self.root / "pkg" / "skiller"
        package.mkdir(parents=True)
        (package / "extension.json").write_text(json.dumps({
            "id": "skiller", "name": "Skiller", "version": "1", "api_version": 2, "cutroom_versions": ">=0.1",
            "entry": "main.py", "permissions": ["skills"]}), encoding="utf-8")
        (package / "main.py").write_text("API = None\n\ndef activate(api):\n    global API\n    API = api\n",
                                         encoding="utf-8")
        record = window.extensions.install(package)
        self.addCleanup(lambda: "skiller" in window.extensions.records and window.extensions.remove("skiller"))
        self.assertEqual(record.error, "", record.error)
        api = record.module.API
        api.skills.install(make_skill(self.root / "skills", "from-extension", name="From an extension"))
        self.assertIn("From an extension", self.listed(panel), "The panel shows what the extension added")
        self.assertEqual(window.skill_store().get("from-extension").name, "From an extension")
        api.skills.remove("from-extension")
        self.assertNotIn("From an extension", self.listed(panel))
        shutil.rmtree(self.root / "skills")


if __name__ == "__main__":
    unittest.main()
