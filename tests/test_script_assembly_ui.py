"""Auto Edit > Assemble from Script... (script_dialog.py): the script box and a script file; Find Takes fills one row
per line with its ranked takes, why and a play button; the choice box changes the chosen take; Assemble places the
takes through the window's one edit path as one undo step and again replaces them; a recording without a transcript
is named with a Transcribe button; the play button seeks the timeline only once the take is there; no recording with
a transcript shows what to do; the menu action and its catalog entry. No files are decoded, no network."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox

import command_catalog
from command_fixtures import _source
from project import Editor, Project, clone_data
import script_assembly as sa
import script_dialog
from script_dialog import NOT_PLACED, NO_RECORDINGS, AssembleFromScriptDialog
from ui_command_catalog import UI_COMMANDS

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parents[1]
command_catalog.install_commands()
SCRIPT = "The message of today is patience.\nHold on to it.\nNothing like this was said."


def words(text, start, step=300, gap=50):
    out, cursor = [], start
    for token in text.split():
        out.append([cursor, cursor + step, token])
        cursor += step + gap
    return out


def takes_editor(*, transcript=True, silent_extra=False):
    """(editor, talk source id): a project whose Media Bin holds the talk with its word-timed transcript (the line
    said three ways) and, with ``silent_extra``, a second recording with no transcript."""
    editor = Editor(Project.new("Takes"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = _source("src-talk", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)
    if transcript:
        talk.transcript_words = (words("the the message of today is patience", 1000)
                                 + words("the message of today is patience", 6000) + words("hold on to it", 10000)
                                 + words("the massage of today is patients", 14000))
        talk.transcript = [[1000, 3450, "the the message of today is patience"],
                           [6000, 8100, "the message of today is patience"], [10000, 11350, "hold on to it"],
                           [14000, 16100, "the massage of today is patients"]]
    talk_id = editor.add_source(talk)
    if silent_extra:
        editor.add_source(_source("src-b", "second.wav", "Audio", 30000, False, True))
    return Editor(editor.project), talk_id


class Window:
    """The main window as the dialog uses it: the editor, the one edit path, Transcribe and the status bar."""

    def __init__(self, editor):
        self.editor = editor
        self.messages, self.errors, self.transcribed = [], [], []

    def _edit(self, operation) -> bool:
        try:
            operation()
        except ValueError as error:
            self.errors.append(str(error))
            return False
        return True

    def transcribe_dialog(self, source_ids=None):
        self.transcribed.append(list(source_ids or []))

    def statusBar(self):  # noqa: N802 - the window's own name
        return self

    def showMessage(self, text):  # noqa: N802
        self.messages.append(text)


class DialogTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(AssembleFromScriptDialog, "synchronous", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        measured = mock.patch.object(sa, "measure", lambda recordings, cancel_event=None, progress=None: None)
        measured.start()
        self.addCleanup(measured.stop)

    def dialog(self, editor=None, selected=(), script=SCRIPT):
        editor = editor or takes_editor()[0]
        window = Window(editor)
        dialog = AssembleFromScriptDialog(window, selected_source_ids=selected)
        self.addCleanup(dialog.deleteLater)
        if script:
            dialog.script.setPlainText(script)
        return dialog, window

    def box(self, dialog, row) -> QComboBox:
        return dialog.table.cellWidget(row, 2)

    def test_find_takes_fills_a_row_per_line_with_ranked_takes_why_and_play(self):
        dialog, _window = self.dialog()
        dialog.find()
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual([dialog.table.item(row, 1).text() for row in range(3)], sa.parse_script(SCRIPT))
        box = self.box(dialog, 0)
        self.assertEqual(box.count(), 3)
        self.assertTrue(box.itemText(0).startswith("1. talk.mp4 0:05-0:08 (100 %)"), box.itemText(0))
        self.assertIn("No filler or restart.", dialog.table.item(0, 3).text())
        self.assertIn("the message of today is patience", dialog.table.item(0, 3).text())
        self.assertIsNone(self.box(dialog, 2))
        self.assertEqual(dialog.table.item(2, 2).text(), "No take")
        self.assertEqual(dialog.table.item(2, 3).text(), "No recording says this line.")
        self.assertFalse(dialog.table.cellWidget(2, 4).isEnabled())
        self.assertTrue(dialog.table.cellWidget(0, 4).isEnabled())
        self.assertEqual(dialog.status.text(), "2 of 3 lines found in 1 recording. 1 line nobody said (see the Why "
                                               "column).")
        self.assertTrue(dialog.assemble_button.isEnabled())

    def test_the_choice_box_changes_the_chosen_take_and_its_why(self):
        dialog, _window = self.dialog()
        dialog.find()
        self.box(dialog, 0).setCurrentIndex(2)
        self.assertEqual(dialog.lines[0].chosen, 2)
        self.assertIn("restart", dialog.lines[0].take.why.lower())
        self.assertEqual(dialog.table.item(0, 3).text(), dialog._why(dialog.lines[0]))
        self.assertEqual([take.in_ms for take in dialog.chosen_takes()], [dialog.lines[0].takes[2].in_ms,
                                                                         dialog.lines[1].takes[0].in_ms])

    def test_assemble_places_the_takes_as_one_undo_and_again_replaces_them(self):
        dialog, window = self.dialog()
        editor = window.editor
        dialog.find()
        before = clone_data(editor.project)
        dialog.gap.setValue(100)
        dialog.assemble()
        self.assertEqual(window.errors, [])
        clips = [editor.project.clip(clip_id) for clip_id in dialog.placed_ids]
        self.assertEqual([(clip.start_ms, clip.in_ms, clip.label) for clip in clips],
                         [(0, 5850, "1. The message of today is patience."), (2450, 9850, "2. Hold on to it.")])
        self.assertEqual(dialog.placed_start, 0)
        self.assertIn("Placed 2 lines on the timeline from 0:00 as one undo step (Assemble from script). 1 line had "
                      "no take and was left out: 3.", window.messages[-1])
        labels, index = editor.history()
        self.assertEqual(labels[index], sa.LABEL)
        self.box(dialog, 0).setCurrentIndex(1)
        dialog.assemble()
        self.assertEqual(window.errors, [])
        self.assertEqual(len(editor.project.clips), 2, "The earlier clips were replaced")
        self.assertEqual(editor.project.clip(dialog.placed_ids[0]).in_ms, dialog.lines[0].takes[1].in_ms)
        self.assertIn("The clips placed before were replaced.", window.messages[-1])
        editor.undo()
        self.assertEqual([clip.in_ms for clip in editor.project.clips], [5850, 9850])
        editor.undo()
        self.assertEqual(editor.project, before)

    def test_assemble_before_find_and_a_refused_edit_say_so(self):
        dialog, window = self.dialog()
        dialog.assemble()
        self.assertEqual(dialog.status.text(), "No line has a take yet. Press Find Takes first.")
        dialog.find()
        window.editor.set_source_protected_ranges("src-talk", [[7000, 20000]])
        dialog.assemble()
        self.assertEqual(len(window.errors), 1)
        self.assertIn("protected", window.errors[0])
        self.assertEqual(dialog.placed_ids, [])

    def test_play_seeks_the_timeline_only_once_the_take_is_there(self):
        dialog, window = self.dialog()
        dialog.find()
        seen = []
        dialog.seekRequested.connect(seen.append)
        dialog.play(0)
        self.assertEqual(seen, [])
        self.assertEqual(dialog.status.text(), NOT_PLACED)
        dialog.assemble()
        dialog.play(0)
        self.assertEqual(seen, [150], "The first word plays 150 ms (the handle) into the placed clip")
        dialog.play(1)
        self.assertEqual(seen[-1], 2350 + script_dialog.DEFAULT_GAP_MS + (10000 - 9850),
                         "The first clip lasts 2350 ms, then the default gap, then the handle")

    def test_a_recording_without_a_transcript_is_named_and_transcribe_opens_the_windows_dialog(self):
        editor, _talk = takes_editor(silent_extra=True)
        dialog, window = self.dialog(editor)
        dialog.find()
        self.assertTrue(dialog.missing_note.isVisibleTo(dialog))
        self.assertEqual(dialog.missing_note.text(), "1 recording with sound but no transcript yet (not searched): "
                                                     "second.wav.")
        dialog.transcribe()
        self.assertEqual(window.transcribed, [["src-b"]])
        self.assertEqual(dialog.table.rowCount(), 3, "The transcribed recording was still searched")

    def test_no_recording_with_a_transcript_shows_what_to_do(self):
        editor, _talk = takes_editor(transcript=False)
        dialog, window = self.dialog(editor)
        dialog.find()
        self.assertTrue(dialog.empty.isVisibleTo(dialog))
        self.assertEqual(dialog.empty.text(), NO_RECORDINGS)
        self.assertFalse(dialog.assemble_button.isEnabled())
        self.assertEqual(dialog.lines, [])

    def test_only_the_selected_recordings_are_searched_when_ticked(self):
        editor, _talk = takes_editor(silent_extra=True)
        dialog, _window = self.dialog(editor, selected=["src-b"])
        self.assertTrue(dialog.only_selected.isVisibleTo(dialog))
        self.assertEqual(dialog.only_selected.text(), "Only the 1 selected in the Media Bin")
        dialog.only_selected.setChecked(True)
        dialog.find()
        self.assertEqual(dialog.empty.text(), NO_RECORDINGS)
        dialog.only_selected.setChecked(False)
        dialog.find()
        self.assertEqual(dialog.table.rowCount(), 3)

    def test_an_empty_script_asks_for_one_and_a_file_can_be_opened(self):
        dialog, _window = self.dialog(script="")
        dialog.find()
        self.assertEqual(dialog.status.text(), "Paste or open the script first.")
        with tempfile.TemporaryDirectory(prefix="cutroom-script-") as folder:
            path = Path(folder) / "script.txt"
            path.write_text("First line\n\nSecond\nline", encoding="utf-8")
            dialog.load_script(path)
        self.assertEqual(dialog.script_lines(), ["First line", "Second line"])
        self.assertEqual(dialog.status.text(), "Opened script.txt: 2 lines.")


class MenuTests(unittest.TestCase):
    def test_the_auto_edit_menu_has_assemble_from_script_with_its_catalog_entry(self):
        source = (ROOT / "main_window.py").read_text(encoding="utf-8")
        self.assertIn('self._action("Assemble from Script...", self.assemble_from_script)', source)
        self.assertIn("def assemble_from_script(self)", source)
        description, use_when = UI_COMMANDS["assemble_from_script"]
        self.assertIn("one undo step", description)
        self.assertIn("never invented", description)
        self.assertTrue(use_when)
        self.assertIs(script_dialog.AssembleFromScriptDialog, AssembleFromScriptDialog)


if __name__ == "__main__":
    unittest.main()
