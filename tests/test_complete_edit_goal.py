"""Complete Edit on a video with little or no talk (the owner's report of 14 November 2026, 21:03-21:27).

He gave a 21 s vertical family video with no sound and clicked Complete Edit. It ran "Clean a talk" for 23 minutes on
Cutroom's own model on the processor, every step failed, and the end message spoke of Quran recitation the video did
not have. Now:
1. Complete Edit's talk goal becomes Polish when the video has little or no talk (talk_share: the speech map's voice
   and the transcript's words; no sound is no talk), and the status line says which goal and why;
2. the recitation words of the goal, the members' instructions, the bayan-etiquette skill (its marked parts), the
   rule lines and the music line go to the model only when the video has recitation (auto_plan.has_recitation);
3. a plan where every step failed ends with a plain sentence: what was tried, why nothing changed, what to do;
4. when a plan would use Cutroom's own model and Ollama answers on this PC with a model that can plan, Auto Edit
   offers it once (Use Ollama / Keep Cutroom's Model) and remembers the answer.
No network: Ollama's answer and the local install are stand-ins.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import agent_runtime
import auto_edit_ui
import auto_edit_window
import auto_plan
import skills
import speech_map
from auto_plan import Plan, Step
from media_engine import discover_tools, probe_media
from project import Editor, Project, Source

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SKILL_DIR = Path(__file__).resolve().parent.parent / "skills" / "bayan-etiquette"
RECITATION_LINE = "- [starter.religious.verses] Never cut mid-verse: Never cut Quran recitation mid-verse."
OTHER_LINE = "- [starter.captions.reading_speed] Reading speed: at most 15 characters a second."


def fake_map(classes, levels=None):
    """A speech map of 20 ms frames with the given classes (speech_map.QUIET / NOISE / MUSIC / SPEECH)."""
    classes = np.asarray(classes, dtype=np.uint8)
    levels = np.full(len(classes), -30.0) if levels is None else np.asarray(levels, dtype=np.float64)
    return speech_map.SpeechMap(levels, np.ones(len(classes)), classes, -60.0, None)


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers, self.prompts, self.systems, self.last_usage = list(answers), [], [], None

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.systems.append(system)
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else {"summary": "Nothing to do.", "steps": []}


def _wait(app, condition, seconds=90):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-complete-goal-"))
        cls.sound = cls.folder / "sound.wav"
        cls.sound.write_bytes(b"RIFF")  # Only its name is read: the speech map is a stand-in.

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def project(self, *, words=(), protected=(), duration=10000, audio=True):
        editor = Editor(Project.new("Family"))
        source = Source(uuid.uuid4().hex, str(self.sound), "sound.wav", "Video", duration, True, audio,
                        protected_ranges=[list(item) for item in protected],
                        transcript_words=[list(item) for item in words])
        source_id = editor.add_source(source)
        editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=duration)
        return editor.project


class TalkShareTests(Media):
    def test_no_sound_is_no_talk(self):
        self.assertEqual(auto_edit_window.talk_share(self.project(audio=False), get_map=None), 0.0)

    def test_music_is_no_talk_and_the_voice_is_measured_on_the_timeline(self):
        music = fake_map([speech_map.MUSIC] * 500)
        self.assertEqual(auto_edit_window.talk_share(self.project(), get_map=lambda *_a: music), 0.0)
        # 2 s of voice in 10 s of sound: 20 %, under the 30 % of a talk.
        some = fake_map([speech_map.SPEECH] * 100 + [speech_map.MUSIC] * 400)
        share = auto_edit_window.talk_share(self.project(), get_map=lambda *_a: some)
        self.assertAlmostEqual(share, 0.2, places=2)
        self.assertLess(share, auto_edit_window.TALK_MIN_SHARE)
        talk = fake_map([speech_map.SPEECH] * 400 + [speech_map.QUIET] * 100)
        self.assertAlmostEqual(auto_edit_window.talk_share(self.project(), get_map=lambda *_a: talk), 0.8, places=2)

    def test_words_count_and_a_map_that_cannot_tell_keeps_the_goal(self):
        background = fake_map([speech_map.QUIET] * 500)  # A steady test tone: all "background".
        self.assertIsNone(auto_edit_window.talk_share(self.project(), get_map=lambda *_a: background))
        self.assertIsNone(auto_edit_window.talk_share(self.project(), get_map=lambda *_a: None))
        words = [(0, 3000, "Assalamu"), (3000, 6000, "alaikum")]
        share = auto_edit_window.talk_share(self.project(words=words), get_map=lambda *_a: background)
        self.assertAlmostEqual(share, 0.6, places=2)
        silent = fake_map([speech_map.QUIET] * 500, levels=[-120.0] * 500)
        self.assertEqual(auto_edit_window.talk_share(self.project(), get_map=lambda *_a: silent), 0.0)

    def test_every_goal_transcribes_a_talk_clip_that_has_no_words_first(self):
        """The owner's IMG_7188 edit (17 Nov 2026): Polish did not transcribe, the brain saw 0 % talk, made no
        captions and the model invented every title."""
        for goal in auto_plan.GOALS:
            self.assertTrue(auto_edit_window.transcribes(goal), goal)
        self.assertFalse(auto_edit_window.transcribes(""))

    def test_the_status_sentences(self):
        self.assertEqual(auto_edit_window.picture_goal_note(0.0),
                         "No talk found in this video, so Complete Edit made \"Polish\" instead.")
        self.assertIn("speech in 12 % of it", auto_edit_window.picture_goal_note(0.12))


class RecitationWordsTests(Media):
    def setUp(self):
        self.skill = skills.read_skill(SKILL_DIR)
        example = skills.example_text(self.skill.examples[0])
        self.skills_text = f"Skill \"{self.skill.name}\" ({self.skill.id}):\n{self.skill.text}\n{example}"
        self.extra = "Rules:\n" + RECITATION_LINE + "\n" + OTHER_LINE

    def prompt(self, project, goal="clean_talk"):
        return auto_plan.build_prompt(project, goal, auto_plan.commands_for(goal), skills_text=self.skills_text,
                                      extra=self.extra, templates=[])[0]

    def test_without_recitation_the_model_reads_one_neutral_line(self):
        project = self.project(words=[(0, 900, "Today"), (900, 1500, "we"), (1500, 2500, "play")])
        self.assertFalse(auto_plan.has_recitation(project))
        prompt = self.prompt(project)
        goal_line = next(line for line in prompt.splitlines() if line.startswith("Goal: "))
        self.assertNotIn("Quran", goal_line)
        self.assertIn("Keep every quotation whole.", goal_line)
        for words in ("Find the recitation and the quotations first", "Never cut Quran recitation mid-verse",
                      "This video has Quran recitation", "No zoom, punch-in or pop animation on recitation",
                      "Approved example plan", auto_plan.RECITATION_START, auto_plan.RECITATION_END):
            self.assertNotIn(words, prompt)
        for kept in ("Find the quotations first", "Honorifics in full", OTHER_LINE, "No speed changes on speech"):
            self.assertIn(kept, prompt, "The other Islamic rules stay")
        short = auto_plan.goal_task("daily_short", project)
        self.assertIn("every quotation whole with who said it", short)
        self.assertNotIn("Quran", short)

    def test_with_recitation_every_rule_is_sent_without_the_markers(self):
        for project in (self.project(protected=[(1000, 4000)]),
                        self.project(words=[(0, 400, "بِسْمِ"), (450, 900, "اللَّهِ"), (950, 1500, "الرَّحْمَٰنِ")])):
            self.assertTrue(auto_plan.has_recitation(project))
            prompt = self.prompt(project)
            for words in ("Never cut Quran recitation or a quotation in the middle of a verse.",
                          "Find the recitation and the quotations first", RECITATION_LINE,
                          "Approved example plan", "This video has Quran recitation"):
                self.assertIn(words, prompt)
            self.assertNotIn(auto_plan.RECITATION_START, prompt)
            self.assertNotIn(auto_plan.RECITATION_END, prompt)

    def test_polish_without_words_says_what_to_make_of_the_pictures(self):
        import command_catalog
        import re
        command_catalog.install_commands()
        line = auto_plan.PICTURE_TASK["polish"]
        named = set(re.findall(r"\b([a-z]+\.[a-z_]+)\b", line))
        self.assertTrue(named)
        self.assertEqual(named - {spec.id for spec in auto_plan.commands_for("polish")}, set(),
                         "It names only commands Polish offers")
        start = "This video has no talk and no transcript"
        project = self.project()
        task = auto_plan.goal_task("polish", project)
        self.assertIn(start, task)
        self.assertIn(json.dumps(auto_plan.picture_title(project)), task, "The title example fits this frame")
        self.assertNotIn(start, auto_plan.goal_task("polish", self.project(words=[(0, 500, "Today")])))
        self.assertNotIn(start, auto_plan.goal_task("polish"))
        # The example title stays inside the 5 % safe margins of a vertical and a wide frame, and it is accepted.
        for width, height in ((2160, 4096), (1920, 1080)):
            editor = Editor(Project.new("Frame"))
            editor.set_sequence_settings(width=width, height=height, fps=30)
            box = auto_plan.picture_title(editor.project, "A Happy Family")
            self.assertGreaterEqual(box["x"], width * 0.05)
            self.assertLessEqual(box["x"] + box["width"], width * 0.95)
            self.assertGreaterEqual(box["y"], height * 0.05)
            self.assertLessEqual(box["y"] + box["height"], height * 0.95)
            import rules_engine
            for zx, zy, zw, zh in rules_engine.button_zones(editor.project, []):  # A Short's button areas.
                self.assertFalse(box["x"] < zx + zw and zx < box["x"] + box["width"]
                                 and box["y"] < zy + zh and zy < box["y"] + box["height"], (width, height))
            steps = [Step("graphic.add", {"graphic": box, "track_id": "v2", "start_ms": 0, "duration_ms": 3000})]
            auto_plan.dry_run(editor.project, steps, {})
            self.assertEqual(steps[0].error, "")

    def test_the_members_and_the_director(self):
        for name, words in (("editor", "Never cut a recitation"), ("graphics", "pop on a recitation"),
                            ("audio", "No music under a recitation")):
            self.assertIn(words, agent_runtime.role_instructions(name, True))
            self.assertNotIn("recitation", agent_runtime.role_instructions(name, False))
            self.assertEqual(agent_runtime.role_instructions(name, False), agent_runtime.ROLES[name].instructions)
        self.assertIn("quotation", agent_runtime.role_instructions("editor", False))
        ctx = agent_runtime.Context(extra="This is an Islamic video: never add ordinary music.\n" + RECITATION_LINE)
        plain = agent_runtime.director_request(self.project(), "clean_talk", ctx, {"editor": 3})
        self.assertNotIn("Quran", plain)
        self.assertIn("never add ordinary music", plain)
        marked = agent_runtime.director_request(self.project(protected=[(0, 900)]), "clean_talk", ctx, {"editor": 3})
        self.assertIn("Never cut Quran recitation", marked)


class NothingChangedTests(Media):
    def test_every_step_failed_says_what_was_tried_why_and_what_to_do(self):
        plan = Plan("clean_talk", "Plan to remove pauses while respecting Quranic recitation rules", [
            Step("chapters.make", {}, "chapters", 0.8, error="no topics in the transcript"),
            Step("timeline.extract_many", {"ranges": [[5, 1]]}, "pauses", 0.8, error="a range ends before it starts"),
        ])
        text = auto_edit_window.nothing_changed(plan, self.project(audio=False))
        self.assertTrue(text.startswith("Nothing was changed. Auto Edit tried 2 step(s) for \"Clean a talk\" "
                                        "(chapters.make, timeline.extract_many)"), text)
        self.assertIn("for example: no topics in the transcript", text)
        self.assertIn("This video has no talk to clean. Try Polish, or add a title with Graphics.", text)
        self.assertNotIn("Quranic", text, "The model's own summary is not repeated when its steps failed")
        empty = auto_edit_window.nothing_changed(Plan("captions", "nothing to do", []), self.project())
        self.assertIn("proposed no changes for \"Captions\". The AI said: nothing to do.", empty)
        self.assertIn("no transcript", empty)


class OllamaOfferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-ollama-offer-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        bar = mock.Mock()
        self.window = mock.Mock(data_dir=self.folder)
        self.window.statusBar.return_value = bar
        with mock.patch.object(auto_edit_window.AutoEditController, "__init__", lambda self, window: None):
            self.controller = auto_edit_window.AutoEditController(self.window)
        self.controller.window = self.window
        self.controller.settings = auto_edit_window.AISettings(self.folder)
        self.controller._ollama_asked = False
        import ai_local
        self.installed = mock.patch.object(ai_local, "configured_install", return_value={"model": "qwen3-4b"})
        self.installed.start()
        self.addCleanup(self.installed.stop)
        # Where Ollama runs is asked of the stand-in, never of an Ollama on this PC.
        self.on_card = mock.patch.object(auto_edit_window, "ollama_on_card", return_value=True)
        self.on_card.start()
        self.addCleanup(self.on_card.stop)

    def test_the_model_ollama_offers(self):
        self.assertEqual(auto_edit_window.ollama_model_for_plans(["nomic-embed-text:latest", "qwen3:8b",
                                                                  "qwen3.5:4b"]), "qwen3.5:4b")
        self.assertEqual(auto_edit_window.ollama_model_for_plans(["llava:7b", "qwen3:8b"]), "qwen3:8b")
        self.assertEqual(auto_edit_window.ollama_model_for_plans(["nomic-embed-text", "llava:7b"]), "")

    def test_use_ollama_is_asked_once_and_remembered(self):
        with mock.patch.object(auto_edit_window, "ollama_answers", return_value=["qwen3.5:4b"]), \
                mock.patch.object(auto_edit_ui, "ask_use_ollama", return_value="ollama") as asked:
            choice = self.controller.offer_ollama(mode="local")
            self.assertEqual(choice["provider"], "ollama")
            self.assertEqual(choice["model"], "qwen3.5:4b")
            self.assertEqual(self.controller.settings.choice("plan")["provider"], "ollama")
            fresh = auto_edit_window.AutoEditController.__new__(auto_edit_window.AutoEditController)
            fresh.window, fresh.settings, fresh._ollama_asked = self.window, self.controller.settings, False
            self.assertIsNone(fresh.offer_ollama(choice={"provider": "local", "model": "", "endpoint": ""}))
        asked.assert_called_once()
        self.assertEqual(self.controller.ollama_offer_answer(), "ollama")

    def test_keep_is_remembered_and_nothing_changes(self):
        with mock.patch.object(auto_edit_window, "ollama_answers", return_value=["qwen3:4b"]), \
                mock.patch.object(auto_edit_ui, "ask_use_ollama", return_value="keep") as asked:
            self.assertIsNone(self.controller.offer_ollama(mode="local"))
            self.controller._ollama_asked = False
            self.assertIsNone(self.controller.offer_ollama(mode="local"))
        asked.assert_called_once()
        self.assertEqual(self.controller.settings.choice("plan")["provider"], "local")
        self.assertEqual(json.loads((self.folder / "ai" / "ollama_offer.json").read_text())["answer"], "keep")

    def test_not_offered_without_a_reason(self):
        with mock.patch.object(auto_edit_ui, "ask_use_ollama") as asked:
            with mock.patch.object(auto_edit_window, "ollama_answers", return_value=[]):
                self.assertIsNone(self.controller.offer_ollama(mode="local"))  # Ollama does not answer.
            with mock.patch.object(auto_edit_window, "ollama_answers", return_value=["qwen3.5:4b"]):
                self.assertIsNone(self.controller.offer_ollama(
                    choice={"provider": "ollama", "model": "qwen3.5:4b", "endpoint": ""}))  # Already Ollama.
                import ai_local
                with mock.patch.object(ai_local, "configured_install", return_value=None):
                    self.assertIsNone(self.controller.offer_ollama(mode="local"))  # No Cutroom model installed.
        asked.assert_not_called()

    def test_the_question_is_one_plain_sentence(self):
        self.assertEqual(auto_edit_ui.OLLAMA_OFFER.format(model="qwen3.5:4b"),
                         "Ollama is running on this PC with qwen3.5:4b. It is much faster than Cutroom's own model. "
                         "Use it for Auto Edit?")
        for _key, (label, words) in auto_edit_ui.FINISH_CHOICES.items():
            self.assertLessEqual(len(words), 70, label)
        dialog = auto_edit_ui.FinishChoiceDialog()
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.windowTitle(), "Complete Edit - After the Edit")

    # Audit of 14 November 2026, item 1: plan on the fast engine when it is there.
    def test_offered_only_for_the_processor_build_and_an_ollama_on_the_graphics_card(self):
        import ai_local
        with mock.patch.object(auto_edit_ui, "ask_use_ollama") as asked, \
                mock.patch.object(auto_edit_window, "ollama_answers", return_value=["qwen3.5:4b"]):
            with mock.patch.object(ai_local, "configured_install", return_value={"model_key": "qwen3-4b",
                                                                                 "build": "vulkan"}):
                self.assertIsNone(self.controller.offer_ollama(mode="local"), "Cutroom's model is on the card")
            with mock.patch.object(auto_edit_window, "ollama_on_card", return_value=False) as where:
                self.assertIsNone(self.controller.offer_ollama(mode="local"), "Ollama runs on the processor")
            where.assert_called_once_with(auto_edit_window.PROVIDERS["ollama"].endpoint, "qwen3.5:4b")
        asked.assert_not_called()

    def test_a_closed_offer_plans_with_ollama_this_session_and_asks_again_next_time(self):
        with mock.patch.object(auto_edit_window, "ollama_answers", return_value=["qwen3.5:4b"]), \
                mock.patch.object(auto_edit_ui, "ask_use_ollama", return_value=None) as asked:
            first = self.controller.offer_ollama(mode="local")
            again = self.controller.offer_ollama(choice={"provider": "local", "model": "", "endpoint": ""})
        asked.assert_called_once()
        for choice in (first, again):
            self.assertEqual((choice["provider"], choice["model"]), ("ollama", "qwen3.5:4b"))
        self.assertEqual(self.controller.settings.choice("plan")["provider"], "local", "Nothing is remembered")
        self.assertEqual(self.controller.ollama_offer_answer(), "")
        self.assertIn("Auto Edit plans with Ollama's qwen3.5:4b this time", self.window.statusBar().showMessage
                      .call_args.args[0])
        with mock.patch.object(auto_edit_window, "ollama_answers", return_value=[]):
            self.assertIsNone(self.controller.offer_ollama(mode="local"), "Ollama stopped: Cutroom's own plans")
        fresh = auto_edit_window.AutoEditController.__new__(auto_edit_window.AutoEditController)
        fresh.window, fresh.settings, fresh._ollama_asked = self.window, self.controller.settings, False
        with mock.patch.object(auto_edit_window, "ollama_answers", return_value=["qwen3.5:4b"]), \
                mock.patch.object(auto_edit_ui, "ask_use_ollama", return_value="ollama") as next_session:
            self.assertEqual(fresh.offer_ollama(mode="local")["provider"], "ollama")
        next_session.assert_called_once()

    def test_closing_the_offer_window_is_no_answer(self):
        from PySide6.QtCore import QTimer

        def close_it():
            box = QApplication.activeModalWidget()
            self.assertIsInstance(box, QMessageBox)
            box.close()  # The window's X (Escape does the same).
        QTimer.singleShot(50, close_it)
        self.assertIsNone(auto_edit_ui.ask_use_ollama(None, "qwen3.5:4b"), "Not \"Keep\", remembered for good")

    def test_the_graphics_card_build_is_offered_once_for_a_model_on_the_processor(self):
        import ai_local
        import ai_local_ui
        import ai_providers
        pc = {"memory_gb": 31.9, "graphics_card": True, "vram_gb": 6.0, "build": "vulkan",
              "adapters": ["NVIDIA GeForce RTX 2060"],
              "graphics": [{"name": "NVIDIA GeForce RTX 2060", "vram_gb": 6.0, "own_memory": True}]}
        record = {"model_key": "qwen3-4b", "build": "cpu"}
        with mock.patch.object(ai_local, "configured_install", return_value=record), \
                mock.patch.object(ai_providers, "_pc_check", return_value=pc), \
                mock.patch.object(self.controller, "setup_local", create=True) as setup, \
                mock.patch.object(ai_local_ui, "ask_use_card", return_value="card") as asked:
            self.assertTrue(self.controller.offer_card())
            self.assertFalse(self.controller.offer_card(), "Asked once")
        asked.assert_called_once()
        self.assertEqual(asked.call_args.args[1], "NVIDIA GeForce RTX 2060, 6.0 GB of its own")
        setup.assert_called_once_with(card=True)
        self.assertEqual(self.controller.card_offer_answer(), "card")
        self.controller._card_asked = False
        (self.folder / "ai" / auto_edit_window.CARD_OFFER_FILE).unlink()
        with mock.patch.object(ai_local, "configured_install", return_value=record), \
                mock.patch.object(ai_providers, "_pc_check", return_value=pc), \
                mock.patch.object(ai_local_ui, "ask_use_card", return_value=None) as closed:
            self.assertFalse(self.controller.offer_card())
            self.assertEqual(self.controller.card_offer_answer(), "", "Closed: asked again next session")
            self.controller._card_asked = False
            closed.return_value = "keep"
            self.assertFalse(self.controller.offer_card())
            self.controller._card_asked = False
            self.assertFalse(self.controller.offer_card(), "Keep the Processor is remembered")
        self.assertEqual(closed.call_count, 2)
        self.assertEqual(self.controller.card_offer_answer(), "keep")
        self.controller._card_asked = False
        (self.folder / "ai" / auto_edit_window.CARD_OFFER_FILE).unlink()
        with mock.patch.object(ai_local_ui, "ask_use_card") as never, \
                mock.patch.object(ai_providers, "_pc_check", return_value=pc):
            with mock.patch.object(ai_local, "configured_install", return_value={**record, "build": "vulkan"}):
                self.assertFalse(self.controller.offer_card(), "On the card already")
            with mock.patch.object(ai_local, "configured_install", return_value=record), \
                    mock.patch.object(ai_providers, "_pc_check", return_value={**pc, "build": "cpu"}):
                self.assertFalse(self.controller.offer_card(), "No card that holds the model")
        never.assert_not_called()

    def test_plan_an_edit_with_ai_offers_both_and_stops_for_the_switch(self):
        import ai_local
        controller = self.controller
        info = auto_edit_window.PROVIDERS["local"]
        with mock.patch.object(controller, "video_mode", create=True, return_value=("local", 1.0)), \
                mock.patch.object(controller, "_new_guard", create=True), \
                mock.patch.object(controller, "_made", create=True, return_value="made"), \
                mock.patch.object(ai_local, "installed", return_value={"model_key": "qwen3-4b"}), \
                mock.patch.object(controller, "offer_ollama", return_value=None) as ollama, \
                mock.patch.object(controller, "offer_card", return_value=True) as card:
            self.assertIsNone(controller._provider(), "The switch runs first; the plan starts again after")
            ollama.assert_called_once()
            card.assert_called_once()
            card.reset_mock()
            self.assertEqual(controller._provider(card=False), ("made", info), "Mid-chain: not offered")
            card.assert_not_called()
            ollama.return_value = {"provider": "ollama", "model": "qwen3.5:4b", "endpoint": "http://127.0.0.1:11434"}
            self.assertEqual(controller._provider(), ("made", auto_edit_window.PROVIDERS["ollama"]))
            card.assert_not_called()
            self.assertEqual(controller._made.call_args.args[1]["provider"], "ollama", "This plan uses Ollama")


class PlanStartTests(unittest.TestCase):
    """Audit of 14 November 2026: a word goal on a video without words is refused before any model round (item 4),
    and a team of Cutroom's own model on the processor plans with one planner (item 8)."""

    def controller(self):
        controller = auto_edit_window.AutoEditController.__new__(auto_edit_window.AutoEditController)
        controller.window = mock.Mock()
        controller.job = None
        controller.window.editor.project.clips = [object()]
        return controller

    def test_plan_says_why_a_word_goal_cannot_run_before_asking_any_model(self):
        controller = self.controller()
        with mock.patch.object(auto_plan, "no_words_reason", return_value="No transcript yet.") as why, \
                mock.patch.object(controller, "_provider", create=True, return_value=None) as provider:
            controller.plan("clean_talk")
            why.assert_called_once_with("clean_talk", controller.window.editor.project)
            provider.assert_not_called()
            controller.window.statusBar().showMessage.assert_called_with("No transcript yet.")
            why.return_value = ""
            controller.plan("clean_talk")
            provider.assert_called_once()

    def test_a_team_on_the_processor_plans_with_one_planner(self):
        controller = self.controller()
        controller.tools = mock.Mock()
        vidu = mock.Mock()
        member = mock.Mock(id="local")
        with mock.patch.object(controller, "_vidu", create=True, return_value=vidu), \
                mock.patch.object(controller, "style_text", return_value=""), \
                mock.patch.object(controller, "islamic_text", return_value=""), \
                mock.patch.object(controller, "feedback_text", return_value=""), \
                mock.patch.object(controller, "team_on", return_value=True), \
                mock.patch.object(controller, "team_providers", return_value={"editor": member}), \
                mock.patch.object(auto_edit_window, "transcript_budget", return_value=4000), \
                mock.patch.object(agent_runtime, "cpu_model", return_value=True) as cpu:
            work = controller._planning_work("polish", mock.Mock(id="local"), None, {})
            self.assertFalse(work.team, "Cutroom's own model on the processor: one planner")
            self.assertEqual(cpu.call_count, 2)
            cpu.return_value = False
            self.assertTrue(controller._planning_work("polish", mock.Mock(id="local"), None, {}).team)


