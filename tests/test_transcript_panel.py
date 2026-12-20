"""The Transcript panel (transcript_panel.py; UI_GAP_LIST.md row 15, docs/STEP16_BATCH2.md section 3).

The panel shows the sequence's words in paragraphs, in the order the clips play them: a word outside a clip's part
of the media, a switched-off clip, a muted track and an unlinked picture add none, and a clip at 200 % plays its
words in half the time. The spoken word lights up while playing (moving the playhead never rebuilds), a click goes to
a word, and Delete cuts the selected words out with ONE timeline.extract_many on frame boundaries. Every command the
panel asks for is also run here through the command layer, as the window runs it, to show what it removes. Pauses
show as chips that "Remove pauses longer than" shortens, fillers are underlined, Find selects, Make captions sends the
ranges the window's captions-from-transcript path takes, media without a transcript offers Transcribe, 9 000 words
build in a small part of a second, and the panel fits a 320 px column.
"""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import command_catalog
import command_layer
from command_fixtures import basic
import motion_templates
from project import Source
from timecode import frame_of, ms_of
from transcript_panel import (
    NO_PAUSES, NO_TRANSCRIPT_YET, NOTHING_SELECTED, PAUSE_KEEP_MS, PAUSE_TEXT, TranscriptPanel, build_transcript,
    caption_cues, cut_ranges, on_frames, pause_ranges, visual_order,
)
from ui_theme import COLORS

URDU_WORDS = ["یہ", "یعنی", "اردو", "میں", "ہے۔"]
# talk.mp4's words in media time. The fixture plays media 0-10 s at 0-10 s (v1a) and media 20-30 s at 10-20 s (v1b).
WORDS = [
    [1000, 1400, "Hello"], [1450, 1800, "there"], [1850, 2100, "um"], [2150, 2600, "friends."],
    [3600, 4000, "Today"], [4050, 4300, "we"], [4350, 4800, "cut."],        # After a 1.0 s pause: a chip.
    [6500, 6900, "Then"], [6950, 7300, "captions."],                        # After 1.7 s: a new paragraph.
    [7400, 7800, "Thank"], [7850, 8200, "you."],                            # Bilal speaks: a new paragraph.
    [15000, 15400, "skipped"],                                              # Outside both clips.
    [21000, 21400, "Second"], [21450, 21800, "part"],
] + [[24000 + 350 * step, 24300 + 350 * step, word] for step, word in enumerate(URDU_WORDS)] + [
    [35000, 35400, "later"],                                                # Inside v1b only at 200 %.
]
CUES = [[1000, 4800, "Amina: Hello there um friends. Today we cut."], [6500, 7300, "Then captions."],
        [7400, 8200, "Bilal: Thank you."], [15000, 15400, "skipped"], [21000, 21800, "Second part"],
        [24000, 26000, " ".join(URDU_WORDS)], [35000, 35400, "later"]]
SPOKEN = ["Hello", "there", "um", "friends.", "Today", "we", "cut.", "Then", "captions.", "Thank", "you.", "Second",
          "part"] + URDU_WORDS
PROTECTED = "That would cut a protected part of talk.mp4 (1 to 2 s in the media). Protected parts are never cut."


class TranscriptPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.editor.set_source_transcript(self.refs["talk"], CUES, WORDS)
        self.panel = TranscriptPanel()
        self.panel.resize(320, 700)
        self.sent, self.seeks, self.captions, self.transcribe = [], [], [], []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.seekRequested.connect(self.seeks.append)
        self.panel.makeCaptionsRequested.connect(self.captions.append)
        self.panel.transcribeRequested.connect(self.transcribe.append)
        self.panel.show()

    def tearDown(self):
        for key in (Qt.Key.Key_Shift, Qt.Key.Key_Control):  # Qt keeps a pressed modifier for the whole application.
            QTest.keyRelease(self.panel.view, key)
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    # ----- helpers
    @property
    def project(self):
        return self.editor.project

    def show(self, playhead=0):
        self.panel.set_context(self.project, playhead, self.project.fps)
        self.settle()

    def settle(self):
        for _round in range(3):
            self.app.processEvents()
        self.panel.view.doItemsLayout()
        self.app.processEvents()

    def texts(self, kind="word"):
        return [token.text for token in self.panel.tokens() if kind is None or token.kind == kind]

    def at(self, text):
        """The position of the word ``text`` in the panel."""
        return next(index for index, token in enumerate(self.panel.tokens()) if token.text == text)

    def point(self, index):
        rect = self.panel.token_rect(index)
        self.assertFalse(rect.isNull(), index)
        return rect.center()

    def click(self, index, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mouseClick(self.panel.view.viewport(), Qt.MouseButton.LeftButton, modifiers, self.point(index))
        self.app.processEvents()

    def run_one(self):
        """Run the one command the panel asked for, as the window does: ONE new undo step."""
        self.assertEqual(len(self.sent), 1, self.sent)
        steps = len(self.editor._undo)
        command_id, args = self.sent.pop()
        result = command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step")
        self.show(self.panel.playhead_ms)
        return result

    def on_frames_of(self, ranges, fps=30):
        for start, end in ranges:
            self.assertEqual(start, ms_of(frame_of(start, fps), fps), "The cut starts on a frame")
            self.assertEqual(end, ms_of(frame_of(end, fps), fps), "The cut ends on a frame")

    # ----- which words, where
    def test_the_words_follow_the_clips_in_the_order_they_play(self):
        project = self.project
        first, second = project.clip(self.refs["v1a"]), project.clip(self.refs["v1b"])
        first.start_ms, second.start_ms = 10000, 0  # The two parts of the talk swapped on the timeline.
        self.show()
        tokens = {token.text: token for token in self.panel.tokens()}
        self.assertEqual(self.texts(), ["Second", "part"] + URDU_WORDS + SPOKEN[:11])
        self.assertNotIn("skipped", tokens, "Media 15 s is in neither clip")
        self.assertNotIn("later", tokens, "Media 35 s is past the second clip's Out")
        self.assertEqual((tokens["Second"].start_ms, tokens["Second"].end_ms), (1000, 1400))
        self.assertEqual((tokens["Hello"].start_ms, tokens["Hello"].end_ms), (11000, 11400))
        self.assertEqual(tokens["Hello"].clip_id, first.id)

        second.enabled = False
        self.show()
        self.assertEqual(self.texts(), SPOKEN[:11], "A switched-off clip's words are left out")

        second.enabled, second.speed = True, 2.0  # Plays media 20-40 s in its 10 s.
        self.show()
        tokens = {token.text: token for token in self.panel.tokens()}
        self.assertEqual((tokens["Second"].start_ms, tokens["Second"].end_ms), (500, 700), "Twice as fast")
        self.assertEqual((tokens["part"].start_ms, tokens["part"].end_ms), (725, 900))
        self.assertEqual((tokens["later"].start_ms, tokens["later"].end_ms), (7500, 7700))
        self.assertEqual(tokens["Hello"].start_ms, 11000, "The other clip is untouched")

    def test_only_words_you_hear_are_shown(self):
        sound = self.editor.unlink_audio(self.refs["v1a"])
        self.show()
        self.assertEqual(self.texts().count("Hello"), 1, "An unlinked picture and its sound give the words once")
        self.assertEqual(self.panel.tokens()[self.at("Hello")].clip_id, sound)
        self.editor.set_track_state(self.project.clip(sound).track_id, muted=True)
        self.show()
        self.assertNotIn("Hello", self.texts(), "A muted track is not heard")
        self.assertIn("Second", self.texts())

    def test_a_word_cut_by_a_frame_stays_and_a_sliver_does_not(self):
        project = self.project
        clip = project.clip(self.refs["v1a"])
        clip.in_ms, clip.duration_ms = 1467, 8533  # The first 17 ms of "there" are left out.
        self.show()
        self.assertEqual(self.texts()[:2], ["there", "um"], "Hello's middle is not played; there's middle is")
        self.assertEqual(self.panel.tokens()[0].start_ms, 0, "A word starts no earlier than its clip")
        clip.in_ms, clip.duration_ms = 0, 1467  # Now only a sliver of "there" plays.
        self.show()
        self.assertEqual(self.texts()[:2], ["Hello", "Second"])

    def test_paragraphs_start_at_long_pauses_and_new_speakers(self):
        self.show()
        paragraphs = self.panel.paragraphs()
        tokens = self.panel.tokens()
        shown = [[token.text for token in tokens[paragraph.first:paragraph.last]] for paragraph in paragraphs]
        self.assertEqual(shown, [
            ["Hello", "there", "um", "friends.", PAUSE_TEXT, "Today", "we", "cut.", PAUSE_TEXT],
            ["Then", "captions."],
            ["Thank", "you.", PAUSE_TEXT],
            ["Second", "part", PAUSE_TEXT],
            URDU_WORDS,
        ])
        self.assertEqual([paragraph.speaker for paragraph in paragraphs],
                         ["Amina", "Amina", "Bilal", "Bilal", "Bilal"],
                         "A line without a name keeps the speaker before it")
        self.assertEqual([paragraph.rtl for paragraph in paragraphs], [False] * 4 + [True],
                         "Urdu reads from the right")
        self.assertEqual([paragraph.start_ms for paragraph in paragraphs], [1000, 6500, 7400, 11000, 14000])
        chips = [(token.start_ms, token.end_ms) for token in tokens if token.kind == "pause"]
        self.assertEqual(chips, [(2600, 3600), (4800, 6500), (8200, 11000), (11800, 14000)],
                         "Only pauses longer than 0.7 s are chips; across the cut the two clips touch")

    def test_a_long_paragraph_ends_at_a_sentence_end(self):
        words, at = [], 0
        for number in range(130):
            text = "word." if number % 10 == 9 else "word"
            words.append([at, at + 200, text])
            at += 250
        self.editor.set_source_transcript(self.refs["talk"], [[0, at, "long"]], words)
        self.project.clip(self.refs["v1a"]).duration_ms = 40000  # All 130 words, with no pause.
        self.project.clip(self.refs["v1b"]).enabled = False
        self.show()
        self.assertEqual([paragraph.last - paragraph.first for paragraph in self.panel.paragraphs()], [120, 10])

    # ----- playing
    def test_the_spoken_word_lights_up_and_nothing_is_rebuilt(self):
        self.show()
        builds = self.panel.build_count
        self.panel.update_playhead(1200)
        self.assertEqual(self.panel.lit_token(), self.at("Hello"))
        self.panel.update_playhead(1420)
        self.assertEqual(self.panel.lit_token(), self.at("Hello"), "A short gap keeps the word before it lit")
        self.panel.update_playhead(3000)
        self.assertEqual(self.panel.tokens()[self.panel.lit_token()].kind, "pause", "A long pause lights its chip")
        self.panel.update_playhead(14100)
        self.assertEqual(self.panel.lit_token(), self.at(URDU_WORDS[0]))
        self.panel.update_playhead(50000)
        self.assertEqual(self.panel.lit_token(), -1, "Past the last word nothing is lit")
        self.assertEqual(self.panel.build_count, builds, "Moving the playhead never rebuilds")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.seeks, [], "Lighting a word does not move the playhead")

    def test_a_click_goes_to_the_word(self):
        self.show()
        self.click(self.at("Today"))
        self.assertEqual(self.seeks, [3600])
        self.assertEqual(self.panel.selected(), [self.at("Today")])
        paragraph = self.panel.paragraphs()[1]
        header = self.panel.view.visualRect(self.panel.model.index(1))
        QTest.mouseClick(self.panel.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(header.left() + 12, header.top() + 8))
        self.assertEqual(self.seeks[-1], 6500, "A click on a paragraph's time goes to its first word")
        self.assertEqual(self.panel.selected(), [paragraph.first])

    def test_drag_shift_and_ctrl_select_words(self):
        self.show()
        viewport = self.panel.view.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         self.point(self.at("Hello")))
        QTest.mouseMove(viewport, self.point(self.at("friends.")))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           self.point(self.at("friends.")))
        self.assertEqual(self.panel.selected(), [0, 1, 2, 3])
        self.assertEqual(self.seeks, [1000], "Only the press goes to a word")
        self.click(self.at("we"), Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.panel.selected(), list(range(0, self.at("we") + 1)), "Shift+click selects up to it")
        self.click(self.at("um"), Qt.KeyboardModifier.ControlModifier)
        self.assertNotIn(self.at("um"), self.panel.selected(), "Ctrl+click takes a word away")
        self.assertEqual(self.seeks, [1000])
        QTest.keyClick(self.panel.view, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.panel.selected()), len(self.panel.tokens()))
        QTest.keyClick(self.panel.view, Qt.Key.Key_Escape)
        self.assertEqual(self.panel.selected(), [])
        self.assertFalse(self.panel.remove_button.isEnabled(), "Nothing to remove")
        self.click(self.at("Today"))
        QTest.keyClick(self.panel.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyClick(self.panel.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.panel.selected(), [self.at("Today"), self.at("we"), self.at("cut.")])

    def test_the_window_shortcuts_do_not_take_the_keys(self):
        """Delete is also the window's Delete Clip: while the words have focus, the panel takes it."""
        self.show()
        for key, modifiers, ours in ((Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier, True),
                                     (Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier, True),
                                     (Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier, True),
                                     (Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, False),
                                     (Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier, False)):
            event = QKeyEvent(QEvent.Type.ShortcutOverride, key, modifiers)
            event.ignore()
            QApplication.sendEvent(self.panel.view, event)
            self.assertEqual(event.isAccepted(), ours, key)

    # ----- cutting words out
    def test_delete_cuts_the_selected_words_out_in_one_undo_step(self):
        self.show()
        self.click(self.at("there"))
        self.click(self.at("um"), Qt.KeyboardModifier.ShiftModifier)
        QTest.keyClick(self.panel.view, Qt.Key.Key_Delete)
        self.assertEqual(self.sent, [("timeline.extract_many", {"ranges": [[1467, 2100]]})],
                         "One range for words side by side, from 1450 moved to the frame at 1467")
        self.on_frames_of(self.sent[0][1]["ranges"])
        before = self.project.duration_ms
        self.assertEqual(self.run_one(), 633)
        self.assertEqual(self.project.duration_ms, before - 633)
        self.assertEqual(self.texts()[:3], ["Hello", "friends.", "Today"], "The two words are gone")
        tokens = self.panel.tokens()
        self.assertEqual((tokens[0].start_ms, tokens[1].start_ms), (1000, 2150 - 633), "The rest moved up")
        self.assertEqual(self.panel.note(), "Removed 2 words (0.63 s). One undo puts them back.")
        self.assertEqual(self.panel.selected(), [], "The removed words were the selection")
        self.editor.undo()
        self.show()
        self.assertEqual(self.texts(), SPOKEN)

    def test_separate_words_make_separate_ranges_and_a_chip_joins_its_words(self):
        self.show()
        self.click(self.at("Hello"))
        self.click(self.at("cut."), Qt.KeyboardModifier.ControlModifier)
        self.panel.remove_selection()
        self.assertEqual(self.sent.pop(), ("timeline.extract_many", {"ranges": [[1000, 1400], [4333, 4800]]}))
        self.panel.select([self.at("friends."), self.at("friends.") + 1, self.at("Today")])
        self.assertEqual(self.panel.tokens()[self.at("friends.") + 1].kind, "pause")
        self.assertEqual(self.panel.selection_ranges(), [[2133, 4000]], "The words and the pause between them go")
        self.panel.remove_selection()
        self.assertEqual(self.run_one(), 1867)
        self.assertEqual(self.texts()[:4], ["Hello", "there", "um", "we"])
        self.assertEqual(self.panel.note(), "Removed 2 words and 1 pause (1.87 s). One undo puts them back.")

    def test_selection_follows_its_words_when_something_else_changes(self):
        self.show()
        self.click(self.at("Today"))
        builds = self.panel.build_count
        self.editor.move_clip(self.refs["title"], 1000)  # Not sound: the words stay as they are.
        self.show()
        self.assertEqual(self.panel.build_count, builds, "Nothing to rebuild")
        self.panel.select([self.at("Today"), self.at("there")])
        self.sent.append(("timeline.extract_many", {"ranges": [[1467, 1800]]}))  # Someone else cut "there".
        self.run_one()
        self.assertEqual(self.panel.selected(), [self.at("Today")], "Today stays selected where it is now")

    def test_a_protected_part_of_the_media_is_refused_with_the_editors_sentence(self):
        self.editor.set_source_protected_ranges(self.refs["talk"], [[1000, 2000]])
        self.show()
        self.click(self.at("Hello"))
        self.assertFalse(self.panel.remove_selection())
        self.assertEqual(self.sent, [])
        self.assertEqual(self.panel.message(), PROTECTED)
        self.click(self.at("Today"))
        self.assertTrue(self.panel.remove_selection())
        self.assertEqual(self.panel.message(), "")
        self.assertEqual(self.sent, [("timeline.extract_many", {"ranges": [[3600, 4000]]})])

    def test_nothing_selected_says_how_to_select(self):
        self.show()
        QTest.keyClick(self.panel.view, Qt.Key.Key_Delete)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.panel.message(), NOTHING_SELECTED)

    # ----- pauses and fillers
    def test_a_pause_chip_is_selected_like_a_word(self):
        self.show()
        chip = self.at("friends.") + 1
        self.click(chip)
        self.assertEqual(self.seeks, [2600])
        self.panel.remove_selection()
        expected = on_frames([(2600 + PAUSE_KEEP_MS, 3600 - PAUSE_KEEP_MS)], 30)
        self.assertEqual(self.sent, [("timeline.extract_many", {"ranges": expected})])
        self.assertEqual(expected, [[2733, 3467]], "0.15 s of silence stays on each side")
        self.run_one()
        self.assertEqual(self.texts(kind="pause"), [PAUSE_TEXT] * 3, "The shortened pause is no longer a chip")

    def test_remove_pauses_longer_than_shortens_them_all_in_one_step(self):
        self.show()
        self.assertEqual(self.panel.pause_spin.value(), 0.7)
        self.panel.pauses_button.click()
        ranges = self.sent[-1][1]["ranges"]
        self.assertEqual(len(ranges), 4)
        self.on_frames_of(ranges)
        before = self.project.duration_ms
        removed = self.run_one()
        self.assertEqual(removed, sum(end - start for start, end in ranges))
        self.assertEqual(self.project.duration_ms, before - removed)
        self.assertEqual(self.texts(kind="pause"), [], "No pause longer than 0.7 s is left")
        self.assertEqual(self.texts(), SPOKEN, "Every word stays")
        tokens = [token for token in self.panel.tokens()]
        self.assertAlmostEqual(tokens[self.at("Today")].start_ms - tokens[self.at("friends.")].end_ms,
                               2 * PAUSE_KEEP_MS, delta=34)
        self.assertEqual(self.panel.note(), f"Removed 4 pauses ({removed / 1000:.2f} s). One undo puts them back.")

        self.editor.undo()
        self.show()
        self.panel.pause_spin.setValue(2.0)
        self.panel.remove_pauses()
        self.assertEqual(len(self.sent.pop()[1]["ranges"]), 2, "Only the pauses longer than 2 s")
        self.panel.pause_spin.setValue(5.0)
        self.assertFalse(self.panel.remove_pauses())
        self.assertEqual(self.panel.message(), NO_PAUSES.format(seconds="5"))

    def test_a_gap_between_clips_is_not_a_pause_to_remove(self):
        self.project.clip(self.refs["v1b"]).start_ms = 13000  # 3 s with no clip on the track: not the talk's pause.
        self.show()
        tokens = self.panel.tokens()
        you = self.at("you.")
        self.assertEqual(tokens[you + 1].text, "Second", "No chip across the gap")
        self.assertEqual(tokens[you + 1].paragraph, tokens[you].paragraph + 1, "It still starts a paragraph")
        ranges = pause_ranges(tokens, 700, 30)
        self.assertFalse(any(start < 13000 and end > 10000 for start, end in ranges), ranges)
        self.assertEqual(len(ranges), 3)

    def test_fillers_are_underlined(self):
        self.show()
        fillers = [token.text for token in self.panel.tokens() if token.filler]
        self.assertEqual(fillers, ["um", "یعنی"])
        self.panel.update_playhead(50000)
        self.app.processEvents()
        picture = self.panel.view.viewport().grab().toImage()
        warning = QColor(COLORS["warning"])

        def underlined(index):
            rect = self.panel.token_rect(index)
            for y in range(rect.bottom() - 6, rect.bottom() + 1):
                for x in range(rect.left() + 3, rect.right() - 2):
                    colour = picture.pixelColor(x, y)
                    if (abs(colour.red() - warning.red()) < 30 and abs(colour.green() - warning.green()) < 30
                            and abs(colour.blue() - warning.blue()) < 30):
                        return True
            return False
        self.assertTrue(underlined(self.at("um")))
        self.assertTrue(underlined(self.at("یعنی")))
        self.assertFalse(underlined(self.at("there")))
        self.assertFalse(underlined(self.at("Today")))

    # ----- find
    def test_find_selects_every_match(self):
        self.show()
        self.assertEqual(self.panel.find("the"), 2, "Found while typing: the start of a word matches")
        self.assertEqual(self.panel.selected(), [self.at("there"), self.at("Then")])
        self.assertEqual(self.panel.find_count.text(), "2 matches. Enter goes to the next one.")
        self.assertEqual(self.panel.find("hello th"), 1)
        self.assertEqual(self.panel.selected(), [self.at("Hello"), self.at("there")], "Several words in a row")
        self.panel.find("CUT")
        self.assertEqual(self.panel.selected(), [self.at("cut.")], "Capitals and punctuation do not matter")
        self.panel.find_edit.setText("اردو")  # Typed as written (QTest cannot type Urdu).
        self.assertEqual(self.panel.selected(), [self.at("اردو")])
        self.panel.find("the")
        self.panel.update_playhead(5000)
        self.panel.find_edit.returnPressed.emit()
        self.assertEqual(self.seeks, [6500], "Enter goes to the next match after the playhead")
        self.panel.find_next()
        self.assertEqual(self.seeks, [6500, 1450], "and round to the first")
        self.assertEqual(self.panel.find("nothing like this"), 0)
        self.assertEqual(self.panel.selected(), [])
        self.panel.find("we")
        self.panel.remove_selection()
        self.assertEqual(self.sent, [("timeline.extract_many", {"ranges": [[4067, 4300]]})], "Delete cuts the match")
        self.panel.find("")
        self.assertEqual(self.panel.selected(), [], "Clearing the field clears what it selected")
        self.assertTrue(self.panel.find_count.isHidden())

    # ----- captions
    def test_make_captions_sends_the_selection_and_the_window_path_makes_them(self):
        self.show()
        self.panel.select([self.at("Today"), self.at("we"), self.at("cut.")])
        self.panel.captions_button.click()
        self.assertEqual(self.captions, [[[3600, 4800]]])
        cues = caption_cues(self.project, self.captions[0])
        self.assertEqual(cues, [[3600, 4800, "Today we cut.", [[3600, 4000, "Today"], [4050, 4300, "we"],
                                                                [4350, 4800, "cut."]]]])
        payload = motion_templates.default_caption(self.project)
        made = command_layer.run(self.editor, "captions.insert_template", {"payload": payload, "cues": cues},
                                 source_name="ui")
        caption = self.project.clip(made[0])
        graphic = self.project.source(caption.source_id).graphic
        self.assertEqual((caption.start_ms, caption.end_ms, graphic.text), (3600, 4800, "Today we cut."))
        self.assertEqual(graphic.word_times, [[0, 400], [450, 700], [750, 1200]], "Each word lights as it is said")

    def test_make_captions_with_nothing_selected_takes_every_line(self):
        self.show()
        self.panel.make_captions()
        self.assertEqual(self.captions, [[[0, self.project.duration_ms]]])
        cues = caption_cues(self.project, self.captions[0])
        # Short lines show for at least 5/6 s (subtitles.tidy_caption_timing), ending 2 frames before the next one.
        self.assertEqual([(start, end, text) for start, end, text, _words in cues], [
            (1000, 4800, "Hello there um friends. Today we cut."), (6500, 7333, "Then captions."),
            (7400, 8233, "Thank you."), (11000, 11833, "Second part"), (14000, 16000, " ".join(URDU_WORDS))])

    def test_lines_without_word_timings_share_their_time(self):
        self.editor.set_source_transcript(self.refs["talk"], CUES)  # No word timings.
        self.show()
        tokens = self.panel.tokens()
        self.assertEqual(self.texts()[:4], ["Hello", "there", "um", "friends."], "The speaker's name is not a word")
        self.assertTrue(all(token.estimated for token in tokens if token.kind == "word"))
        self.assertEqual(self.panel.paragraphs()[0].speaker, "Amina")
        self.assertEqual(tokens[0].start_ms, 1000)
        self.assertGreater(tokens[1].start_ms, tokens[0].start_ms)
        cues = caption_cues(self.project, [[0, self.project.duration_ms]])
        self.assertEqual(cues[0][:3], [1000, 4800, "Hello there um friends. Today we cut."])
        self.assertEqual(cues[0][3], [], "No made-up word timings")

    def test_words_outside_any_line_are_grouped_into_caption_lines(self):
        words = [[1000, 1400, "Hello"], [1450, 1800, "uh huh"], [1850, 2300, "friends."], [4000, 4400, "Next"]]
        self.editor.set_source_transcript(self.refs["talk"], [], words)  # Word timings without lines.
        self.show()
        self.assertEqual(self.texts(), ["Hello", "uh huh", "friends.", "Next"])
        self.assertEqual(self.panel.tokens()[1].line, -1)
        self.assertEqual(caption_cues(self.project, [[0, 20000]]), [
            [1000, 2300, "Hello uh huh friends.", [[1000, 1400, "Hello"], [1450, 1800, "uh huh"],
                                                   [1850, 2300, "friends."]]],
            [4000, 4833, "Next", [[4000, 4400, "Next"]]]],
            "A sentence end and a long pause start new lines; a one-word line shows for 5/6 s")

    def test_the_lit_word_follows_a_refresh_without_a_rebuild(self):
        self.show(playhead=1200)
        self.assertEqual(self.panel.lit_token(), self.at("Hello"))
        builds = self.panel.build_count
        self.show(playhead=3700)
        self.assertEqual(self.panel.lit_token(), self.at("Today"))
        self.assertEqual(self.panel.build_count, builds)

    # ----- no transcript
    def test_media_without_a_transcript_offers_transcribe(self):
        self.show()
        self.assertEqual(self.panel.missing(), [("src-music", "music.mp3")])
        button = self.panel.transcribe_buttons["src-music"]
        self.assertTrue(button.isVisible())
        labels = [label.text() for label in self.panel.missing_box.findChildren(type(self.panel.empty_label))]
        self.assertIn("music.mp3 has no transcript", labels)
        button.click()
        self.assertEqual(self.transcribe, ["src-music"])
        self.editor.set_source_sound_type([self.refs["music"]], "music")
        self.show()
        self.assertEqual(self.panel.missing(), [], "Music is not offered")
        self.assertTrue(self.panel.missing_box.isHidden())

    def test_a_talk_with_no_transcript_says_what_to_do(self):
        self.editor.set_source_transcript(self.refs["talk"], [])
        self.show()
        self.assertEqual(self.panel.tokens(), [])
        self.assertTrue(self.panel.view.isHidden())
        self.assertEqual(self.panel.empty_label.text(), NO_TRANSCRIPT_YET)
        self.assertEqual([source_id for source_id, _name in self.panel.missing()], ["src-talk", "src-music"])
        self.panel.transcribe_buttons["src-talk"].click()
        self.assertEqual(self.transcribe, ["src-talk"])
        self.assertFalse(self.panel.captions_button.isEnabled())
        self.assertFalse(self.panel.pauses_button.isEnabled())

    # ----- speed
    def test_nine_thousand_words_build_quickly_and_the_playhead_never_rebuilds(self):
        words, at = [], 0
        for number in range(9000):
            at += 900 if number % 37 == 0 else (1700 if number % 211 == 0 else 60)
            words.append([at, at + 250, ("um" if number % 50 == 0 else f"word{number % 400}")
                          + ("." if number % 13 == 0 else "")])
            at += 250
        length = at + 1000
        long_talk = self.editor.add_source(Source("src-long", "C:/media/long-talk.mp4", "long-talk.mp4", "Video",
                                                  length, True, True, 1920, 1080, 30.0))
        self.editor.set_source_transcript(long_talk, [[0, length, "one long talk"]], words)
        self.editor.add_clip(long_talk, "v1", start_ms=20000, in_ms=0, duration_ms=length)
        started = time.perf_counter()
        self.panel.set_context(self.project, 0, self.project.fps)
        self.panel.view.doItemsLayout()
        self.app.processEvents()
        took = time.perf_counter() - started
        self.assertGreater(len(self.panel.tokens()), 9000)
        self.assertLess(took, 0.6, f"Building 9 000 words took {took:.3f} s")
        builds = self.panel.build_count
        started = time.perf_counter()
        for step in range(600):  # 20 seconds of playing, 30 times a second.
            self.panel.update_playhead(1_500_000 + 33 * step)
        took = time.perf_counter() - started
        self.assertLess(took, 0.25, f"600 playhead moves took {took:.3f} s")
        self.assertEqual(self.panel.build_count, builds, "Moving the playhead never rebuilds")
        lit = self.panel.lit_token()
        self.assertGreaterEqual(lit, 0)
        self.app.processEvents()
        self.assertTrue(self.panel.view.viewport().rect().contains(self.panel.token_rect(lit)),
                        "The spoken word is kept in view")
        started = time.perf_counter()
        self.panel.set_context(self.project, 1_500_000, self.project.fps)
        self.assertLess(time.perf_counter() - started, 0.3)
        self.assertEqual(self.panel.build_count, builds, "The same words refresh without a rebuild")

    # ----- 320 px
    def test_fits_a_320_px_column(self):
        for setup in ("empty", "words", "find"):
            if setup == "empty":
                self.panel.set_context(self.project.__class__.new("Empty"), 0, 30)
                self.settle()
            else:
                self.show()
            if setup == "find":
                self.panel.find("the")
            self.panel.resize(320, 700)
            self.settle()
            self.assertLessEqual(self.panel.minimumSizeHint().width(), 320, setup)
            self.assertFalse(self.panel.view.horizontalScrollBar().isVisible(), setup)
            for widget in self.panel.findChildren(QWidget):
                if widget.isVisible() and widget.width() > 0 and widget.window() is self.panel:
                    right = widget.mapTo(self.panel, QPoint(widget.width(), 0)).x()
                    self.assertLessEqual(right, 320, (setup, widget.accessibleName() or widget))
        width = self.panel.view.viewport().width()
        for index in range(len(self.panel.tokens())):
            rect = self.panel.token_rect(index)
            self.assertGreaterEqual(rect.left(), 0, index)
            self.assertLessEqual(rect.right(), width, index)
        first, second = (self.panel.token_rect(self.at(word)) for word in URDU_WORDS[:2])
        self.assertGreater(first.left(), second.left(), "Urdu reads from the right")
        self.assertLess(self.panel.token_rect(0).left(), self.panel.token_rect(1).left())

    # ----- the helpers on their own
    def test_visual_order_keeps_runs_of_each_direction_together(self):
        self.assertEqual(visual_order([1, 2, 3], ["L", "L", "L"], False), [1, 2, 3])
        self.assertEqual(visual_order([1, 2, 3], ["R", "R", "R"], True), [3, 2, 1])
        self.assertEqual(visual_order([1, 2, 3, 4, 5], ["R", "R", "L", "L", "R"], True), [5, 3, 4, 2, 1],
                         "An English name inside Urdu still reads left to right")
        self.assertEqual(visual_order([1, 2, 3, 4], ["L", "R", "R", "L"], False), [1, 3, 2, 4])
        self.assertEqual(visual_order([1, 2, 3], ["R", "", "R"], True), [3, 2, 1], "A pause goes with its words")
        self.assertEqual(visual_order([1, 2, 3], ["L", "", "L"], True), [1, 2, 3], "English with a pause inside")
        self.assertEqual(visual_order([1, 2, 3], ["L", "", "R"], True), [3, 2, 1], "Undecided: the paragraph's way")

    def test_cut_ranges_join_neighbours_and_land_on_frames(self):
        self.show()
        tokens = self.panel.tokens()
        self.assertEqual(cut_ranges(tokens, [0, 1], 30), [[1000, 1800]], "Side by side: one range with the gap")
        self.assertEqual(cut_ranges(tokens, [0, 2], 30), [[1000, 1400], [1867, 2100]])
        self.assertEqual(cut_ranges(tokens, [1], 25), [[1440, 1800]], "25 fps frames are 40 ms")
        ntsc = cut_ranges(tokens, [1], "30000/1001")
        self.on_frames_of(ntsc, "30000/1001")
        self.assertEqual(on_frames([(1000, 1010)], 30), [[1000, 1033]], "A cut is at least one frame")
        self.assertEqual(on_frames([(1000, 1500), (1490, 2000)], 30), [[1000, 2000]], "Touching cuts join")
        self.assertEqual(on_frames([(19900, 21000)], 30, limit_ms=20000), [[19900, 20000]], "Not past the end")
        transcript = build_transcript(self.project)
        self.assertEqual([token.text for token in transcript.tokens], [token.text for token in tokens])


if __name__ == "__main__":
    unittest.main()
