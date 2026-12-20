"""The Captions panel (captions_panel.py; UI_GAP_LIST.md row 14, docs/STEP16_BATCH2.md section 2).

The panel lists every caption of the caption tracks in time order and turns each finished change into ONE command:
graphic.update for the words, captions.set_times for the In and Out, captions.add, captions.split, captions.merge,
captions.replace_text and captions.restyle. A change the editor would refuse is not sent: the panel says why. Every
command it asks for is also run here through the command layer, as the window runs it, to show it does what the
panel promised in one undo step. Urdu runs right to left, 900 captions build in a small part of a second, moving
the playhead never rebuilds the list, and the panel fits a 320 px column.
"""

from dataclasses import replace
import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import captions_panel
from captions_panel import (
    EMPTY_TEXT, IN_AFTER_OUT, LOCKED, NO_NEXT, NO_ROOM, NO_SPLIT, OUT_BEFORE_IN, TOO_SHORT, CaptionsPanel,
    match_spans, replace_in_caption, retimed_words, text_direction,
)
import command_catalog
import command_layer
from command_fixtures import basic, brand_kit_fixture
import motion_templates

URDU = "یہ اردو میں ایک جملہ ہے"
ARABIC = "السلام عليكم"
HINDI = "यह हिंदी में है"


class CaptionsPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.panel = CaptionsPanel()
        self.panel.resize(320, 700)
        self.sent, self.groups, self.seeks, self.plays, self.exports, self.offers = [], [], [], [], [], []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.commandsRequested.connect(lambda label, commands: self.groups.append((label, commands)))
        self.panel.seekRequested.connect(self.seeks.append)
        self.panel.playRangeRequested.connect(lambda start, end: self.plays.append((start, end)))
        self.panel.exportRequested.connect(self.exports.append)
        self.panel.autoCaptionsRequested.connect(lambda: self.offers.append("auto"))
        self.panel.transcriptCaptionsRequested.connect(lambda: self.offers.append("transcript"))
        self.panel.show()

    def tearDown(self):
        QTest.keyRelease(self.panel, Qt.Key.Key_Control)  # Qt keeps a pressed modifier for the whole application.
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    # ----- helpers
    def add_captions(self, cues, track_name=None):
        """A caption track with these cues (start, end, text[, word timings]); returns the new clip ids."""
        payload = motion_templates.default_caption(self.editor.project)
        ids = self.editor.insert_caption_template(payload, cues)
        if track_name:
            track_id = self.editor.project.clip(ids[0]).track_id
            self.editor.rename_track(track_id, track_name)
        return ids

    def three(self):
        words = [(1000, 1500, "Hello"), (1500, 2000, "there"), (2000, 2800, "world")]
        return self.add_captions([(1000, 3000, "Hello there world", words), (3000, 5000, "hello again, Hello"),
                                  (6000, 8000, URDU)])

    def show(self, playhead=0):
        self.panel.set_context(self.editor.project, playhead, self.editor.project.fps)
        self.settle()

    def settle(self):
        for _round in range(3):
            self.app.processEvents()
        self.panel.view.doItemsLayout()
        self.app.processEvents()

    def open(self, clip_id):
        self.assertTrue(self.panel.select_caption(clip_id))
        self.settle()
        editor = self.panel.row_editor()
        self.assertIsNotNone(editor)
        self.assertEqual(editor.clip_id, clip_id)
        return editor

    def text_of(self, clip_id):
        project = self.editor.project
        return project.source(project.clip(clip_id).source_id).graphic.text

    def focus(self, widget):
        self.panel.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.panel, 2000))
        widget.setFocus()
        self.app.processEvents()
        self.assertTrue(widget.hasFocus())

    def type_time(self, edit, text):
        edit.selectAll()
        QTest.keyClicks(edit, text)
        QTest.keyClick(edit, Qt.Key.Key_Return)

    def run_one(self):
        """Run the one command the panel asked for, as the window does: ONE new undo step."""
        self.assertEqual(len(self.sent), 1, self.sent)
        steps = len(self.editor._undo)
        command_id, args = self.sent.pop()
        result = command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step")
        self.show(self.panel.playhead_ms)
        return result

    def run_group(self):
        self.assertEqual(len(self.groups), 1, self.groups)
        steps = len(self.editor._undo)
        label, commands = self.groups.pop()
        with command_layer.group(self.editor, label):
            for command_id, args in commands:
                command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step for the whole change")
        self.show(self.panel.playhead_ms)

    def row_point(self, number):
        index = self.panel.model.index(number - 1)
        self.panel.view.scrollTo(index)
        self.app.processEvents()
        return self.panel.view.visualRect(index)

    # ----- what it shows
    def test_no_captions_says_so_and_offers_the_window_actions(self):
        self.show()
        panel = self.panel
        self.assertTrue(panel.empty_label.isVisibleTo(panel))
        self.assertEqual(panel.empty_label.text(), EMPTY_TEXT)
        self.assertFalse(panel.view.isVisibleTo(panel))
        self.assertEqual(panel.rows(), [], "The title on V2 is not on a caption track")
        QTest.mouseClick(panel.auto_button, Qt.MouseButton.LeftButton)
        QTest.mouseClick(panel.transcript_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.offers, ["auto", "transcript"])
        self.assertTrue(panel.add_button.isEnabled(), "+ makes the caption track")
        self.assertFalse(panel.split_button.isEnabled() or panel.merge_button.isEnabled())
        self.assertFalse(any(action.isEnabled() for action in panel.export_actions.values()))
        self.assertEqual((self.sent, self.groups), ([], []))

    def test_captions_on_two_tracks_in_time_order(self):
        first = self.add_captions([(1000, 2000, "One"), (5000, 6000, "Three")])
        second = self.add_captions([(3000, 4000, "Two"), (7000, 8000, "Four")], track_name="Captions Urdu")
        self.show()
        rows = self.panel.rows()
        self.assertEqual([row.text for row in rows], ["One", "Two", "Three", "Four"])
        self.assertEqual([row.number for row in rows], [1, 2, 3, 4])
        self.assertEqual([row.clip_id for row in rows], [first[0], second[0], first[1], second[1]])
        self.assertEqual([row.track_name for row in rows], ["Captions", "Captions Urdu", "Captions", "Captions Urdu"])
        self.assertEqual([(row.start_ms, row.end_ms) for row in rows[:2]], [(1000, 2000), (3000, 4000)])
        self.assertTrue(self.panel.empty_box.isHidden())
        self.assertTrue(all(action.isEnabled() for action in self.panel.export_actions.values()))
        editor = self.open(second[0])
        self.assertEqual(editor.track_label.text(), "Captions Urdu", "Two caption tracks: the track is named")
        self.assertEqual((editor.number_label.text(), editor.in_edit.text(), editor.out_edit.text()),
                         ("2", "00:00:03:00", "00:00:04:00"))

    def test_urdu_and_arabic_rows_run_right_to_left(self):
        ids = self.three()
        self.add_captions([(9000, 10000, ARABIC), (11000, 12000, HINDI), (13000, 14000, f"Amina: {URDU}")],
                          track_name="Captions 2")
        self.show()
        directions = {row.text: row.direction for row in self.panel.rows()}
        rtl, ltr = Qt.LayoutDirection.RightToLeft, Qt.LayoutDirection.LeftToRight
        self.assertEqual((directions[URDU], directions[ARABIC], directions[f"Amina: {URDU}"]), (rtl, rtl, rtl),
                         "A speaker's name in front does not count")
        self.assertEqual((directions["Hello there world"], directions[HINDI]), (ltr, ltr))
        box = self.open(ids[2]).text_box
        self.assertEqual(box.toPlainText(), URDU)
        self.assertEqual(box.layoutDirection(), rtl)
        option = box.document().defaultTextOption()
        self.assertEqual(option.textDirection(), rtl)
        self.assertEqual(option.alignment(), Qt.AlignmentFlag.AlignRight, "Urdu lines up on the right")
        box = self.open(ids[0]).text_box
        self.assertEqual((box.layoutDirection(), box.document().defaultTextOption().textDirection()), (ltr, ltr))
        box.selectAll()
        box.insertPlainText(URDU)  # QTest can only type Latin letters.
        self.assertEqual(box.layoutDirection(), rtl, "The box follows the words as they are typed")
        self.assertEqual(text_direction(""), ltr)

    # ----- changes
    def test_edited_words_send_graphic_update_for_that_caption(self):
        ids = self.three()
        self.show()
        box = self.open(ids[0]).text_box
        project = self.editor.project
        source = project.source(project.clip(ids[0]).source_id)
        box.selectAll()
        QTest.keyClicks(box, "Hello there big world")
        self.assertEqual(self.sent, [], "Typing alone sends nothing")
        QTest.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.sent), 1)
        command_id, args = self.sent[0]
        self.assertEqual((command_id, args["clip_id"]), ("graphic.update", ids[0]))
        graphic = args["graphic"]
        self.assertEqual(graphic.text, "Hello there big world")
        self.assertEqual((graphic.font_size, graphic.color, graphic.stroke_width),
                         (source.graphic.font_size, source.graphic.color, source.graphic.stroke_width),
                         "The caption's own look is kept")
        self.assertEqual(graphic.word_times, [[0, 500], [500, 750], [750, 1000], [1000, 1800]],
                         "Kept words keep their timing; a word typed with no pause shares the word before it")
        self.assertEqual(args["name"], "Hello there big world", "The Media Bin name follows the words")
        self.assertIsNot(graphic, source.graphic, "The project's graphic is never changed by the panel")
        self.assertEqual(source.graphic.text, "Hello there world")
        self.run_one()
        self.assertEqual(self.text_of(ids[0]), "Hello there big world")
        self.assertEqual(self.panel.rows()[0].text, "Hello there big world")
        box = self.panel.row_editor().text_box
        self.focus(box)
        box.selectAll()
        QTest.keyClicks(box, "Gone")
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual(box.toPlainText(), "Hello there big world", "Esc puts the words back")
        QTest.keyClicks(box, "!")
        self.focus(self.panel.find_edit if self.panel.find_edit.isVisible() else self.panel.look_combo)
        self.assertEqual([(command_id, args["graphic"].text) for command_id, args in self.sent],
                         [("graphic.update", "Hello there big world!")], "Leaving the box applies the words")

    def test_in_and_out_send_set_times_and_refuse_with_a_sentence(self):
        ids = self.three()
        self.show()
        editor = self.open(ids[1])
        self.type_time(editor.in_edit, "00:00:03:15")
        self.assertEqual(self.sent, [("captions.set_times", {"clip_id": ids[1], "start_ms": 3500, "end_ms": 5000})])
        self.run_one()
        clip = self.editor.project.clip(ids[1])
        self.assertEqual((clip.start_ms, clip.end_ms), (3500, 5000))
        editor = self.panel.row_editor()
        self.type_time(editor.out_edit, "00:00:05:15")
        self.assertEqual(self.sent, [("captions.set_times", {"clip_id": ids[1], "start_ms": 3500, "end_ms": 5500})])
        self.run_one()
        editor = self.panel.row_editor()
        for field, typed, sentence in ((editor.out_edit, "00:00:02:00", OUT_BEFORE_IN),
                                       (editor.in_edit, "00:00:06:00", IN_AFTER_OUT),
                                       (editor.out_edit, "00:00:03:16", TOO_SHORT)):
            self.type_time(field, typed)
            self.assertEqual(self.panel.message(), sentence, typed)
            self.assertTrue(self.panel.message_label.isVisibleTo(self.panel))
            self.assertEqual(self.sent, [], f"{typed}: nothing is sent")
            self.assertEqual((editor.in_edit.ms(), editor.out_edit.ms()), (3500, 5500), "The project's times again")
        self.type_time(editor.out_edit, "00:00:06:15")
        self.assertIn("caption 3", self.panel.message(), "Running into the next caption names it")
        self.assertEqual(self.sent, [])
        self.type_time(editor.in_edit, "00:00:02:15")
        self.assertIn("caption 1", self.panel.message())
        self.editor.set_track_state(self.editor.project.clip(ids[1]).track_id, locked=True)
        self.show()
        editor = self.panel.row_editor()
        self.assertTrue(editor.in_edit.isReadOnly() and editor.text_box.isReadOnly(), "A locked caption is read-only")
        self.assertIn("locked", editor.track_label.text())
        self.panel._time_entered(ids[1], "in", 3600)
        self.assertEqual((self.panel.message(), self.sent), (LOCKED, []))

    def test_a_change_the_window_refuses_leaves_the_projects_values_showing(self):
        """The window shows its own sentence and does not refresh the panel: the fields show the project again."""
        ids = self.three()
        self.show()
        editor = self.open(ids[1])
        self.type_time(editor.in_edit, "00:00:03:15")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(editor.in_edit.ms(), 3000)
        box = editor.text_box
        box.selectAll()
        QTest.keyClicks(box, "Refused words")
        QTest.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(box.toPlainText(), "hello again, Hello")
        self.assertFalse(box.unsaved())

    def test_plus_adds_a_caption_at_the_playhead_and_opens_it(self):
        ids = self.three()
        self.show(playhead=10000)
        QTest.mouseClick(self.panel.add_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.add", {"at_ms": 10000})])
        new_id = self.run_one()
        self.assertEqual([row.start_ms for row in self.panel.rows()], [1000, 3000, 6000, 10000])
        self.assertEqual(self.panel.current_caption(), new_id, "The new caption opens, ready for its words")
        self.assertTrue(self.panel.row_editor().text_box.hasFocus())
        self.show(playhead=7000)
        QTest.mouseClick(self.panel.add_button, Qt.MouseButton.LeftButton)
        self.assertEqual((self.panel.message(), self.sent), (NO_ROOM, []))
        self.assertEqual(self.text_of(ids[2]), URDU)

    def test_plus_with_no_caption_track_makes_one(self):
        self.show(playhead=2000)
        QTest.mouseClick(self.panel.add_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.add", {"at_ms": 2000})])
        new_id = self.run_one()
        self.assertEqual([row.clip_id for row in self.panel.rows()], [new_id])
        self.assertTrue(self.panel.empty_box.isHidden())

    def test_split_at_the_text_cursor(self):
        ids = self.three()
        self.show()
        box = self.open(ids[0]).text_box
        box.set_cursor_char(len("Hello "))
        QTest.mouseClick(self.panel.split_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.split", {"clip_id": ids[0], "at_char": 6})])
        new_id = self.run_one()
        self.assertEqual((self.text_of(ids[0]), self.text_of(new_id)), ("Hello", "there world"))
        self.assertEqual([row.text for row in self.panel.rows()[:2]], ["Hello", "there world"])
        for position in (0, len("Hello")):
            self.panel.select_caption(ids[0])
            self.panel.row_editor().text_box.set_cursor_char(position)
            QTest.mouseClick(self.panel.split_button, Qt.MouseButton.LeftButton)
            self.assertEqual((self.panel.message(), self.sent), (NO_SPLIT, []), position)

    def test_split_counts_characters_as_python_does_and_sends_typed_words_first(self):
        ids = self.add_captions([(1000, 4000, "Wave \U0001F44B then go")])
        self.show()
        box = self.open(ids[0]).text_box
        box.set_cursor_char(len("Wave \U0001F44B "))
        self.assertEqual(box.textCursor().position(), 8, "Qt counts the emoji as two")
        QTest.mouseClick(self.panel.split_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.split", {"clip_id": ids[0], "at_char": 7})])
        self.sent.clear()
        box.selectAll()
        QTest.keyClicks(box, "First half second half")
        box.set_cursor_char(len("First half "))
        QTest.mouseClick(self.panel.split_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [])
        label, commands = self.groups[0]
        self.assertEqual([command_id for command_id, _args in commands], ["graphic.update", "captions.split"])
        self.assertEqual((commands[0][1]["graphic"].text, commands[1][1]["at_char"]), ("First half second half", 11))
        self.run_group()
        self.assertEqual([row.text for row in self.panel.rows()], ["First half", "second half"])
        self.assertEqual(self.panel.row_editor().text_box.toPlainText(), "First half", "Typed words are not put back")

    def test_merge_with_the_next_caption(self):
        ids = self.three()
        self.show()
        self.open(ids[0])
        QTest.mouseClick(self.panel.merge_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.merge", {"clip_id": ids[0]})])
        self.run_one()
        self.assertEqual(self.text_of(ids[0]), "Hello there world hello again, Hello")
        self.assertEqual([row.end_ms for row in self.panel.rows()], [5000, 8000])
        self.open(ids[2])
        QTest.mouseClick(self.panel.merge_button, Qt.MouseButton.LeftButton)
        self.assertEqual((self.panel.message(), self.sent), (NO_NEXT, []))

    def test_find_and_replace_shows_counts_and_replaces_in_one_step(self):
        ids = self.three()
        self.show()
        panel = self.panel
        QTest.mouseClick(panel.find_button, Qt.MouseButton.LeftButton)
        self.assertTrue(panel.find_bar.isVisibleTo(panel))
        QTest.keyClicks(panel.find_edit, "hello")
        self.assertEqual(panel.find_count.text(), "3 matches in 2 captions.")
        panel.case_box.setChecked(True)
        self.assertEqual(panel.find_count.text(), "1 match in 1 caption.")
        panel.case_box.setChecked(False)
        panel.find_edit.setText("hell")
        panel.words_box.setChecked(True)
        self.assertEqual(panel.find_count.text(), "No caption has these words.", "Whole words: hell is not hello")
        panel.find_edit.setText("hello")
        QTest.keyClick(panel.find_edit, Qt.Key.Key_Return)
        self.assertEqual((panel.current_caption(), self.seeks), (ids[0], [1000]), "Enter goes to the first match")
        QTest.mouseClick(panel.next_button, Qt.MouseButton.LeftButton)
        self.assertEqual((panel.current_caption(), self.seeks[-1]), (ids[1], 3000))
        self.assertEqual(panel.row_editor().text_box.textCursor().selectedText(), "hello", "The match is selected")
        QTest.keyClicks(panel.replace_edit, "Salaam")
        QTest.mouseClick(panel.replace_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.replace_text", {"find": "hello", "replace": "Salaam",
                                                                "match_case": False, "whole_words": True})])
        changed = self.run_one()
        self.assertEqual(changed, 2)
        self.assertEqual([self.text_of(clip_id) for clip_id in ids[:2]],
                         ["Salaam there world", "Salaam again, Salaam"])
        self.assertEqual(panel.find_count.text(), "Replaced the words in 2 captions. One undo puts them back.")
        QTest.mouseClick(panel.replace_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [], "Nothing left to replace")
        self.assertTrue(panel.message())

    def test_the_panel_counts_matches_as_the_command_changes_them(self):
        """The panel's count and the captions.replace_text command agree, Urdu and Hindi included."""
        self.add_captions([(1000, 2000, "Hello hello HELLO"), (3000, 4000, "othello is here"),
                           (5000, 6000, "कमला और कमल"), (7000, 8000, "اردو اور اردوئے"), (9000, 10000, "a_b ab")])
        self.show()
        cases = [("hello", False, False), ("hello", True, False), ("hello", False, True), ("कमल", False, True),
                 ("कमल", False, False), ("اردو", False, True), ("b", False, True), ("ab", True, True)]
        for find, match_case, whole_words in cases:
            options = {"match_case": match_case, "whole_words": whole_words}
            expected = sum(1 for row in self.panel.rows() if replace_in_caption(row.text, find, "X", **options)[1])
            try:
                changed = command_layer.run(self.editor, "captions.replace_text",
                                            {"find": find, "replace": "X", **options}, source_name="ui")
            except ValueError:
                changed = 0  # The command refuses when no caption has the words.
            else:
                self.editor.undo()
            self.assertEqual(expected, changed, (find, options))
        self.assertEqual(match_spans("कमला और कमल", "कमल", whole_words=True), [(8, 11)], "A matra is part of its word")

    def test_clicking_a_row_seeks_and_arrow_keys_walk_the_captions(self):
        ids = self.three()
        self.show()
        rect = self.row_point(2)
        QTest.mouseClick(self.panel.view.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
        self.assertEqual(self.seeks, [3000])
        self.assertEqual(self.panel.current_caption(), ids[1], "The clicked caption opens")
        self.settle()
        self.focus(self.panel.view)
        QTest.keyClick(self.panel.view, Qt.Key.Key_Down)
        self.assertEqual((self.seeks[-1], self.panel.current_caption()), (6000, ids[2]))
        self.settle()
        editor = self.panel.row_editor()
        QTest.mouseClick(editor.number_label, Qt.MouseButton.LeftButton)
        self.assertEqual(self.seeks, [3000, 6000, 6000], "A click on the open caption's row goes to its In again")
        self.focus(self.panel.view)
        QTest.keyClick(self.panel.view, Qt.Key.Key_Return)
        self.assertTrue(editor.text_box.hasFocus(), "Enter in the list puts the cursor in the open caption's words")
        self.assertEqual(editor.text_box.textCursor().selectedText(), URDU)
        self.assertEqual(self.sent, [])

    def test_the_play_button_asks_for_the_rows_range(self):
        ids = self.three()
        self.show()
        editor = self.open(ids[1])
        QTest.mouseClick(editor.play_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.plays, [(3000, 5000)])
        rect = self.row_point(3)
        QTest.mouseClick(self.panel.view.viewport(), Qt.MouseButton.LeftButton,
                         pos=self.panel.play_rect(rect).center())
        self.assertEqual(self.plays[-1], (6000, 8000), "A row's triangle plays that line")
        self.assertEqual((self.panel.current_caption(), self.seeks), (ids[2], []), "It opens without a seek")

    def test_a_caption_double_clicked_on_the_timeline_is_opened_for_typing(self):
        ids = self.three()
        self.show()
        self.focus(self.panel.view)
        self.assertTrue(self.panel.select_caption(ids[2], edit=True))
        self.settle()
        box = self.panel.row_editor().text_box
        self.assertTrue(box.hasFocus())
        self.assertEqual(box.textCursor().selectedText(), URDU)
        self.assertEqual(self.seeks, [], "The window already knows where the caption is")
        self.assertFalse(self.panel.select_caption(self.refs["title"]), "A title is not a caption")
        self.assertTrue(captions_panel.is_caption_clip(self.editor.project, ids[0]))
        self.assertFalse(captions_panel.is_caption_clip(self.editor.project, self.refs["title"]))

    def test_typed_words_survive_a_refresh(self):
        ids = self.three()
        self.show()
        box = self.open(ids[1]).text_box
        box.selectAll()
        QTest.keyClicks(box, "Half typed")
        self.show()
        self.assertEqual(self.panel.row_editor().text_box.toPlainText(), "Half typed", "Same captions: kept")
        self.add_captions([(20000, 21000, "Elsewhere")], track_name="Captions 2")
        self.show()
        self.assertEqual(self.panel.build_count, 2)
        editor = self.panel.row_editor()
        self.assertEqual((editor.clip_id, editor.text_box.toPlainText()), (ids[1], "Half typed"),
                         "A new caption elsewhere: the open caption and its typed words stay")
        self.assertEqual(self.sent, [])

    def test_looks_and_the_brand_kit_look(self):
        ids = self.three()
        project = self.editor.project
        graphic = project.source(project.clip(ids[2]).source_id).graphic
        graphic = replace(graphic, color="#ffd400")
        command_layer.run(self.editor, "graphic.update", {"clip_id": ids[2], "graphic": graphic}, source_name="ui")
        self.show()
        combo = self.panel.look_combo
        self.assertEqual([count for _words, count in self.panel.looks()], [2, 1])
        self.assertEqual(combo.itemData(0), None, "Several looks: the first entry only says so")
        index = next(i for i in range(combo.count()) if combo.itemData(i) == ("look", ids[2]))
        self.assertIn("#FFD400", combo.itemText(index))
        combo.activated.emit(index)
        self.assertEqual(self.sent, [("captions.restyle", {"from_clip_id": ids[2]})])
        self.run_one()
        self.assertEqual(len(self.panel.looks()), 1)
        self.assertEqual(combo.currentData(), ("look", ids[0]), "One look: it shows as chosen")
        combo.activated.emit(combo.currentIndex())
        self.assertEqual((self.panel.message(), self.sent), (captions_panel.SAME_LOOK, []))
        self.panel.set_brand_kit(brand_kit_fixture())
        brand = next(i for i in range(combo.count()) if combo.itemData(i) == ("brand", ""))
        self.assertEqual(combo.itemText(brand), "Brand Kit: Fixture Channel")
        combo.activated.emit(brand)
        label, commands = self.groups[0]
        self.assertEqual([(command_id, args["clip_id"] if "clip_id" in args else args["from_clip_id"])
                          for command_id, args in commands],
                         [("graphic.update", ids[0]), ("captions.restyle", ids[0])])
        self.assertEqual((commands[0][1]["graphic"].font_family, commands[0][1]["graphic"].text),
                         ("Arial", "Hello there world"))
        self.run_group()
        project = self.editor.project  # Every change gives the editor a new project.
        fonts = {project.source(project.clip(clip_id).source_id).graphic.font_family for clip_id in ids}
        self.assertEqual(fonts, {"Arial"})
        self.assertEqual(self.text_of(ids[2]), URDU, "Words stay")

    def test_the_menu_exports_and_restyles(self):
        ids = self.three()
        self.show()
        for fmt in ("srt", "vtt", "ass", "burn"):
            self.panel.export_actions[fmt].trigger()
        self.assertEqual(self.exports, ["srt", "vtt", "ass", "burn"])
        self.open(ids[0])
        self.panel.restyle_action.trigger()
        # The owner's decision 43 (14 Nov): the Urdu caption got Noto Nastaliq Urdu by itself. A restyle keeps it
        # (caption_restyle, 18 Nov: before, it turned the Urdu letters into Segoe UI's Naskh), so it is not a look of
        # its own: every caption already has the look.
        self.assertEqual((self.panel.message(), self.sent), (captions_panel.SAME_LOOK, []))
        graphic = replace(self.editor.project.source(self.editor.project.clip(ids[0]).source_id).graphic,
                          color="#ffd400")
        command_layer.run(self.editor, "graphic.update", {"clip_id": ids[0], "graphic": graphic}, source_name="ui")
        self.show()
        self.open(ids[0])
        self.panel.restyle_action.trigger()
        self.assertEqual(self.sent, [("captions.restyle", {"from_clip_id": ids[0]})])
        self.run_one()
        self.open(ids[0])
        self.panel.restyle_action.trigger()
        self.assertEqual((self.panel.message(), self.sent), (captions_panel.SAME_LOOK, []))

    # ----- many captions, narrow panels
    def test_900_captions_build_fast_and_the_playhead_never_rebuilds(self):
        cues = [(index * 4000, index * 4000 + 3000, f"Caption {index} of a sixty minute talk") for index in range(900)]
        self.add_captions(cues)
        started = time.perf_counter()
        self.panel.set_context(self.editor.project, 0, self.editor.project.fps)
        self.app.processEvents()
        self.panel.view.viewport().repaint()
        built = time.perf_counter() - started
        self.assertEqual(len(self.panel.rows()), 900)
        self.assertLess(built, 1.0, f"900 captions took {built:.2f} s to show")
        builds = self.panel.build_count
        with patch.object(self.panel.model, "replace", side_effect=AssertionError("rebuilt")):
            started = time.perf_counter()
            for step in range(300):
                self.panel.update_playhead(step * 12000 + 500)
            moved = time.perf_counter() - started
        self.assertLess(moved, 0.5, f"300 playhead moves took {moved:.2f} s")
        self.assertEqual(self.panel.build_count, builds)
        self.assertEqual(self.panel.lit_caption(), self.panel.rows()[897].clip_id)
        self.app.processEvents()
        lit = self.panel.view.visualRect(self.panel.model.index(897))
        self.assertTrue(lit.intersects(self.panel.view.viewport().rect()), "The list scrolled to the lit caption")
        self.panel.update_playhead(3500)
        self.assertEqual(self.panel.lit_caption(), "", "Between captions nothing is lit")
        started = time.perf_counter()
        self.panel.set_context(self.editor.project, 0, self.editor.project.fps)
        self.app.processEvents()
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertEqual(self.panel.build_count, builds, "The same captions refresh without a rebuild")

    def test_fits_a_320_px_column(self):
        ids = self.three()
        self.add_captions([(9000, 10000, "A caption on a second track with a long name")],
                          track_name="Captions with a rather long track name")
        for setup in ("empty", "list", "find"):
            if setup == "empty":
                self.panel.set_context(self.editor.project.__class__.new("Empty"), 0, 30)
            else:
                self.show()
                self.open(ids[0])
            if setup == "find":
                self.panel.open_find()
            self.panel.resize(320, 700)
            self.settle()
            self.assertLessEqual(self.panel.minimumSizeHint().width(), 320, setup)
            self.assertFalse(self.panel.view.horizontalScrollBar().isVisible(), setup)
            for widget in self.panel.findChildren(QWidget):
                if widget.isVisible() and widget.width() > 0 and widget.window() is self.panel:
                    right = widget.mapTo(self.panel, QPoint(widget.width(), 0)).x()
                    self.assertLessEqual(right, 320, (setup, widget.accessibleName() or widget))

    # ----- the helpers on their own
    def test_word_timings_follow_their_words(self):
        times = [[0, 500], [500, 1000], [1000, 1800]]
        self.assertEqual(retimed_words("a b c", times, "a b c", 2000), times)
        self.assertEqual(retimed_words("a b c", times, "a B c", 2000), times, "A spelling fix keeps the time")
        self.assertEqual(retimed_words("a b c", times, "a c", 2000), [[0, 500], [1000, 1800]])
        self.assertEqual(retimed_words("a b c", times, "a b c d", 2000), times + [[1800, 2000]])
        self.assertEqual(retimed_words("a b c", times, "x a b c", 2000), [[0, 250], [250, 500]] + times[1:],
                         "No pause before the first word: the new word shares its time")
        self.assertEqual(retimed_words("a b c", times, "a b z c", 2000), [[0, 500], [500, 750], [750, 1000],
                                                                         [1000, 1800]])
        self.assertEqual(retimed_words("a b", [[0, 400], [900, 1500]], "a x b", 2000), [[0, 400], [400, 900],
                                                                                      [900, 1500]],
                         "A word typed in a pause takes the pause")
        self.assertEqual(retimed_words("a b c", times, "a x y c", 2000), [[0, 500], [500, 750], [750, 1000],
                                                                         [1000, 1800]])
        self.assertEqual(retimed_words("a b c", [], "a b", 2000), [], "No timings: none are made up")
        self.assertEqual(retimed_words("a b c", times, "", 2000), [])


if __name__ == "__main__":
    unittest.main()