class CompleteEditPolishesPicturesTests(unittest.TestCase):
    """The window: Complete Edit asked for "Clean a talk" on a picture-only video makes Polish instead, says so, and
    the plan's goal line names no recitation."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-complete-picture-"))
        cls.picture = cls.folder / "family.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=180x320:r=30:d=4", "-c:v", "libx264", "-preset", "ultrafast", str(cls.picture)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def test_clean_a_talk_on_a_picture_video_becomes_polish(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}",
                                        offer_recovery=False)
        window._error = mock.Mock()
        try:
            editor = Editor(Project.new("Family"))
            editor.set_sequence_settings(width=180, height=320, fps=30)
            source = editor.add_source(probe_media(self.picture))
            editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=4000)
            window.editor.reset(editor.project, saved=True)
            window._refresh()
            controller = window.auto_edit
            controller.settings.choose("plan", "ollama", "qwen3:4b")  # A server on this PC: no consent question.
            model = ScriptedModel()

            def no_dialog(_dialog):
                raise AssertionError("no dialog")
            with mock.patch.object(controller.settings, "provider", return_value=model), \
                    mock.patch.object(controller, "team_on", return_value=False), \
                    mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                    mock.patch.object(agent_runtime, "prefetch_assets", return_value=[]), \
                    mock.patch.object(QDialog, "exec", no_dialog), \
                    mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")):
                controller.complete_edit("clean_talk")
                self.assertTrue(_wait(self.app, lambda: controller.job is None and controller._complete_job is None
                                      and model.prompts and window.statusBar().currentMessage().startswith(
                                          "No talk found")))
            window._error.assert_not_called()
            job = controller.journal.jobs()[0]
            self.assertEqual(job.goal, "polish")
            message = window.statusBar().currentMessage()
            self.assertTrue(message.startswith("No talk found in this video, so Complete Edit made \"Polish\" "
                                               "instead."), message)
            # The owner's request 103 (15 November): Complete Edit's Polish plans through the edit brief and a
            # playbook - short closed questions by moment ID - instead of the goal's prompt; the model's empty
            # answer leaves the playbook's own choices, so the edit is made.
            import edit_compile
            self.assertEqual(model.systems[-1], edit_compile.SYSTEM)
            prompt = model.prompts[-1]
            self.assertTrue(prompt.startswith("Style: Warm Family"), prompt[:80])
            self.assertNotIn("recitation", prompt.lower())
            self.assertNotIn("Clean a talk", prompt)
            self.assertNotIn("proposed no changes", message)
        finally:
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
