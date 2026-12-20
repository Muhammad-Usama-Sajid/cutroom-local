"""Auto Edit in the window (order of work step 9): the panel's "Plan with AI" asks the chosen model (a scripted one
here), a paid provider only after consent, the Brand Kit's steps join the plan, and "Clean with Rules" cuts a talk's
pauses without any model. Since the owner's decisions of 12 November 2026 (P18, Q5, X2) a plan applies directly to the
open sequence - after a recovery checkpoint, as one undo, with no dialog before or after it (the tests make the review
dialog fail if it is opened) - and Auto Edit > Restore AI Checkpoint... brings the project back as one undo step.

Since step 10 every plan runs through Vidu's agent runtime with the starter rules: a cut in the talk leaves an audio
cut without fades, so the rule "short fades at every audio cut" adds Cutroom's own audio.cut_fades step (ticked, as
a rule's fix) after the model's steps - the tests expect it."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox

import auto_edit_ui
from media_engine import discover_tools, probe_media
from project import Editor, Project, clone_data

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers = list(answers)

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        return self.answers.pop(0)


def _no_review(dialog):
    raise AssertionError("An AI edit applies directly: no review dialog may open before or after it.")


def _wait(app, condition, seconds=60):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class AutoEditWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-autoedit-"))
        # A talk: 1 s tone, 2 s silence, 1 s tone, 1.5 s silence, 1 s tone (with a picture).
        talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6.5",
                        "-f", "lavfi", "-i", f"{tone}:duration=6.5", "-filter_complex",
                        "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                        "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(talk)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        cls.talk = talk

    def _window(self, words: bool = False):
        import main_window
        import uuid
        # Each window its own data folder: settings, consent and memories never leak from one test to the next.
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}", offer_recovery=False)
        window._error = mock.Mock()  # An error dialog would block the offscreen test; the tests check the mock.
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        if words:
            # A word goal needs the talk's words: without a transcript Plan refuses before any model (audit item 4).
            editor.set_source_transcript(source, [[0, 1500, "Assalamu alaikum, and welcome."]])
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_plan_an_edit_with_ai_applies_directly_after_a_checkpoint(self):
        """"Plan an Edit with AI..." applies at once to the open sequence (no dialog), after a checkpoint of the
        project that restores - as one undo step - after other edits; What Changed and Why... blocks nothing."""
        window = self._window(words=True)
        try:
            controller = window.auto_edit
            controller.settings.choose("plan", "ollama", "qwen3:4b")  # A local server (no consent needed).
            clip_id = window.editor.project.clips[0].id
            before = window.editor.project.to_dict()
            model = ScriptedModel({"summary": "Two tightening cuts", "steps": [
                {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 1200, "end_ms": 2800}),
                 "reason": "a long pause", "confidence": 0.9},
                # After the cut, the clip's id stays with the part before it (0 - 1.2 s).
                {"cmd": "clip.split", "args_json": json.dumps({"clip_id": clip_id, "position_ms": 600}),
                 "reason": "a breath", "confidence": 0.3}]})
            with mock.patch.object(controller.settings, "provider", return_value=model), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch("auto_edit_window.QMessageBox.question",
                               return_value=QMessageBox.StandardButton.No) as asked, \
                    mock.patch.object(window, "_error") as error:
                controller.plan("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None
                                      and bool(controller.last_change or asked.called or error.called)))
                asked.assert_not_called()  # The plan did not fail.
                error.assert_not_called()
            project = window.editor.project
            self.assertEqual(project.sequence_names, ["Sequence 1"], "Applied in the open sequence")
            self.assertEqual(project.duration_ms, 6500 - 1600)
            self.assertEqual(window.editor.history()[0][-1], "Auto Edit: Clean a talk")
            parts = sorted((clip for clip in project.clips), key=lambda clip: clip.start_ms)
            self.assertEqual((parts[0].audio_fade_out_ms, parts[1].audio_fade_in_ms), (10, 10), "The cut is faded")
            self.assertEqual(len(parts), 2, "The split below 35 % was not applied")
            self.assertEqual(window.statusBar().currentMessage(),
                             "Auto Edit applied 2 changes to this sequence. Ctrl+Z undoes them all; Auto Edit > "
                             "Restore AI Checkpoint... brings back the project as it was before.")
            traces = window.vidu.traces.traces()
            self.assertEqual([step.kind for step in traces[-1].steps], ["plan", "act", "observe", "fix", "stop"])
            self.assertEqual(traces[-1].applied, [0, 2])
            checkpoints = controller.checkpoints.list(project.id)
            self.assertEqual(len(checkpoints), 1)
            self.assertTrue(checkpoints[0].label.startswith("Before Auto Edit: Clean a talk ("))
            self.assertEqual(controller.checkpoints.load(checkpoints[0]).to_dict(), before,
                             "The checkpoint holds the project as it was before the AI edit")
            # What Changed and Why: the applied proposals with their reasons, beside the work (never exec()).
            with mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review):
                controller.what_changed()
            changes = controller._changes
            self.assertTrue(changes.isVisible())
            self.assertEqual(changes.accepted_indexes(), [0, 2])
            self.assertIn("a breath", [changes.tree.topLevelItem(g).child(c).text(2)
                                       for g in range(changes.tree.topLevelItemCount())
                                       for c in range(changes.tree.topLevelItem(g).childCount())])
            changes.close()
            # The owner edits on; later the AI edit is taken back from its checkpoint, as one undo step.
            window._edit(lambda: window.editor.add_marker(1000, "Mine"))
            edited = clone_data(window.editor.project)
            titles = [action.text() for action in window.menuBar().actions() if action.text() == "Auto Edit"]
            self.assertEqual(titles, ["Auto Edit"])
            auto_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "Auto Edit")
            self.assertIn("Restore AI Checkpoint...", [action.text() for action in auto_menu.actions()])
            self.assertIn("What Changed and Why...", [action.text() for action in auto_menu.actions()])
            shown = []

            def restore(dialog):
                shown.append(dialog)
                return QDialog.DialogCode.Accepted
            with mock.patch.object(QDialog, "exec", restore):
                window.restore_ai_checkpoint()
            note = " ".join(label.text() for label in shown[0].findChildren(QLabel))
            self.assertIn("the Media Bin included", note)
            self.assertIn("Ctrl+Z undoes the restore", note)
            self.assertEqual(window.editor.project.to_dict(), before, "The whole project as it was")
            window.editor.undo()
            self.assertEqual(window.editor.project, edited, "The restore is one undo step")
            window.editor.undo()
            window.editor.undo()
            self.assertEqual(window.editor.project.to_dict(), before, "The AI edit itself is one undo step")
        finally:
            self._close(window)

    def test_paid_providers_ask_once_before_anything_leaves(self):
        window = self._window(words=True)
        try:
            controller = window.auto_edit
            controller.settings.choose("plan", "claude")
            # A paid provider is connected: the video's Local / Paid / Mixed question comes first (ai_budget).
            mode = mock.patch("auto_edit_ui.ask_video_mode", return_value=("paid", 1.0, False))
            mode.start()
            self.addCleanup(mode.stop)
            with mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as asked, \
                    mock.patch.object(controller.settings, "provider") as provider:
                controller.plan("captions")
                provider.assert_not_called()  # Declined: nothing was sent.
            self.assertFalse(controller.settings.consented("claude"))
            consent = asked.call_args[0][2]
            for named in ("titles and captions", "sequence's name", "media file names", "preferences",
                          "revision requests", "Never your video"):
                self.assertIn(named, consent, "The consent text says everything that leaves (finding 7)")
            model = ScriptedModel({"summary": "nothing to do", "steps": []})
            with mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                    mock.patch.object(controller.settings, "provider", return_value=model):
                controller.plan("captions")
                self.assertTrue(_wait(self.app, lambda: controller.job is None and "proposed no changes" in
                                      window.statusBar().currentMessage()))
            self.assertTrue(controller.settings.consented("claude"))
        finally:
            self._close(window)

    def test_rules_cut_the_pauses_without_a_model(self):
        window = self._window()
        try:
            controller = window.auto_edit
            with mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review):
                controller.rules()
                self.assertTrue(_wait(self.app, lambda: controller.job is None and controller.last_change, 90))
            window._error.assert_not_called()
            ranges = controller.last_change[0].steps[0].args["ranges"]
            self.assertEqual(len(ranges), 2, ranges)
            for (start, end), (silence_start, silence_end) in zip(ranges, ((1000, 3000), (4000, 5500))):
                self.assertAlmostEqual(start, silence_start + 150, delta=120)
                self.assertAlmostEqual(end, silence_end - 150, delta=120)
            self.assertLess(window.editor.project.duration_ms, 6500 - 2500)
        finally:
            self._close(window)

    def test_brand_kit_steps_join_the_plan(self):
        window = self._window()
        try:
            from command_fixtures import brand_kit_fixture
            controller = window.auto_edit
            kit = brand_kit_fixture()
            placeholders = {"brand_kit": kit, "caption_template": {}}
            plan = __import__("auto_plan").Plan("polish", "s", [])
            controller.brand_steps(plan, placeholders)
            self.assertEqual([step.cmd for step in plan.steps],
                             ["brand.insert_intro", "brand.insert_outro", "brand.watermark"])
            self.assertTrue(all(step.error == "" for step in plan.steps), [step.error for step in plan.steps])
        finally:
            self._close(window)


class AutoEditPart2Tests(AutoEditWindowTests):
    """Step 9 part 2: learning and the confidence strip, watch folders into the review queue, recipe parameters and
    batch runs, and the local model's one-click setup."""

    # The part 1 tests are not run twice.
    test_plan_an_edit_with_ai_applies_directly_after_a_checkpoint = None
    test_paid_providers_ask_once_before_anything_leaves = None
    test_rules_cut_the_pauses_without_a_model = None
    test_brand_kit_steps_join_the_plan = None

    def test_learning_and_the_confidence_strip_follow_an_apply(self):
        window = self._window(words=True)
        try:
            controller = window.auto_edit
            controller.settings.choose("plan", "ollama", "qwen3:4b")
            model = ScriptedModel({"summary": "one cut", "steps": [
                {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 1000, "end_ms": 2000}),
                 "reason": "a pause", "confidence": 0.9},
                # After the cut the clip's id stays with the part before it (0 - 1 s).
                {"cmd": "clip.split", "args_json": json.dumps({"clip_id": window.editor.project.clips[0].id,
                                                                "position_ms": 600}),
                 "reason": "a guess", "confidence": 0.2}]})
            with mock.patch.object(controller.settings, "provider", return_value=model), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                controller.plan("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None and controller.last_change))
            name = window.editor.project.sequence_name
            strip_name, spans = window.timeline._confidence
            self.assertEqual(strip_name, name)
            self.assertEqual([(start, end, confidence) for start, end, confidence, _text in spans], [(750, 1250, 0.9)],
                             "The removed range is gone: its mark is the join where the cut closed up (finding 3)")
            entries = controller.learning.entries()
            self.assertEqual([(p["cmd"], p["kept"]) for p in entries[-1]["proposals"]],
                             [("timeline.extract", True), ("clip.split", False), ("audio.cut_fades", True)],
                             "The split was unticked; the fade rule's own step was kept")
            self.assertEqual(entries[-1]["chosen_by"], "cutroom",
                             "Applied directly: Cutroom's threshold chose, not the owner (architecture audit)")
            self.assertEqual(entries[-1]["project"], "Talk")
            self.assertEqual(entries[-1]["proposals"][0]["at_ms"], 1000)
            window._edit(lambda: window.editor.add_marker(4000, "My own"))  # The owner's change afterwards.
            self.assertEqual(controller.learning.entries()[-1], {**controller.learning.entries()[-1],
                                                                  "type": "after", "cmd": "marker.add"})
            # Findings 2 and 9: a followup carries the plan's run id (three after one plan are one correction),
            # housekeeping is never a followup, and leaving the Auto Edit sequence ends the recording.
            self.assertEqual(entries[-1]["run"], window.vidu.traces.traces()[-1].id)
            self.assertEqual(controller.learning.entries()[-1]["run"], entries[-1]["run"])
            window._edit(lambda: window.editor.add_marker(4500, "Another"))
            window._edit(lambda: window.editor.add_marker(5000, "A third"))
            self.assertEqual([s for s in controller.learning.suggestions() if s["kind"] == "add"], [],
                             "Three hand edits after one plan are one correction")
            count = len(controller.learning.entries())
            window._edit(lambda: window.editor.rename_track("v1", "Talk video"))
            window._error.assert_not_called()
            self.assertEqual(len(controller.learning.entries()), count, "Track housekeeping is not a followup")
            window._edit(lambda: window.editor.add_sequence("Another"))  # Leaves the sequence Auto Edit changed.
            self.assertIsNone(controller._last_applied, "Leaving the Auto Edit sequence ends the recording")
            window._edit(lambda: window.editor.add_marker(100, "Elsewhere"))
            self.assertEqual(len(controller.learning.entries()), count, "Neither the switch nor edits elsewhere")
        finally:
            self._close(window)

    def test_watch_folders_plan_new_files_into_the_review_queue(self):
        import shutil
        window = self._window()
        try:
            controller = window.auto_edit
            inbox = self.folder / f"inbox-{id(window)}"
            inbox.mkdir()
            controller.watch.add(inbox, goal="clean_talk")
            shutil.copy(self.talk, inbox / "new talk.mp4")
            controller.check_watch_folders()  # First look: it may still be growing.
            self.assertIsNone(controller.job)
            controller.check_watch_folders()  # The same size: planned (no model installed: the rules).
            self.assertTrue(_wait(self.app, lambda: controller.job is None and controller.watch.waiting(), 90))
            item = controller.watch.waiting()[0]
            self.assertEqual(item["plan"]["steps"][0]["cmd"], "timeline.extract_many")
            self.assertIn("(1)", window.auto_edit_panel.queue_button.text())
            import watch_ui

            def open_first(dialog):
                dialog.openRequested.emit(item["id"])
                return QDialog.DialogCode.Accepted
            with mock.patch.object(watch_ui.ReviewQueueDialog, "exec", open_first), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch.object(window, "_confirm_unsaved", return_value=True), \
                    mock.patch.object(window, "save", return_value=True) as saved:
                controller.review_queue()
            self.assertEqual(controller.watch.waiting(), [])
            saved.assert_called_once()
            self.assertLess(window.editor.project.duration_ms, 6500 - 2500, "The pauses were cut")
            self.assertEqual(window.auto_edit_panel.queue_button.text(), "Review Queue")
        finally:
            self._close(window)

    def test_recipe_parameters_and_a_batch_run(self):
        import main_window
        from project_store import load_project
        window = self._window()
        try:
            clip_id = window.editor.project.clips[0].id
            window._edit(lambda: window.editor.rename_clip(clip_id, "Talk part"))
            with mock.patch.object(main_window.QInputDialog, "getInt", return_value=(1, True)), \
                    mock.patch.object(main_window.QInputDialog, "getText", return_value=("Name the talk", True)):
                window.save_recipe_from_history()
            data = window._recipe_store().load("Name the talk")
            self.assertEqual(data["steps"][0]["args"]["clip_id"], "{{clip}}")
            self.assertEqual(data["params"][0]["default"], clip_id)
            out = self.folder / f"batch-{id(window)}"
            out.mkdir()
            with mock.patch.object(window, "_choose_recipe", return_value="Name the talk"), \
                    mock.patch("auto_edit_window.QFileDialog.getOpenFileNames", return_value=([str(self.talk)], "")), \
                    mock.patch("auto_edit_window.QFileDialog.getExistingDirectory", return_value=str(out)):
                window.auto_edit.run_recipe_on_files()
                self.assertTrue(_wait(self.app, lambda: window.auto_edit.job is None, 90))
            made = list(out.glob("*.cutroom"))
            self.assertEqual(len(made), 1)
            self.assertEqual(load_project(made[0]).clips[0].label, "Talk part", "The file's clip filled the parameter")
        finally:
            self._close(window)

    def test_local_model_setup_chooses_the_local_provider(self):
        import ai_local
        import ai_local_ui
        window = self._window()
        try:
            controller = window.auto_edit
            check = {"summary": "test PC", "recommended": "qwen3-4b", "build": "cpu"}
            finished = []

            def run(dialog):
                dialog.installRequested.emit("qwen3-4b", "cpu")
                _wait(self.app, lambda: "now plans" in dialog.status.text(), 30)
                finished.append(dialog.status.text())
                return QDialog.DialogCode.Accepted
            with mock.patch.object(ai_local, "pc_check", return_value=check), \
                    mock.patch.object(ai_local, "install", return_value={"model_key": "qwen3-4b"}), \
                    mock.patch.object(ai_local_ui.LocalSetupDialog, "exec", run):
                controller.setup_local()
                self.assertTrue(_wait(self.app, lambda: bool(finished), 60))
            self.assertTrue(finished[0].startswith("Installed"), finished)
            self.assertEqual(controller.settings.choice()["provider"], "local")
            self.assertEqual(controller.settings.choice()["model"], "qwen3-4b")
        finally:
            self._close(window)


class AutoEditTeamTests(AutoEditWindowTests):
    """Step 15 (Phase C): the Auto Edit panel's Team switch - its default by the plan's provider (question 36), the
    owner's change kept - and a plan by the team (the Director, then the Editor on the role provider the owner chose
    for it), reviewed and applied like any plan."""

    # The part 1 tests are not run again.
    test_plan_an_edit_with_ai_applies_directly_after_a_checkpoint = None
    test_paid_providers_ask_once_before_anything_leaves = None
    test_rules_cut_the_pauses_without_a_model = None
    test_brand_kit_steps_join_the_plan = None

    def test_the_team_switch_plans_with_a_team(self):
        window = self._window(words=True)
        try:
            controller = window.auto_edit
            controller.settings.choose("plan", "claude")
            self.assertTrue(controller.team_on(), "A paid provider: a team by default")
            self.assertIn("On by default", controller.team_why())
            controller.settings.choose("plan", "ollama", "qwen3:4b")
            self.assertFalse(controller.team_on(), "Another server on this PC: one planner by default")
            panel = window.auto_edit_panel
            controller.attach_team_switch(panel)
            self.assertFalse(panel.team.isChecked())
            self.assertIn("speed Cutroom does not know", panel.team.toolTip())
            panel.team.click()  # The owner turns the team on.
            self.assertTrue(controller.team_on())
            self.assertTrue(json.loads(controller.team_path.read_text(encoding="utf-8"))["team"])
            self.assertIn("Set by you.", panel.team.toolTip())
            controller.settings.choose("role:editor", "lmstudio")  # A stronger model for the heavier role.
            lead = ScriptedModel({"summary": "Cut the long pause.",
                                  "roles": [{"role": "editor", "brief": "The pause after the first sentence."}]})
            cutter = ScriptedModel({"summary": "One cut", "steps": [
                {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 1200, "end_ms": 2800}),
                 "reason": "a long pause", "confidence": 0.9}]})
            asked = []

            def provider(task="plan"):
                asked.append(task)
                return lead if task == "plan" else cutter
            with mock.patch.object(controller.settings, "provider", side_effect=provider), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch("auto_edit_window.QMessageBox.question",
                               return_value=QMessageBox.StandardButton.No) as question, \
                    mock.patch.object(window, "_error") as error:
                controller.plan("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None
                                      and bool(controller.last_change or question.called or error.called)))
                question.assert_not_called()
                error.assert_not_called()
            self.assertEqual(asked, ["plan", "role:editor"])
            self.assertEqual([step.cmd for step in controller.last_change[0].steps],
                             ["timeline.extract", "audio.cut_fades"])
            self.assertEqual(window.editor.project.duration_ms, 6500 - 1600)
            self.assertEqual(window.editor.history()[0][-1], "Auto Edit: Clean a talk")
            trace = window.vidu.traces.traces()[-1]
            self.assertEqual(trace.team, [{"role": "editor", "brief": "The pause after the first sentence.",
                                           "provider": "scripted"}])
            self.assertEqual([(step.kind, step.role) for step in trace.steps][:3],
                             [("plan", "director"), ("plan", "editor"), ("merge", "")])
            self.assertEqual(trace.applied, [0, 1])
            panel.team.click()  # And off again: one planner.
            self.assertFalse(controller.team_on())
        finally:
            self._close(window)


