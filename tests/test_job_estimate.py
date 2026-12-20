"""R46 (the owner's answer of 14 November 2026, decision 55): "agents: free and local first; a heavy job shows a
one-time summary with the time and the AI credit estimate, he approves once, then it runs".

Complete Edit - the window's heavy agent job - says in its Preview First / Direct Final Export question what will
run, the time it may take on this PC (this PC's measures, else rough rules that say so) and the AI it uses (free on
this PC, or the paid requests' estimate beside the video's budget left). "Do not show this summary again" is kept in
the data folder. Its stages record their speed, so the next summary uses this PC's own times. No network.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

import ai_budget
import auto_edit_ui
import job_estimate
from ai_providers import PAID_OUTPUT_CAP, PROVIDERS
from job_estimate import JobSummary, Part, SpeedRecord, SummaryChoice
from media_engine import discover_tools, probe_media
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TITLES = {key: info.title for key, info in PROVIDERS.items()}
PAID = lambda provider_id: PROVIDERS[provider_id].leaves_pc  # noqa: E731


class _Folder(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-job-estimate-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)


class WordsAndSpeedsTests(_Folder):
    def test_time_in_plain_words(self):
        self.assertEqual(job_estimate.time_words(0), "less than a minute")
        self.assertEqual(job_estimate.time_words(59), "less than a minute")
        self.assertEqual(job_estimate.time_words(60), "about 1 minute")
        self.assertEqual(job_estimate.time_words(61), "about 2 minutes")
        self.assertEqual(job_estimate.time_words(25 * 60), "about 25 minutes")
        self.assertEqual(job_estimate.time_words(3600), "about 1 hour")
        self.assertEqual(job_estimate.time_words(68 * 60), "about 1 hour 10 minutes")
        self.assertEqual(job_estimate.time_words(2 * 3600 + 1), "about 2 hours 5 minutes")

    def test_the_speed_record_keeps_the_last_runs_and_gives_their_median(self):
        speeds = SpeedRecord(self.folder)
        self.assertIsNone(speeds.rate("probe"), "Nothing measured yet")
        speeds.add("probe", 30, 10)        # 3 s a minute
        speeds.add("probe", 0, 10)         # No length: not counted
        speeds.add("probe", 10, 0)
        speeds.add("probe", float("nan"), 1)
        self.assertEqual(speeds.rate("probe"), 3.0)
        for seconds in (10, 20, 40, 50, 60, 70):
            speeds.add("plan:ollama:qwen3:4b:one", seconds)
        data = json.loads((self.folder / "ai" / job_estimate.SPEEDS_FILE).read_text(encoding="utf-8"))
        self.assertEqual(data["plan:ollama:qwen3:4b:one"], [20.0, 40.0, 50.0, 60.0, 70.0], "The last KEEP runs")
        self.assertEqual(SpeedRecord(self.folder).rate("plan:ollama:qwen3:4b:one"), 50.0, "Kept in the data folder")
        (self.folder / "ai" / job_estimate.SPEEDS_FILE).write_text("not json", encoding="utf-8")
        self.assertIsNone(speeds.rate("probe"), "A damaged file: nothing measured")
        speeds.add("probe", 6, 1)
        self.assertEqual(speeds.rate("probe"), 6.0, "A damaged file is written again")

    def test_rough_rules(self):
        self.assertEqual(job_estimate.rough_transcribe("ggml-base.bin"), job_estimate.ROUGH_TRANSCRIBE_S_PER_MIN["base"])
        self.assertEqual(job_estimate.rough_transcribe("C:/m/ggml-large-v3-turbo-q5_0.bin"),
                         job_estimate.ROUGH_TRANSCRIBE_S_PER_MIN["turbo"])
        self.assertEqual(job_estimate.rough_transcribe("own.bin"), job_estimate.ROUGH_TRANSCRIBE_DEFAULT)
        self.assertEqual(job_estimate.rough_plan("local", False, False), job_estimate.ROUGH_PLAN_S["local"])
        self.assertEqual(job_estimate.rough_plan("ollama", False, False), job_estimate.ROUGH_PLAN_S["server"])
        self.assertEqual(job_estimate.rough_plan("claude", True, True),
                         job_estimate.ROUGH_PLAN_S["paid"] * job_estimate.ROUGH_TEAM_FACTOR)
        self.assertEqual(job_estimate.plan_key("ollama", "qwen3:4b", True), "plan:ollama:qwen3:4b:team")
        self.assertEqual(job_estimate.transcribe_key("C:/models/ggml-base.bin"), "transcribe:ggml-base.bin")

    def test_do_not_show_again_is_kept_per_kind(self):
        choice = SummaryChoice(self.folder)
        self.assertFalse(choice.hidden("complete_edit"))
        self.assertTrue(choice.hide("complete_edit"))
        self.assertTrue(SummaryChoice(self.folder).hidden("complete_edit"))
        self.assertFalse(SummaryChoice(self.folder).hidden("find_shorts"), "Only that kind")


class CompleteEditSummaryTests(_Folder):
    def _summary(self, speeds, **given):
        values = dict(talk_ms=45 * 60000, transcribe_ms=45 * 60000, whisper_model="ggml-base.bin",
                      plan_title="Ollama, model qwen3:4b", plan_key_="plan:ollama:qwen3:4b:one", plan_rough_s=180.0,
                      team=False, timeline_ms=40 * 60000, ai="AI: free.")
        values.update(given)
        return job_estimate.complete_edit_summary(speeds, **values)

    def test_without_measures_every_time_is_a_rough_guess(self):
        summary = self._summary(SpeedRecord(self.folder))
        self.assertEqual([part.words for part in summary.parts],
                         ["Find the pauses in the talk", "Make the transcript on this PC (45 minutes of speech)",
                          "Plan the edit with Ollama, model qwen3:4b", "Check the plan and apply it"])
        base = job_estimate.ROUGH_TRANSCRIBE_S_PER_MIN["base"]
        self.assertEqual([part.seconds for part in summary.parts],
                         [job_estimate.ROUGH_PROBE_S_PER_MIN * 45, base * 45, 180.0, job_estimate.ROUGH_APPLY_S])
        self.assertTrue(summary.rough)
        lines = summary.lines()
        self.assertEqual(lines[0], "Find the pauses in the talk: about 3 minutes (rough guess).")
        self.assertEqual(lines[3], "Check the plan and apply it: less than a minute.")
        self.assertEqual(lines[4], f"In all: {job_estimate.time_words(summary.seconds)} on this PC (a rough guess).")
        self.assertEqual(lines[5], "Direct Final Export makes the video file: about 40 minutes more (rough guess).")
        self.assertEqual(lines[6], "AI: free.")

    def test_measured_speeds_are_used_and_said(self):
        speeds = SpeedRecord(self.folder)
        speeds.add("probe", 1, 1)                                   # 1 s a minute of talk
        speeds.add("transcribe:ggml-base.bin", 30, 1)               # 30 s a minute of speech
        speeds.add("plan:ollama:qwen3:4b:one", 95)
        summary = self._summary(speeds)
        self.assertEqual([part.seconds for part in summary.parts], [45.0, 30.0 * 45, 95.0, job_estimate.ROUGH_APPLY_S])
        self.assertFalse(summary.rough)
        self.assertEqual(summary.lines()[1], "Make the transcript on this PC (45 minutes of speech): about 23 minutes "
                                             "(measured on this PC).")
        self.assertTrue(summary.lines()[4].endswith("on this PC."), "No 'rough guess' when every time is measured")
        self.assertEqual(self._summary(speeds, team=True, plan_key_="plan:ollama:qwen3:4b:team").parts[2].measured,
                         False, "A team's plan is measured on its own")

    def test_no_transcript_part_without_speech_to_transcribe_and_no_export_part_without_a_timeline(self):
        summary = self._summary(SpeedRecord(self.folder), transcribe_ms=0, timeline_ms=0, team=True,
                                plan_title="Cutroom local model (llama.cpp)")
        self.assertEqual([part.words for part in summary.parts],
                         ["Find the pauses in the talk", "Plan the edit with a team on Cutroom local model (llama.cpp)",
                          "Check the plan and apply it"])
        self.assertIsNone(summary.after)


class AiEstimateTests(unittest.TestCase):
    def test_estimate_requests_counts_each_request_and_its_tries(self):
        sizes = [10_000, 3_000]
        guess = ai_budget.estimate_requests("claude", "claude-sonnet-4-6", sizes, tries=4)
        likely = sum(ai_budget.cost("claude", "claude-sonnet-4-6", size, ai_budget.LIKELY_OUTPUT) for size in sizes)
        most = 4 * sum(ai_budget.cost("claude", "claude-sonnet-4-6", size, PAID_OUTPUT_CAP) for size in sizes)
        self.assertAlmostEqual(guess.likely_usd, likely)
        self.assertAlmostEqual(guess.most_usd, most)
        self.assertEqual(guess.input_tokens, 13_000)
        self.assertGreater(guess.likely_usd, 0)
        self.assertEqual(ai_budget.estimate_requests("ollama", "qwen3:4b", sizes, tries=4).most_usd, 0.0,
                         "A model on this PC costs nothing")

    def test_the_transcript_and_prompt_sizes(self):
        self.assertEqual(job_estimate.transcript_tokens(["abc def", "ghi"], 60000),
                         (ai_budget.count_tokens("abc def ghi"), True))
        self.assertEqual(job_estimate.transcript_tokens([], 10 * 60000),
                         (10 * job_estimate.ROUGH_WORD_TOKENS_PER_MIN, False), "No words yet: from the talk's length")
        self.assertEqual(job_estimate.transcript_tokens([], 600 * 60000)[0], job_estimate.MOST_TRANSCRIPT_TOKENS)
        self.assertEqual(job_estimate.prompt_tokens([], 7000), job_estimate.ROUGH_PROMPT_TOKENS + 7000)
        earlier = [{"task": "plan", "input": 9000}, {"task": "role:editor", "input": 11000},
                   {"task": "vision", "input": 99999}, {"task": "plan", "input": 13000}]
        self.assertEqual(job_estimate.prompt_tokens(earlier, 7000), 11000, "This video's earlier plan requests")

    def test_paid_requests_follow_the_video_mode(self):
        claude = {"provider": "claude", "model": "claude-sonnet-4-6"}
        ollama = {"provider": "ollama", "model": "qwen3:4b"}
        self.assertEqual(job_estimate.paid_requests({"plan": ollama}, team=False, prompt=9000, words=4000,
                                                    paid=PAID), [], "Local: nothing paid")
        self.assertEqual(job_estimate.paid_requests({"plan": claude}, team=False, prompt=9000, words=4000, paid=PAID),
                         [("claude", "claude-sonnet-4-6", 9000)])
        # Mixed: the Director, the Editor and Graphics on the paid AI; Captions and Audio on this PC.
        choices = {"plan": claude, "role:director": claude, "role:editor": claude, "role:graphics": claude,
                   "role:captions": ollama, "role:audio": ollama}
        found = job_estimate.paid_requests(choices, team=True, prompt=9000, words=4000, paid=PAID)
        import agent_runtime
        self.assertEqual(found, [("claude", "claude-sonnet-4-6", 9000 - 4000 + agent_runtime.DIRECTOR_TRANSCRIPT),
                                 ("claude", "claude-sonnet-4-6", 9000), ("claude", "claude-sonnet-4-6", 9000)])

    def test_the_ai_words(self):
        words, paid = job_estimate.ai_words([], tries=1, local_title="Ollama, model qwen3:4b", titles=TITLES,
                                            spent=0.0, budget=1.0)
        self.assertFalse(paid)
        self.assertEqual(words, "AI: free. The AI works on this PC (Ollama, model qwen3:4b). Nothing leaves this PC.")
        requests = [("claude", "claude-sonnet-4-6", 9000), ("claude", "claude-sonnet-4-6", 9000)]
        guess = ai_budget.estimate_requests("claude", "claude-sonnet-4-6", [9000, 9000], tries=4)
        words, paid = job_estimate.ai_words(requests, tries=4, local_title="", titles=TITLES, spent=0.25, budget=1.0)
        self.assertTrue(paid)
        self.assertTrue(words.startswith(f"AI: 2 paid requests to {TITLES['claude']}, model claude-sonnet-4-6: about "
                                         f"{ai_budget.usd(guess.likely_usd)}, at most {ai_budget.usd(guess.most_usd)}. "
                                         "This video has $0.75 left of its $1.00 budget."), words)
        self.assertIn("run on this PC for free", words)
        self.assertEqual("Cutroom stops and asks you" in words, guess.most_usd > 0.75)
        words, _paid = job_estimate.ai_words(requests, tries=4, local_title="", titles=TITLES, spent=0.0,
                                             budget=1000.0)
        self.assertNotIn("Cutroom stops and asks you", words, "Within the budget")
        words, _paid = job_estimate.ai_words([("claude", "claude-unknown-9", 9000)], tries=1, local_title="",
                                             titles=TITLES, spent=0.0, budget=1.0)
        self.assertIn("not in Cutroom's price table", words, "A price that is a guess says so")


class FinishQuestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _summary(self):
        return JobSummary("complete_edit", [Part("Find the pauses in the talk", 90, False)], "AI: free.",
                          Part("Direct Final Export makes the video file", 600, False))

    def test_the_summary_is_part_of_the_start_question(self):
        dialog = auto_edit_ui.FinishChoiceDialog(None, self._summary())
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.summary_label.text(), self._summary().text())
        self.assertEqual(dialog.hide_summary.text(), "Do not show this summary again")
        self.assertFalse(dialog.hide_summary.isChecked())
        self.assertEqual(list(dialog.choice_buttons), ["preview", "export"], "Still one question with its answers")
        plain = auto_edit_ui.FinishChoiceDialog()
        self.addCleanup(plain.deleteLater)
        self.assertIsNone(plain.summary_label, "Without a summary the question is as before")

    def test_the_tick_is_kept_only_when_the_job_starts(self):
        hide = mock.Mock()

        def answer(choice, tick):
            def run(dialog):
                dialog.hide_summary.setChecked(tick)
                if choice is None:
                    return 0
                dialog.choice = choice
                return 1
            return run
        for choice, tick, hidden in ((None, True, 0), ("preview", False, 0), ("export", True, 1)):
            with mock.patch.object(auto_edit_ui.FinishChoiceDialog, "exec", answer(choice, tick)):
                self.assertEqual(auto_edit_ui.ask_finish_choice(None, self._summary(), hide=hide), choice)
            self.assertEqual(hide.call_count, hidden, (choice, tick))


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers = list(answers)

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        return self.answers.pop(0)


def _wait(app, condition, seconds=60):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class CompleteEditWindowTests(unittest.TestCase):
    """The window: Complete Edit hands its summary to the start question; the tick hides it later; its stages
    record this PC's speed, and the next summary says "measured on this PC"."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-job-estimate-window-"))
        talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=6.5",
                        "-f", "lavfi", "-i", f"{tone}:duration=6.5", "-filter_complex",
                        "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                        "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(talk)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        cls.talk = talk

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def _window(self):
        import uuid

        import main_window
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}", offer_recovery=False)
        window._error = mock.Mock()
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        self.addCleanup(self._close, window)
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_complete_edit_asks_once_with_its_summary_and_measures_its_stages(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")  # A server on this PC: no consent question.
        asked = []

        def finish(answer):
            def ask(parent, summary=None, *, hide=None, start=None):  # start: the instruction line (task BRAIN)
                asked.append((summary, hide))
                return answer
            return ask
        with mock.patch.object(controller, "team_on", return_value=False), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", finish(None)):
            controller.complete_edit("clean_talk")
        self.assertEqual(len(asked), 1, "One question")
        summary, hide = asked[0]
        self.assertIsNotNone(summary, "The summary is part of the start question")
        self.assertEqual([part.words for part in summary.parts],
                         ["Find the pauses in the talk", f"Plan the edit with {TITLES['ollama']}, model qwen3:4b",
                          "Check the plan and apply it"])
        self.assertEqual(summary.ai, f"AI: free. The AI works on this PC ({TITLES['ollama']}, model qwen3:4b). "
                                     "Nothing leaves this PC.")
        self.assertEqual(summary.parts[1].measured, False)
        self.assertEqual(summary.after.words, "Direct Final Export makes the video file")
        self.assertIsNone(controller._complete_job, "Cancel starts nothing")
        # The run: its stages record this PC's speed.
        extract = {"summary": "One cut", "steps": [
            {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 1200, "end_ms": 2800}),
             "reason": "a long pause", "confidence": 0.9}]}
        with mock.patch.object(controller.settings, "provider", return_value=ScriptedModel(extract)), \
                mock.patch.object(controller, "team_on", return_value=False), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", finish("preview")), \
                mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", side_effect=AssertionError("no review")), \
                mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            controller.complete_edit("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and controller._complete_job is None
                                  and controller.last_change is not None))
        window._error.assert_not_called()
        self.assertIsNotNone(controller.speeds.rate("probe"), "The pauses' speed on this PC")
        self.assertIsNotNone(controller.speeds.rate("plan:scripted:test:one"), "The plan's time with this model")
        with mock.patch.object(controller.speeds, "rate", side_effect=lambda key: 1.0):
            measured = controller.complete_summary("clean_talk", "local")
        self.assertTrue(all(part.measured is not False for part in measured.parts))
        # "Do not show this summary again": the question comes without it from then on.
        hide()
        asked.clear()
        with mock.patch.object(controller, "team_on", return_value=False), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", finish(None)):
            controller.complete_edit("clean_talk")
        self.assertEqual(len(asked), 1)
        self.assertIsNone(asked[0][0], "Hidden for Complete Edit")
        self.assertTrue((Path(window.data_dir) / "ai" / job_estimate.CHOICES_FILE).is_file())

    def test_a_mixed_video_shows_the_paid_estimate_and_its_budget_left(self):
        window = self._window()
        controller = window.auto_edit
        project = window.editor.project
        controller.settings.choose("plan", "claude", "claude-sonnet-4-6")
        controller.ledger.set_mode(project.id, "mixed", 2.0, name=project.name)
        controller.ledger.record(project.id, {"usd": 0.5, "provider": "claude", "model": "claude-sonnet-4-6",
                                              "task": "plan", "input": 8000, "output": 2000, "measured": True})
        with mock.patch.object(controller, "team_on", return_value=True):
            summary = controller.complete_summary("clean_talk", "mixed")
        self.assertTrue(summary.paid)
        self.assertEqual(summary.parts[1].words, f"Plan the edit with a team on {TITLES['claude']}, model "
                                                 "claude-sonnet-4-6")
        # Mixed: the Director, the Editor and Graphics on the paid AI (the Captions and Audio members on this PC);
        # each request the size of this video's earlier plan request.
        import agent_runtime
        tries = agent_runtime.limits_for("claude").fix_rounds + 1
        guess = ai_budget.estimate_requests("claude", "claude-sonnet-4-6", [8000] * 3, tries=tries)
        self.assertTrue(summary.ai.startswith(f"AI: 3 paid requests to {TITLES['claude']}, model claude-sonnet-4-6: "
                                              f"about {ai_budget.usd(guess.likely_usd)}, at most "
                                              f"{ai_budget.usd(guess.most_usd)}. This video has $1.50 left of its "
                                              "$2.00 budget."), summary.ai)
        with mock.patch.object(controller, "team_on", return_value=False):
            local = controller.complete_summary("clean_talk", "local")
        self.assertFalse(local.paid)
        self.assertTrue(local.ai.startswith("AI: free."), "A Local video: nothing paid")


if __name__ == "__main__":
    unittest.main()
