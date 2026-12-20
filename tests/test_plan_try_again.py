"""Auto Edit's failure question with Try Again (13 November: the owner met Google's "503 high demand"), and Model
Settings' Test API Key run through ai_providers.check_key on a worker.

- A plan whose model failed with an error worth trying again (ProviderError.retryable: a busy service) asks with
  Try Again, Use the Rules (Clean a talk) and Cancel; Try Again plans once more - here with a fake provider that
  fails once and then plans, and the plan is applied.
- An error not worth trying again keeps the old question: Use the Rules and Cancel, no Try Again.
- Test API Key: the window runs check_key on a worker and the dialog shows its answer.
No network: the providers are fakes.
"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import auto_edit_ui
from ai_providers import KeyCheck, ProviderError
from media_engine import discover_tools, probe_media
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PLAN = {"summary": "One tightening cut", "steps": [
    {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 1200, "end_ms": 2800}),
     "reason": "a long pause", "confidence": 0.9}]}


class FlakyModel:
    """Fails ``failures`` times with ``error``, then answers the plan."""
    id, model = "scripted", "test"

    def __init__(self, error, failures=1):
        self.error, self.failures, self.calls = error, failures, 0

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return json.loads(json.dumps(PLAN))


def _wait(app, condition, seconds=60):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def _no_review(_dialog):
    raise AssertionError("An AI edit applies directly: no review dialog.")


class Answer:
    """QMessageBox.exec stand-in (``exec``, a plain function so it binds to the box): records the question and
    clicks the button named ``choose``."""

    def __init__(self, choose):
        self.choose, self.asked = choose, []

        def run(box):
            self.asked.append((box.text(), [button.text() for button in box.buttons()]))
            button = next(button for button in box.buttons() if button.text().replace("&", "") == self.choose)
            button.click()
            return 0
        self.exec = run


class TryAgainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-tryagain-"))
        talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=30:d=6.5",
                        "-f", "lavfi", "-i", f"{tone}:duration=6.5", "-filter_complex",
                        "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]", "-map", "0:v",
                        "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                        str(talk)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        cls.talk = talk

    def _window(self):
        import main_window
        import uuid
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}", offer_recovery=False)
        window._error = mock.Mock()
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        # A word goal needs the talk's words: without a transcript Plan refuses before any model (audit item 4).
        editor.set_source_transcript(source, [[0, 1500, "Assalamu alaikum, and welcome."]])
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        self.addCleanup(self._close, window)
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_a_busy_service_offers_try_again_and_the_second_try_plans(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")  # A server on this PC: no consent question.
        busy = ProviderError("Google Gemini is busy right now (503): too many people are using this model at the "
                             "moment.", retryable=True)
        busy.status = 503  # As ai_providers._busy_error makes it.
        model = FlakyModel(busy)
        answer = Answer("Try Again")
        with mock.patch.object(controller.settings, "provider", return_value=model), \
                mock.patch.object(auto_edit_ui.PlanReviewDialog, "exec", _no_review), \
                mock.patch.object(QMessageBox, "exec", answer.exec):
            controller.plan("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and bool(controller.last_change), 90))
        self.assertEqual(len(answer.asked), 1, "Asked once: the second try planned")
        text, buttons = answer.asked[0]
        self.assertEqual(sorted(label.replace("&", "") for label in buttons), ["Cancel", "Try Again", "Use the Rules"])
        self.assertIn("The model could not plan: Google Gemini is busy right now (503)", text)
        self.assertIn("This is often over in a minute. Try Again asks the model once more", text)
        self.assertGreaterEqual(model.calls, 2)
        window._error.assert_not_called()
        self.assertEqual(window.editor.project.duration_ms, 6500 - 1600, "The second try's plan was applied")

    def test_a_server_that_is_not_there_gets_try_again_but_not_often_over_in_a_minute(self):
        """The owner's screenshot (13 November, 03:28): Ollama refused the connection (it is not installed)."""
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        import ai_providers
        gone = ProviderError(ai_providers._server_down("http://127.0.0.1:11434/api/chat"), retryable=True)
        answer = Answer("Cancel")
        with mock.patch.object(controller.settings, "provider", return_value=FlakyModel(gone, failures=5)), \
                mock.patch.object(QMessageBox, "exec", answer.exec):
            controller.plan("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and bool(answer.asked), 60))
        text, buttons = answer.asked[0]
        self.assertIn("The model could not plan: Ollama is not running on this PC. Start Ollama, or choose 'Cutroom "
                      "local model'", text)
        self.assertNotIn("often over in a minute", text)
        self.assertIn("Try Again asks the model once more", text)
        self.assertEqual(sorted(label.replace("&", "") for label in buttons), ["Cancel", "Try Again", "Use the Rules"])

    def test_a_local_video_with_ollama_not_running_and_nothing_installed_asks_to_set_up(self):
        import ai_providers
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")  # Chosen once, long ago: the local side.
        controller.settings.choose("plan", "gemini", "gemini-flash-latest")
        mode = mock.patch("auto_edit_ui.ask_video_mode", return_value=("local", 1.0, False))
        mode.start()
        self.addCleanup(mode.stop)
        for reply, setups in ((QMessageBox.StandardButton.No, 0), (QMessageBox.StandardButton.Yes, 1)):
            with mock.patch.object(ai_providers, "server_answers", return_value=False), \
                    mock.patch.object(controller.settings, "provider", side_effect=AssertionError("nothing sent")), \
                    mock.patch.object(controller, "setup_local") as setup, \
                    mock.patch("auto_edit_window.QMessageBox.question", return_value=reply) as asked:
                controller.plan("clean_talk")
            self.assertEqual(asked.call_args[0][2], "Ollama is not running on this PC and no Cutroom local model is "
                                                    "installed. Set up Cutroom's local model now?")
            self.assertEqual(setup.call_count, setups)
            self.assertIsNone(controller.job, "Nothing started")

    def test_an_error_not_worth_retrying_keeps_use_the_rules_and_cancel(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        model = FlakyModel(ProviderError("The key was not accepted (401)."), failures=5)
        answer = Answer("Cancel")
        with mock.patch.object(controller.settings, "provider", return_value=model), \
                mock.patch.object(QMessageBox, "exec", answer.exec):
            controller.plan("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and bool(answer.asked), 60))
        self.assertEqual(sorted(label.replace("&", "") for label in answer.asked[0][1]), ["Cancel", "Use the Rules"])
        self.assertEqual(model.calls, 1, "Cancel: not asked again")
        self.assertEqual(window.editor.project.duration_ms, 6500, "Nothing changed")

    def test_other_goals_get_try_again_too_and_an_error_otherwise(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        busy = ProviderError("The model service answered 503.", retryable=True)
        answer = Answer("Cancel")
        with mock.patch.object(controller.settings, "provider", return_value=FlakyModel(busy, failures=5)), \
                mock.patch.object(QMessageBox, "exec", answer.exec):
            controller.plan("captions")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and bool(answer.asked), 60))
        self.assertEqual(sorted(label.replace("&", "") for label in answer.asked[0][1]), ["Cancel", "Try Again"])
        window._error.assert_not_called()
        with mock.patch.object(controller.settings, "provider",
                               return_value=FlakyModel(ProviderError("Unknown model."), failures=5)), \
                mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")):
            controller.plan("captions")
            self.assertTrue(_wait(self.app, lambda: controller.job is None and window._error.called, 60))
        self.assertIn("The model could not plan: Unknown model.", window._error.call_args[0][1])


class TestApiKeyWiringTests(TryAgainTests):
    """Model Settings > Test API Key in the window: check_key on a worker, its answer shown by the dialog."""

    def test_the_window_runs_check_key_and_the_dialog_shows_the_answer(self):
        import ai_providers
        window = self._window()
        controller = window.auto_edit
        asked, shown = [], []
        answer = KeyCheck("openai", False, "no_credit", "OpenAI (your API key): this OpenAI account cannot pay for "
                          "API use.", ("gpt-5-mini",))

        def fake(provider_id, **options):
            asked.append((provider_id, options))
            return answer

        def run(dialog):
            dialog.provider.setCurrentIndex(dialog.provider.findData("openai"))
            dialog.key.setText("sk-proj-FAKEwiringtest0123456789ABCD")
            dialog.model.setEditText("gpt-5-mini")
            dialog._test()
            _wait(self.app, lambda: "cannot pay" in dialog.status.text(), 30)
            shown.append(dialog.status.text())
            return QDialog.DialogCode.Rejected
        with mock.patch.object(ai_providers, "check_key", side_effect=fake), \
                mock.patch.object(auto_edit_ui.ModelSettingsDialog, "exec", run):
            controller.model_settings()
        self.assertEqual(asked[0][0], "openai")
        self.assertEqual(asked[0][1]["key"], "sk-proj-FAKEwiringtest0123456789ABCD")
        self.assertEqual(asked[0][1]["model"], "gpt-5-mini")
        self.assertEqual(shown, ["OpenAI (your API key): this OpenAI account cannot pay for API use."])

    # The failure-question tests are TryAgainTests' own; not run twice here.
    test_a_busy_service_offers_try_again_and_the_second_try_plans = None
    test_an_error_not_worth_retrying_keeps_use_the_rules_and_cancel = None
    test_other_goals_get_try_again_too_and_an_error_otherwise = None
    test_a_server_that_is_not_there_gets_try_again_but_not_often_over_in_a_minute = None
    test_a_local_video_with_ollama_not_running_and_nothing_installed_asks_to_set_up = None


if __name__ == "__main__":
    unittest.main()