class TranscriptBudgetTests(unittest.TestCase):
    """Reviewer's finding 11: with Cutroom's own local model the transcript sent fits the installed model's context
    window (about 3 characters a token, room kept for the commands, the rules and the answer)."""

    def test_the_budget_follows_the_installed_context(self):
        import types
        import ai_local
        from ai_providers import PROVIDERS
        from auto_edit_window import CHARS_PER_TOKEN, PROMPT_RESERVE_TOKENS, transcript_budget
        local = types.SimpleNamespace(id="local")
        with mock.patch.object(ai_local, "installed", return_value={"context": 8192}):
            self.assertEqual(transcript_budget(local, PROVIDERS["local"]), (8192 - PROMPT_RESERVE_TOKENS) * CHARS_PER_TOKEN)
        with mock.patch.object(ai_local, "installed", return_value={"context": 12288}):
            self.assertEqual(transcript_budget(local, PROVIDERS["local"]), 16000, "Never more than a local server gets")
        with mock.patch.object(ai_local, "installed", return_value={"context": 4096}):
            self.assertEqual(transcript_budget(local, PROVIDERS["local"]), 2000, "A floor: a plan still sees some words")
        with mock.patch.object(ai_local, "installed", return_value=None):
            self.assertEqual(transcript_budget(local, PROVIDERS["local"]), 16000)
        self.assertEqual(transcript_budget(types.SimpleNamespace(id="ollama"), PROVIDERS["ollama"]), 16000)
        self.assertEqual(transcript_budget(types.SimpleNamespace(id="claude"), PROVIDERS["claude"]), 60000)


