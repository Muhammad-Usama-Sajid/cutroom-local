"""The generators' dialogs (generator_dialogs.py; Picture and Motion > Chart..., Counter..., Callout..., Kinetic
Type...): each collects values and shows the data first (the table of labels and values, the first and last count,
the word timing list); spec() gives the command's arguments; a selected instance of the same kind opens with its
values and Replace; run() places the instance through the window's one edit path at the playhead and selects it;
the selected caption's words and times feed Kinetic Type. A stub window, no real MainWindow, no network."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import command_catalog
from command_fixtures import fixture_template_store
from effects import Graphic
import generator_dialogs as gd
from project import Editor, Project

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()


class Timeline:
    def __init__(self):
        self.selected_clip_id = ""
        self.selected = []

    def set_selected(self, clip_id):
        self.selected.append(clip_id)
        self.selected_clip_id = clip_id


class StatusBar:
    def __init__(self):
        self.messages = []

    def showMessage(self, text, *_args):
        self.messages.append(text)


class Window:
    """The main window as the dialogs use it: the editor, the timeline's selection, the playhead, the one edit
    path and the status bar."""

    def __init__(self, width=320, height=180):
        editor = Editor(Project.new("Tiny"))
        editor.set_sequence_settings(width=width, height=height, fps=30)
        self.editor = Editor(editor.project)
        self.editor.template_store = fixture_template_store()
        self.timeline = Timeline()
        self._playhead_ms = 2000
        self.status = StatusBar()
        self.errors = []

    def statusBar(self):
        return self.status

    def _edit(self, operation) -> bool:
        try:
            operation()
        except (ValueError, OSError) as error:
            self.errors.append(str(error))
            return False
        return True


class ChartDialogTests(unittest.TestCase):
    def test_pasted_data_shows_as_a_table_and_becomes_the_command_arguments(self):
        window = Window()
        dialog = gd.ChartDialog(window)
        self.assertEqual(dialog.table.rowCount(), 0)
        dialog.data_edit.setPlainText("Month, Views\nJan, 1,200\nFeb, 1800\nMar, 900")
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual((dialog.table.item(0, 0).text(), dialog.table.item(0, 1).text()), ("Jan", "1,200"))
        self.assertEqual(dialog.hint.text(), "3 item(s).")
        dialog.title_edit.setText("Views")
        dialog.unit_edit.setText("k")
        dialog.kind_box.setCurrentIndex(dialog.kind_box.findData("line"))
        dialog.length_spin.setValue(6.0)
        self.assertEqual(dialog.spec(), {"kind": "line", "labels": ["Jan", "Feb", "Mar"],
                                         "values": [1200.0, 1800.0, 900.0], "title": "Views", "unit": "k",
                                         "duration_ms": 6000, "digits": "western"})
        self.assertFalse(dialog.replace_box.isVisible())
        dialog.data_edit.setPlainText("Jan, twelve")
        self.assertIn("has no number", dialog.hint.text())
        dialog._accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected, "Bad data never accepts")

    def test_a_selected_chart_opens_with_its_numbers_and_replace_runs_as_one_undo(self):
        window = Window()
        clip_id = window.editor.insert_chart("bar", ["Jan", "Feb"], [12, 18], title="Views", unit="k", start_ms=1000)
        window.editor.set_template_values(clip_id, {"label_2": "February"})
        window.timeline.selected_clip_id = clip_id
        dialog = gd.ChartDialog(window)
        self.assertIsNotNone(dialog.existing)
        self.assertEqual(dialog.title_edit.text(), "Views")
        self.assertEqual(dialog.unit_edit.text(), "k")
        self.assertEqual(dialog.data_edit.toPlainText(), "Jan, 12\nFebruary, 18")
        self.assertTrue(dialog.replace_box.isChecked())
        dialog.data_edit.setPlainText("Jan, 12\nFebruary, 18\nMar, 30")
        spec = dialog.spec()
        self.assertEqual(spec["replace_clip_id"], clip_id)
        steps = len(window.editor._undo)
        with mock.patch.object(gd.ChartDialog, "exec", lambda self: QDialog.DialogCode.Accepted), \
                mock.patch.object(gd.ChartDialog, "spec", lambda self: spec):
            new_id = gd.run(window, "chart")
        self.assertEqual(len(window.editor._undo), steps + 1, "Replace is one undo")
        self.assertEqual(window.editor.project.clip(new_id).start_ms, 1000)
        self.assertFalse(any(clip.id == clip_id for clip in window.editor.project.clips))
        self.assertEqual(window.timeline.selected, [new_id])
        self.assertIn("one undo", window.status.messages[-1])

    def test_run_places_the_instance_at_the_playhead_and_cancel_changes_nothing(self):
        window = Window()
        spec = {"kind": "pie", "labels": ["a", "b"], "values": [1.0, 3.0], "title": "", "unit": "", "duration_ms": 5000,
                "digits": "western"}
        with mock.patch.object(gd.ChartDialog, "exec", lambda self: QDialog.DialogCode.Rejected):
            self.assertIsNone(gd.run(window, "chart"))
        self.assertEqual(len(window.editor._undo), 0)
        with mock.patch.object(gd.ChartDialog, "exec", lambda self: QDialog.DialogCode.Accepted), \
                mock.patch.object(gd.ChartDialog, "spec", lambda self: dict(spec)):
            clip_id = gd.run(window, "chart")
        self.assertEqual(window.editor.project.clip(clip_id).start_ms, 2000, "At the playhead")
        self.assertEqual(len(window.editor._undo), 1)


class CounterAndCalloutDialogTests(unittest.TestCase):
    def test_the_counter_dialog_previews_the_first_and_last_number(self):
        window = Window()
        dialog = gd.CounterDialog(window)
        dialog.end_spin.setValue(12500)
        dialog.prefix_edit.setText("$")
        dialog.digits_box.setCurrentIndex(dialog.digits_box.findData("urdu"))
        self.assertIn("$۱۲,۵۰۰", dialog.preview.text())
        self.assertIn("2.2 s", dialog.preview.text())
        spec = dialog.spec()
        self.assertEqual((spec["start"], spec["end"], spec["prefix"], spec["digits"], spec["easing"],
                          spec["duration_ms"]), (0.0, 12500.0, "$", "urdu", "ease_out", 3000))
        dialog.decimals_spin.setValue(2)
        self.assertEqual(dialog.end_spin.decimals(), 2)
        clip_id = window.editor.insert_counter(**spec, start_ms=0)
        window.timeline.selected_clip_id = clip_id
        again = gd.CounterDialog(window)
        self.assertEqual((again.end_spin.value(), again.prefix_edit.text(), again.digits_box.currentData()),
                         (12500.0, "$", "urdu"))
        self.assertEqual(again.spec()["replace_clip_id"], clip_id)

    def test_the_callout_dialog_works_in_the_sequence_s_pixels(self):
        window = Window(1280, 720)
        dialog = gd.CalloutDialog(window)
        self.assertEqual((dialog.x_spin.value(), dialog.y_spin.value()), (640, 360))
        self.assertEqual(dialog.x_spin.maximum(), 1280)
        dialog.label_edit.setText("Look here")
        dialog.shape_box.setCurrentIndex(dialog.shape_box.findData("box"))
        dialog.x_spin.setValue(1000)
        dialog.y_spin.setValue(200)
        dialog.size_spin.setValue(120)
        spec = dialog.spec()
        self.assertEqual(spec, {"label": "Look here", "x": 1000.0, "y": 200.0, "size": 120.0, "shape": "box",
                                "duration_ms": 4000})
        clip_id = window.editor.insert_callout(**spec, start_ms=0)
        source = window.editor.project.source(window.editor.project.clip(clip_id).source_id)
        self.assertEqual(source.graphic.template["values"]["label"], "Look here")
        window.timeline.selected_clip_id = clip_id
        again = gd.CalloutDialog(window)
        self.assertEqual((again.x_spin.value(), again.y_spin.value(), again.size_spin.value()), (1000, 200, 120),
                         "The place comes back in the sequence's pixels")
        self.assertEqual(again.shape_box.currentData(), "box")


class KineticTypeDialogTests(unittest.TestCase):
    def test_the_selected_caption_s_words_and_times_fill_the_dialog(self):
        window = Window()
        caption = Graphic(kind="text", text="one two three", word_times=[[100, 400], [500, 900], [1000, 1500]])
        clip_id = window.editor.add_graphic(caption, "v2", 3000, 2000, name="Caption")
        window.timeline.selected_clip_id = clip_id
        dialog = gd.KineticTypeDialog(window)
        self.assertEqual(dialog.text_edit.toPlainText(), "one two three")
        self.assertEqual(dialog.length_spin.value(), 2.0)
        self.assertEqual(dialog.table.rowCount(), 3)
        self.assertEqual((dialog.table.item(1, 0).text(), dialog.table.item(1, 1).text()), ("two", "0.50 s"))
        self.assertIn("Timed to the spoken words", dialog.timing_note.text())
        spec = dialog.spec()
        self.assertEqual(spec["word_times"], [[100, 400], [500, 900], [1000, 1500]])
        dialog.text_edit.setPlainText("one two three four")
        self.assertIn("do not match", dialog.timing_note.text())
        self.assertIsNone(dialog.spec()["word_times"])
        self.assertEqual(dialog.table.item(0, 2).text(), "0.30 s", "Evenly over the length before the tail")
        dialog.personality_box.setCurrentIndex(dialog.personality_box.findData("drop"))
        dialog.mode_box.setCurrentIndex(dialog.mode_box.findData("line"))
        spec = dialog.spec()
        self.assertEqual((spec["personality"], spec["by"], spec["text"]), ("drop", "line", "one two three four"))
        new_id = window.editor.insert_kinetic_type(**spec, start_ms=0)
        window.timeline.selected_clip_id = new_id
        again = gd.KineticTypeDialog(window)
        self.assertEqual(again.text_edit.toPlainText(), "one two three four")
        self.assertEqual(again.personality_box.currentData(), "drop")
        self.assertTrue(again.replace_box.isChecked())
        empty = gd.KineticTypeDialog(Window())
        self.assertEqual(empty.text_edit.toPlainText(), "")
        with self.assertRaisesRegex(ValueError, "Type or paste"):
            empty.values()


if __name__ == "__main__":
    unittest.main()
