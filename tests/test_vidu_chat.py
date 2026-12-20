"""Vidu's chat (vidu_chat.py; owner's decisions 69-72, 17 Nov 2026): one chat window at the top of the Vidu panel.

Send says back what Vidu read and starts the edit through the controller's callback; Enter sends and Shift+Enter
starts a new line; the AI that plans is Qwen (Ollama) unless the owner chose another, and his choice is saved in
AISettings; each project's chat is kept in the window's data folder and comes back; progress and the end of the edit
appear as lines; a follow-up carries the earlier words, its own words winning; nothing modal opens.
"""

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import ai_providers
import edit_brief
import vidu_chat
from ai_providers import AISettings, ProviderInfo
from vidu_chat import ChatRequest, EditWatcher, ViduChat


class ChatCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.started: list[ChatRequest] = []
        self.explained: list[bool] = []

    def chat(self, *, settings=None, project="p1", **kwargs) -> ViduChat:
        kwargs.setdefault("start", self.started.append)
        kwargs.setdefault("explain", lambda: self.explained.append(True))
        chat = ViduChat(data_dir=self.data, settings=settings, **kwargs)
        self.addCleanup(lambda: shiboken6.isValid(chat) and shiboken6.delete(chat))
        chat.set_target(project, "Friday Bayan", "Main")
        return chat

    def texts(self, chat, who=None, kind=None) -> list[str]:
        return [item["text"] for item in chat.messages
                if (who is None or item["who"] == who) and (kind is None or item["kind"] == kind)]


