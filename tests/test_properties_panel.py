"""The Properties panel (properties_panel.py; UI_GAP_LIST.md row 9, docs/STEP16_DAILY_TOOLS.md).

The panel shows the selected clip(s) - nothing, one video clip, a title, several clips with different values shown
as "-" - and turns each finished change into ONE existing command with the arguments the old bottom rows used. A
drag sends nothing until it is let go (only a preview), and a value the editor would refuse is not sent: the panel
says why. Every command it asks for is run here through the command layer, as the window runs it, to show it does
what the field says in one undo step. The panel also fits a 320 px column.
"""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import command_catalog
import command_layer
from command_fixtures import basic
from properties_panel import ANIMATED, EMPTY_TEXT, LOCKED, OVERLAP, PropertiesPanel
from timecode import format_tc, parse_tc


class PropertiesPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.panel = PropertiesPanel()
        self.panel.resize(320, 900)
        self.sent, self.groups, self.previews = [], [], []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.commandsRequested.connect(lambda label, commands: self.groups.append((label, commands)))
        self.panel.previewRequested.connect(self.previews.append)
        self.panel.show()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    # ----- helpers
    def select(self, *names, playhead=0, fps=None):
        ids = [self.refs.get(name, name) for name in names]
        self.panel.set_context(self.editor.project, ids, playhead, fps or self.editor.project.fps)
        for _round in range(3):  # Sections inside sections: their sizes settle over a few turns of the event loop.
            self.app.processEvents()

    def clip(self, name):
        return self.editor.project.clip(self.refs[name])

    def type_time(self, field, text):
        edit = self.panel.times[field]
        edit.selectAll()
        QTest.keyClicks(edit, text)
        QTest.keyClick(edit, Qt.Key.Key_Return)

    def type_number(self, widget, text):
        """Click the number (it opens its typing box), type and press Enter, as the owner does."""
        number = getattr(widget, "number", widget)  # The rotation dial holds its number beside the dial.
        QTest.mouseClick(number, Qt.MouseButton.LeftButton, pos=QPoint(8, number.height() // 2))
        number.editor.selectAll()
        QTest.keyClicks(number.editor, text)
        QTest.keyClick(number.editor, Qt.Key.Key_Return)

    def drag(self, widget, *xs):
        """Press the number, move the mouse through ``xs`` with the button held, and keep holding."""
        y = widget.height() / 2
        def send(kind, x, buttons):
            event = QMouseEvent(kind, QPointF(x, y), widget.mapToGlobal(QPointF(x, y)), Qt.MouseButton.LeftButton,
                                buttons, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(widget, event)
        send(QEvent.Type.MouseButtonPress, 40, Qt.MouseButton.LeftButton)
        for x in xs:
            send(QEvent.Type.MouseMove, x, Qt.MouseButton.LeftButton)
        return lambda: send(QEvent.Type.MouseButtonRelease, xs[-1], Qt.MouseButton.NoButton)

    def run_one(self):
        """Run the one command the panel asked for, as the window does: it must be ONE new undo step."""
        self.assertEqual(len(self.sent), 1, self.sent)
        steps = len(self.editor._undo)
        command_id, args = self.sent.pop()
        command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step")
        self.assertEqual(self.editor.history_commands()[-1], [command_id])

    def run_group(self):
        """Several clips: the window runs the commands together as ONE undo step."""
        self.assertEqual(len(self.groups), 1, self.groups)
        steps = len(self.editor._undo)
        label, commands = self.groups.pop()
        with command_layer.group(self.editor, label):
            for command_id, args in commands:
                command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step for every selected clip")

    def shown(self, key):
        return self.panel.sections[key].isVisibleTo(self.panel)

    def row_shown(self, key, field):
        return self.panel.sections[key].form.isRowVisible(field)

    # ----- what it shows
    def test_nothing_selected_asks_for_a_clip(self):
        self.select()
        self.assertTrue(self.panel.empty_label.isVisibleTo(self.panel))
        self.assertEqual(self.panel.empty_label.text(), EMPTY_TEXT)
        self.assertEqual(EMPTY_TEXT, "Select a clip on the timeline.")
        self.assertFalse(any(self.shown(key) for key in self.panel.sections))
        self.select("a-clip-that-was-deleted")
        self.assertTrue(self.panel.empty_label.isVisibleTo(self.panel), "A deleted clip counts as nothing")
        self.assertEqual((self.sent, self.groups), ([], []))

    def test_one_video_clip_shows_its_timing_picture_and_sound(self):
        self.select("v1a")
        panel = self.panel
        self.assertFalse(panel.empty_label.isVisibleTo(panel))
        self.assertEqual(panel.title_label.text(), "talk.mp4")
        self.assertEqual(panel.name_edit.text(), "")
        self.assertEqual(panel.name_edit.placeholderText(), "talk.mp4", "An empty name shows the media's name")
        self.assertEqual([panel.track_combo.itemData(i) for i in range(panel.track_combo.count())], ["v1", "v2"])
        self.assertEqual(panel.track_combo.currentData(), "v1")
        for field, ms in (("start", 0), ("in", 0), ("out", 10000), ("duration", 10000)):
            self.assertEqual(panel.times[field].ms(), ms, field)
            self.assertEqual(panel.times[field].text(), format_tc(ms, 30), field)
        self.assertEqual(panel.times["out"].text(), "00:00:10:00")
        self.assertTrue(self.row_shown("clip", panel.numbers["speed"]))
        self.assertEqual(panel.numbers["speed"].value(), 100)
        self.assertTrue(self.shown("picture") and self.shown("sound"))
        self.assertFalse(self.shown("text"), "Not a title")
        expected = {"opacity": 100, "scale": 100, "x": 0, "y": 0, "rotation": 0, "gain": 0, "fade_in": 0,
                    "fade_out": 0, "pan": 0}
        self.assertEqual({name: panel.numbers[name].value() for name in expected}, expected,
                         "No Transform yet: the defaults show")
        self.assertEqual(panel.mixed_fields(), set())

    def test_a_title_shows_its_text_and_no_sound_or_speed(self):
        self.select("title")
        panel = self.panel
        self.assertEqual(panel.title_label.text(), "Title")
        self.assertTrue(self.shown("text") and self.shown("picture"))
        self.assertFalse(self.shown("sound"), "A title has no sound")
        self.assertFalse(self.row_shown("clip", panel.numbers["speed"]), "Speed is for video and sound clips")
        self.assertTrue(self.row_shown("clip", panel.times["in"]))
        self.assertEqual(panel.text_edit.toPlainText(), "Title")
        self.assertEqual(panel.numbers["font_size"].value(), 64)
        self.assertEqual(panel.colour_button.text(), "#ffffff")
        self.assertTrue(panel.align_buttons["left"].isChecked())
        self.assertFalse(panel.align_buttons["center"].isChecked() or panel.align_buttons["right"].isChecked())

    def test_two_clips_show_only_shared_fields_and_mixed_values_as_a_dash(self):
        self.editor.set_clip_audio(self.refs["v1a"], gain_db=-3.0)
        self.select("v1a", "v1b")
        panel = self.panel
        self.assertEqual(panel.title_label.text(), "2 clips selected")
        for widget in (panel.name_edit, panel.track_combo, panel.times["in"], panel.times["out"],
                       panel.times["duration"]):
            self.assertFalse(self.row_shown("clip", widget), "Each clip has its own name, track and In / Out")
        self.assertTrue(self.row_shown("clip", panel.times["start"]))
        self.assertEqual(panel.times["start"].ms(), 0, "Start is where the first selected clip starts")
        self.assertTrue(self.shown("picture") and self.shown("sound"))
        self.assertFalse(self.shown("text"))
        self.assertTrue(panel.numbers["gain"].is_mixed())
        self.assertEqual(panel.numbers["gain"].text(), "-")
        self.assertFalse(panel.numbers["fade_in"].is_mixed(), "The same value shows as itself")
        self.assertFalse(panel.numbers["scale"].is_mixed(), "v1b's animated scale is 100 % at the playhead too")
        self.assertEqual(panel.mixed_fields(), {"gain"})
        self.select("v1a", "a1clip")
        self.assertFalse(self.shown("picture"), "Music has no picture, so Picture is not shared")
        self.assertTrue(self.shown("sound"))
        self.assertEqual((self.sent, self.groups), ([], []), "Showing values never asks for a change")

    def test_sections_fold_and_stay_as_left(self):
        self.select("v1a")
        picture = self.panel.sections["picture"]
        QTest.mouseClick(picture.header, Qt.MouseButton.LeftButton)
        self.assertFalse(picture.body.isVisibleTo(self.panel))
        self.select("v1b")
        self.assertFalse(picture.is_open(), "Another clip: the section stays shut")
        self.assertFalse(self.panel.section_states()["picture"])
        self.assertTrue(self.panel.section_states()["clip"])
        self.panel.restore_section_states({"picture": True})
        self.assertTrue(picture.body.isVisibleTo(self.panel))

    def test_animated_values_follow_the_playhead(self):
        self.select("v1b", playhead=11000)
        self.assertAlmostEqual(self.panel.numbers["scale"].value(), 110.0, "1 s into a 100 % to 120 % key pair")
        self.panel.update_playhead(12000)
        self.assertAlmostEqual(self.panel.numbers["scale"].value(), 120.0)
        self.assertEqual(self.sent, [])

    # ----- what each field sends
    def test_start_typed_moves_the_clip(self):
        self.select("title")
        self.type_time("start", "00:00:06:00")
        self.assertEqual(self.sent, [("clip.move", {"clip_id": self.refs["title"], "start_ms": 6000})])
        self.run_one()
        self.assertEqual(self.clip("title").start_ms, 6000)
        self.select("title")
        QTest.keyClick(self.panel.times["start"], Qt.Key.Key_Up)
        self.assertEqual(self.sent, [("clip.move", {"clip_id": self.refs["title"], "start_ms": 6033})],
                         "Up: one frame later")

    def test_times_are_frames_of_the_sequence_rate(self):
        self.editor.set_sequence_settings(width=1920, height=1080, fps="30000/1001")
        rate = self.editor.project.fps
        self.select("title")
        self.assertEqual(self.panel.times["out"].text(), format_tc(5000, rate))
        self.type_time("start", "00:00:06:00")
        self.assertEqual(self.sent, [("clip.move", {"clip_id": self.refs["title"],
                                                    "start_ms": parse_tc("00:00:06:00", rate)})])
        self.assertEqual(self.sent[0][1]["start_ms"], 6006, "Frame 180 at 29.97 starts at 6006 ms")
        self.run_one()

    def test_in_out_and_duration_trim_as_the_old_rows_did(self):
        self.select("v1a")
        self.type_time("out", "00:00:08:00")
        self.assertEqual(self.sent, [("clip.trim", {"clip_id": self.refs["v1a"], "in_ms": 0, "out_ms": 8000})])
        self.run_one()
        self.select("v1a")
        self.type_time("in", "00:00:01:00")
        self.assertEqual(self.sent, [("clip.trim", {"clip_id": self.refs["v1a"], "in_ms": 1000, "out_ms": 8000})])
        self.run_one()
        clip = self.clip("v1a")
        self.assertEqual((clip.start_ms, clip.in_ms, clip.duration_ms), (0, 1000, 7000), "The start stays put")
        self.select("v1a")
        self.type_time("duration", "00:00:05:00")
        self.assertEqual(self.sent, [("clip.trim", {"clip_id": self.refs["v1a"], "in_ms": 1000, "out_ms": 6000})])
        self.run_one()
        self.assertEqual(self.clip("v1a").duration_ms, 5000)

    def test_name_and_track(self):
        self.select("v1a")
        self.panel.name_edit.selectAll()
        QTest.keyClicks(self.panel.name_edit, "Opening")
        QTest.keyClick(self.panel.name_edit, Qt.Key.Key_Return)
        self.assertEqual(self.sent, [("clip.rename", {"clip_id": self.refs["v1a"], "name": "Opening"})])
        self.run_one()
        self.assertEqual(self.clip("v1a").label, "Opening")
        self.select("a1clip")
        combo = self.panel.track_combo
        index = combo.findData("a2")
        combo.setCurrentIndex(index)
        combo.activated.emit(index)
        self.assertEqual(self.sent, [("clip.move", {"clip_id": self.refs["a1clip"], "start_ms": 0, "track_id": "a2"})])
        self.run_one()
        self.assertEqual(self.clip("a1clip").track_id, "a2")

    def test_speed(self):
        self.select("v1b")
        self.type_number(self.panel.numbers["speed"], "200")
        self.assertEqual(self.sent, [("clip.speed", {"clip_id": self.refs["v1b"], "speed": 2.0})])
        self.run_one()
        self.assertEqual(self.clip("v1b").duration_ms, 5000)

    def test_picture_values_create_the_transform_on_the_first_change(self):
        self.select("v1a")
        self.assertFalse(any(effect.kind == "transform" for effect in self.clip("v1a").effects))
        self.type_number(self.panel.numbers["opacity"], "50")
        self.assertEqual(self.sent[-1], ("clip.transform", {"clip_id": self.refs["v1a"], "values": {"opacity": 0.5}}))
        self.previews.clear()
        self.run_one()
        transform = next(effect for effect in self.clip("v1a").effects if effect.kind == "transform")
        self.assertEqual(transform.params["opacity"], 0.5)
        self.select("v1a")
        self.type_number(self.panel.numbers["x"], "-120")
        self.assertEqual(self.sent, [("clip.transform", {"clip_id": self.refs["v1a"], "values": {"x": -120.0},
                                                         "effect_id": transform.id})])
        self.run_one()
        self.select("v1a")
        self.type_number(self.panel.numbers["y"], "40")
        self.assertEqual(self.sent, [("clip.transform", {"clip_id": self.refs["v1a"], "values": {"y": 40.0},
                                                         "effect_id": transform.id})])
        self.run_one()
        self.select("v1a")
        self.assertEqual((self.panel.numbers["x"].value(), self.panel.numbers["y"].value()), (-120.0, 40.0))
        self.select("v1a")
        self.type_number(self.panel.rotation_dial, "45")
        self.assertEqual(self.sent[-1][1]["values"], {"rotation": 45.0}, "The rotation dial's number")
        self.run_one()
        self.assertEqual(transform.id, next(e for e in self.clip("v1a").effects if e.kind == "transform").id)
        self.assertEqual(self.editor.project.clip(self.refs["v1a"]).effects[-1].params["rotation"], 45.0)

    def test_an_animated_value_becomes_a_keyframe_at_the_playhead(self):
        self.select("v1b", playhead=11000)
        self.type_number(self.panel.numbers["scale"], "150")
        self.assertEqual(self.sent, [("clip.transform", {
            "clip_id": self.refs["v1b"], "values": {"scale": 1.5}, "effect_id": self.refs["transform"],
            "keyframe_times": {"scale": 1000}})])
        self.run_one()
        keys = self.clip("v1b").effects[0].keyframes["scale"]
        self.assertEqual([(key.time_ms, key.value) for key in keys], [(0, 1.0), (1000, 1.5), (2000, 1.2)])
        self.select("v1b", playhead=500)
        self.panel.update_playhead(25000)
        self.type_number(self.panel.numbers["scale"], "90")
        self.assertEqual(self.sent, [], "Outside the clip an animated value cannot be changed")
        self.assertEqual(self.panel.message(), ANIMATED)

    def test_sound_values(self):
        self.select("v1a")
        self.type_number(self.panel.numbers["gain"], "-6")
        self.assertEqual(self.sent, [("audio.clip", {"clip_id": self.refs["v1a"], "gain_db": -6.0})])
        self.run_one()
        self.select("v1a")
        self.type_number(self.panel.numbers["fade_in"], "0.5")
        self.assertEqual(self.sent, [("audio.clip", {"clip_id": self.refs["v1a"], "fade_in_ms": 500})])
        self.run_one()
        self.select("v1a")
        self.type_number(self.panel.numbers["fade_out"], "1.25")
        self.assertEqual(self.sent, [("audio.clip", {"clip_id": self.refs["v1a"], "fade_out_ms": 1250})])
        self.run_one()
        clip = self.clip("v1a")
        self.assertEqual((clip.audio_gain_db, clip.audio_fade_in_ms, clip.audio_fade_out_ms), (-6.0, 500, 1250))
        self.select("v1a")
        self.type_number(self.panel.numbers["pan"], "-50")
        self.assertEqual(self.sent, [("track.state", {"track_id": "v1", "pan": -0.5})], "Pan is the track's")
        self.run_one()
        self.assertEqual(self.editor.project.track("v1").pan, -0.5)

    def test_the_reset_arrow_sends_the_default(self):
        self.editor.set_clip_audio(self.refs["v1a"], gain_db=-3.0)
        self.select("v1a")
        QTest.mouseClick(self.panel.numbers["gain"].reset_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("audio.clip", {"clip_id": self.refs["v1a"], "gain_db": 0.0})])
        self.run_one()

    def test_title_text_size_colour_and_alignment(self):
        self.select("title")
        box = self.panel.text_edit
        box.selectAll()
        QTest.keyClicks(box, "New words")
        self.assertEqual(self.sent, [], "Typing alone sends nothing")
        QTest.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.sent), 1)
        command_id, args = self.sent[0]
        self.assertEqual((command_id, args["clip_id"], args["graphic"].text), ("graphic.update", self.refs["title"],
                                                                              "New words"))
        self.assertEqual(args["graphic"].font_size, 64, "The rest of the title is kept")
        self.run_one()
        self.assertEqual(self.editor.project.source(self.clip("title").source_id).graphic.text, "New words")
        self.select("title")
        self.type_number(self.panel.numbers["font_size"], "80")
        self.assertEqual(self.sent[0][1]["graphic"].font_size, 80)
        self.run_one()
        self.select("title")
        with patch("properties_panel.QColorDialog.getColor", return_value=QColor("#ff0000")):
            QTest.mouseClick(self.panel.colour_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent[0][1]["graphic"].color, "#ff0000")
        self.run_one()
        self.select("title")
        QTest.mouseClick(self.panel.align_buttons["center"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent[0][1]["graphic"].alignment, "center")
        self.run_one()
        graphic = self.editor.project.source(self.clip("title").source_id).graphic
        self.assertEqual((graphic.text, graphic.font_size, graphic.color, graphic.alignment),
                         ("New words", 80, "#ff0000", "center"))

    def focus(self, widget):
        self.panel.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.panel, 2000))
        widget.setFocus()
        self.app.processEvents()
        self.assertTrue(widget.hasFocus())

    def test_leaving_the_text_box_applies_the_words_once(self):
        self.select("title")
        box = self.panel.text_edit
        self.focus(box)
        box.selectAll()
        QTest.keyClicks(box, "Hello")
        QTest.keyClick(box, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.focus(self.panel.name_edit)  # Leaving after Ctrl+Enter does not send the words again.
        self.assertEqual([(command_id, args["graphic"].text) for command_id, args in self.sent],
                         [("graphic.update", "Hello")])
        self.run_one()
        self.select("title")
        self.focus(box)
        box.selectAll()
        QTest.keyClicks(box, "Goodbye")
        QTest.keyClick(box, Qt.Key.Key_Escape)
        self.assertEqual(box.toPlainText(), "Hello", "Esc puts the words back")
        box.selectAll()
        QTest.keyClicks(box, "Bye")
        self.focus(self.panel.name_edit)
        self.assertEqual([args["graphic"].text for _command_id, args in self.sent], ["Bye"], "Leaving applies")

    def test_typing_left_unfinished_never_lands_on_the_next_clip(self):
        self.select("v1a")
        self.focus(self.panel.name_edit)
        QTest.keyClicks(self.panel.name_edit, "Half typed")
        self.select("v1b")
        self.assertEqual(self.panel.name_edit.text(), "", "The next clip's own name shows")
        self.focus(self.panel.times["start"])
        self.assertEqual(self.sent, [])

    def test_several_clips_change_together_in_one_step(self):
        self.editor.set_clip_audio(self.refs["v1a"], gain_db=-3.0)
        self.select("v1a", "v1b")
        self.type_number(self.panel.numbers["gain"], "-6")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.groups, [("Gain of 2 clips", [
            ("audio.clip", {"clip_id": self.refs["v1a"], "gain_db": -6.0}),
            ("audio.clip", {"clip_id": self.refs["v1b"], "gain_db": -6.0})])])
        self.run_group()
        self.assertEqual({self.clip("v1a").audio_gain_db, self.clip("v1b").audio_gain_db}, {-6.0})
        self.select("title", "a1clip")
        self.type_time("start", "00:00:02:00")
        self.assertEqual(self.sent, [("clip.move_many", {"moves": [[self.refs["title"], 2000, "v2"],
                                                                   [self.refs["a1clip"], 2000, "a1"]]})],
                         "Several clips move together, keeping their spacing: one command")
        self.run_one()
        self.assertEqual((self.clip("title").start_ms, self.clip("a1clip").start_ms), (2000, 2000))

    def test_nothing_is_sent_while_dragging(self):
        self.select("v1a")
        opacity = self.panel.numbers["opacity"]
        release = self.drag(opacity, 30, 20)
        self.assertEqual((self.sent, self.groups), ([], []), "Only a preview while the mouse is held")
        self.assertEqual(self.previews[-1], [("clip.transform", {"clip_id": self.refs["v1a"],
                                                                 "values": {"opacity": 0.8}})])
        release()
        self.assertEqual(self.sent, [("clip.transform", {"clip_id": self.refs["v1a"], "values": {"opacity": 0.8}})],
                         "Let go: one command")
        self.run_one()
        self.select("v1a")
        gain = self.panel.numbers["gain"]
        release = self.drag(gain, 30, 20)
        self.assertEqual(self.sent, [])
        release()
        self.assertEqual(self.sent, [("audio.clip", {"clip_id": self.refs["v1a"], "gain_db": -2.0})])

    # ----- refusals
    def test_an_out_before_the_in_is_refused_with_the_reason(self):
        self.select("v1b")  # In 00:00:20:00, Out 00:00:30:00 of a 60 s talk
        self.type_time("out", "00:00:05:00")
        self.assertEqual(self.sent, [])
        self.assertEqual(self.panel.message(), "The Out point must be after the In point.")
        self.assertTrue(self.panel.message_label.isVisibleTo(self.panel))
        self.assertEqual(self.panel.times["out"].ms(), 30000, "The project's Out shows again")
        self.type_time("in", "00:00:40:00")
        self.assertEqual(self.panel.message(), "The In point must be before the Out point.")
        self.type_time("out", "00:01:30:00")
        self.assertEqual(self.panel.message(),
                         "The media is only 00:01:00:00 long, so the clip cannot end later in it.")
        self.type_time("out", "00:00:25:00")
        self.assertEqual(self.panel.message(), "", "A change that goes through clears the reason")
        self.assertFalse(self.panel.message_label.isVisibleTo(self.panel))
        self.assertEqual(len(self.sent), 1)

    def test_overlaps_locks_and_speed_are_refused_with_the_reason(self):
        self.select("v1a")
        self.type_number(self.panel.numbers["speed"], "50")
        self.assertEqual(self.panel.message(), OVERLAP, "At 50 % the clip would run into the next one")
        self.assertEqual(self.panel.numbers["speed"].value(), 100, "The project's speed shows again")
        self.select("title")
        combo = self.panel.track_combo
        combo.activated.emit(combo.findData("v1"))
        self.assertEqual(self.panel.message(), OVERLAP)
        self.editor.set_clip_speed(self.refs["v1b"], 2.0)
        self.select("v1b")
        self.type_time("out", "00:00:25:00")
        self.assertIn("speed back to 100 %", self.panel.message())
        self.editor.set_track_state("v1", locked=True)
        self.select("v1a")
        self.type_number(self.panel.numbers["gain"], "-6")
        self.assertEqual(self.panel.message(), LOCKED)
        self.assertEqual((self.sent, self.groups), ([], []), "Nothing refused is sent")

    def test_an_unreadable_time_says_why(self):
        self.select("v1a")
        self.type_time("start", "soon")
        self.assertEqual(self.sent, [])
        self.assertTrue(self.panel.message(), "The time field's sentence shows in the panel")

    # ----- size
    def test_a_kanzul_iman_caption_keeps_only_the_recited_words(self):
        """The owner's decision R22 in the Properties panel: the verified line's words with ticks; Keep Ticked Words
        runs quran.keep_words (one undo); Whole Line takes it back; nothing is ever typed."""
        from command_fixtures import FIXTURES
        self.editor, self.refs = FIXTURES["quran"]()
        self.select("v1a")
        self.assertFalse(self.shown("quran"), "Only a Kanzul Iman caption has the Quran part")
        self.select("kanzul_caption")
        panel = self.panel
        self.assertTrue(self.shown("quran"))
        words = [panel.word_list.item(row).text() for row in range(panel.word_list.count())]
        self.assertEqual(words, "آزمائشی سطر 1:1 پہلا دوسرا تیسرا چوتھا".split())
        self.assertEqual(panel.ticked_words(), list(range(len(words))), "The whole line by default")
        self.assertFalse(panel.whole_line_button.isEnabled(), "Already the whole line")
        for row in (0, 1):
            panel.word_list.item(row).setCheckState(Qt.CheckState.Unchecked)
        panel.keep_words_button.click()
        self.assertEqual(self.sent, [("quran.keep_words", {"clip_id": self.refs["kanzul_caption"],
                                                           "words": [2, 3, 4, 5, 6]})])
        self.run_one()
        self.assertEqual(self.clip("kanzul_caption").quran_line["kept"], [2, 3, 4, 5, 6])
        self.select("kanzul_caption")
        self.assertEqual(panel.ticked_words(), [2, 3, 4, 5, 6], "The list shows what the caption keeps")
        self.assertTrue(panel.whole_line_button.isEnabled())
        for row in range(panel.word_list.count()):
            panel.word_list.item(row).setCheckState(Qt.CheckState.Unchecked)
        panel.keep_words_button.click()
        self.assertEqual(self.sent, [])
        self.assertEqual(panel.message(), "Tick at least one word to keep.")
        panel.whole_line_button.click()
        self.assertEqual(self.sent[-1][1]["words"], [])
        self.run_one()
        self.assertEqual(self.clip("kanzul_caption").quran_line["kept"], [])

    def test_a_sound_file_in_an_islamic_video_can_be_the_background_nasheed(self):
        """Decision 51: in an Islamic video a sound file's Sound part offers Play Under the Talk, which runs
        audio.background_nasheed (one undo); in other videos, and for the talk itself, it does not show."""
        nasheed_row = self.panel.nasheed_button
        self.select("a1clip")
        self.assertFalse(self.row_shown("sound", nasheed_row), "Not an Islamic video")
        self.editor.project.islamic_video = "on"
        self.select("v1a")
        self.assertFalse(self.row_shown("sound", nasheed_row), "The talk's own video is not a nasheed")
        self.select("a1clip")
        self.assertTrue(self.row_shown("sound", nasheed_row))
        music = self.editor.project.source(self.refs["music"])
        self.editor.nasheed_phrase_ends = {music.path: list(range(4000, 60000, 4000))}  # Measured by the window.
        nasheed_row.click()
        self.assertEqual(self.sent, [("audio.background_nasheed", {"source_id": self.refs["music"]})])
        self.run_one()
        track = next(track for track in self.editor.project.tracks if track.name == "Background Nasheed")
        self.assertTrue(any(clip.track_id == track.id for clip in self.editor.project.clips))
        laid = next(clip for clip in self.editor.project.clips if clip.track_id == track.id)
        self.select(laid.id)
        self.assertFalse(self.row_shown("sound", nasheed_row), "Already the background nasheed")

    def test_fits_a_320_px_column(self):
        from command_fixtures import FIXTURES
        quran_editor, quran_refs = FIXTURES["quran"]()
        quran_editor.project.islamic_video = "on"  # The nasheed row shows for a1clip too.
        self.editor, self.refs = quran_editor, quran_refs
        for names in (("v1a",), ("title",), ("v1a", "v1b"), ("a1clip",), ("kanzul_caption",)):
            self.select(*names)
            viewport = self.panel.scroll.viewport()
            self.assertFalse(self.panel.scroll.horizontalScrollBar().isVisible(), names)
            self.assertLessEqual(self.panel.scroll.widget().minimumSizeHint().width(), viewport.width(), names)
            for widget in self.panel.scroll.widget().findChildren(QWidget):
                if widget.isVisible() and widget.width() > 0:
                    right = widget.mapTo(viewport, QPoint(widget.width(), 0)).x()
                    self.assertLessEqual(right, viewport.width(), (names, widget.accessibleName() or widget))


if __name__ == "__main__":
    unittest.main()
