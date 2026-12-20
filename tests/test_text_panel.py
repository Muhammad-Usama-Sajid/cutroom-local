"""The Text panel (text_panel.py; UI_GAP_LIST.md row 16, docs/STEP16_BATCH2.md section 4) and what the Type tool
takes from it (typed_title, free_title_track).

The panel shows nothing, a text title, a shape (no text parts) or a title in several parts (its layer list, one
layer changed at a time). Every finished change becomes ONE existing command - graphic.update for the title,
effect.add / effect.enable / effect.update for its Drop Shadow, composition.update for a layer - and each command
asked for is run here through the command layer, as the window runs it, to show it does what the field says in one
undo step. A drag sends only previews until it is let go. The panel fits a 320 px column.
"""

import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

import command_catalog
import command_layer
import motion_templates
from command_fixtures import basic
from effects import Graphic, validate_graphic
from project import Project
from text_panel import (
    EMPTY_TEXT, LOCKED, NO_LAYERS_TEXT, NOT_A_TITLE, SEVERAL_TEXT, TextPanel, default_look, free_title_track,
    typed_title, typed_title_name,
)


class TextPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()
        self.panel = TextPanel()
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
    def select(self, *names):
        ids = [self.refs.get(name, name) for name in names]
        self.panel.set_context(self.editor.project, ids, 0, self.editor.project.fps)
        for _round in range(3):  # Sections inside sections: their sizes settle over a few turns of the event loop.
            self.app.processEvents()

    def graphic(self, name="title"):
        project = self.editor.project
        return project.source(project.clip(self.refs[name]).source_id).graphic

    def restyle(self, name="title", **values):
        graphic = self.graphic(name)
        for field, value in values.items():
            setattr(graphic, field, value)
        self.editor.update_graphic(self.refs[name], graphic)

    def add_shape(self):
        shape = Graphic(kind="rectangle", text="", x=100, y=100, width=400, height=200, color="#2358a8")
        self.refs["shape"] = self.editor.add_graphic(shape, "v2", 6000, 2000, name="Box")

    def add_composition(self):
        payload = motion_templates.starter_title(self.editor.project, "Lower Third")
        self.refs["comp"] = command_layer.run(self.editor, "title.insert_motion", {"payload": payload,
                                                                                   "start_ms": 20000})
        clip = self.editor.project.clip(self.refs["comp"])
        return self.editor.project.source(clip.source_id)

    def inner(self, source):
        return Project.from_dict(self.editor.project.source(source.id).graphic.composition)

    def type_number(self, widget, text):
        """Click the number (it opens its typing box), type and press Enter, as the owner does."""
        number = getattr(widget, "number", widget)  # A dial holds its number beside the dial.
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
        self.assertEqual(self.groups, [])
        steps = len(self.editor._undo)
        command_id, args = self.sent.pop()
        command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step")
        self.assertEqual(self.editor.history_commands()[-1], [command_id])
        return command_id, args

    def one_update(self):
        """The one graphic.update asked for: its new graphic."""
        self.assertEqual(len(self.sent), 1, self.sent)
        command_id, args = self.sent[0]
        self.assertEqual((command_id, args["clip_id"]), ("graphic.update", self.panel.clip_id))
        return args["graphic"]

    def changed_fields(self, before, after):
        return {name: getattr(after, name) for name in vars(after) if getattr(after, name) != getattr(before, name)}

    def shown(self, key):
        return self.panel.sections[key].isVisibleTo(self.panel)

    def tick(self, key):
        QTest.mouseClick(self.panel.ticks[key], Qt.MouseButton.LeftButton, pos=QPoint(6, 6))

    # ----- what it shows
    def test_nothing_or_no_title_selected_says_what_to_do(self):
        self.select()
        self.assertTrue(self.panel.empty_label.isVisibleTo(self.panel))
        self.assertEqual(self.panel.empty_label.text(), EMPTY_TEXT)
        self.assertFalse(any(self.shown(key) for key in self.panel.sections))
        self.select("v1a")
        self.assertEqual(self.panel.empty_label.text(), NOT_A_TITLE, "A video clip is not a title")
        self.select("title", "v1a")
        self.assertEqual(self.panel.empty_label.text(), SEVERAL_TEXT)
        self.select("a-clip-that-was-deleted")
        self.assertEqual(self.panel.empty_label.text(), EMPTY_TEXT, "A deleted clip counts as nothing")
        self.assertFalse(TextPanel.can_edit(self.editor.project, [self.refs["v1a"]]))
        self.assertFalse(TextPanel.can_edit(self.editor.project, [self.refs["title"], self.refs["v1a"]]))
        self.assertTrue(TextPanel.can_edit(self.editor.project, self.refs["title"]))
        self.assertEqual((self.sent, self.groups), ([], []))

    def test_a_text_title_shows_its_words_and_whole_look(self):
        self.restyle(font_family="Arial", bold=True, underline=True, font_size=72.0, alignment="center",
                     letter_spacing=2.0, stroke_width=3.0, stroke_color="#112233", background="#000000",
                     gradient_color="#ff0000", gradient_angle=45.0, reveal_cps=12.0, highlight_color="#00ff00",
                     highlight_animation="bounce", x=100.0, y=900.0, width=800.0, height=100.0)
        self.select("title")
        panel = self.panel
        self.assertFalse(panel.empty_label.isVisibleTo(panel))
        self.assertEqual(panel.title_label.text(), "Title")
        self.assertEqual({key: self.shown(key) for key in panel.sections},
                         {"layers": False, "text": True, "appearance": True, "animation": True, "transform": True})
        self.assertEqual(panel.text_edit.toPlainText(), "Title")
        self.assertEqual({name: button.isChecked() for name, button in panel.style_buttons.items()},
                         {"bold": True, "italic": False, "underline": True})
        self.assertEqual([value for value, button in panel.align_buttons.items() if button.isChecked()], ["center"])
        numbers = {name: panel.numbers[name].value() for name in ("font_size", "letter_spacing", "stroke_width",
                                                                  "gradient_angle", "reveal_cps", "x", "y", "width",
                                                                  "height")}
        self.assertEqual(numbers, {"font_size": 72, "letter_spacing": 2, "stroke_width": 3, "gradient_angle": 45,
                                   "reveal_cps": 12, "x": 100, "y": 900, "width": 800, "height": 100})
        ticks = {key: tick.isChecked() for key, tick in panel.ticks.items()}
        self.assertEqual(ticks, {"fill": True, "stroke": True, "background": True, "shadow": False, "gradient": True,
                                 "highlight": True})
        self.assertFalse(panel.ticks["fill"].isEnabled(), "Letters are always filled")
        self.assertEqual({key: swatch.colour() for key, swatch in panel.swatches.items()},
                         {"fill": "#ffffff", "stroke": "#112233", "background": "#000000", "shadow": "#000000",
                          "gradient": "#ff0000", "highlight": "#00ff00"})
        self.assertFalse(panel.swatches["shadow"].isEnabled(), "The shadow is black only")
        self.assertFalse(panel.numbers["shadow_distance"].isEnabled(), "No shadow yet: its values wait for the tick")
        self.assertEqual(panel.motion_combo.currentData(), "bounce")
        self.assertEqual(self.sent, [], "Showing sends nothing")

    def test_a_shape_hides_the_text_parts_and_can_be_left_hollow(self):
        self.add_shape()
        self.select("shape")
        self.assertEqual({key: self.shown(key) for key in self.panel.sections},
                         {"layers": False, "text": False, "appearance": True, "animation": False, "transform": True})
        self.assertTrue(self.panel.ticks["fill"].isEnabled())
        self.assertTrue(self.panel.ticks["fill"].isChecked())
        self.tick("fill")
        before = self.graphic("shape")
        self.assertEqual(self.changed_fields(before, self.one_update()), {"fill_enabled": False})
        self.run_one()
        self.assertFalse(self.graphic("shape").fill_enabled)

    def test_a_title_in_several_parts_lists_its_layers_and_changes_one(self):
        source = self.add_composition()
        self.assertTrue(TextPanel.can_edit(self.editor.project, [self.refs["comp"]]))
        self.select("comp")
        panel = self.panel
        self.assertTrue(self.shown("layers"))
        names = [(name, shown) for _layer_id, name, shown in panel.layers()]
        self.assertEqual(names, [("Editable text", True), ("Card", True)], "Top layer first")
        text_id, card_id = [layer_id for layer_id, _name, _shown in panel.layers()]
        self.assertEqual(panel.layer_id(), text_id, "The text layer is changed first")
        self.assertEqual(panel.title_label.text(), "Lower Third: Editable text")
        self.assertEqual(panel.text_edit.toPlainText(), "Your title")
        self.assertTrue(panel.layer_rows[text_id][1].isChecked())
        self.assertFalse(panel.template_label.isVisibleTo(panel), "Not made from a template")
        self.type_number(panel.numbers["font_size"], "90")
        self.assertEqual(len(self.sent), 1)
        command_id, args = self.sent[0]
        self.assertEqual((command_id, args["source_id"]), ("composition.update", source.id))
        child = args["child"]
        self.assertEqual(child.source(child.clip(text_id).source_id).graphic.font_size, 90)
        self.assertEqual(child.source(child.clip(card_id).source_id).graphic.color, "#2358a8", "The card is kept")
        self.run_one()
        inner = self.inner(source)
        self.assertEqual(inner.source(inner.clip(text_id).source_id).graphic.font_size, 90)
        self.select("comp")
        QTest.mouseClick(panel.layer_rows[card_id][1], Qt.MouseButton.LeftButton)
        self.assertEqual(panel.layer_id(), card_id)
        self.assertEqual(self.sent, [], "Choosing a layer changes nothing")
        self.assertEqual(panel.title_label.text(), "Lower Third: Card")
        self.assertFalse(self.shown("text"), "The card is a shape")
        self.assertEqual(panel.swatches["fill"].colour(), "#2358a8")
        self.tick("shadow")  # A layer's shadow is that layer's own Drop Shadow.
        command_id, args = self.sent[0]
        self.assertEqual(command_id, "composition.update")
        self.assertEqual([effect.kind for effect in args["child"].clip(card_id).effects], ["drop_shadow"])
        self.run_one()
        self.select("comp")
        self.assertEqual(panel.layer_id(), card_id, "The same layer stays chosen")
        self.assertTrue(panel.ticks["shadow"].isChecked())
        QTest.mouseClick(panel.layer_rows[card_id][0], Qt.MouseButton.LeftButton)  # The card's eye.
        self.run_one()
        inner = self.inner(source)
        self.assertEqual({clip.id: clip.enabled for clip in inner.clips if clip.id in (text_id, card_id)},
                         {text_id: True, card_id: False})
        self.select("comp")
        self.assertEqual([shown for _id, _name, shown in panel.layers()], [True, False])
        self.editor.undo()
        self.editor.undo()
        self.editor.undo()
        inner = self.inner(source)
        self.assertEqual(inner.source(inner.clip(text_id).source_id).graphic.font_size,
                         round(self.editor.project.height * .055, 6), "Three undos take the three changes back")

    def test_a_title_in_several_parts_without_text_or_shapes(self):
        child = Project.new("Empty")
        child.width, child.height = 1920, 1080
        clip_id = self.editor.add_graphic(Graphic(kind="composition", text="", composition=child.to_dict()), "v2",
                                          6000, 2000, name="Empty")
        self.refs["empty"] = clip_id
        self.select("empty")
        self.assertEqual(self.panel.empty_label.text(), NO_LAYERS_TEXT)
        self.assertFalse(TextPanel.can_edit(self.editor.project, clip_id))

    # ----- each field: one graphic.update per gesture
    def test_words_font_style_and_lines(self):
        self.select("title")
        panel = self.panel
        before = self.graphic()
        panel.text_edit.selectAll()
        QTest.keyClicks(panel.text_edit, "New words")
        self.assertEqual(self.sent, [], "Typing alone sends nothing")
        QTest.keyClick(panel.text_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.changed_fields(before, self.one_update()), {"text": "New words"})
        self.run_one()
        self.select("title")
        panel.font_combo.addItem("Noto Nastaliq Urdu")  # The test platform lists no fonts of its own.
        index = panel.font_combo.findText("Noto Nastaliq Urdu")
        panel.font_combo.setCurrentIndex(index)
        panel.font_combo.activated.emit(index)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"font_family": "Noto Nastaliq Urdu"})
        self.run_one()
        for name in ("bold", "italic", "underline"):
            self.select("title")
            QTest.mouseClick(panel.style_buttons[name], Qt.MouseButton.LeftButton)
            self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {name: True}, name)
            self.run_one()
        self.select("title")
        QTest.mouseClick(panel.style_buttons["bold"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"bold": False}, "Click again: off")
        self.run_one()
        self.select("title")
        QTest.mouseClick(panel.align_buttons["right"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"alignment": "right"})
        self.run_one()
        graphic = self.graphic()
        self.assertEqual((graphic.text, graphic.font_family, graphic.bold, graphic.italic, graphic.underline,
                          graphic.alignment), ("New words", "Noto Nastaliq Urdu", False, True, True, "right"))

    def test_size_and_spacing_once_per_gesture(self):
        self.select("title")
        self.type_number(self.panel.numbers["font_size"], "80")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"font_size": 80})
        self.run_one()
        self.select("title")
        release = self.drag(self.panel.numbers["letter_spacing"], 50, 60, 70)
        self.assertEqual((self.sent, self.groups), ([], []), "Only previews while the mouse is held")
        self.assertGreaterEqual(len(self.previews), 2)
        self.assertEqual(self.previews[-1][0][0], "graphic.update")
        self.assertEqual(self.previews[-1][0][1]["graphic"].letter_spacing, 15.0, "30 px at 0.5 px each")
        release()
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"letter_spacing": 15.0},
                         "Let go: one command")
        self.run_one()
        self.assertEqual((self.graphic().font_size, self.graphic().letter_spacing), (80, 15.0))

    def test_new_words_for_a_timed_caption_share_its_time(self):
        self.restyle(word_times=[[0, 900]])
        self.select("title")
        self.panel.text_edit.selectAll()
        QTest.keyClicks(self.panel.text_edit, "Two words")
        QTest.keyClick(self.panel.text_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()),
                         {"text": "Two words", "word_times": []}, "Not refused: the words share the time evenly")
        self.run_one()

    # ----- Appearance
    def test_fill_stroke_and_background_rows(self):
        self.select("title")
        with patch("text_panel.QColorDialog.getColor", return_value=QColor("#ff8800")):
            QTest.mouseClick(self.panel.swatches["fill"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"color": "#ff8800"})
        self.run_one()
        self.select("title")
        self.assertFalse(self.panel.ticks["stroke"].isChecked())
        self.tick("stroke")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"stroke_width": 4.0},
                         "On: an outline a sixteenth of the letters' height")
        self.run_one()
        self.select("title")
        self.type_number(self.panel.numbers["stroke_width"], "7")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"stroke_width": 7.0})
        self.run_one()
        self.select("title")
        self.tick("stroke")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"stroke_width": 0.0})
        self.run_one()
        self.select("title")
        self.tick("stroke")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"stroke_width": 7.0},
                         "Ticked again: the width it had comes back")
        self.run_one()
        self.select("title")
        with patch("text_panel.QColorDialog.getColor", return_value=QColor("#003366")):
            QTest.mouseClick(self.panel.swatches["stroke"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"stroke_color": "#003366"})
        self.run_one()
        self.select("title")
        self.tick("background")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"background": "#242830"})
        self.run_one()
        self.select("title")
        self.tick("background")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"background": ""})
        self.run_one()
        self.select("title")
        with patch("text_panel.QColorDialog.getColor", return_value=QColor("#102030")):
            QTest.mouseClick(self.panel.swatches["background"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"background": "#102030"},
                         "Choosing its colour turns the background on")
        self.run_one()
        with patch("text_panel.QColorDialog.getColor", return_value=QColor()):  # Cancel in the colour window.
            QTest.mouseClick(self.panel.swatches["background"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [])

    def test_the_shadow_tick_adds_the_drop_shadow_and_its_values_change_it(self):
        self.select("title")
        title = self.refs["title"]
        self.tick("shadow")
        self.assertEqual(self.sent, [("effect.add", {"clip_id": title, "kind": "drop_shadow"})], "One command")
        self.run_one()
        effects = self.editor.project.clip(title).effects
        self.assertEqual([effect.kind for effect in effects], ["drop_shadow"])
        effect_id = effects[0].id
        self.select("title")
        panel = self.panel
        self.assertTrue(panel.ticks["shadow"].isChecked())
        self.assertTrue(panel.numbers["shadow_distance"].isEnabled())
        self.assertTrue(panel.numbers["shadow_blur"].isVisibleTo(panel), "Its details show once it is on")
        self.assertEqual({name: panel.numbers[name].value() for name in ("shadow_distance", "shadow_blur",
                                                                          "shadow_opacity", "shadow_angle")},
                         {"shadow_distance": 12, "shadow_blur": 8, "shadow_opacity": 60, "shadow_angle": 45})
        for name, typed, params in (("shadow_distance", "20", {"distance": 20.0}),
                                    ("shadow_opacity", "80", {"opacity": 0.8}),
                                    ("shadow_blur", "2.5", {"blur": 2.5}),
                                    ("shadow_angle", "90", {"angle": 90.0})):
            self.select("title")
            self.type_number(panel.numbers[name], typed)
            self.assertEqual(self.sent, [("effect.update", {"clip_id": title, "effect_id": effect_id,
                                                            "params": params})], name)
            self.run_one()
        self.assertEqual(self.editor.project.clip(title).effects[0].params,
                         {"distance": 20.0, "angle": 90.0, "blur": 2.5, "opacity": 0.8})
        self.select("title")
        self.tick("shadow")
        self.assertEqual(self.sent, [("effect.enable", {"clip_id": title, "effect_id": effect_id, "enabled": False})])
        self.run_one()
        self.select("title")
        self.assertFalse(panel.ticks["shadow"].isChecked())
        self.assertFalse(panel.numbers["shadow_blur"].isVisibleTo(panel))
        self.tick("shadow")
        self.assertEqual(self.sent, [("effect.enable", {"clip_id": title, "effect_id": effect_id, "enabled": True})],
                         "Ticked again: the same shadow with its values, not a second one")
        self.run_one()
        self.assertEqual(len(self.editor.project.clip(title).effects), 1)

    def test_the_gradient_runs_the_way_the_dial_points(self):
        self.select("title")
        dial = self.panel.numbers["gradient_angle"]
        self.assertFalse(dial.isEnabled(), "No gradient: the dial waits for the tick")
        self.tick("gradient")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"gradient_color": "#555555"},
                         "White letters fade to a dark grey")
        self.run_one()
        self.select("title")
        self.assertTrue(dial.isEnabled())
        self.assertEqual(dial.value(), 90, "Top to bottom")
        face = dial.face
        size = face.width()
        for point, angle in ((QPoint(size - 2, size // 2), 0.0), (QPoint(size // 2, size - 2), 90.0),
                             (QPoint(size // 2, 2), -90.0)):
            self.select("title")
            QTest.mousePress(face, Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseRelease(face, Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"gradient_angle": angle},
                             f"Clicked at {point}: the line points there (0 right, 90 down)")
            self.run_one()
        self.select("title")
        self.type_number(dial, "-30")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"gradient_angle": -30.0})
        self.run_one()
        self.select("title")
        with patch("text_panel.QColorDialog.getColor", return_value=QColor("#0000ff")):
            QTest.mouseClick(self.panel.swatches["gradient"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"gradient_color": "#0000ff"})
        self.run_one()

    def test_typewriter_and_spoken_word(self):
        self.select("title")
        self.type_number(self.panel.numbers["reveal_cps"], "15")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"reveal_cps": 15.0})
        self.run_one()
        self.select("title")
        self.assertFalse(self.panel.motion_combo.isEnabled(), "Word motion needs Highlight")
        self.tick("highlight")
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"highlight_color": "#ffd23f"})
        self.run_one()
        self.select("title")
        combo = self.panel.motion_combo
        index = combo.findData("pop")
        combo.setCurrentIndex(index)
        combo.activated.emit(index)
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"highlight_animation": "pop"})
        self.run_one()

    # ----- Align and Transform
    def test_the_align_buttons_use_the_frame_size(self):
        self.select("title")  # A 600 x 120 box in a 1920 x 1080 frame.
        expected = (("right", {"x": 1320.0}), ("hcenter", {"x": 660.0}), ("left", {"x": 0.0}),
                    ("bottom", {"y": 960.0}), ("vcenter", {"y": 480.0}), ("top", {"y": 0.0}))
        for key, values in expected:
            self.select("title")
            QTest.mouseClick(self.panel.frame_buttons[key], Qt.MouseButton.LeftButton)
            self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), values, key)
            self.run_one()
        self.select("title")
        QTest.mouseClick(self.panel.frame_buttons["top"], Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [], "Already there: nothing to do")
        self.editor.set_sequence_settings(width=1080, height=1920, fps=30)  # A vertical Short.
        for key, values in (("hcenter", {"x": 240.0}), ("bottom", {"y": 1800.0})):
            self.select("title")
            QTest.mouseClick(self.panel.frame_buttons[key], Qt.MouseButton.LeftButton)
            self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), values, key)
            self.run_one()

    def test_position_and_box(self):
        self.select("title")
        for name, typed in (("x", "150"), ("y", "-20"), ("width", "900"), ("height", "200")):
            self.select("title")
            self.type_number(self.panel.numbers[name], typed)
            self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {name: float(typed)}, name)
            self.run_one()
        self.select("title")
        release = self.drag(self.panel.numbers["x"], 45, 50)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.previews[-1][0][1]["graphic"].x, 160.0)
        release()
        self.assertEqual(self.changed_fields(self.graphic(), self.one_update()), {"x": 160.0})

    # ----- refusals
    def test_a_locked_track_is_refused_with_the_reason(self):
        self.editor.set_track_state("v2", locked=True)
        self.select("title")
        self.type_number(self.panel.numbers["font_size"], "90")
        self.tick("shadow")
        QTest.mouseClick(self.panel.frame_buttons["left"], Qt.MouseButton.LeftButton)
        self.assertEqual((self.sent, self.groups), ([], []), "Nothing refused is sent")
        self.assertEqual(self.panel.message(), LOCKED)
        self.assertTrue(self.panel.message_label.isVisibleTo(self.panel))
        self.assertEqual(self.panel.numbers["font_size"].value(), 64, "The project's size shows again")
        self.assertFalse(self.panel.ticks["shadow"].isChecked())
        self.editor.set_track_state("v2", locked=False)
        self.select("title")
        self.type_number(self.panel.numbers["font_size"], "90")
        self.assertEqual(self.panel.message(), "", "A change that goes through clears the reason")
        self.assertEqual(len(self.sent), 1)

    # ----- the panel's own state
    def test_sections_fold_and_stay_as_left(self):
        self.select("title")
        self.panel.sections["animation"].header.click()
        self.assertFalse(self.panel.sections["animation"].body.isVisibleTo(self.panel))
        self.add_shape()
        self.select("shape")
        self.select("title")
        self.assertFalse(self.panel.sections["animation"].body.isVisibleTo(self.panel), "Still folded")
        self.assertFalse(self.panel.section_states()["animation"])
        self.panel.restore_section_states({"animation": True})
        self.assertTrue(self.panel.sections["animation"].body.isVisibleTo(self.panel))

    def test_fits_a_320_px_column(self):
        self.add_shape()
        source = self.add_composition()
        self.editor.add_effect(self.refs["title"], "drop_shadow")  # Its detail rows show too.
        for height in (900, 300):  # 300: the column scrolls, so its scroll bar takes room too.
            self.panel.resize(320, height)
            for names in (("title",), ("shape",), ("comp",)):
                self.select(*names)
                viewport = self.panel.scroll.viewport()
                if height == 300:
                    self.assertTrue(self.panel.scroll.verticalScrollBar().isVisible(), names)
                self.assertFalse(self.panel.scroll.horizontalScrollBar().isVisible(), (names, height))
                self.assertLessEqual(self.panel.scroll.widget().minimumSizeHint().width(), viewport.width(), names)
                for widget in self.panel.scroll.widget().findChildren(QWidget):
                    if widget.isVisible() and widget.width() > 0:
                        right = widget.mapTo(viewport, QPoint(widget.width(), 0)).x()
                        self.assertLessEqual(right, viewport.width(), (names, widget.accessibleName() or widget))
        self.assertTrue(source.id)


