"""The Template section's fields (plan v2 B7, section 6.6): the right control for every parameter kind - text,
colour, picture, number, choice, toggle, font, duration, repeater - grouped in sections with the parameter's own
label and help, and repeater rows named after their group with add / remove."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFontComboBox, QLabel, QLineEdit,
                               QPushButton)

import ui_theme
from template_panel import RepeaterRows, SECTIONS, TemplateValuesWidget, ValueControl, help_text, section_of

TEMPLATE = {
    "name": "Every kind", "parameters": [
        {"key": "title", "kind": "text", "label": "Title", "default": "Hello", "max_length": 40,
         "help": "The big words at the top."},
        {"key": "accent", "kind": "color", "label": "Accent colour", "default": "#ffd400"},
        {"key": "logo", "kind": "image", "label": "Logo", "default": ""},
        {"key": "size", "kind": "number", "label": "Title size", "default": 64, "min": 24, "max": 160, "step": 1},
        {"key": "motion", "kind": "choice", "label": "Motion", "default": "slide",
         "choices": [{"value": "slide", "label": "Slide in"}, {"value": "pop", "label": "Pop"}, "fade"],
         "help": "How the title comes in."},
        {"key": "shadow", "kind": "toggle", "label": "Shadow", "default": True},
        {"key": "font", "kind": "font", "label": "Font", "default": "Segoe UI"},
        {"key": "length", "kind": "duration", "label": "Duration", "default": 5000, "min": 2000, "max": 30000},
        {"key": "steps", "kind": "repeater", "label": "Steps", "min_items": 1, "max_items": 3, "group": "Step",
         "item": [{"key": "label", "kind": "text", "label": "Step text", "default": "Step", "max_length": 40}],
         "default": [{"label": "Record"}]},
        {"key": "note", "kind": "text", "label": "Footnote", "default": "", "section": "Small print"},
    ]}


class TemplatePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def widget(self, values=None) -> TemplateValuesWidget:
        widget = TemplateValuesWidget(TEMPLATE, values or {})
        self.addCleanup(widget.deleteLater)
        return widget

    def test_every_kind_has_the_right_control(self):
        widget = self.widget()
        kinds = {"title": QLineEdit, "accent": QPushButton, "logo": QLineEdit, "size": QDoubleSpinBox,
                 "motion": QComboBox, "shadow": QCheckBox, "font": QFontComboBox, "length": QDoubleSpinBox}
        for key, editor_type in kinds.items():
            control = widget.controls[key]
            self.assertIsInstance(control, ValueControl, key)
            self.assertIsInstance(control.editor, editor_type, key)
            self.assertEqual(control.editor.accessibleName(), next(p["label"] for p in TEMPLATE["parameters"]
                                                                     if p["key"] == key))
        self.assertIsInstance(widget.controls["steps"], RepeaterRows)
        motion = widget.controls["motion"]
        self.assertEqual([motion.editor.itemText(i) for i in range(motion.editor.count())], ["Slide in", "Pop", "fade"])
        self.assertEqual(motion.editor.currentData(), "slide")
        self.assertEqual(motion.editor.toolTip(), "How the title comes in.")
        self.assertTrue(widget.controls["shadow"].editor.isChecked())
        self.assertEqual(widget.controls["size"].editor.decimals(), 0)
        self.assertEqual(widget.controls["length"].editor.suffix(), " s")
        with self.assertRaises(ValueError):
            ValueControl({"key": "x", "kind": "mystery", "default": 1}, 1)

    def test_choices_and_toggles_emit_their_values_and_show_them_back(self):
        widget = self.widget()
        emitted = []
        widget.valuesChanged.connect(emitted.append)
        motion = widget.controls["motion"]
        motion.editor.setCurrentIndex(1)
        self.assertEqual(emitted[-1]["motion"], "pop")
        motion.editor.setCurrentIndex(2)
        self.assertEqual(emitted[-1]["motion"], "fade")
        widget.controls["shadow"].editor.setChecked(False)
        self.assertIs(emitted[-1]["shadow"], False)
        count = len(emitted)
        widget.set_values({"motion": "pop", "shadow": True, "title": "Again"})
        self.assertEqual(len(emitted), count, "set_values does not emit")
        self.assertEqual(motion.editor.currentData(), "pop")
        self.assertTrue(widget.controls["shadow"].editor.isChecked())
        self.assertEqual(widget.controls["title"].editor.text(), "Again")
        widget.controls["accent"]._commit("#101010")
        sheet = widget.controls["accent"].editor.styleSheet()
        self.assertIn("#101010", sheet)
        self.assertIn(ui_theme.color("text.on_accent").name(), sheet, "Light ink on a dark swatch, from the tokens")
        widget.controls["accent"]._commit("#f0f0f0")
        self.assertIn(ui_theme.color("text.on_bright").name(), widget.controls["accent"].editor.styleSheet())

    def test_the_parameters_are_grouped_with_their_label_and_help(self):
        widget = self.widget()
        self.assertEqual(list(widget.sections), ["Words", "Choices", "Colours", "Pictures", "Font and size", "Timing",
                                                 "Items", "Small print"])
        self.assertEqual([title for title, _kinds in SECTIONS][:3], ["Words", "Choices", "Colours"])
        self.assertEqual(section_of(TEMPLATE["parameters"][-1]), "Small print", "A parameter's own section wins")
        self.assertEqual(section_of({"kind": "number"}), "Font and size")
        words = widget.sections["Words"]
        labels = [words.itemAt(i, words.ItemRole.LabelRole).widget().text() for i in range(words.rowCount())]
        self.assertEqual(labels, ["Title"])
        field = words.itemAt(0, words.ItemRole.FieldRole).widget()
        captions = [label.text() for label in field.findChildren(QLabel) if label.property("role") == "caption"]
        self.assertEqual(captions, ["The big words at the top."], "The help sits under the control")
        self.assertEqual(widget.controls["title"].editor.toolTip(), "The big words at the top.")
        self.assertEqual(help_text({"hint": " Older files say hint. "}), "Older files say hint.")
        self.assertEqual(help_text({}), "")
        choices = widget.sections["Choices"]
        choice_labels = [choices.itemAt(i, choices.ItemRole.LabelRole).widget().text()
                         for i in range(choices.rowCount())]
        self.assertEqual(choice_labels, ["Motion", "Shadow"])

    def test_repeater_rows_carry_their_groups_name_and_add_and_remove(self):
        widget = self.widget()
        emitted = []
        widget.valuesChanged.connect(emitted.append)
        rows = widget.controls["steps"]
        self.assertEqual(rows.item_name(), "Step")
        self.assertEqual(rows.add_button.text(), "Add step")
        self.assertEqual(len(rows._rows), 1)
        row_labels = [label.text() for label in rows._rows[0][0].findChildren(QLabel)]
        self.assertIn("Step 1", row_labels)
        self.assertIn("Step text", row_labels)
        rows._add()
        rows._add()
        self.assertEqual(len(emitted[-1]["steps"]), 3)
        self.assertFalse(rows.add_button.isEnabled(), "max_items holds")
        rows._remove(2)
        self.assertEqual(len(emitted[-1]["steps"]), 2)
        self.assertTrue(rows.add_button.isEnabled())
        rows._rows[1][1]["label"].editor.setText("Cut")
        rows._rows[1][1]["label"].editor.editingFinished.emit()
        self.assertEqual(emitted[-1]["steps"], [{"label": "Record"}, {"label": "Cut"}])
        plain = RepeaterRows({"key": "p", "kind": "repeater", "label": "Pictures", "item": []}, [])
        self.assertEqual(plain.item_name(), "Picture", "No group: the label without its plural s")


if __name__ == "__main__":
    unittest.main()
