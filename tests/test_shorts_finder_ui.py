"""Auto Edit > Find Shorts... (shorts_dialog.py): the list with tick boxes, rank, title, length, score and why; the
play button that moves the timeline's playhead; Rank with AI through the video's mode (a fake model, no network);
Make Shorts into new sequences through the window's one edit path; a changed timeline makes nothing; no transcript
shows what to do; the menu action and its catalog entry."""

import os
from pathlib import Path
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from project import Editor, Project
import shorts_dialog
from shorts_dialog import FindShortsDialog, NO_TRANSCRIPT
import shorts_finder as sf
from ui_command_catalog import UI_COMMANDS

try:  # The suite (unittest discover -s tests) has the tests folder on the path; a single run has the project's.
    from test_shorts_finder import Model, loud_signals, talk_editor
except ImportError:
    from tests.test_shorts_finder import Model, loud_signals, talk_editor

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parents[1]


class Controller:
    """Auto Edit's controller as the dialog uses it: the video's mode (None: the owner cancelled the question)."""

    def __init__(self, mode=("local", 1.0)):
        self.mode = mode
        self.settings = object()
        self.ledger = None

    def video_mode(self):
        return self.mode

    def _consent(self, provider_id, what="text"):
        return False

    def _ask_budget(self, *args):
        return "cancel", None


class Window:
    """The main window as the dialog uses it: the editor, Auto Edit, the one edit path and the status bar."""

    def __init__(self, editor, controller=None):
        self.editor = editor
        self.auto_edit = controller or Controller()
        self.messages, self.errors = [], []

    def _edit(self, operation) -> bool:
        try:
            operation()
        except ValueError as error:
            self.errors.append(str(error))
            return False
        return True

    def statusBar(self):  # noqa: N802 - the window's own name
        return self

    def showMessage(self, text):  # noqa: N802
        self.messages.append(text)


class DialogTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(FindShortsDialog, "synchronous", True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dialog(self, editor=None, controller=None):
        editor = editor or talk_editor()[0]
        window = Window(editor, controller)
        signals = loud_signals(editor.project.duration_ms)
        with mock.patch.object(sf, "measure", return_value=signals) as measure:
            dialog = FindShortsDialog(window)
        self.addCleanup(dialog.deleteLater)
        return dialog, window, measure

    def test_the_list_by_heat_with_tick_boxes_and_a_play_button(self):
        dialog, _window, measure = self.dialog()
        measure.assert_called_once()
        table = dialog.table
        self.assertGreater(table.rowCount(), 1)
        self.assertEqual(table.rowCount(), len(dialog.candidates))
        self.assertEqual(table.item(0, 0).checkState(), Qt.CheckState.Checked, "The best one is ticked")
        self.assertEqual(table.item(1, 0).checkState(), Qt.CheckState.Unchecked)
        best = dialog.candidates[0]
        self.assertEqual([table.item(0, column).text() for column in range(1, 5)],
                         ["-", "Charity teaches zakat through orphans", "60 s", str(best.heat)])
        self.assertIn("8 dB louder than usual", table.item(0, 5).text())
        self.assertTrue(dialog.note.text().startswith("Ranked by heat score: no model was asked."))
        seeks = []
        dialog.seekRequested.connect(seeks.append)
        table.cellWidget(1, 6).click()
        self.assertEqual(seeks, [dialog.candidates[1].start_ms])
        self.assertEqual(table.cellWidget(1, 6).icon_name, "play")
        windows = dialog.report["windows"]
        dialog.longest.setValue(90)
        self.assertGreater(dialog.report["windows"], windows, "A longer setting finds again at once")

    def test_the_measuring_runs_in_the_background(self):
        editor = talk_editor()[0]
        with mock.patch.object(FindShortsDialog, "synchronous", False), \
                mock.patch.object(sf, "measure", return_value=loud_signals(editor.project.duration_ms)):
            dialog = FindShortsDialog(Window(editor))
            self.addCleanup(dialog.deleteLater)
            self.assertFalse(dialog.make_button.isEnabled(), "Busy while measuring")
            deadline = time.monotonic() + 10
            while (dialog.job is not None or not dialog.candidates) and time.monotonic() < deadline:
                APP.processEvents()
                time.sleep(0.01)
        self.assertTrue(dialog.candidates)
        self.assertTrue(dialog.make_button.isEnabled())
        self.assertEqual(dialog.status.text(), f"{len(dialog.candidates)} Shorts found.")

    def test_make_shorts_makes_the_ticked_ones_as_new_sequences(self):
        dialog, window, _measure = self.dialog()
        main = window.editor.project.sequence_name
        dialog.table.item(1, 0).setCheckState(Qt.CheckState.Checked)
        chosen = dialog.chosen()
        self.assertEqual(len(chosen), 2)
        dialog.make()
        project = window.editor.project
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(len(project.sequence_names), 3)
        self.assertEqual(project.sequence_name, sf.short_name(chosen[1]), "The last Short is open")
        self.assertIn(main, project.other_sequences)
        self.assertTrue(window.messages[-1].startswith("Made 2 Shorts as new vertical sequences:"))
        self.assertIn("Reframe for Vertical / Shorts can follow a face", window.messages[-1])

    def test_a_changed_timeline_makes_nothing(self):
        dialog, window, _measure = self.dialog()
        window.editor.add_marker(1000, "A change")
        names = list(window.editor.project.sequence_names)
        dialog.make()
        self.assertEqual(window.editor.project.sequence_names, names)
        self.assertIn("The timeline changed since the Shorts were found", dialog.status.text())
        dialog.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        dialog.make()
        self.assertEqual(dialog.status.text(), "Tick the Shorts to make first.")

    def test_without_a_transcript_it_says_what_to_do(self):
        dialog, _window, measure = self.dialog(Editor(Project.new("Empty")))
        measure.assert_not_called()
        self.assertFalse(dialog.empty.isHidden())
        self.assertEqual(dialog.empty.text(), NO_TRANSCRIPT)
        self.assertFalse(dialog.make_button.isEnabled())
        self.assertFalse(dialog.rank_button.isEnabled())

    def test_rank_with_ai_follows_the_video_mode(self):
        dialog, _window, _measure = self.dialog()
        last = dialog.candidates[-1]
        ranker = Model({"ranked": [{"id": last.id, "title": "The patient heart", "why": "A clear promise."}]})
        with mock.patch.object(sf, "ranking_providers", return_value=(None, ranker, "")) as route:
            dialog.rank()
        self.assertEqual(route.call_args.args[1], "local", "The video's mode")
        self.assertEqual(dialog.candidates[0].id, last.id)
        self.assertEqual([dialog.table.item(0, column).text() for column in (1, 2)], ["1", "The patient heart"])
        self.assertTrue(dialog.table.item(0, 5).text().startswith("A clear promise."))
        self.assertEqual(dialog.note.text(), "fake-model ranked the best 1; the others follow by heat score.")
        cancelled, _window, _measure = self.dialog(controller=Controller(mode=None))
        order = [candidate.id for candidate in cancelled.candidates]
        cancelled.rank()
        self.assertEqual(cancelled.note.text(), "Choose Local, Paid or Mixed for this video first; no model was "
                                                "asked. Ranked by heat score.")
        self.assertEqual([candidate.id for candidate in cancelled.candidates], order)

    def test_rank_with_ai_offers_ollama_like_plan_an_edit(self):
        """Audit of 14 November 2026: Find Shorts' ranking is a planning entry too - Auto Edit's one-time offer
        (Ollama on the graphics card instead of Cutroom's own model on the processor) comes from here."""
        local = {"provider": "local", "model": "", "endpoint": "http://127.0.0.1:8735/v1"}
        ollama = {"provider": "ollama", "model": "qwen3.5:4b", "endpoint": "http://127.0.0.1:11434"}

        class Offering(Controller):
            def __init__(self, answer):
                super().__init__()
                self.settings = mock.Mock()
                self.settings.routed_choice.return_value = local
                self.offers, self.answer = [], answer

            def offer_ollama(self, *, mode="", choice=None):
                self.offers.append(choice)
                return self.answer

            def ollama_offer_answer(self):
                return ""

        cpu = Model(model="cutroom-cpu")
        cpu.id = "local"
        for answer in (None, ollama):
            controller = Offering(answer)
            fast = Model({"ranked": []}, model="qwen3.5:4b")
            controller.settings.provider.return_value = fast
            dialog, _window, _measure = self.dialog(controller=controller)
            with mock.patch.object(sf, "ranking_providers", return_value=(None, cpu, "")), \
                    mock.patch.object(sf, "rank_candidates", return_value=(dialog.candidates, "ranked")) as ranked:
                dialog.rank()
            self.assertEqual(controller.offers, [local], "Offered with the ranking's own choice")
            controller.settings.routed_choice.assert_called_once_with("rank", "local")
            if answer is None:
                self.assertIs(ranked.call_args.kwargs["ranker"], cpu, "Nothing offered: as before")
            else:
                # The offer closed unanswered: this session's ranking uses Ollama (nothing is remembered).
                self.assertIs(ranked.call_args.kwargs["ranker"], fast)
                self.assertEqual(controller.settings.provider.call_args.kwargs["choice"], ollama)


class MenuTests(unittest.TestCase):
    def test_the_auto_edit_menu_has_find_shorts_with_its_catalog_entry(self):
        source = (ROOT / "main_window.py").read_text(encoding="utf-8")
        self.assertIn('self._action("Find Shorts...", self.find_shorts)', source)
        self.assertIn("def find_shorts(self)", source)
        description, use_when = UI_COMMANDS["find_shorts"]
        self.assertIn("new vertical sequence", description)
        self.assertTrue(use_when)
        self.assertIs(shorts_dialog.FindShortsDialog, FindShortsDialog)


if __name__ == "__main__":
    unittest.main()