class TestSending(ChatCase):
    def test_send_calls_the_start_callback_with_the_words(self):
        chat = self.chat()
        chat.input.setPlainText("  make a one-minute   short with captions ")
        chat.send_button.click()
        self.assertEqual(len(self.started), 1)
        request = self.started[0]
        self.assertEqual(request.words, "make a one-minute short with captions")
        self.assertEqual(request.said, request.words)
        self.assertEqual(request.project_id, "p1")
        self.assertEqual(chat.input.toPlainText(), "", "The box is empty for the next line")
        self.assertEqual(self.texts(chat, "owner"), ["make a one-minute short with captions"])

    def test_the_reply_says_what_was_read_a_short_of_about_60_seconds(self):
        chat = self.chat()
        request = chat.send("make a one-minute short with captions")
        self.assertEqual(request.goal, "daily_short")
        self.assertEqual(request.instruction.length_s, 60.0)
        self.assertEqual(request.instruction.platform, "shorts")
        reply = self.texts(chat, "vidu")[0]
        self.assertEqual(reply, request.reply)
        self.assertIn("Short", reply)
        self.assertIn("about 60 s", reply)
        self.assertTrue(reply.startswith("I will make"), reply)
        # The same reading Complete Edit makes of the same words (one reader, edit_brief).
        self.assertEqual(request.instruction.to_dict(), edit_brief.parse_instruction(request.words).to_dict())

    def test_an_empty_line_sends_nothing(self):
        chat = self.chat()
        self.assertIsNone(chat.send("   \n "))
        self.assertEqual(self.started, [])
        self.assertEqual(chat.messages, [])

    def test_enter_sends_and_shift_enter_starts_a_new_line(self):
        chat = self.chat()
        chat.input.setFocus()
        QTest.keyClicks(chat.input, "make a short")
        QTest.keyClick(chat.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyClicks(chat.input, "with captions")
        self.assertEqual(self.started, [], "Shift+Enter does not send")
        self.assertEqual(chat.input.toPlainText(), "make a short\nwith captions")
        QTest.keyClick(chat.input, Qt.Key.Key_Return)
        self.assertEqual([request.said for request in self.started], ["make a short with captions"])
        chat.edit_done("Done.")
        QTest.keyClicks(chat.input, "make it calm")
        QTest.keyClick(chat.input, Qt.Key.Key_Enter)  # The number pad's Enter sends too.
        self.assertEqual(len(self.started), 2)

    def test_while_an_edit_runs_a_new_line_waits_and_stays_in_the_box(self):
        chat = self.chat()
        chat.send("make a one-minute short with captions")
        chat.input.setPlainText("make it calm")
        chat.send_button.click()
        self.assertEqual(len(self.started), 1, "No second edit while the first one runs")
        self.assertEqual(chat.input.toPlainText(), "make it calm")
        self.assertEqual(self.texts(chat, "vidu")[-1], vidu_chat.BUSY_TEXT)
        chat.edit_done("Auto Edit applied 4 changes to this sequence.")
        chat.send_button.click()
        self.assertEqual(len(self.started), 2)

    def test_a_start_that_refuses_is_said_in_the_chat(self):
        def refuse(_request):
            raise ValueError("Auto Edit is not available in this window, so the words were not used.")
        chat = self.chat(start=refuse)
        chat.send("make a short")
        self.assertFalse(chat.busy)
        self.assertEqual(chat.messages[-1]["kind"], "failed")
        self.assertIn("not available", chat.messages[-1]["text"])

    def test_a_quick_command_that_ran_starts_no_edit(self):
        chat = self.chat(quick=lambda words: "Undone: the last change." if words == "undo" else None)
        chat.send("undo")
        self.assertEqual(self.started, [])
        self.assertEqual(self.texts(chat, "vidu"), ["Undone: the last change."])
        chat.send("make a short")
        self.assertEqual(len(self.started), 1, "Words that are no quick command go on to the edit")

    def test_the_start_questions_are_asked_until_the_defaults_say_otherwise(self):
        self.assertEqual(vidu_chat.START_DEFAULTS, {"finish": "", "ai_mode": ""})
        request = self.chat().send("make a short")
        self.assertEqual(request.defaults, {"finish": "", "ai_mode": ""}, "Empty: the controller asks as today")
        with mock.patch.dict(vidu_chat.START_DEFAULTS, {"finish": "preview", "ai_mode": "local"}):
            request = self.chat(project="p2").send("make a short")
        self.assertEqual(request.defaults, {"finish": "preview", "ai_mode": "local"})


class TestFollowUps(ChatCase):
    def test_a_follow_up_carries_the_earlier_words(self):
        chat = self.chat()
        chat.send("make a one-minute short with captions")
        chat.edit_done("Auto Edit applied 4 changes.")
        request = chat.send("make the title bigger")
        self.assertTrue(request.follow_up)
        self.assertTrue(request.words.startswith("make the title bigger; "), request.words)
        self.assertIn("short with captions", request.words)
        self.assertEqual(request.goal, "daily_short", "The earlier Short is still the video")
        self.assertIn("bigger", request.instruction.unread, "The words no rule reads go on to the model")
        self.assertTrue(request.reply.startswith("A change to the edit before:"), request.reply)

    def test_the_new_words_win_over_the_earlier_ones(self):
        words = vidu_chat.with_context("make it 30 seconds", "make a one-minute short with captions")
        reading = edit_brief.parse_instruction(words)
        self.assertEqual(reading.length_s, 30.0, words)
        self.assertEqual(reading.goal, "daily_short", words)
        self.assertEqual(reading.platform, "shorts", words)
        self.assertNotIn("one-minute", words)

    def test_a_new_kind_of_video_is_not_a_follow_up(self):
        chat = self.chat()
        chat.send("make a one-minute short with captions")
        chat.edit_done("Done.")
        request = chat.send("a calm bayan for youtube, 5 minutes")
        self.assertFalse(request.follow_up)
        self.assertEqual(request.words, "a calm bayan for youtube, 5 minutes")
        self.assertEqual(request.instruction.length_s, 300.0)

    def test_a_question_is_marked_for_the_controller(self):
        chat = self.chat()
        chat.send("make a one-minute short with captions")
        chat.edit_done("Done.")
        request = chat.send("why did you cut at 1:20?")
        self.assertTrue(request.question)
        self.assertTrue(request.follow_up, "For now a question goes on like a follow-up")
        self.assertFalse(vidu_chat.is_question("make it calm"))
        self.assertTrue(vidu_chat.is_question("kyun kata?"))


class TestProgressAndDone(ChatCase):
    def test_progress_lines_then_what_changed(self):
        chat = self.chat()
        chat.send("make a one-minute short with captions")
        self.assertTrue(chat.busy)
        chat.edit_progress("Complete Edit is listening for talk in the video...")
        chat.edit_progress("Qwen is reading the talk: 10%")
        chat.edit_progress("Qwen is reading the talk: 40%")
        chat.edit_progress("Qwen is reading the talk: 40%")
        self.assertEqual(self.texts(chat, kind="progress"),
                         ["Complete Edit is listening for talk in the video...", "Qwen is reading the talk: 40%"],
                         "A counting line replaces itself; the same line twice shows once")
        self.assertEqual(len(chat.rows()), len(chat.messages), "What is shown is what the chat holds")
        chat.edit_done("Auto Edit made the new sequence 'Short 1'; the original sequence is unchanged.")
        self.assertFalse(chat.busy)
        done = chat.messages[-1]
        self.assertEqual(done["kind"], "done")
        self.assertEqual(done["text"], "Done. Auto Edit made the new sequence 'Short 1'; the original sequence is "
                                       "unchanged.")
        button = chat.rows()[-1].explain_button
        self.assertEqual(button.text(), "What Changed and Why")
        button.click()
        self.assertEqual(self.explained, [True])

    def test_each_progress_step_is_written_with_its_time(self):
        # Stage 4 (1 Dec 2026): a 54 s video took 59 minutes and nothing said which step took the time.
        chat = self.chat()
        chat.send("make a short")
        chat.edit_progress("Looking at frames of the video...")
        chat.edit_progress("Looking at frames of the video...")
        chat.edit_progress("Asking the model for a plan...")
        lines = (Path(self.data) / "vidu" / "steps.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual([line.split("\t")[2] for line in lines],
                         ["Looking at frames of the video...", "Asking the model for a plan..."])
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\tp1\t")

    def test_the_last_status_line_is_not_said_twice(self):
        chat = self.chat()
        chat.send("make a short")
        chat.edit_progress("Planning...")
        chat.edit_progress("Auto Edit applied 2 changes to this sequence.")
        chat.edit_done("Auto Edit applied 2 changes to this sequence.")
        self.assertEqual(self.texts(chat, "vidu")[-2:], ["Planning...", "Done. Auto Edit applied 2 changes to this "
                                                                        "sequence."])
        self.assertEqual(len(chat.rows()), len(chat.messages))

    def test_replace_progress_moves_one_line_on(self):
        """A skill run's progress (vidu_window._skill_progress) keeps ONE moving line, through a public method."""
        chat = self.chat()
        chat.add("owner", "make a faceless short about water")
        first = chat.replace_progress(None, "Faceless Shorts: writing the script")
        second = chat.replace_progress(first, "Faceless Shorts: voicing it")
        self.assertEqual(self.texts(chat, kind="progress"), ["Faceless Shorts: voicing it"])
        self.assertEqual(len(chat.rows()), 2, "The old progress row is gone from the column too")
        chat.add("vidu", "A note in between.")
        chat.replace_progress(second, "Faceless Shorts: drawing the shots")
        self.assertEqual(self.texts(chat, kind="progress"),
                         ["Faceless Shorts: voicing it", "Faceless Shorts: drawing the shots"],
                         "A line that is no longer the last one stays")

    def test_progress_after_the_end_is_not_shown(self):
        chat = self.chat()
        chat.edit_progress("Planning...")
        self.assertEqual(chat.messages, [], "No edit runs: no progress line")

    def test_an_edit_that_changed_nothing_has_no_link(self):
        chat = self.chat()
        chat.send("make a short")
        chat.edit_done("Auto Edit's proposals changed nothing in this sequence.", changed=False)
        self.assertTrue(chat.messages[-1]["text"].startswith("I finished, but nothing was changed."))
        self.assertFalse(hasattr(chat.rows()[-1], "explain_button"))

    def test_failed_and_not_started_are_said(self):
        chat = self.chat()
        chat.send("make a short")
        chat.edit_failed("The model could not plan: Ollama is not running.")
        self.assertEqual(chat.messages[-1]["text"], "The edit stopped: The model could not plan: Ollama is not "
                                                    "running.")
        chat.send("make a short")
        chat.edit_not_started("Complete Edit did not start: choose Preview First or Direct Final Export.")
        self.assertFalse(chat.busy)
        self.assertTrue(chat.messages[-1]["text"].startswith("The edit did not start."))

    def test_the_watcher_follows_the_edit_to_its_end(self):
        chat = self.chat()
        state = {"busy": False, "change": None, "status": ""}
        watcher = EditWatcher(chat, busy=lambda: state["busy"], status=lambda: state["status"],
                              marker=lambda: state["change"])

        def start(_request):
            state["busy"], state["status"] = True, "Complete Edit is planning..."
            watcher.progress("Complete Edit is listening for talk in the video...")  # Before the start returns.
        chat.set_callbacks(start=start)
        watcher.begin()
        chat.send("make a one-minute short with captions")
        self.assertTrue(watcher.started())
        watcher.progress("Planning: 50%", 0.5)
        watcher.check()
        self.assertTrue(chat.busy, "Still working: not done yet")
        state.update(busy=False, change=object(), status="Auto Edit applied 3 changes to this sequence.")
        watcher.check()
        self.assertFalse(watcher.watching)
        self.assertEqual(chat.messages[-1]["text"], "Done. Auto Edit applied 3 changes to this sequence.")
        self.assertEqual(self.texts(chat, kind="progress"),
                         ["Complete Edit is listening for talk in the video...", "Planning: 50%"])
        watcher.progress("A late status line.")
        self.assertNotIn("A late status line.", self.texts(chat), "After the end the watcher passes nothing on")

    def test_the_watcher_says_when_the_start_question_was_closed(self):
        chat = self.chat()
        watcher = EditWatcher(chat, busy=lambda: False, status=lambda: "Complete Edit did not start: choose "
                                                                         "Preview First or Direct Final Export.",
                              marker=lambda: None)
        watcher.begin()
        chat.send("make a short")
        self.assertFalse(watcher.started())
        self.assertFalse(chat.busy)
        self.assertIn("did not start", chat.messages[-1]["text"])


class TestEngine(ChatCase):
    def settings(self) -> AISettings:
        return AISettings(self.data, secrets=mock.Mock())

    def test_qwen_is_the_default_and_is_saved_with_the_first_edit(self):
        settings = self.settings()
        chat = self.chat(settings=settings)
        self.assertEqual(chat.current_engine(), "ollama")
        self.assertEqual(chat.engine.itemData(0), "ollama")
        self.assertIn("Qwen", chat.engine.itemText(0))
        self.assertIn("default", chat.engine.itemText(0))
        self.assertFalse(settings.chosen("plan"), "Showing the list saves nothing")
        request = chat.send("make a short")
        self.assertEqual(request.engine, "ollama")
        self.assertEqual(settings.choice("plan")["provider"], "ollama")
        self.assertEqual(settings.choice("plan")["model"], ai_providers.PROVIDERS["ollama"].model)

    def test_the_owners_choice_is_saved_and_shown_next_time(self):
        settings = self.settings()
        chat = self.chat(settings=settings)
        chat.choose_engine("claude_cli")  # The owner, 17 Nov: Claude through the CLI, no API.
        self.assertEqual(AISettings(self.data, secrets=mock.Mock()).choice("plan")["provider"], "claude_cli")
        self.assertIn("I will plan with", self.texts(chat, "vidu")[-1])
        again = self.chat(settings=self.settings())
        self.assertEqual(again.current_engine(), "claude_cli")
        self.assertEqual(again.send("make a short").engine, "claude_cli")

    def test_settings_given_after_the_chat_is_built_show_the_owners_choice(self):
        # The window builds the chat first and gives it the settings later (vidu_window.attach_chat); the owner's
        # Claude (CLI) must then be shown, never the Qwen the empty list started with (17 Nov 2026).
        self.settings().choose("plan", "claude_cli", "opus", "")
        chat = self.chat()
        self.assertEqual(chat.current_engine(), "ollama")
        chat.settings = self.settings()
        chat.refresh_engines()
        self.assertEqual(chat.current_engine(), "claude_cli")
        self.assertEqual(chat.send("make a short").engine, "claude_cli")

    def test_cutroom_s_own_local_model_is_hidden(self):
        """The owner (17 Nov 2026): Cutroom's own llama.cpp model is "not needed" - its files were deleted; hidden."""
        chat = self.chat(settings=self.settings())
        ids = [chat.engine.itemData(index) for index in range(chat.engine.count())]
        self.assertNotIn("local", ids)
        import auto_edit_ui
        keyless = mock.patch.object(ai_providers.AISettings, "key", return_value="")
        keyless.start()
        self.addCleanup(keyless.stop)
        dialog = auto_edit_ui.ModelSettingsDialog(self.settings())
        self.addCleanup(dialog.deleteLater)
        shown = [dialog.provider.itemData(index) for index in range(dialog.provider.count())]
        self.assertNotIn("local", shown)
        chosen = self.settings()
        chosen.choose("plan", "local", "qwen3-4b")
        dialog = auto_edit_ui.ModelSettingsDialog(chosen)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("local", [dialog.provider.itemData(index) for index in range(dialog.provider.count())],
                      "kept in the list while it is the one chosen, so the dialog can show it")

    def test_no_ai_that_bills_through_an_api_key_is_offered(self):
        """The owner, 17 Nov 2026: "no API" - Qwen and the other models on this PC, and Claude (CLI) only."""
        chat = self.chat(settings=self.settings())
        ids = [chat.engine.itemData(index) for index in range(chat.engine.count())]
        for key in ("claude", "gemini", "openai"):
            self.assertNotIn(key, ids)
        self.assertIn("claude_cli", ids)
        with self.assertRaises(ValueError):
            chat.choose_engine("claude")

    def test_an_earlier_choice_of_model_is_kept(self):
        settings = self.settings()
        settings.choose("plan", "ollama", "qwen3.5:9b")
        chat = self.chat(settings=settings)
        chat.choose_engine("ollama")
        self.assertEqual(settings.choice("plan")["model"], "qwen3.5:9b")

    def test_a_claude_cli_provider_comes_right_after_qwen(self):
        cli = ProviderInfo("claude_cli", "Claude (CLI)", True, False, "", "", "Your Claude Code.")
        with mock.patch.dict(ai_providers.PROVIDERS, {"claude_cli": cli}):
            chat = self.chat(settings=self.settings())
            ids = [chat.engine.itemData(index) for index in range(chat.engine.count())]
            self.assertEqual(ids[:2], ["ollama", "claude_cli"])
            self.assertEqual(chat.engine.itemText(1), "Claude (CLI)")
        self.assertNotIn(ai_providers.NO_MODEL, ids, "The vision task's 'no model' cannot plan")


class TestHistory(ChatCase):
    def test_the_chat_is_kept_per_project_and_comes_back(self):
        chat = self.chat(project="talk-1")
        chat.send("make a one-minute short with captions")
        chat.edit_progress("Planning: 20%")
        chat.edit_done("Auto Edit applied 3 changes to this sequence.")
        path = self.data / "vidu" / "chat" / "talk-1.json"
        self.assertTrue(path.is_file())
        kept = [item["text"] for item in chat.messages if item["kind"] != "progress"]

        again = self.chat(project="talk-1")
        self.assertEqual([item["text"] for item in again.messages], kept, "Progress lines are not kept")
        self.assertEqual(len(again.rows()), len(kept))
        self.assertTrue(again.empty.isHidden())
        follow = again.send("make it 30 seconds")
        self.assertTrue(follow.follow_up, "The earlier words come back with the chat")
        self.assertEqual(follow.instruction.length_s, 30.0)
        self.assertEqual(follow.goal, "daily_short")

        other = self.chat(project="talk-2")
        self.assertEqual(other.messages, [])
        self.assertEqual(other.rows(), [])
        other.set_target("talk-1", "Friday Bayan")
        self.assertEqual(other.messages[0]["text"], "make a one-minute short with captions")

    def test_the_history_is_written_safely_and_survives_damage(self):
        chat = self.chat(project="p/1:x")
        chat.send("make a short")
        path = vidu_chat.history_path(self.data, "p/1:x")
        self.assertEqual(path.parent, self.data / "vidu" / "chat", "A project id never leaves the chat folder")
        chat.edit_done("Done.")
        self.assertTrue(path.with_name(path.name + ".bak1").is_file(), "The file it replaced is kept")
        path.write_text("{ half written", encoding="utf-8")
        with self.assertLogs("cutroom", "WARNING"):
            again = self.chat(project="p/1:x")
        self.assertEqual(again.messages[0]["text"], "make a short", "The last good copy came back")

    def test_without_a_data_folder_nothing_is_written(self):
        chat = ViduChat(start=self.started.append)
        self.addCleanup(lambda: shiboken6.delete(chat))
        chat.set_target("p1", "Video")
        chat.send("make a short")
        self.assertEqual(list(self.data.iterdir()), [])


class TestWhatTheOwnerSees(ChatCase):
    def test_use_for_names_the_open_video_and_sequence(self):
        chat = self.chat()
        self.assertEqual(chat.target.text(), 'Use for: Friday Bayan - sequence "Main"')
        chat.set_target("p1", "", "")
        self.assertEqual(chat.target.text(), "Use for: Untitled video")

    def test_messages_are_plain_text_never_html(self):
        chat = self.chat()
        chat.send("<b>make</b> a short")
        bubble = chat.rows()[0].bubble
        self.assertEqual(bubble.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(bubble.text(), "<b>make</b> a short")

    def test_the_empty_chat_says_what_to_type(self):
        chat = self.chat(project="new")
        self.assertFalse(chat.empty.isHidden())
        self.assertIn("one-minute Short with captions", chat.empty.text())
        chat.send("make a short")
        self.assertTrue(chat.empty.isHidden())

    def test_nothing_modal_opens_in_a_whole_conversation(self):
        def no_dialog(*_args, **_kwargs):
            raise AssertionError("A dialog opened")
        with mock.patch.object(QDialog, "exec", no_dialog), mock.patch.object(QMessageBox, "exec", no_dialog):
            chat = self.chat(settings=AISettings(self.data, secrets=mock.Mock()))
            chat.choose_engine("ollama")
            chat.send("make a one-minute short with captions")
            chat.edit_progress("Planning: 10%")
            chat.edit_done("Auto Edit applied 2 changes.")
            chat.rows()[-1].explain_button.click()
            chat.send("why did you cut at 1:20?")
            chat.edit_failed("Stopped.")
        self.assertIsNone(QApplication.activeModalWidget())

    def test_the_words_are_plain_and_short(self):
        chat = self.chat(settings=AISettings(self.data, secrets=mock.Mock()))
        chat.choose_engine("ollama")
        chat.send("make a one-minute short with captions")
        chat.send("make it calm")
        chat.edit_done("")
        chat.send("make a short")
        chat.edit_done("", changed=False)
        chat.send("make a short")
        chat.edit_failed("")
        words = [*(item["text"] for item in chat.messages if item["who"] == "vidu"), vidu_chat.EMPTY_TEXT,
                 vidu_chat.PLACEHOLDER, vidu_chat.ENGINE_TIP, vidu_chat.BUSY_TEXT, vidu_chat.NO_START_TEXT,
                 chat.target.text(), chat.send_button.toolTip()]
        for line in words:
            self.assertNotRegex(line, r"None|\{|\}|Traceback|\bnull\b", line)
            for sentence in re.split(r"(?<=[.!?])\s+", line):
                self.assertLessEqual(len(sentence.split()), 25, sentence)


if __name__ == "__main__":
    unittest.main()
