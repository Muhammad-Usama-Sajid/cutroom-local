"""Vidu in the window (order of work step 10, Phase A; owner's Build Addendum r3 section 12.7 acceptance and request
73): the Vidu panel in its workspaces with the starter rules and the Why tab; a caption edit that corrects a name
becomes a "Remember?" card, approved it corrects later transcripts, forgotten it stops; an approved rule shapes the
next run and its trace, switched off it no longer does; a rejected suggestion is not proposed again; an edited
starter rule survives a restart; Complete Edit applies directly to the open sequence (one undo, no dialog before or
after it: the owner's decisions of 12 November 2026) and leaves a plan it is not sure of to 4 Review; the numbered
steps plan, check, review and apply one at a time; Remember This stores a memory through a command."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import auto_edit_ui
import command_layer
import vidu_panel
from effects import Graphic
from media_engine import discover_tools, probe_media
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers, self.prompts, self.last_usage = list(answers), [], None

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append(prompt)
        return self.answers.pop(0)


def _wait(app, condition, seconds=90):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def _no_review(dialog):
    raise AssertionError("An AI edit applies directly: no review dialog may open before or after it.")


def plan_answer(*steps):
    return {"summary": "scripted", "steps": [
        {"cmd": cmd, "args_json": json.dumps(args), "reason": reason, "confidence": confidence}
        for cmd, args, reason, confidence in steps]}


class ViduWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-vidu-window-"))
        talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6.5",
                        "-f", "lavfi", "-i", f"{tone}:duration=6.5", "-filter_complex",
                        "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                        "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(talk)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        cls.talk = talk

    def _window(self, data_dir=None):
        import main_window
        window = main_window.MainWindow(data_dir=data_dir or self.folder / f"appdata-{uuid.uuid4().hex[:8]}",
                                        offer_recovery=False)
        window._error = mock.Mock()
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        # A word goal needs the talk's words: without a transcript Plan refuses before any model (audit item 4).
        editor.set_source_transcript(source, [[0, 1500, "Assalamu alaikum, and welcome."]])
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        window.auto_edit.settings.choose("plan", "ollama", "qwen3:4b")  # A local server: no consent dialog.
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def _commands(self):
        """The ids of the commands run from now on (rule.* and memory.* make no undo step: they are logged)."""
        seen = []
        listener = lambda record, _before, _after: seen.append(record.id)  # noqa: E731
        command_layer.add_listener(listener)
        self.addCleanup(command_layer.remove_listener, listener)
        return seen

    def _plan(self, window, model, goal="clean_talk"):
        """Plan an Edit with AI: planned, then applied directly (no dialog). Returns the steps applied (the run's
        trace keeps them)."""
        controller = window.auto_edit
        runs = len(window.vidu.traces.traces())
        with mock.patch.object(controller.settings, "provider", return_value=model), \
                mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            controller.plan(goal)
            self.assertTrue(_wait(self.app, lambda: controller.job is None
                                  and (len(window.vidu.traces.traces()) > runs or window._error.called)))
        window._error.assert_not_called()
        return window.vidu.traces.traces()[-1].applied

    def test_typed_words_no_quick_command_knows_start_complete_edit_with_them(self):
        """Architecture audit (17 Nov 2026): requested("ask", words) had no handler - the words went nowhere."""
        window = self._window()
        self.addCleanup(self._close, window)
        with mock.patch.object(window.auto_edit, "complete_edit") as started:
            window.vidu.handle("ask", "  make it   calm and warm ")
        # Decision 70 (17 Nov 2026): the words start the edit with no start question; the plan's AI decides.
        started.assert_called_once_with("polish", words="make it calm and warm", engine="ollama")
        with mock.patch.object(window.auto_edit, "complete_edit") as started:
            window.vidu.handle("ask", "   ")
        started.assert_not_called()

    def test_a_mistake_he_points_out_is_kept_as_a_guideline_every_plan_reads(self):
        """The owner (17 Nov 2026): "the mistakes I point out must never be made again - keep them as guidelines"."""
        import agent_runtime
        import edit_design
        window = self._window()
        self.addCleanup(self._close, window)
        window.vidu.show_chat()
        chat = window.vidu.chat
        with mock.patch.object(window.auto_edit, "complete_edit"):
            chat.send("the title covers his face, never do that")
        kept = [memory for memory in window.vidu.data.memory.items() if "guideline" in memory.tags]
        self.assertEqual(len(kept), 1)
        self.assertIn("the title covers his face, never do that", kept[0].text)
        self.assertIn("Kept as a guideline", " ".join(row["text"] for row in chat.messages))
        chat.busy = False
        with mock.patch.object(window.auto_edit, "complete_edit"):
            chat.send("make it 30 seconds")
        self.assertEqual(len([memory for memory in window.vidu.data.memory.items() if "guideline" in memory.tags]),
                         1, "an ordinary wish is not a guideline")
        ctx = window.vidu.context("polish", {}, None)
        self.assertIn(kept[0].id, [memory.id for memory in ctx.memories], "every plan reads it")
        text = agent_runtime._memory_text(ctx.memories)
        brief = mock.Mock()
        brief.text.return_value = "VIDEO: a talk."
        self.assertIn("the title covers his face", edit_design.request(mock.Mock(text="polish it"), brief,
                                                                       guidelines=text))

    def test_an_edit_from_the_chat_asks_the_owner_nothing(self):
        """Decision 70 (17 Nov 2026): no start question from the chat. The AI he chose answers the video's mode
        (Qwen: Local; Claude (CLI): Paid at $0); Preview or Export comes from his words, the model for words that
        may mean either, else Preview."""
        import edit_brief
        import vidu_decide
        window = self._window()
        self.addCleanup(self._close, window)
        controller = window.auto_edit
        project_id = window.editor.project.id
        said = []
        window.statusBar().messageChanged.connect(said.append)
        no_dialog = mock.Mock(side_effect=AssertionError("no question may be asked"))
        with mock.patch.object(auto_edit_ui, "ask_finish_choice", no_dialog), \
                mock.patch.object(auto_edit_ui, "ask_video_mode", no_dialog), \
                mock.patch.object(controller, "offer_ollama", no_dialog), \
                mock.patch.object(controller, "_start_complete") as started:
            controller.complete_edit("polish", words="make it warm and export the final video", engine="ollama")
            self.assertEqual(started.call_args[0][1:], (("local", 0.0), "export"))
            self.assertEqual(controller.ledger.read(project_id)["mode"], "local")
            kind = edit_brief.quick_kind(window.editor.project)
            self.assertEqual(edit_brief.InstructionMemory(window.data_dir).get(kind),
                             "make it warm and export the final video")
            with mock.patch.object(controller, "_consent", return_value=True):
                controller.complete_edit("polish", words="captions in Urdu", engine="claude_cli")
            self.assertEqual(started.call_args[0][1:], (("paid", 0.0), "preview"), "nothing said: Preview")
            self.assertEqual(controller.ledger.read(project_id)["budget_usd"], 0.0, "the subscription pays")
            model = ScriptedModel({"finish": "export", "why": "He wants the file to post."})
            with mock.patch.object(controller, "_consent", return_value=True), \
                    mock.patch.object(controller.settings, "provider", return_value=model):
                controller.complete_edit("polish", words="make it ready, I will post it tonight", engine="claude_cli")
                self.assertTrue(_wait(self.app, lambda: started.call_count == 3))
            self.assertEqual(started.call_args[0][2], "export")
            self.assertIn("I will post it tonight", model.prompts[0])
            self.assertTrue(any("chose Direct Final Export: He wants the file to post" in line for line in said),
                            said)
        no_dialog.assert_not_called()
        self.assertEqual(vidu_decide.finish_from_rules("pehle dikha do, export mat karo"), "preview")
        self.assertEqual(vidu_decide.finish_from_rules("export kar do"), "export")

    def test_the_vidu_chat_is_the_one_place_to_type_and_starts_complete_edit(self):
        """The owner's decision 69 (17 Nov 2026): one chat window in the Vidu panel; his words start Complete Edit
        for the goal they name, and the old Ask path and the menu lead to the same chat."""
        window = self._window()
        self.addCleanup(self._close, window)
        window.vidu.show_chat()
        chat = window.vidu.chat
        self.assertIsNotNone(chat, "the Vidu panel has the chat")
        self.assertIs(window.vidu.panel.chat, chat)
        self.assertFalse(window.vidu.panel.ask_edit.isVisibleTo(window.vidu.panel), "only one place to type")
        actions = [action for action in window.menuBar().actions()
                   for action in (action.menu().actions() if action.menu() else [])]
        texts = [action.text() for action in actions]
        # Vidu and Complete Edit are one (the owner, 17 Nov 2026): Complete Edit... opens this chat; no second item.
        self.assertNotIn("Chat with Vidu", texts)
        window.vidu.panel.tabs.setFocus()
        with mock.patch.object(window.auto_edit, "ask_goal", side_effect=AssertionError("no goal question")):
            next(action for action in actions if action.text() == "Complete Edit...").trigger()
        self.assertTrue(chat.input.hasFocus() or chat.input.isVisibleTo(window.vidu.panel))
        window.vidu.show_chat(goal="daily_short")
        self.assertTrue(chat.input.toPlainText().startswith("Daily Short"), "the panel's goal as words to send")
        chat.input.clear()
        with mock.patch.object(window.auto_edit, "complete_edit") as started:
            request = chat.send("make a one minute short with captions")
        started.assert_called_once_with("daily_short", words=request.words, engine="ollama")
        self.assertEqual(request.goal, "daily_short")
        chat.busy = False
        with mock.patch.object(window.auto_edit, "complete_edit") as started:
            window.vidu.handle("ask", "make it calm and warm")
        started.assert_called_once()
        self.assertIn("make it calm and warm", [row["text"] for row in chat.messages if row.get("who") == "owner"])

    def test_a_style_used_with_auto_edit_gives_the_run_its_style_dna(self):
        """Architecture audit (17 Nov 2026): Context.style_dna was never set, so the craft checks never used the pace
        of the style the owner chose (Learn > Use with Auto Edit makes the skill "style-<name>")."""
        window = self._window()
        self.addCleanup(self._close, window)
        dna = {"pace": 0.8, "pauses": 0.5}

        class Store:
            def names(self):
                return ["Other", "Calm Talks"]

            def style_dna(self, name):
                return dna if name == "Calm Talks" else {"pace": 0.1}

        listed = [{"id": "fixture-gentle-pace", "loaded": True}, {"id": "style-calm-talks", "loaded": True}]
        with mock.patch.object(window, "_style_store", return_value=Store()), \
                mock.patch.object(window.vidu, "_skills", return_value=("", listed, None, [])):
            ctx = window.vidu.context("clean_talk", {}, None)
            self.assertEqual(ctx.style_dna, dna)
        with mock.patch.object(window.vidu, "_skills", return_value=("", listed[:1], None, [])):
            self.assertIsNone(window.vidu.context("clean_talk", {}, None).style_dna, "no style skill: none")

    def test_the_panel_lists_the_starter_rules_and_shows_why_after_a_run(self):
        window = self._window()
        try:
            manager = window.workspaces
            self.assertIn("vidu", manager.docks)
            self.assertNotIn("memory", manager.docks, "The Memory placeholder became the Vidu panel's Memory tab")
            manager.switch("Auto Edit")
            self.app.processEvents()
            self.assertFalse(manager.dock("vidu").isHidden())
            panel = window.vidu_panel
            self.assertIs(window.vidu.panel, panel)
            areas = [panel.rule_tree.topLevelItem(i).text(0) for i in range(panel.rule_tree.topLevelItemCount())]
            self.assertIn("Captions", areas)
            self.assertIn("Religious content", areas)
            self.assertEqual(panel.rule_tree.topLevelItem(areas.index("Captions")).childCount(), 5)
            self.assertEqual(panel.runs.count(), 0)
            self.assertIn("No runs yet", panel.trace_view.toPlainText())
            self._plan(window, ScriptedModel(plan_answer(("timeline.extract", {"start_ms": 1000, "end_ms": 2000},
                                                           "a pause", 0.9))))
            self.assertEqual(window.editor.project.duration_ms, 6500 - 1000, "Applied to the open sequence")
            self.assertEqual(panel.runs.count(), 1, "The Why tab lists the run")
            why = panel.trace_view.toPlainText()
            self.assertIn("Clean a talk with scripted test: ready", why)
            self.assertIn("Fades at audio cuts, music under speech", why, "The rule that added the fade step")
            self.assertIn("Checked every step on a copy of the project", why)
            trace = window.vidu.traces.traces()[-1]
            self.assertEqual(trace.applied, [0, 1])
            self.assertEqual(window.auto_edit_panel.plan_buttons["learned"].text(), "Vidu Panel...")
            window.vidu.show("why")
            self.assertEqual(panel.tabs.currentIndex(), panel.tab_names.index("why"))
            self.assertEqual(panel.tab_names[0], "tools", "Auto Edit's tools are Vidu's first tab")
        finally:
            self._close(window)

    def test_a_caption_correction_becomes_a_memory_that_fixes_later_captions(self):
        window = self._window()
        try:
            vidu = window.vidu
            track = window.editor.add_track("Video")
            window.editor.rename_track(track, "Captions")
            clip = window.editor.add_graphic(Graphic(kind="text", text="Jinah said hello"), track, 0, 2000, name="Caption")
            self.assertTrue(window._edit(lambda: window.editor.update_graphic(
                clip, Graphic(kind="text", text="Jinnah said hello"))))
            self.app.processEvents()
            inbox = vidu.data.suggestions.inbox()
            self.assertEqual([card.kind for card in inbox], ["spelling"])
            card = inbox[0]
            self.assertEqual(card.sentence, 'Remember that "Jinah" is spelled "Jinnah"?')
            self.assertEqual(card.evidence[0]["project"], "Talk")
            self.assertEqual(window.auto_edit_panel.plan_buttons["learned"].text(), "Vidu Panel (1)...")
            commands = self._commands()
            vidu.handle("approve", card.id)
            memories = vidu.data.memory.items()
            self.assertEqual([(m.kind, m.data["right"], m.data["wrong"], m.source) for m in memories],
                             [("spelling", "Jinnah", ["Jinah"], "correction")])
            self.assertEqual(vidu.data.suggestions.inbox(), [])
            self.assertEqual(commands, ["rule.approve"], "Approved through a command (logged, no undo step)")
            cues, words, note = vidu.spell_transcript([[0, 1000, "Jinah again"]], [[0, 500, "Jinah"], [500, 1000, "again"]])
            self.assertEqual((cues[0][2], words[0][2]), ("Jinnah again", "Jinnah"))
            self.assertIn("spelled the names as you taught it", note)
            self.assertEqual(vidu.data.memory.items()[0].uses, 1)
            values, note = vidu.spell_values({"text:1": "Jinah speaks", "color:1": "#Jinah"}, {"text:1"})
            self.assertEqual(values, {"text:1": "Jinnah speaks", "color:1": "#Jinah"})
            self.assertIn("Jinnah speaks", note)
            vidu.handle("memory_forget", memories[0].id)
            self.assertEqual(vidu.data.memory.items(), [])
            cues, _words, note = vidu.spell_transcript([[0, 1000, "Jinah again"]], None)
            self.assertEqual((cues[0][2], note), ("Jinah again", ""), "Forgotten: no effect from the next use on")
            self.assertEqual(commands[-1], "memory.forget")
        finally:
            self._close(window)

    def test_an_approved_rule_shapes_the_next_run_until_it_is_switched_off(self):
        window = self._window()
        try:
            vidu = window.vidu
            clip_id = window.editor.project.clips[0].id
            split = ("clip.split", {"clip_id": clip_id, "position_ms": 600}, "a breath", 0.9)
            ticks = [self._plan(window, ScriptedModel(plan_answer(split)))]
            self.assertEqual(ticks[-1], [0, 1], "Sure of the split: applied (with the fade rule's step)")
            window.editor.undo()  # The talk as it was, for the next plan.
            rule_id = window.editor.rule_create("No splits", "Never split a talk.", "preference",
                                                {"avoid_command": "clip.split"})
            self.assertTrue(rule_id.startswith("rule-"))
            ticks.append(self._plan(window, ScriptedModel(plan_answer(split))))
            trace = vidu.traces.traces()[-1]
            self.assertIn(rule_id, trace.rules_used, "The trace shows the rule shaped the run")
            self.assertNotIn(0, ticks[-1], "The avoided command is proposed unticked: not applied")
            # Only Cutroom's own fade step was sure, and alone it is no edit: nothing is applied, and the status bar
            # sends the owner to 4 Review (the owner's decision: Auto Edit applies only what it is sure of).
            self.assertEqual(ticks[-1], [])
            self.assertIn("applied nothing", window.statusBar().currentMessage())
            self.assertEqual(len(window.editor.project.clips), 1, "The talk was not split")
            self.assertEqual(vidu.data.rules.get(rule_id).stats["used"], 1)
            window.editor.rule_disable(rule_id)
            ticks.append(self._plan(window, ScriptedModel(plan_answer(split))))
            self.assertIn(0, ticks[-1], "Switched off: the next run no longer applies it")
            self.assertNotIn(rule_id, vidu.traces.traces()[-1].rules_used)
            window.auto_edit.settings.choose("plan", "lmstudio")  # Another provider: the rules and memories stay.
            import rules_engine  # The starter rules and the one approved: they stay with another provider.
            self.assertEqual(len(vidu.data.rules.rules()), len(rules_engine.STARTER) + 1)
        finally:
            self._close(window)

    def test_rejected_suggestions_stay_away_and_edited_starter_rules_survive_a_restart(self):
        data_dir = self.folder / f"appdata-{uuid.uuid4().hex[:8]}"
        window = self._window(data_dir)
        try:
            vidu = window.vidu
            learning = window.auto_edit.learning
            from auto_plan import Plan, Step
            for project in ("Talk 1", "Talk 1", "Talk 2"):
                plan = Plan("clean_talk", "s", [Step("transition.add", {"start_ms": 1000}, "soft", 0.5)])
                learning.record_plan(plan, [], project=project, project_id=project.lower())
            vidu.refresh()
            inbox = vidu.data.suggestions.inbox()
            self.assertEqual([card.id for card in inbox], ["avoid:clean_talk:transition.add"])
            panel = window.vidu_panel  # Built when first shown or asked for; a card is shown in it.
            panel.inbox.setCurrentRow(0)  # As the owner clicks the card: the panel asks, the controller shows it.
            self.app.processEvents()
            self.assertIn("Vidu noticed", panel.card.toPlainText())
            self.assertIn("What it would have changed", panel.card.toPlainText())
            self.assertEqual(panel.inbox.count(), 1)
            vidu.handle("reject", inbox[0].id)
            self.assertEqual(vidu.data.suggestions.inbox(), [])
            for project in ("Talk 3", "Talk 4"):
                plan = Plan("clean_talk", "s", [Step("transition.add", {"start_ms": 1000}, "soft", 0.5)])
                learning.record_plan(plan, [], project=project, project_id=project.lower())
            self.assertEqual(vidu.data.suggestions.inbox(), [], "Rejected: not proposed again with a little more evidence")
            version = window.editor.rule_update("starter.captions.reading_speed",
                                                {"action": {"check": "caption_reading_speed", "max_cps": 15.0}})
            self.assertEqual(version, 2)
        finally:
            self._close(window)
        again = self._window(data_dir)  # A restart: the same data folder.
        try:
            rule = again.vidu.data.rules.get("starter.captions.reading_speed")
            self.assertEqual((rule.action["max_cps"], rule.version), (15.0, 2))
            self.assertEqual(again.vidu.data.suggestions.inbox(), [])
            self.assertEqual([r.version for r in again.vidu.data.rules.history(rule.id)], [1])
        finally:
            self._close(again)

    def test_complete_edit_applies_directly_with_no_dialog(self):
        """The owner's decisions P18, Q5, X2 (12 November 2026): Complete Edit applies to the open sequence as one
        undo, after a checkpoint, and nothing modal opens before or after it; a plan with no proposal sure enough
        applies nothing and waits for 4 Review."""
        window = self._window()
        try:
            controller = window.auto_edit
            extract = ("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause", 0.9)
            with mock.patch.object(controller.settings, "provider", return_value=ScriptedModel(plan_answer(extract))), \
                    mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch.object(QDialog, "exec", _no_review), \
                    mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                controller.complete_edit("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None and controller.last_change))
            window._error.assert_not_called()
            self.assertEqual(window.editor.project.sequence_names, ["Sequence 1"], "In the open sequence")
            self.assertEqual(window.editor.project.duration_ms, 6500 - 1000)
            self.assertEqual(window.vidu.traces.traces()[-1].applied, [0, 1])
            self.assertIn("Auto Edit applied 2 changes to this sequence. Ctrl+Z undoes them all",
                          window.statusBar().currentMessage())
            self.assertIsNone(controller.draft)
            self.assertEqual(controller.learning.entries()[-1]["type"], "plan")
            self.assertEqual(len(controller.checkpoints.list(window.editor.project.id)), 1)
            window.editor.undo()
            self.assertEqual(window.editor.project.duration_ms, 6500, "Complete Edit is one undo")
            # Not sure of anything: nothing is applied, the status bar points to 4 Review, the plan waits there.
            unsure = ("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a guess", 0.2)
            with mock.patch.object(controller.settings, "provider", return_value=ScriptedModel(plan_answer(unsure))), \
                    mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                controller.complete_edit("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None
                                      and "applied nothing" in window.statusBar().currentMessage()))
            self.assertIn("4 Review", window.statusBar().currentMessage())
            self.assertEqual(window.editor.project.duration_ms, 6500)
            self.assertIsNotNone(controller.draft)
            self.assertFalse(hasattr(window.preferences, "vidu_review_first"), "Review First is gone")
        finally:
            self._close(window)

    def test_complete_edit_asks_preview_first_or_direct_final_export_every_time(self):
        """The owner's decision P12: every Complete Edit asks at the start, after the AI mode question; Cancel starts
        nothing; Direct Final Export is the same edit and checkpoint, then the window's export_direct; Preview First
        exports nothing; an edit that applied nothing is not exported."""
        window = self._window()
        try:
            controller = window.auto_edit
            order = []
            mode = controller.video_mode
            controller.video_mode = lambda **kw: (order.append("mode"), mode(**kw))[1]
            exported = mock.Mock(return_value=True)
            window.export_direct = exported
            extract = ("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause", 0.9)

            def asked(answer):
                return lambda parent, *_summary, **_hide: (order.append("finish"), answer)[1]  # R46: + summary
            with mock.patch.object(auto_edit_ui, "ask_finish_choice", asked(None)), \
                    mock.patch.object(controller, "analyze") as analyze:
                controller.complete_edit("clean_talk")
            analyze.assert_not_called()
            self.assertIn("did not start", window.statusBar().currentMessage())
            self.assertEqual(order, ["mode", "finish"], "Asked after the AI mode question")
            for answer, calls in (("preview", 0), ("export", 1)):
                with mock.patch.object(controller.settings, "provider",
                                       return_value=ScriptedModel(plan_answer(extract))), \
                        mock.patch.object(auto_edit_ui, "ask_finish_choice", asked(answer)), \
                        mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                        mock.patch("auto_edit_window.QMessageBox.question",
                                   return_value=QMessageBox.StandardButton.No):
                    controller.last_change = None
                    controller.complete_edit("clean_talk")
                    self.assertTrue(_wait(self.app, lambda: controller.job is None and controller.last_change))
                self.assertEqual(exported.call_count, calls, answer)
                window.editor.undo()
            exported.assert_called_once_with("Complete Edit")
            self.assertEqual(len(controller.checkpoints.list(window.editor.project.id)), 2, "A checkpoint each time")
            self.assertEqual(order.count("finish"), 3, "Asked every time; nothing is remembered")
            unsure = ("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a guess", 0.2)
            with mock.patch.object(controller.settings, "provider", return_value=ScriptedModel(plan_answer(unsure))), \
                    mock.patch.object(auto_edit_ui, "ask_finish_choice", asked("export")), \
                    mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                    mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                controller.complete_edit("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None
                                      and "Nothing was exported" in window.statusBar().currentMessage()))
            self.assertEqual(exported.call_count, 1, "Nothing applied: nothing exported")
            window._error.assert_not_called()
        finally:
            self._close(window)

    def test_the_finish_question_has_no_preselected_answer(self):
        """P12: neither Preview First nor Direct Final Export is the default; Enter chooses nothing."""
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        dialog = auto_edit_ui.FinishChoiceDialog()
        self.addCleanup(dialog.deleteLater)
        buttons = list(dialog.choice_buttons.values())
        self.assertEqual([button.text() for button in buttons], ["Preview First", "Direct Final Export"])
        self.assertTrue(all(not button.isDefault() and not button.autoDefault() for button in buttons))
        dialog.show()
        self.app.processEvents()
        QTest.keyClick(dialog, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible(), "Enter picks no finish")
        self.assertIsNone(dialog.choice)
        dialog.choice_buttons["export"].click()
        self.assertEqual((dialog.choice, dialog.result()), ("export", QDialog.DialogCode.Accepted))
        with mock.patch.object(auto_edit_ui.FinishChoiceDialog, "exec", return_value=0):
            self.assertIsNone(auto_edit_ui.ask_finish_choice(None), "Cancel starts nothing")

    def test_the_numbered_steps_and_remember_this(self):
        window = self._window()
        try:
            controller = window.auto_edit
            clip_id = window.editor.project.clips[0].id
            model = ScriptedModel(plan_answer(("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause", 0.9),
                                              ("clip.split", {"clip_id": clip_id, "position_ms": 600}, "a guess", 0.2)))
            with mock.patch.object(controller.settings, "provider", return_value=model), \
                    mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                controller.step("analyze", "clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None and "analyzed" in
                                      window.statusBar().currentMessage()))
                self.assertIn("2 pause(s)", window.statusBar().currentMessage())
                controller.step("apply", "clean_talk")
                self.assertIn("no plan yet", window.statusBar().currentMessage().lower())
                controller.step("plan", "clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None and controller.draft is not None))
            self.assertEqual([step.cmd for step in controller.draft["plan"].steps],
                             ["timeline.extract", "clip.split", "audio.cut_fades"])
            self.assertEqual(window.editor.project.sequence_name, "Sequence 1", "Planned only: nothing applied")
            controller.step("check", "clean_talk")
            self.assertIn("3 proposal(s) pass, 0 do not", window.statusBar().currentMessage())
            self.assertEqual(window.vidu.traces.traces()[-1].steps[-1].title, "Checked again (3 Check)")

            def tick_all(dialog):
                self.assertEqual(dialog.mode, "keep")
                dialog.set_ticked([0, 1, 2])
                return QDialog.DialogCode.Accepted
            with mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", tick_all):
                controller.step("review", "clean_talk")
            self.assertEqual(controller.draft["ticked"], [0, 1, 2])
            controller.step("apply", "clean_talk")
            self.assertEqual(window.editor.project.sequence_names, ["Sequence 1"], "Applied to the open sequence")
            self.assertEqual(window.editor.project.duration_ms, 6500 - 1000)
            self.assertEqual(len(window.editor.project.clips), 3, "The split was applied too: 3 parts of the talk")
            self.assertIsNone(controller.draft)
            # Remember This... (Auto Edit menu): a memory through the memory.remember command.

            def fill(dialog):
                dialog.kind.setCurrentIndex([dialog.kind.itemData(i) for i in range(dialog.kind.count())].index("dislike"))
                dialog.text.setText("Never zoom on Arabic quotations.")
                return QDialog.DialogCode.Accepted
            commands = self._commands()
            with mock.patch.object(vidu_panel.MemoryDialog, "exec", fill):
                window.vidu.handle("memory_new")
            memories = window.vidu.data.memory.items()
            self.assertEqual([(m.kind, m.text, m.source) for m in memories],
                             [("dislike", "Never zoom on Arabic quotations.", "remember")])
            self.assertEqual(commands, ["memory.remember"])
            self.assertEqual(window.editor.project.duration_ms, 6500 - 1000, "No project change")
        finally:
            self._close(window)


if __name__ == "__main__":
    unittest.main()
