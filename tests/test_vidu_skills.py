"""His Nafay 3D skills from the Vidu chat and from Auto Edit > Vidu Skills (decision 84, 21 Nov 2026).

- The words: "make a faceless short about ...", "<topic> par faceless short banao", "make clips from this stream
  <link>", "is lambi video se shorts nikalo" and the AI Video Editor by name go to the skill (edit_brief.skill_route);
  an ordinary edit request ("make a one minute short with captions", "make a short from this video") does not.
- In the window: the skill runs as a background job (skill_runner.run_route) with its steps as one moving progress
  line in the chat; the finished videos come in as NEW sequences (the content check, one undo step), then "What Vidu
  used" and POSTING.md in the chat; "stop" ends it and nothing comes in; a normal edit still starts Complete Edit.
- The menu: one entry per skill (with an icon) and Stop the Skill Run, each a documented menu command.

No Claude Code runs: skill_runner.run_route is replaced by a stand-in that returns small videos made here."""

import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QInputDialog

import edit_brief
import skill_runner
from content_policy import Verdict
from media_engine import discover_tools, probe_media
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _wait(app, condition, seconds=30):
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class SkillWordsTests(unittest.TestCase):
    """edit_brief.skill_route: rules only, no model."""

    def test_a_faceless_short_in_english_roman_urdu_and_urdu(self):
        route = edit_brief.skill_route("make a faceless short about patience in hard times, 45 seconds")
        self.assertEqual((route.skill, route.topic, route.seconds, route.style),
                         ("faceless-shorts", "patience in hard times", 45, ""))
        self.assertEqual(route.words, "make a faceless short about patience in hard times, 45 seconds")
        self.assertEqual(edit_brief.skill_route("sabr par faceless short banao").topic, "sabr")
        self.assertEqual(edit_brief.skill_route("faceless short banao: sabr ki fazilat").topic, "sabr ki fazilat")
        self.assertEqual(edit_brief.skill_route("صبر پر فیس لیس شارٹ بناؤ").topic, "صبر")
        route = edit_brief.skill_route("make a faceless video about the moon landing in the deep-dive style please")
        self.assertEqual((route.topic, route.style), ("the moon landing", "deep-dive"))
        self.assertIn("faceless Short about \"the moon landing\", in the deep-dive style,",
                      edit_brief.describe_skill(route))

    def test_clips_from_a_stream_a_link_a_file_or_the_long_video(self):
        route = edit_brief.skill_route("make clips from this stream https://www.youtube.com/watch?v=abc123.")
        self.assertEqual((route.skill, route.links, route.this_video, route.count),
                         ("stream-clips", ["https://www.youtube.com/watch?v=abc123"], False, 0))
        self.assertEqual(edit_brief.skill_route("make 3 clips from this video https://youtu.be/xyz").count, 3)
        for words in ("is lambi video se shorts nikalo", "اس لمبی ویڈیو سے شارٹس نکالو",
                      "extract shorts from this long video"):
            route = edit_brief.skill_route(words)
            self.assertEqual((route.skill, route.this_video, route.links), ("stream-clips", True, []), words)
        self.assertEqual(edit_brief.skill_route("is lambi video se teen shorts nikal do").count, 3)
        self.assertEqual(edit_brief.skill_route("is lambi video se do clips bana do").count, 2)
        self.assertEqual(edit_brief.skill_details("stream-clips", "bana do clips").count, 0, "'bana do' is a verb")
        route = edit_brief.skill_route('make 2 clips from "D:\\talks\\long bayan.mp4"')
        self.assertEqual((route.files, route.count, route.this_video), (["D:\\talks\\long bayan.mp4"], 2, False))
        route = edit_brief.skill_route("make 3 clips from GTA 6 streams")
        self.assertEqual((route.topic, route.count, route.links), ("GTA 6", 3, []))
        self.assertIn("3 clips from the biggest streams about \"GTA 6\"", edit_brief.describe_skill(route))

    def test_the_ai_video_editor_only_when_he_names_it(self):
        route = edit_brief.skill_route("edit this video with the AI Video Editor skill, warm-canvas style")
        self.assertEqual((route.skill, route.this_video), ("ai-video-editor", True))
        self.assertEqual(edit_brief.skill_route("nafay ki skill se edit karo").skill, "ai-video-editor")
        self.assertIsNone(edit_brief.skill_route("edit this video, warm and calm"))

    def test_an_ordinary_edit_request_is_not_a_skill(self):
        for words in ("make a one minute short with captions", "make a short from this video",
                      "is video se ek short banao", "make it calm and warm", "remove the pauses",
                      "add b-roll clips from my video library", "the title covers his face, never do that",
                      "make a 60 sec short with captions in urdu", "captions in Urdu", "", "   "):
            self.assertIsNone(edit_brief.skill_route(words), words)

    def test_stop_words(self):
        for words in ("stop", "Stop!", "cancel the skill", "ruko", "band karo", "stop it now", "روکو"):
            self.assertTrue(edit_brief.is_skill_stop(words), words)
        for words in ("stop adding zooms", "never stop the music", "make a faceless short", ""):
            self.assertFalse(edit_brief.is_skill_stop(words), words)

    def test_the_words_of_a_menu_box(self):
        route = edit_brief.skill_details("faceless-shorts", "patience, 30 seconds, stick-story")
        self.assertEqual((route.topic, route.seconds, route.style), ("patience", 30, "stick-story"))
        route = edit_brief.skill_details("stream-clips", "https://x.test/live 4 clips")
        self.assertEqual((route.links, route.count), (["https://x.test/live"], 4))
        self.assertEqual(edit_brief.skill_details("stream-clips", "chess").topic, "chess")
        self.assertTrue(edit_brief.skill_details("ai-video-editor", "warm").this_video)
        with self.assertRaises(ValueError):
            edit_brief.skill_details("nothing", "x")


class ViduSkillWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls._temp = tempfile.TemporaryDirectory(prefix="cutroom-vidu-skills-")
        cls.folder = Path(cls._temp.name)
        ffmpeg = discover_tools()[0]
        cls.talk = cls.folder / "talk.mp4"
        cls.made = []
        jobs = [(cls.talk, "testsrc2=s=320x180:r=30:d=3")]
        for name in ("short-a", "short-b"):
            path = cls.folder / "skill" / f"{name}.mp4"
            path.parent.mkdir(exist_ok=True)
            cls.made.append(path)
            jobs.append((path, "color=c=blue:s=360x640:r=30:d=1"))
        for path, picture in jobs:
            subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", picture, "-f", "lavfi", "-i",
                            "sine=f=440:d=3", "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt",
                            "yuv420p", "-c:a", "aac", str(path)], check=True, capture_output=True, timeout=120,
                           creationflags=NO_WINDOW)
        cls.posting = cls.folder / "skill" / "POSTING.md"
        cls.posting.write_text("# Title: Patience\nHashtags: #sabr #shorts\n", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def setUp(self):
        import main_window
        self.window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}",
                                             offer_recovery=False)
        self.addCleanup(self._close)
        self.window._error = mock.Mock()
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        self.window.editor.reset(editor.project, saved=True)
        self.window._refresh()
        self.window.auto_edit.settings.choose("plan", "ollama", "qwen3:4b")
        self.policy = mock.Mock()
        self.policy.check_file.return_value = Verdict("ok", 0.0)
        self.calls = []
        self.gate = threading.Event()
        self.files = [self.made[0]]
        self.failure = None
        for patcher in (mock.patch.object(skill_runner, "run_route", side_effect=self._run_route),
                        mock.patch.object(self.window, "content_policy", self.policy)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.window.vidu.show_chat()
        self.chat = self.window.vidu.chat

    def _close(self):
        self.gate.set()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def _run_route(self, route, *, data_dir, video=None, progress=None, cancel=None):
        """The stand-in for Claude Code running the skill: progress lines, then it waits for the test (or Stop)."""
        self.calls.append({"route": route, "data_dir": data_dir, "video": video,
                           "thread": threading.current_thread() is threading.main_thread()})
        progress("Claude Code started (opus); skills: faceless-shorts")
        progress("Running: render the shots 1/12")
        progress("Running: render the shots 2/12")
        while not self.gate.wait(0.05):
            if cancel is not None and cancel.is_set():
                raise InterruptedError("Stopped.")
        if self.failure:
            raise skill_runner.SkillError(self.failure)
        return skill_runner.SkillResult(route.skill, True, files=list(self.files), extras=[self.posting],
                                        style="inside-out", seconds=65, model="opus",
                                        tokens={"input": 1200, "output": 300, "cache_read": 900, "cache_write": 0})

    def texts(self):
        return [row["text"] for row in self.chat.messages]

    def test_his_words_run_the_skill_in_the_background_and_the_video_comes_in_as_a_new_sequence(self):
        vidu, editor = self.window.vidu, self.window.editor
        before = list(editor.project.sequence_names)
        with mock.patch.object(self.window.auto_edit, "complete_edit") as edit:
            sent = self.chat.send("make a faceless short about patience, 45 seconds")
            self.assertIsNone(sent, "not an edit of the timeline")
            edit.assert_not_called()
            self.assertTrue(_wait(self.app, lambda: any("2/12" in text for text in self.texts())))
        self.assertTrue(vidu.skill_running())
        self.assertFalse(self.chat.busy, "the chat stays free while the skill runs")
        self.assertIn("I will make a faceless Short about \"patience\", 45 s long, with your Faceless Shorts skill",
                      "\n".join(self.texts()))
        moving = [row for row in self.chat.messages if row.get("kind") == "progress"]
        self.assertEqual(len(moving), 1, "one progress line that moves on")
        self.assertEqual(moving[0]["text"], "Faceless Shorts: Running: render the shots 2/12")
        route = self.calls[0]["route"]
        self.assertEqual((route.skill, route.topic, route.seconds), ("faceless-shorts", "patience", 45))
        self.assertIsNone(self.calls[0]["video"])
        self.assertFalse(self.calls[0]["thread"], "the skill runs off the window's thread")
        self.assertEqual(self.calls[0]["data_dir"], Path(self.window.data_dir))
        self.gate.set()
        self.assertTrue(_wait(self.app, lambda: not vidu.skill_running()))
        names = editor.project.sequence_names
        self.assertEqual(names, [*before, "Faceless Shorts - short-a"])
        self.assertEqual(editor.project.sequence_name, "Faceless Shorts - short-a")
        self.assertEqual((editor.project.width, editor.project.height), (360, 640))
        self.policy.check_file.assert_any_call(self.made[0], media_type="Video")
        said = "\n".join(self.texts())
        self.assertIn("Done. 1 new sequence: Faceless Shorts - short-a.", said)
        self.assertIn("What Vidu used:", said)
        self.assertIn("- The skill: Faceless Shorts (Nafay 3D), run by Claude Code (opus)", said)
        self.assertIn("- Its style: inside-out.", said)
        self.assertIn("- Tokens: 1,200 read (900 of them from the cache), 300 written.", said)
        self.assertIn("Hashtags: #sabr #shorts", said)
        self.assertEqual(vidu.last_used[0], "What Vidu used:")
        editor.undo()  # One undo takes it out again.
        self.assertEqual(editor.project.sequence_names, before)

    def test_clips_from_the_long_video_on_the_timeline(self):
        vidu, editor = self.window.vidu, self.window.editor
        before = list(editor.project.sequence_names)
        self.files = list(self.made)
        self.gate.set()
        with mock.patch.object(self.window.auto_edit, "complete_edit") as edit:
            self.chat.send("is lambi video se shorts nikalo")
            self.assertTrue(_wait(self.app, lambda: self.calls and not vidu.skill_running()))
        edit.assert_not_called()
        route = self.calls[0]["route"]
        self.assertEqual((route.skill, route.this_video), ("stream-clips", True))
        self.assertEqual(self.calls[0]["video"].resolve(), self.talk.resolve())
        self.assertEqual(editor.project.sequence_names[len(before):],
                         ["Stream Clips - short-a", "Stream Clips - short-b"])
        self.assertIn("Done. 2 new sequences: Stream Clips - short-a, Stream Clips - short-b.", "\n".join(self.texts()))
        editor.undo()  # Both in one undo step.
        self.assertEqual(editor.project.sequence_names, before)

    def test_the_videos_wait_for_an_edit_that_runs_now(self):
        """A new sequence switches the timeline: never in the middle of a Complete Edit."""
        vidu, editor = self.window.vidu, self.window.editor
        before = list(editor.project.sequence_names)
        self.gate.set()
        with mock.patch.object(self.window.auto_edit, "job", object()):
            self.chat.send("make a faceless short about rain")
            self.assertTrue(_wait(self.app, lambda: any("come in when the edit" in text for text in self.texts())))
            _wait(self.app, lambda: False, seconds=1.5)  # A retry or two while the edit runs
            self.assertEqual(editor.project.sequence_names, before)
            self.assertTrue(vidu.skill_running())
        self.assertTrue(_wait(self.app, lambda: not vidu.skill_running()))
        self.assertEqual(editor.project.sequence_names, [*before, "Faceless Shorts - short-a"])
        self.assertEqual(sum("come in when the edit" in text for text in self.texts()), 1, "said once")

    def test_stop_in_the_chat_ends_it_and_nothing_comes_in(self):
        vidu, editor = self.window.vidu, self.window.editor
        before = list(editor.project.sequence_names)
        memories = len(vidu.data.memory.items())
        with mock.patch.object(self.window.auto_edit, "complete_edit") as edit:
            self.chat.send("make clips from this stream https://x.test/live")
            self.assertTrue(_wait(self.app, lambda: bool(self.calls)))
            self.assertEqual(self.calls[0]["route"].links, ["https://x.test/live"])
            self.chat.send("stop")
            self.assertTrue(_wait(self.app, lambda: not vidu.skill_running()))
        edit.assert_not_called()
        said = "\n".join(self.texts())
        self.assertIn("Stopping your Stream Clips skill...", said)
        self.assertIn("Stopped your Stream Clips skill. Nothing was added.", said)
        self.assertEqual(editor.project.sequence_names, before)
        self.assertEqual(len(vidu.data.memory.items()), memories, "\"stop\" is not kept as a guideline")

    def test_a_run_that_fails_says_why_and_a_normal_edit_still_starts_complete_edit(self):
        vidu, editor = self.window.vidu, self.window.editor
        before = list(editor.project.sequence_names)
        self.failure = "Faceless Shorts: Claude Code on this PC is not signed in."
        with mock.patch.object(self.window.auto_edit, "complete_edit") as edit:
            self.chat.send("sabr par faceless short banao")
            self.assertTrue(_wait(self.app, lambda: bool(self.calls)))
            self.assertIn("is still running", self.window.vidu._chat_quick("make a faceless short about rain"))
            request = self.chat.send("make a one minute short with captions")
            edit.assert_called_once_with("daily_short", words=request.words, engine="ollama")
            self.gate.set()
            self.assertTrue(_wait(self.app, lambda: not vidu.skill_running()))
        self.assertEqual(len(self.calls), 1)
        failed = [row for row in self.chat.messages if row.get("kind") == "failed"]
        self.assertIn("Your Faceless Shorts skill stopped: Faceless Shorts: Claude Code on this PC is not signed in.",
                      failed[-1]["text"])
        self.assertEqual(editor.project.sequence_names, before)

    def test_the_menu_has_each_skill_with_an_icon_and_starts_it(self):
        from ui_command_catalog import UI_COMMANDS
        actions = {}
        for top in self.window.menuBar().actions():
            for action in top.menu().actions() if top.menu() else []:
                if action.menu() and action.text() == "Vidu Skills (Nafay 3D)":
                    actions = {item.text(): item for item in action.menu().actions()}
        self.assertEqual(sorted(actions), ["Clips from a Stream or Long Video...",
                                           "Edit with the AI Video Editor Skill...", "Faceless Short from a Topic...",
                                           "Stop the Skill Run"])
        for item in actions.values():
            self.assertFalse(item.icon().isNull(), item.text())
        for command in ("faceless_short_from_a_topic", "clips_from_a_stream_or_long_video",
                        "edit_with_the_ai_video_editor_skill", "stop_the_skill_run"):
            self.assertIn(command, UI_COMMANDS)
        with mock.patch.object(QInputDialog, "getText", return_value=("", False)):
            actions["Faceless Short from a Topic..."].trigger()
            actions["Edit with the AI Video Editor Skill..."].trigger()
        self.assertEqual(self.calls, [], "Cancel starts nothing")
        actions["Stop the Skill Run"].trigger()  # Nothing runs: only a sentence.
        self.assertEqual(self.window.statusBar().currentMessage(), "Vidu: No skill is running.")
        self.gate.set()
        with mock.patch.object(QInputDialog, "getText", return_value=("patience, stick-story", True)):
            actions["Faceless Short from a Topic..."].trigger()
            self.assertTrue(_wait(self.app, lambda: self.calls and not self.window.vidu.skill_running()))
        route = self.calls[0]["route"]
        self.assertEqual((route.skill, route.topic, route.style), ("faceless-shorts", "patience", "stick-story"))
        with mock.patch.object(QInputDialog, "getText", return_value=("warm, captions", True)):
            actions["Edit with the AI Video Editor Skill..."].trigger()
            self.assertTrue(_wait(self.app, lambda: len(self.calls) == 2 and not self.window.vidu.skill_running()))
        self.assertEqual(self.calls[1]["route"].skill, "ai-video-editor")
        # The open sequence is now the Short that came in: its video is the one edited.
        self.assertEqual(self.calls[1]["video"].resolve(), self.made[0].resolve())
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
