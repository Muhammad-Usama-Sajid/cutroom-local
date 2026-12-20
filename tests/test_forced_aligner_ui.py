"""The forced aligner in the interface: the Captions panel's Re-time Words and Import Script... (captions_panel.py)
and the window's Re-time Caption Words (main_window.retime_caption_words), with the measurement replaced by a fake
so no media is read. No network, no model."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

import captions_panel
from captions_panel import LOCKED, NO_ROW, NO_SCRIPT, CaptionsPanel, ScriptImportDialog
import command_catalog
from command_fixtures import basic
import forced_aligner
import motion_templates

WORDS = [[1000, 1400, "Welcome"], [1500, 1650, "to"], [1700, 1850, "the"], [1900, 2500, "show"]]


class CaptionsPanelAlignerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.panel = CaptionsPanel()
        self.panel.resize(320, 700)
        self.sent, self.retimes, self.scripts = [], [], []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.retimeWordsRequested.connect(self.retimes.append)
        self.panel.scriptImportRequested.connect(self.scripts.append)
        self.panel.show()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def show(self):
        self.panel.set_context(self.editor.project, 0, self.editor.project.fps)
        for _round in range(3):
            self.app.processEvents()
        self.panel.view.doItemsLayout()
        self.app.processEvents()

    def add_caption(self):
        payload = motion_templates.default_caption(self.editor.project)
        return self.editor.insert_caption_template(payload, [(1000, 3000, "Welcome to the show")])[0]

    def test_the_menu_offers_both_actions_and_the_empty_state_offers_the_script(self):
        titles = [action.text() for action in self.panel.menu.actions() if not action.isSeparator()]
        self.assertIn("Re-time Words", titles)
        self.assertIn("Import Script...", titles)
        self.assertEqual(self.panel.script_button.text(), "Import Script...")
        self.assertTrue(self.panel.retime_action.toolTip())

    def test_retime_words_needs_an_open_caption(self):
        self.show()
        self.panel._retime_words()
        self.assertEqual(self.panel.message_label.text(), NO_ROW)
        self.assertEqual(self.retimes, [])

    def test_retime_words_asks_the_window_for_the_open_caption(self):
        clip_id = self.add_caption()
        self.show()
        self.assertTrue(self.panel.select_caption(clip_id))
        self.panel._retime_words()
        self.assertEqual(self.retimes, [clip_id])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.panel.message_label.text(), "")

    def test_typed_words_are_saved_first_then_timed(self):
        clip_id = self.add_caption()
        self.show()
        self.assertTrue(self.panel.select_caption(clip_id))
        self.app.processEvents()
        editor = self.panel.row_editor()
        editor.text_box.setPlainText("Welcome to the real show")
        self.panel._retime_words()
        self.assertEqual([command for command, _args in self.sent], ["graphic.update"])
        self.assertEqual(self.sent[0][1]["graphic"].text, "Welcome to the real show")
        self.assertEqual(self.retimes, [clip_id])

    def test_a_locked_track_is_refused(self):
        clip_id = self.add_caption()
        self.editor.set_track_state(self.editor.project.clip(clip_id).track_id, locked=True)
        self.show()
        self.assertTrue(self.panel.select_caption(clip_id))
        self.panel._retime_words()
        self.assertEqual(self.panel.message_label.text(), LOCKED)
        self.assertEqual(self.retimes, [])

    def test_import_script_sends_the_pasted_text(self):
        self.show()

        def fill():
            dialog = self.panel._script_dialog
            dialog.text_box.setPlainText("First line\nSecond line")
            dialog.accept()
        QTimer.singleShot(0, fill)
        self.panel._import_script()
        self.assertEqual(self.scripts, ["First line\nSecond line"])
        self.assertIsNone(self.panel._script_dialog)

    def test_an_empty_or_cancelled_script_sends_nothing(self):
        self.show()
        QTimer.singleShot(0, lambda: self.panel._script_dialog.accept())
        self.panel._import_script()
        self.assertEqual(self.panel.message_label.text(), NO_SCRIPT)
        QTimer.singleShot(0, lambda: self.panel._script_dialog.reject())
        self.panel._import_script()
        self.assertEqual(self.scripts, [])

    def test_the_dialog_reads_a_text_file(self):
        dialog = ScriptImportDialog()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "script.txt"
            path.write_text("﻿A line\nAnother\n", encoding="utf-8")
            with patch.object(captions_panel.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
                dialog._open_file()
        self.assertEqual(dialog.text(), "A line\nAnother\n")
        dialog.deleteLater()


class WindowAlignerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from main_window import MainWindow
        from project import Editor
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_aligner_ui_")
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "data", offer_recovery=False)
        self.window._error = Mock()
        editor, self.refs = basic()
        editor.set_source_transcript(self.refs["talk"], [[1000, 4000, "Welcome to the show"]], WORDS)
        self.caption = editor.add_caption(1000, "Welcome to the show", 3000)
        self.window.editor = Editor(editor.project)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.app.processEvents()
        self.messages = []  # Every status line (a later refresh notice may replace the one we look for).
        self.window.statusBar().messageChanged.connect(self.messages.append)

    def assertSaid(self, text: str) -> None:
        self.assertTrue(any(text in message for message in self.messages), (text, self.messages[-3:]))

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def wait_idle(self, timeout=30):
        deadline = time.monotonic() + timeout
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def word_times(self, clip_id=None):
        project = self.window.editor.project
        clip = project.clip(clip_id or self.caption)
        return project.source(clip.source_id).graphic.word_times

    def test_without_a_caption_nothing_runs(self):
        self.window.retime_caption_words()
        self.assertIsNone(self.window.job)
        self.assertSaid("Select a caption")

    def test_the_caption_is_retimed_from_the_measurement_in_one_undo(self):
        measured = [[1050, 1400], [1500, 1650], [1700, 1850], [1900, 2600]]
        calls = []

        def fake_align(path, words, heard, *, start_ms, end_ms, **extra):
            calls.append((Path(path).name, list(words), heard, start_ms, end_ms))
            return measured, "dtw"
        revision = self.window.editor.revision
        with patch.object(forced_aligner, "align_in_media", fake_align), \
                patch.object(forced_aligner, "installed_model", return_value=None), \
                patch("onnx_runtime.available", return_value=False):
            self.window.retime_caption_words([self.caption])
            self.assertIsNotNone(self.window.job, "The measurement runs as a job")
            self.wait_idle()
        self.assertEqual(calls, [("talk.mp4", ["Welcome", "to", "the", "show"], WORDS, 1000, 4000)])
        self.assertEqual(self.word_times(), [[50, 400], [500, 650], [700, 850], [900, 1600]])
        self.assertSaid("1 caption re-timed by the transcript and the sound")
        self.window.editor.undo()
        self.assertEqual(self.word_times(), [])
        self.assertEqual(self.window.editor.revision, revision + 2, "One step, undone")

    def test_the_model_is_offered_once_and_downloaded_only_on_yes(self):
        download = Mock(return_value={"key": forced_aligner.DEFAULT_MODEL})
        asked = []

        def question(*args, **kwargs):
            asked.append(args[1])
            return QMessageBox.StandardButton.No
        fake_align = Mock(return_value=([[1000, 1400], [1500, 1650], [1700, 1850], [1900, 2500]], "dtw"))
        with patch.object(forced_aligner, "align_in_media", fake_align), \
                patch.object(forced_aligner, "download_model", download), \
                patch.object(forced_aligner, "installed_model", return_value=None), \
                patch("onnx_runtime.available", return_value=True), \
                patch.object(QMessageBox, "question", question):
            self.window.retime_caption_words([self.caption])
            self.wait_idle()
            self.window.retime_caption_words([self.caption])
            self.wait_idle()
        self.assertEqual(asked, ["Download the alignment model?"], "Asked once per session")
        download.assert_not_called()
        fake_align = Mock(return_value=([[1000, 1400], [1500, 1650], [1700, 1850], [1900, 2500]], "ctc"))
        self.window._aligner_offered = False
        with patch.object(forced_aligner, "align_in_media", fake_align), \
                patch.object(forced_aligner, "download_model", download), \
                patch.object(forced_aligner, "installed_model", return_value=None), \
                patch("onnx_runtime.available", return_value=True), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.window.retime_caption_words([self.caption])
            self.wait_idle()
        download.assert_called_once()
        self.assertEqual(download.call_args.args[0], forced_aligner.DEFAULT_MODEL)
        self.assertIs(download.call_args.kwargs["agreed"], True)
        self.assertSaid("re-timed by the alignment model")

    def test_a_script_becomes_captions_with_the_measured_times(self):
        self.window.timeline.selected_clip_id = self.refs["v1a"]
        words = ["Welcome", "to", "the", "show", "and", "goodbye"]
        measured = [[1000, 1400], [1500, 1650], [1700, 1850], [1900, 2500], [3000, 3200], [3300, 3900]]
        calls = []

        def fake_align(path, given, heard, *, start_ms, end_ms, **extra):
            calls.append((list(given), start_ms, end_ms))
            return measured, "dtw"
        before = len(self.window.editor.project.clips)
        with patch.object(forced_aligner, "align_in_media", fake_align), \
                patch.object(forced_aligner, "installed_model", return_value=None), \
                patch("onnx_runtime.available", return_value=False):
            self.window.retime_caption_words(script="Welcome to the show\nand goodbye\n")
            self.wait_idle()
        self.assertEqual(calls, [(words, 0, 10000)])
        project = self.window.editor.project
        new = [clip for clip in project.clips[before:]]
        self.assertEqual([project.source(clip.source_id).graphic.text for clip in new],
                         ["Welcome to the show", "and goodbye"])
        self.assertEqual(new[0].start_ms, 1000)
        self.assertEqual(project.source(new[0].source_id).graphic.word_times,
                         [[0, 400], [500, 650], [700, 850], [900, 1500]])
        self.assertSaid("2 captions made from the script")
        self.window.editor.undo()
        self.assertEqual(len(self.window.editor.project.clips), before, "One undo removes them all")

    def test_the_menu_action_is_a_documented_command(self):
        from ui_command_catalog import UI_COMMANDS
        ids = [command_id for command_id, _action, _scope in self.window._command_actions]
        self.assertIn("re_time_caption_words", ids)
        self.assertIn("re_time_caption_words", UI_COMMANDS)


if __name__ == "__main__":
    unittest.main()