class TypedTitleTests(unittest.TestCase):
    """What the window uses when the Type tool sends words: the title, its track and its name."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def setUp(self):
        self.editor, self.refs = basic()

    def test_the_last_text_look_shown_is_the_look_of_a_typed_title(self):
        panel = TextPanel()
        try:
            self.assertEqual(panel.last_look().font_size, 65, "Before any title: about 6 % of 1080 px")
            graphic = self.editor.project.source(self.editor.project.clip(self.refs["title"]).source_id).graphic
            graphic.font_size, graphic.color, graphic.bold, graphic.background = 90.0, "#ffd23f", True, "#000000"
            self.editor.update_graphic(self.refs["title"], graphic)
            panel.set_context(self.editor.project, [self.refs["title"]], 0, 30)
            look = panel.last_look()
            panel.set_context(self.editor.project, [self.refs["v1a"]], 0, 30)  # A video clip leaves the look.
            self.assertEqual(panel.last_look().font_size, 90)
        finally:
            panel.deleteLater()
        title = typed_title(self.editor.project, "Hello", 100.4, 200.25, look)
        validate_graphic(title)
        self.assertEqual((title.kind, title.text, title.x, title.y), ("text", "Hello", 100.4, 200.25))
        self.assertEqual((title.font_size, title.color, title.bold, title.background),
                         (90, "#ffd23f", True, "#000000"))
        font = QFont(title.font_family)
        font.setPixelSize(90)
        font.setBold(True)
        self.assertGreaterEqual(title.width, QFontMetricsF(font).horizontalAdvance("Hello"), "Room for the words")
        self.assertGreaterEqual(title.height, QFontMetricsF(font).height())
        two_lines = typed_title(self.editor.project, "One\nTwo", 0, 0, look)
        self.assertGreater(two_lines.height, title.height * 1.5, "Two lines: twice as tall")
        plain = typed_title(self.editor.project, "Plain", 10, 10)
        self.assertEqual((plain.font_size, plain.color, plain.background), (default_look().font_size, "#ffffff", ""))
        with self.assertRaises(ValueError):
            typed_title(self.editor.project, "x" * 10_001, 0, 0)

    def test_the_title_goes_on_the_first_free_video_track_above_the_target(self):
        project = self.editor.project  # V1 talk 0-20 s, V2 title 0-5 s.
        self.assertEqual(free_title_track(project, "v1", 1000, 6000), "", "V2 is taken: the window adds a track")
        self.assertEqual(free_title_track(project, "v1", 6000, 11000), "v2")
        self.assertEqual(free_title_track(project, "a1", 6000, 11000), "v2", "A sound target: above V1")
        self.assertEqual(free_title_track(project, "v2", 6000, 11000), "", "Above V2 there is no track")
        captions = command_layer.run(self.editor, "track.add", {"kind": "Video"})
        self.editor.rename_track(captions, "Captions")
        locked = command_layer.run(self.editor, "track.add", {"kind": "Video"})
        self.editor.set_track_state(locked, locked=True)
        hidden = command_layer.run(self.editor, "track.add", {"kind": "Video"})
        self.editor.set_track_state(hidden, hidden=True)
        top = command_layer.run(self.editor, "track.add", {"kind": "Video"})
        project = self.editor.project
        self.assertEqual(free_title_track(project, "v1", 1000, 6000), top,
                         "Not a caption track, a locked one or a hidden one")
        title = typed_title(project, "Typed", 300, 400)
        steps = len(self.editor._undo)
        clip_id = command_layer.run(self.editor, "graphic.add", {
            "graphic": title, "track_id": top, "start_ms": 1000, "duration_ms": 5000,
            "name": typed_title_name("Typed")}, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1)
        clip = self.editor.project.clip(clip_id)
        self.assertEqual((clip.track_id, clip.start_ms, clip.duration_ms), (top, 1000, 5000))
        self.assertEqual(self.editor.project.source(clip.source_id).name, "Typed")

    def test_the_name_of_a_typed_title(self):
        self.assertEqual(typed_title_name("  Hello   there \nsecond line"), "Hello there")
        self.assertEqual(typed_title_name("\n\nسلام دنیا"), "سلام دنیا")
        self.assertEqual(typed_title_name("a" * 60), "a" * 39 + "…")
        self.assertEqual(typed_title_name("   "), "Title")


if __name__ == "__main__":
    unittest.main()
