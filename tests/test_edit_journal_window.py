"""Resume Complete Edit in the window (edit_journal.py with auto_edit_window.py, main_window.py; plan v2 Phase C
"Resumable Complete Edit"): Complete Edit runs its stages through the journal and leaves a finished job with the
model's prompt saved; a plan that failed leaves the job unfinished, the start-up offer says which stages are done,
Resume skips them and applies the edit (one checkpoint, one undo); Discard removes the job; the menu action and its
catalog entry exist; a job of another project asks for that project. The model is a scripted fake: no network."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

import auto_edit_ui
from ai_providers import ProviderError
from auto_edit_window import COMPLETE_STAGES
from media_engine import discover_tools, probe_media
from project import Editor, Project
from ui_command_catalog import UI_COMMANDS

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PLAN = {"summary": "One tightening cut", "steps": [
    {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 1200, "end_ms": 2800}),
     "reason": "a long pause", "confidence": 0.9}]}


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, failures: int = 0):
        self.failures, self.calls, self.prompts = failures, 0, []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.calls += 1
        self.prompts.append(prompt)
        if self.calls <= self.failures:
            raise ProviderError("The key was not accepted (401).")
        return json.loads(json.dumps(PLAN))


class Answer:
    """QMessageBox.exec stand-in: records each question and clicks the button named ``choose``."""

    def __init__(self, choose):
        self.choose, self.asked = choose, []

        def run(box):
            self.asked.append((box.windowTitle(), box.text(), [button.text() for button in box.buttons()]))
            button = next(button for button in box.buttons() if button.text().replace("&", "") == self.choose)
            button.click()
            return 0
        self.exec = run


def _no_review(_dialog):
    raise AssertionError("An AI edit applies directly: no review dialog.")


def _wait(app, condition, seconds=90):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class ResumeCompleteEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-journal-window-"))
        talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=30:d=6.5", "-f", "lavfi", "-i", f"{tone}:duration=6.5",
                        "-filter_complex", "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]",
                        "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                        "-shortest", str(talk)], check=True, capture_output=True, timeout=120,
                       creationflags=NO_WINDOW)
        cls.talk = talk

    def _window(self):
        import main_window
        import uuid
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}",
                                        offer_recovery=False)
        window._error = mock.Mock()
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        window.auto_edit.settings.choose("plan", "ollama", "qwen3:4b")  # A server on this PC: no consent question.
        self.addCleanup(self._close, window)
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def _stub_job(self, controller, project_id, name, *, done=("probe",)):
        """A job as a crash leaves it: the ``done`` stages finished, the next one running."""
        journal = controller.journal
        job = journal.start_job(project_id=project_id, project_name=name, project_path="", goal="clean_talk",
                                mode="local", finish="preview", stages=COMPLETE_STAGES)
        for stage in done:
            journal.begin_stage(job.id, stage, f"hash-{stage}")
            journal.finish_stage(job.id, stage, {"stage": stage})
        journal.begin_stage(job.id, COMPLETE_STAGES[len(done)], "hash-running")
        return job

    def test_complete_edit_runs_through_the_journal_and_saves_the_prompt(self):
        window = self._window()
        controller = window.auto_edit
        model = ScriptedModel()
        with mock.patch.object(controller.settings, "provider", return_value=model), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")):
            controller.complete_edit("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None
                                  and (controller.last_change or window._error.called)))
        window._error.assert_not_called()
        self.assertEqual(window.editor.project.duration_ms, 6500 - 1600, "The edit was applied")
        self.assertEqual(len(controller.checkpoints.list(window.editor.project.id)), 1, "One checkpoint, as today")
        jobs = controller.journal.jobs()
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual((job.status, job.goal, job.finish, job.mode, job.project_id),
                         ("done", "clean_talk", "preview", "local", window.editor.project.id))
        rows = controller.journal.stages(job.id)
        self.assertEqual([(row.name, row.status) for row in rows], [(name, "done") for name in COMPLETE_STAGES])
        self.assertTrue(all(row.input_hash and row.output_hash for row in rows), "Every stage has its hashes")
        saved = controller.journal.output(job.id, "plan")
        self.assertEqual(saved["plan"]["summary"], "One tightening cut")
        self.assertEqual(controller.journal.output(job.id, "apply"), {"applied": True, "sequence": "Sequence 1"})
        prompt = controller.journal.text(job.id, "prompt.txt")
        self.assertIn("--- system ---", prompt)
        self.assertIn(model.prompts[0], prompt, "The model's full read prompt is saved with the plan stage")
        self.assertTrue(prompt.startswith("=== request at "))
        self.assertTrue((Path(window.data_dir) / "journal.sqlite").is_file(), "Under the data folder only")
        self.assertEqual(controller.unfinished_complete_edits(), [])
        self.assertIsNone(controller._complete_job)

    def test_a_failed_plan_leaves_the_job_and_the_start_up_offer_resumes_it_skipping_what_is_done(self):
        window = self._window()
        controller = window.auto_edit
        failing = ScriptedModel(failures=5)
        cancel = Answer("Cancel")
        with mock.patch.object(controller.settings, "provider", return_value=failing), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                mock.patch.object(QMessageBox, "exec", cancel.exec):
            controller.complete_edit("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and bool(cancel.asked)))
        self.assertEqual(sorted(label.replace("&", "") for label in cancel.asked[0][2]), ["Cancel", "Use the Rules"])
        self.assertEqual(window.editor.project.duration_ms, 6500, "Nothing changed")
        jobs = controller.unfinished_complete_edits()
        self.assertEqual(len(jobs), 1, "The job stays for Resume Complete Edit")
        rows = {row.name: row for row in controller.journal.stages(jobs[0].id)}
        self.assertEqual([rows[name].status for name in COMPLETE_STAGES],
                         ["done", "done", "failed", "waiting", "waiting"])
        self.assertIn("401", rows["plan"].error)
        probe_started = rows["probe"].started
        # The next start: the offer says what is done; Resume runs the rest with a model that answers now.
        working = ScriptedModel()
        resume = Answer("Resume")
        with mock.patch.object(controller.settings, "provider", return_value=working), \
                mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                mock.patch.object(QMessageBox, "exec", resume.exec):
            window._offer_resume_complete_edit()
            self.assertTrue(_wait(self.app, lambda: controller.job is None
                                  and (controller.last_change or window._error.called)))
        window._error.assert_not_called()
        title, text, buttons = resume.asked[0]
        self.assertEqual(title, "Resume Complete Edit")
        self.assertEqual(sorted(label.replace("&", "") for label in buttons), ["Discard", "Later", "Resume"])
        self.assertIn("Complete Edit \"Clean a talk\" of the project 'Talk' did not finish", text)
        self.assertIn("Done: the talk's pauses, the transcript.", text)
        self.assertIn("Still to do: the plan, the check, the edit.", text)
        self.assertIn("The last try stopped at the plan: ", text)
        self.assertEqual(window.editor.project.duration_ms, 6500 - 1600, "The resumed edit was applied")
        self.assertEqual(len(controller.checkpoints.list(window.editor.project.id)), 1)
        self.assertEqual(working.calls, 1)
        job = controller.journal.job(jobs[0].id)
        self.assertEqual(job.status, "done")
        rows = {row.name: row for row in controller.journal.stages(job.id)}
        self.assertEqual([rows[name].status for name in COMPLETE_STAGES], ["done"] * 5)
        self.assertEqual(rows["probe"].started, probe_started, "Unchanged input: the probe stage was not run again")
        self.assertTrue(window.statusBar().currentMessage().startswith(
            "Resumed Complete Edit (kept from the earlier run: the talk's pauses, the transcript). Auto Edit applied"))
        self.assertEqual(controller.unfinished_complete_edits(), [])
        # Nothing left: the menu action says so and the start-up offer asks nothing.
        with mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")):
            window._offer_resume_complete_edit()
            controller.resume_complete_edit()
        self.assertEqual(window.statusBar().currentMessage(), "No Complete Edit was left unfinished.")

    def test_discard_removes_the_job_and_the_action_is_in_the_menu_and_the_catalog(self):
        window = self._window()
        controller = window.auto_edit
        job = self._stub_job(controller, window.editor.project.id, "Talk", done=("probe", "transcribe"))
        self.assertTrue((controller.journal.folder.parent / "journal.sqlite").is_file())
        discard = Answer("Discard")
        with mock.patch.object(QMessageBox, "exec", discard.exec):
            window._offer_resume_complete_edit()
        self.assertEqual(len(discard.asked), 1)
        self.assertIn("Done: the talk's pauses, the transcript.", discard.asked[0][1])
        self.assertIn("Still to do: the plan, the check, the edit.", discard.asked[0][1])
        self.assertEqual(controller.unfinished_complete_edits(), [])
        self.assertIsNone(controller.journal.job(job.id))
        self.assertEqual(window.statusBar().currentMessage(),
                         "The unfinished Complete Edit of 'Talk' was discarded.")
        self.assertEqual(window.editor.project.duration_ms, 6500, "Nothing changed")
        auto_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "Auto Edit")
        titles = [action.text() for action in auto_menu.actions()]
        self.assertIn("Resume Complete Edit...", titles)
        self.assertLess(titles.index("Complete Edit..."), titles.index("Resume Complete Edit..."))
        description, use_when = UI_COMMANDS["resume_complete_edit"]
        self.assertIn("crash", description)
        self.assertIn("Complete Edit", use_when)
        # Later keeps the job.
        job = self._stub_job(controller, window.editor.project.id, "Talk")
        later = Answer("Later")
        with mock.patch.object(QMessageBox, "exec", later.exec):
            controller.resume_complete_edit()
        self.assertEqual([item.id for item in controller.unfinished_complete_edits()], [job.id])

    def test_a_job_of_another_project_asks_to_open_that_project_first(self):
        window = self._window()
        controller = window.auto_edit
        self._stub_job(controller, "another-project", "Friday Bayan")
        resume = Answer("Resume")
        with mock.patch.object(QMessageBox, "exec", resume.exec):
            window._offer_resume_complete_edit()
        self.assertIn("Friday Bayan", resume.asked[0][1])
        window._error.assert_called_once()
        self.assertIn("Open the project 'Friday Bayan' first", window._error.call_args[0][1])
        self.assertIsNone(controller.job, "Nothing started")
        self.assertEqual(len(controller.unfinished_complete_edits()), 1, "The job stays")


if __name__ == "__main__":
    unittest.main()