class VideoLanguagesTests(AutoEditWindowTests):
    """The owner's answer R14: the languages of a video's titles and captions are asked at its start, in the same
    question as Local / Paid / Mixed, and the Captions panel's Translate... offers the chosen caption language."""

    # The part 1 tests are not run again.
    test_plan_an_edit_with_ai_applies_directly_after_a_checkpoint = None
    test_paid_providers_ask_once_before_anything_leaves = None
    test_rules_cut_the_pauses_without_a_model = None
    test_brand_kit_steps_join_the_plan = None

    def test_the_first_auto_edit_of_a_video_asks_its_languages(self):
        window = self._window()
        try:
            controller = window.auto_edit
            controller.settings.choose("plan", "claude")
            project_id = window.editor.project.id
            chosen = {"title": ["en", "ur"], "caption": ["ur"]}
            with mock.patch("auto_edit_ui.ask_video_mode", return_value=("local", 1.0, False, chosen)) as asked:
                self.assertEqual(controller.video_mode(), ("local", 1.0))
                self.assertEqual(controller.video_mode(), ("local", 1.0))
            self.assertEqual(asked.call_count, 1, "Asked once, at the video's first Auto Edit action")
            shown = asked.call_args.kwargs["languages"]
            self.assertEqual((shown["title"], shown["caption"], shown["chosen"]), (["ur", "en"], ["ur", "en"], False),
                             "No words yet: the owner's usual Urdu and English are ticked")
            record = controller.ledger.read(project_id)
            self.assertEqual((record["mode"], record["title_languages"], record["caption_languages"]),
                             ("local", ["en", "ur"], ["ur"]))
            self.assertEqual(controller.video_languages(), {"title": ["en", "ur"], "caption": ["ur"], "chosen": True})
        finally:
            self._close(window)

    def test_translate_offers_the_videos_caption_language_first(self):
        import caption_translate
        import captions_panel
        import motion_templates
        window = self._window()
        try:
            editor = window.editor
            editor.insert_caption_template(motion_templates.default_caption(editor.project),
                                           [[500, 2000, "Patience is a light"]])
            window.auto_edit.ledger.set_languages(editor.project.id, ["en"], ["en", "ur"])
            panel = window.captions_panel
            panel.set_context(editor.project, 0, editor.project.fps)
            offered = []

            def look(dialog):
                offered.append(dialog.language_combo.currentData())
                return QDialog.DialogCode.Rejected
            with mock.patch.object(caption_translate, "default_target", wraps=caption_translate.default_target) as \
                    target, mock.patch.object(captions_panel.TranslateDialog, "exec", look):
                panel._translate()
            target.assert_called_once_with("en", ["en", "ur"])
            self.assertEqual(offered, ["ur"], "English captions: the first chosen language that is not theirs")
        finally:
            self._close(window)


if __name__ == "__main__":
    unittest.main()
