"""Save this edit as a skill (Phase E wave 2 batch N; skill_capture.py, skill_capture_dialog.py): a command journal
of a "clean a talk" edit (pauses removed, a filler cut, one undo) becomes a draft skill with generalised steps, the
right prefer / avoid lists and the owner's recitation rules, holding no id, path or free text; the owner's Save
installs a valid skill that the store lists and the planner's Skills section includes, as a new version when it is
saved again; skill.capture returns the draft without saving; the review dialog and the Learn panel's button work
offscreen."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

import auto_plan
import command_catalog
import command_layer
from command_fixtures import FIXTURES, clean_talk_edit, prepare
import skill_capture
from skill_capture import (CAPTURE_AUTHOR, HARD_RULES, RULES_HEADING, journal_entries, journal_path,
                           private_problems, save_draft, skill_from_edit, split_kept_and_undone, versions,
                           write_journal)
import skills


def _app():
    return QApplication.instance() or QApplication([])


class Case(unittest.TestCase):
    def setUp(self):
        command_catalog.install_commands()
        self.editor, self.refs = FIXTURES["skill_capture"]()
        self.store = self.editor.skill_store
        self.entries, _start = journal_entries(self.store.data_dir, self.editor.project.id)

    def draft(self, **options):
        return skill_from_edit(self.entries, self.editor.project, **options)


class DraftTests(Case):
    def test_a_clean_talk_edit_becomes_generalised_steps_with_prefer_avoid_and_the_rules(self):
        draft = self.draft()
        self.assertEqual(draft.goals, ["clean_talk"])
        self.assertEqual(len(draft.steps), 3, draft.steps)
        self.assertIn("Remove the pauses", draft.steps[0])
        self.assertIn("each pause over 0.8 s", draft.steps[0])
        self.assertIn("timeline.extract_many", draft.steps[0])
        self.assertIn("filler", draft.steps[1])
        self.assertIn("the music", draft.steps[2])
        self.assertIn("-12 dB", draft.steps[2])
        self.assertEqual(draft.prefer, ["timeline.extract_many", "timeline.extract", "audio.clip"])
        self.assertEqual(draft.avoid, ["clip.speed"], "The command undone and never kept is avoided")
        self.assertFalse(any("speed" in step for step in draft.steps), "The undone step is not a step")
        self.assertEqual(draft.rules, list(HARD_RULES))
        text = draft.skill_text()
        self.assertIn(RULES_HEADING, text)
        self.assertIn("Quran recitation", text)
        self.assertIn("nasheeds only", text)

    def test_the_draft_holds_no_id_no_path_and_no_free_text(self):
        project = self.editor.project
        commands = clean_talk_edit(self.refs) + [
            ("captions.replace_text", {"find": "my private words", "replace": "other private words"}),
            ("clip.rename", {"clip_id": self.refs["v1a"], "name": "Friday at the masjid"}),
            ("sequence.import_timeline", {"path": "C:\\Users\\Someone\\edit.fcpxml"})]
        path = write_journal(journal_path(self.store.data_dir, project.id), project, commands)
        entries, _start = journal_entries(self.store.data_dir, project.id)
        self.assertTrue(path.is_file())
        text = str(skill_from_edit(entries, project).as_dict())
        ids = [clip.id for clip in project.clips] + [source.id for source in project.sources]
        for private in ids + ["talk.mp4", "music.mp3", "private words", "masjid", "Someone", "fcpxml", project.id]:
            self.assertNotIn(private, text)
        self.assertEqual(private_problems(skill_from_edit(entries, project).skill_text()), [])
        self.assertTrue(private_problems("C:\\Users\\me\\talk.mp4"))
        self.assertTrue(private_problems("clip 0123456789abcdef0123"))

    def test_undo_redo_and_groups_follow_the_editors_undo_steps(self):
        kept, undone, _notes = split_kept_and_undone([
            {"command": "clip.split", "args": {}, "time": 1},
            {"command": "history.undo", "args": {}, "time": 2},
            {"command": "history.redo", "args": {}, "time": 3},
            {"command": "audio.clip", "args": {}, "time": 4, "group": "Auto Edit", "group_new": True},
            {"command": "transition.add", "args": {}, "time": 5, "group": "Auto Edit"},
            {"command": "history.undo", "args": {}, "time": 6},
            {"command": "clip.remove", "args": {}, "time": 7},
            {"command": "clip.trim", "args": {}, "time": 8, "error": "ValueError: locked", "changed": False}])
        self.assertEqual([entry.command for entry in kept], ["clip.split", "clip.remove"])
        self.assertEqual([entry.command for entry in undone], ["audio.clip", "transition.add"],
                         "One undo takes the whole group back")

    def test_the_range_leaves_older_commands_out_and_an_empty_range_says_so(self):
        cut = self.entries[1].time
        draft = self.draft(since=cut)
        self.assertFalse(any("pause" in step for step in draft.steps))
        with self.assertRaises(ValueError):
            skill_from_edit(self.entries, self.editor.project, since=time.time() + 60)

    def test_the_real_command_journal_reads_back_into_a_draft(self):
        from command_journal import CommandJournal
        editor, refs = FIXTURES["basic"]()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        journal = CommandJournal(temporary.name, fsync=False)
        journal.watch(editor)
        journal.start(editor, None)
        try:
            editor.extract_ranges([[1000, 2000], [4000, 5500]])
            editor.set_clip_speed(refs["v1b"], 1.5)
            editor.undo()
            self.assertTrue(journal.flush(10))
        finally:
            journal.stop()
        entries, start = journal_entries(temporary.name, editor.project.id)
        self.assertGreater(start, 0)
        draft = skill_from_edit(entries, editor.project)
        self.assertIn("timeline.extract_many", draft.prefer)
        self.assertEqual(draft.avoid, ["clip.speed"])


class SaveTests(Case):
    def test_saving_installs_a_valid_skill_the_store_lists_and_the_planner_reads(self):
        skill = save_draft(self.store, self.draft())
        self.assertEqual(skills.problems(skill.folder), [])
        listed = {item.id: item for item in self.store.list()}
        self.assertIn(skill.id, listed)
        self.assertTrue(listed[skill.id].enabled)
        self.assertEqual(listed[skill.id].author, CAPTURE_AUTHOR)
        self.assertEqual(listed[skill.id].avoid, ("clip.speed",))
        self.assertEqual(listed[skill.id].version, "1.0")
        selection = skills.for_plan("clean_talk", self.store, budget_chars=skills.REMOTE_BUDGET,
                                    chosen=[skill.id])
        self.assertIn(skill.id, selection.loaded)
        self.assertIn(RULES_HEADING, selection.text)
        self.assertIn("each pause over 0.8 s", selection.text)
        self.assertIn("clip.speed", selection.avoid)
        self.assertIn(skill.id, skills.for_plan("clean_talk", self.store, budget_chars=skills.REMOTE_BUDGET).listed)

    def test_saving_again_makes_the_next_version_and_keeps_the_earlier_one(self):
        first = save_draft(self.store, self.draft(name="Friday Bayan"))
        second = save_draft(self.store, self.draft(name="Friday Bayan"))
        self.assertEqual(first.id, second.id)
        self.assertEqual(second.version, "2.0")
        self.assertEqual(versions(self.store, first.id), ["1.0"])

    def test_a_name_taken_by_another_skill_gets_its_own_id(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        draft = self.draft(name="Friday Bayan")
        manifest = {**draft.manifest(), "author": "Someone else"}
        self.store.install(skills.write_skill(Path(temporary.name) / draft.id, manifest, "## When to use\nAny."))
        saved = save_draft(self.store, draft)
        self.assertEqual(saved.id, f"{draft.id}-2")
        self.assertEqual(self.store.get(draft.id).author, "Someone else", "The other skill is untouched")

    def test_edited_steps_keep_the_rules_and_private_text_is_refused(self):
        draft = self.draft()
        saved = save_draft(self.store, draft, instructions="1. Cut only the long pauses.")
        self.assertIn(RULES_HEADING, saved.text)
        self.assertIn("1. Cut only the long pauses.", saved.text)
        before = [skill.id for skill in self.store.list()]
        with self.assertRaises(skills.SkillError):
            save_draft(self.store, self.draft(name="Other"), instructions="1. Use C:\\Users\\me\\talk.mp4")
        self.assertEqual([skill.id for skill in self.store.list()], before, "Nothing was installed")


class CommandTests(unittest.TestCase):
    def test_skill_capture_is_owner_only_and_returns_the_draft_without_saving(self):
        command_catalog.install_commands()
        self.assertIn("skill.capture", auto_plan.NOT_FOR_MODELS)
        spec = command_layer.get("skill.capture")
        self.assertEqual(spec.example["expect"], "same")
        editor, args = prepare(spec)
        before = [skill.id for skill in editor.skill_store.list()]
        draft = editor.skill_capture(**args)
        self.assertEqual(draft["avoid"], ["clip.speed"])
        self.assertIn(RULES_HEADING, draft["skill_md"])
        self.assertEqual([skill.id for skill in editor.skill_store.list()], before, "Nothing is saved")
        with self.assertRaises(ValueError):
            editor.skill_capture(goal="no_such_goal")
        self.assertIn("`skill.capture`", (Path(__file__).resolve().parent.parent / "docs" / "MCP.md")
                      .read_text(encoding="utf-8"))


class DialogTests(Case):
    def setUp(self):
        super().setUp()
        _app()

    def dialog(self, build=None):
        from skill_capture_dialog import SkillCaptureDialog
        dialog = SkillCaptureDialog(self.store, build or (lambda minutes: self.draft()))
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_draft_opens_editable_and_save_installs_it(self):
        dialog = self.dialog()
        self.assertEqual(dialog.name_edit.text(), "My clean a talk edit")
        self.assertTrue(dialog.goal_boxes["clean_talk"].isChecked())
        self.assertIn("each pause over 0.8 s", dialog.instructions_edit.toPlainText())
        self.assertEqual(dialog.avoid_edit.text(), "clip.speed")
        self.assertIn("Quran recitation", dialog.rules_label.text())
        self.assertEqual(self.store.enabled("polish"), [])
        dialog.name_edit.setText("Friday Bayan")
        dialog.goal_boxes["polish"].setChecked(True)
        dialog.avoid_edit.setText("clip.speed, clip.speed_ramp")
        dialog.save_button.click()
        self.assertIsNotNone(dialog.saved)
        skill = self.store.get(dialog.saved.id)
        self.assertEqual(skill.name, "Friday Bayan")
        self.assertEqual(skill.goals, ("clean_talk", "polish"))
        self.assertEqual(skill.avoid, ("clip.speed", "clip.speed_ramp"))

    def test_cancel_saves_nothing_and_an_empty_range_cannot_be_saved(self):
        before = [skill.id for skill in self.store.list()]
        dialog = self.dialog()
        dialog.reject()
        self.assertIsNone(dialog.saved)

        def empty(_minutes):
            raise ValueError("No edit was recorded in this range.")
        dialog = self.dialog(empty)
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertIn("No edit", dialog.message.text())
        self.assertEqual([skill.id for skill in self.store.list()], before)

    def test_a_problem_is_shown_and_nothing_is_written(self):
        dialog = self.dialog()
        for box in dialog.goal_boxes.values():
            box.setChecked(False)
        dialog.save_button.click()
        self.assertIsNone(dialog.saved)
        self.assertIn("goal", dialog.message.text())
        dialog.goal_boxes["clean_talk"].setChecked(True)
        dialog.prefer_edit.setText("no.such_command")
        dialog.save_button.click()
        self.assertIsNone(dialog.saved)
        self.assertIn("Not saved", dialog.message.text())


class LearnPanelTests(unittest.TestCase):
    def setUp(self):
        _app()
        from style_profiles import StyleProfileStore
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.styles = StyleProfileStore(Path(self.temporary.name) / "styles")

    def test_share_has_the_button_and_it_uses_the_windows_handler_or_opens_the_dialog(self):
        import ui_kit
        from learn_panel import LearnPanel

        class Window(QWidget):
            editor = object()

            def skill_store(self):
                return None
        window = Window()
        self.addCleanup(window.deleteLater)
        panel = LearnPanel(lambda: self.styles, window, memory=ui_kit.PanelMemory())
        self.assertTrue(panel.groups["share"].body.isAncestorOf(panel.save_skill_button))
        self.assertIn("Use it when", panel.save_skill_button.toolTip())
        with mock.patch("skill_capture_dialog.open_for_window", return_value=None) as opened:
            panel.save_skill_button.click()
        opened.assert_called_once()
        self.assertIs(opened.call_args[0][0], window)
        heard = []
        panel.saveEditAsSkillRequested.connect(lambda: heard.append(True))
        with mock.patch("skill_capture_dialog.open_for_window") as opened:
            panel.save_skill_button.click()
        self.assertEqual(heard, [True])
        opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
