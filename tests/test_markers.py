"""Markers that are coloured and can span a range (UI_GAP_LIST.md row 25; schema 15).

A marker has a colour (one of eight, purple by default), a length (0 = a point in time, more = a range) and a comment.
marker.update changes them in one undo step; old projects open with the defaults. The timeline draws each marker in
its colour (a flag in the ruler, a band for a range), finds it for a double-click and a tooltip, and snaps clips to
it. In the window: Shift+M / Ctrl+Shift+M move the playhead to the next / previous marker, double-clicking a marker
in the ruler opens the marker dialog, and Manage Markers... shows the colour and the length.
"""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLineEdit, QListWidget, QTextEdit

import command_catalog
import command_layer
from command_fixtures import basic
from project import MARKER_COLORS, SCHEMA_VERSION, Editor, Marker, Project, nearest_marker
from project_store import load_project, save_project
from project_validator import check
import ui_theme

ROOT = Path(__file__).resolve().parents[1]


class MarkerModelTests(unittest.TestCase):
    def test_a_marker_is_a_purple_point_with_no_comment_by_default(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 15, "Schema 15 introduced these fields")
        self.assertEqual(len(MARKER_COLORS), 8)
        marker = Marker("m1", 1000, "Hook")
        self.assertEqual((marker.color, marker.duration_ms, marker.comment), (MARKER_COLORS[0], 0, ""))

    def test_colour_length_and_comment_are_saved_and_reopened(self):
        editor, refs = basic()
        made = editor.add_marker(7000, "Quote", color="green", duration_ms=2500, comment="Use in the Short")
        with tempfile.TemporaryDirectory(prefix="cutroom-markers-") as folder:
            path = Path(folder) / "markers.cutroom"
            save_project(editor.project, path)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], SCHEMA_VERSION)
            reopened = load_project(path)
        marker = next(item for item in reopened.markers if item.id == made)
        self.assertEqual((marker.color, marker.duration_ms, marker.comment), ("green", 2500, "Use in the Short"))
        self.assertEqual([str(problem) for problem in check(reopened)], [])

    def test_an_old_schema_14_project_opens_with_purple_point_markers(self):
        editor, refs = basic()
        old = editor.project.to_dict()
        old["schema_version"] = 14
        for marker in old["markers"]:
            for key in ("color", "duration_ms", "comment"):
                del marker[key]
        # A stored (inactive) sequence of the old project has markers without the new fields too.
        editor.add_sequence("Short", width=1080, height=1920, switch=False)
        older = editor.project.to_dict()
        older["schema_version"] = 14
        older["markers"] = old["markers"]
        older["other_sequences"]["Short"]["markers"] = [{"id": "m2", "position_ms": 300, "name": "Old"}]
        project = Project.from_dict(older)
        self.assertEqual([(m.color, m.duration_ms, m.comment) for m in project.markers], [("purple", 0, "")])
        self.assertEqual([str(problem) for problem in check(project)], [])
        switched = Editor(project)
        switched.switch_sequence("Short")
        self.assertEqual([(m.name, m.color, m.duration_ms) for m in switched.project.markers], [("Old", "purple", 0)])

    def test_marker_update_changes_every_field_in_one_undo_step(self):
        editor, refs = basic()
        steps = len(editor.history()[0])
        editor.update_marker(refs["marker"], name="Chapter 1: the hook", color="red", duration_ms=3000,
                             comment="Strong start")
        marker = editor.project.markers[0]
        self.assertEqual((marker.name, marker.color, marker.duration_ms, marker.comment),
                         ("Chapter 1: the hook", "red", 3000, "Strong start"))
        self.assertEqual(marker.position_ms, 5000, "The time stays")
        self.assertEqual(len(editor.history()[0]), steps + 1)
        editor.undo()
        marker = editor.project.markers[0]
        self.assertEqual((marker.name, marker.color, marker.duration_ms, marker.comment),
                         ("Chapter 1", "purple", 0, ""))

    def test_a_value_left_out_stays_as_it_is(self):
        editor, refs = basic()
        editor.update_marker(refs["marker"], color="blue")
        marker = editor.project.markers[0]
        self.assertEqual((marker.name, marker.color, marker.duration_ms), ("Chapter 1", "blue", 0))
        editor.update_marker(refs["marker"], duration_ms=0, comment="")
        self.assertEqual(editor.project.markers[0].color, "blue")

    def test_wrong_values_are_refused_and_change_nothing(self):
        editor, refs = basic()
        before = editor.project.to_dict()
        for values, words in (({"color": "white"}, "colour"), ({"duration_ms": -1}, "duration"),
                              ({"duration_ms": 1.5}, "duration"), ({"comment": "x" * 2001}, "comment"),
                              ({"name": ""}, "name")):
            with self.subTest(values=values):
                with self.assertRaisesRegex(ValueError, words):
                    editor.update_marker(refs["marker"], **values)
        with self.assertRaisesRegex(ValueError, "no longer exists"):
            editor.update_marker("nope", name="x")
        with self.assertRaisesRegex(ValueError, "colour"):
            editor.add_marker(100, "x", color="Purple")
        self.assertEqual(editor.project.to_dict(), before)

    def test_an_unknown_colour_on_open_is_refused(self):
        editor, refs = basic()
        data = editor.project.to_dict()
        data["markers"][0]["color"] = "gold"
        with self.assertRaisesRegex(ValueError, "colour"):
            Project.from_dict(data)

    def test_the_independent_validator_checks_markers(self):
        editor, refs = basic()
        editor.project.markers[0].color = "gold"
        editor.project.markers[0].duration_ms = -5
        codes = [problem.code for problem in check(editor.project) if problem.code == "marker"]
        self.assertEqual(len(codes), 2)

    def test_next_and_previous_marker(self):
        markers = [Marker("a", 1000, "A"), Marker("c", 9000, "C"), Marker("b", 4000, "B")]
        self.assertEqual(nearest_marker(markers, 1000, True).id, "b", "A marker at the playhead is not 'next'")
        self.assertEqual(nearest_marker(markers, 0, True).id, "a")
        self.assertIsNone(nearest_marker(markers, 9000, True))
        self.assertEqual(nearest_marker(markers, 9000, False).id, "b")
        self.assertIsNone(nearest_marker(markers, 1000, False))


class MarkerCommandTests(unittest.TestCase):
    def test_marker_update_is_a_registered_command_with_an_example(self):
        command_catalog.install_commands()
        spec = command_layer.get("marker.update")
        self.assertEqual(spec.method, "update_marker")
        self.assertTrue(spec.reversible)
        self.assertEqual(spec.example["fixture"], "basic")
        params = {param.name: param for param in spec.params}
        self.assertEqual(tuple(params["color"].choices), MARKER_COLORS)
        self.assertEqual(tuple(command_layer.get("marker.add").params[2].choices), MARKER_COLORS)
        self.assertEqual(command_catalog.MARKER_COLORS, MARKER_COLORS)

    def test_the_command_runs_through_the_command_layer(self):
        command_catalog.install_commands()
        editor, refs = basic()
        command_layer.run(editor, "marker.update", {"marker_id": refs["marker"], "color": "cyan",
                                                      "duration_ms": 1200})
        self.assertEqual((editor.project.markers[0].color, editor.project.markers[0].duration_ms), ("cyan", 1200))

    def test_the_written_catalog_lists_the_new_commands(self):
        data = json.loads((ROOT / "docs" / "commands" / "catalog.json").read_text(encoding="utf-8"))
        ids = {command["id"] for command in data["commands"]}
        self.assertIn("marker.update", ids)
        ui = {command["id"] for command in data["ui_commands"]}
        self.assertTrue({"ui.go_to_next_marker", "ui.go_to_previous_marker"} <= ui)
        markdown = (ROOT / "docs" / "commands" / "catalog.md").read_text(encoding="utf-8")
        self.assertIn("marker.update", markdown)

    def test_every_marker_colour_has_a_theme_token(self):
        for name in MARKER_COLORS:
            self.assertTrue(ui_theme.color(f"marker.{name}").isValid(), name)
        self.assertEqual(ui_theme.TOKENS["marker.purple"], ui_theme.TOKENS["marker"], "Old markers keep their look")


class MarkerTimelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from timeline_widget import TimelineWidget
        self.editor, self.refs = basic()
        self.widget = TimelineWidget()
        self.widget.resize(1000, 300)
        self.widget.set_project(self.editor.project)
        self.widget.set_zoom(50)  # 50 px a second: the 8 px snap reach is 160 ms.
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()

    def x(self, ms):
        return round(self.widget._x_for_time(ms))

    def test_a_marker_is_drawn_in_its_colour_as_a_flag_and_a_range_as_a_band(self):
        self.editor.update_marker(self.refs["marker"], color="green")
        self.editor.add_marker(8000, "Range", color="blue", duration_ms=4000)
        self.widget.set_project(self.editor.project)
        self.app.processEvents()
        image = self.widget.viewport().grab().toImage()
        self.assertEqual(image.pixelColor(self.x(5000), 3).name(), ui_theme.TOKENS["marker.green"])
        self.assertEqual(image.pixelColor(self.x(8000), 3).name(), ui_theme.TOKENS["marker.blue"])
        band = image.pixelColor(self.x(10000), 4)
        outside = image.pixelColor(self.x(13300), 4)  # Below the focus frame.
        self.assertEqual(outside.name(), ui_theme.TOKENS["surface.panel"])
        self.assertNotEqual(band.name(), outside.name(), "The range is a see-through band over the ruler")
        self.assertGreater(band.blue(), outside.blue())
        self.assertEqual(image.pixelColor(self.x(10000), self.widget.RULER_HEIGHT - 2).name(),
                         ui_theme.TOKENS["marker.blue"], "A solid edge along the bottom of the ruler")

    def test_a_marker_is_found_by_its_flag_or_inside_its_range(self):
        ranged = self.editor.add_marker(8000, "Range", duration_ms=4000)
        self.widget.set_project(self.editor.project)
        self.assertEqual(self.widget.marker_at(QPoint(self.x(5000) + 3, 10)).id, self.refs["marker"])
        self.assertEqual(self.widget.marker_at(QPoint(self.x(10000), 10)).id, ranged)
        self.assertIsNone(self.widget.marker_at(QPoint(self.x(14000), 10)))
        self.assertIsNone(self.widget.marker_at(QPoint(self.x(5000), self.widget.RULER_HEIGHT + 5)), "Ruler only")
        self.widget.set_view_option("markers", False)
        self.assertIsNone(self.widget.marker_at(QPoint(self.x(5000), 10)), "Hidden markers are not found")

    def test_double_clicking_a_marker_in_the_ruler_asks_to_edit_it(self):
        seen = []
        self.widget.markerDoubleClicked.connect(seen.append)
        QTest.mouseDClick(self.widget.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(self.x(5000), 8))
        self.app.processEvents()
        self.assertEqual(seen, [self.refs["marker"]])
        QTest.mouseDClick(self.widget.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(self.x(15000), 8))
        self.assertEqual(seen, [self.refs["marker"]], "Empty ruler: nothing")

    def test_the_tooltip_names_the_marker_and_its_comment(self):
        self.editor.update_marker(self.refs["marker"], duration_ms=2000, comment="Strong start")
        tip = self.widget._marker_tip(self.editor.project.markers[0])
        self.assertIn("Chapter 1", tip)
        self.assertIn("Strong start", tip)
        self.assertIn("Double-click", tip)

    def test_clips_snap_to_markers_and_to_a_range_end(self):
        self.editor.add_marker(7000, "Snap here", duration_ms=2500)
        self.widget.set_project(self.editor.project)
        self.assertEqual(self.widget._snap(6950, 1000, ""), 7000)
        self.assertEqual(self.widget._snap_guide, 7000)
        self.assertEqual(self.widget._snap_edge(9480, ""), 9500, "The end of a range marker")
        self.widget.set_snapping(False)
        self.assertEqual(self.widget._snap(6950, 1000, ""), 6950)


class MarkerWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom_markers_")
        from main_window import MainWindow
        cls.window = MainWindow(data_dir=Path(cls.temporary.name) / "appdata", offer_recovery=False)
        cls.window._error = Mock()
        cls.window.resize(1400, 860)
        cls.window.show()

    @classmethod
    def tearDownClass(cls):
        window = cls.window
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        cls.app.processEvents()
        cls.temporary.cleanup()

    def setUp(self):
        editor, self.refs = basic()
        editor.add_marker(12000, "Later", color="red", duration_ms=1500, comment="Cut here")
        self.window._replace_project(editor.project, saved=True)
        self.window._error.reset_mock()
        self.settle()

    def tearDown(self):
        QTest.keyRelease(self.window.timeline, Qt.Key.Key_Shift)
        QTest.keyRelease(self.window.timeline, Qt.Key.Key_Control)
        self.window.editor.mark_saved()

    def settle(self):
        for _round in range(3):
            self.app.processEvents()

    def steps(self):
        return len(self.window.editor.history()[0])

    def press(self, key, modifiers):
        self.window.activateWindow()
        self.window.timeline.setFocus()
        self.settle()
        QTest.keyClick(self.window.timeline, key, modifiers)
        self.settle()

    def test_shift_m_and_ctrl_shift_m_jump_between_markers(self):
        window = self.window
        shift, ctrl = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier
        self.assertEqual(window.next_marker_action.shortcut().toString(), "Shift+M")
        self.assertEqual(window.previous_marker_action.shortcut().toString(), "Ctrl+Shift+M")
        window._seek_timeline(1000)
        self.press(Qt.Key.Key_M, shift)
        self.assertEqual(window._playhead_ms, 5000)
        self.press(Qt.Key.Key_M, shift)
        self.assertEqual(window._playhead_ms, 12000)
        self.press(Qt.Key.Key_M, shift)
        self.assertEqual(window._playhead_ms, 12000, "No marker after the last one: the playhead stays")
        self.press(Qt.Key.Key_M, ctrl | shift)
        self.assertEqual(window._playhead_ms, 5000)
        self.assertEqual(len(window.editor.project.markers), 2, "Moving the playhead adds no marker")

    def test_the_marker_dialog_edits_in_one_undo_step(self):
        window = self.window

        def answer(dialog):
            self.assertEqual(dialog.windowTitle(), "Edit Marker")
            self.assertEqual(dialog.findChild(QLineEdit, "marker_name").text(), "Chapter 1")
            colour = dialog.findChild(QComboBox, "marker_color")
            self.assertEqual(colour.count(), 8)
            dialog.findChild(QLineEdit, "marker_name").setText("The hook")
            colour.setCurrentIndex(colour.findData("yellow"))
            dialog.findChild(QLineEdit, "marker_duration").set_ms(2500)
            dialog.findChild(QTextEdit, "marker_comment").setPlainText("Keep for the Short")
            return QDialog.DialogCode.Accepted
        steps = self.steps()
        with patch.object(QDialog, "exec", new=answer):
            self.assertTrue(window.edit_marker(self.refs["marker"]))
        marker = window.editor.project.markers[0]
        self.assertEqual((marker.name, marker.color, marker.duration_ms, marker.comment),
                         ("The hook", "yellow", 2500, "Keep for the Short"))
        self.assertEqual(self.steps(), steps + 1)
        window.editor.undo()
        self.assertEqual(window.editor.project.markers[0].name, "Chapter 1")
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            self.assertFalse(window.edit_marker(self.refs["marker"]))
        self.assertEqual(window.editor.project.markers[0].name, "Chapter 1", "Cancel changes nothing")

    def test_add_marker_asks_for_every_field_and_adds_one_step(self):
        window = self.window
        window._seek_timeline(3000)

        def answer(dialog):
            self.assertEqual(dialog.windowTitle(), "Add Marker")
            colour = dialog.findChild(QComboBox, "marker_color")
            colour.setCurrentIndex(colour.findData("pink"))
            dialog.findChild(QLineEdit, "marker_duration").set_ms(1000)
            return QDialog.DialogCode.Accepted
        steps = self.steps()
        with patch.object(QDialog, "exec", new=answer):
            window.add_marker()
        marker = window.editor.project.markers[-1]
        self.assertEqual((marker.position_ms, marker.name, marker.color, marker.duration_ms),
                         (3000, "Marker 3", "pink", 1000))
        self.assertEqual(self.steps(), steps + 1)

    def test_double_clicking_a_marker_in_the_ruler_opens_its_dialog(self):
        window = self.window
        window.timeline.set_zoom(50)
        self.settle()
        x = round(window.timeline._x_for_time(5000))
        with patch.object(window, "edit_marker") as edit:
            QTest.mouseDClick(window.timeline.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, 8))
            self.settle()
        edit.assert_called_once_with(self.refs["marker"])

    def test_m_with_a_clip_selected_still_adds_a_sequence_marker(self):
        window = self.window
        window.timeline.set_selection([self.refs["v1a"]], self.refs["v1a"])
        window._seek_timeline(2000)
        self.press(Qt.Key.Key_M, Qt.KeyboardModifier.NoModifier)
        self.assertEqual([(m.position_ms, m.name) for m in window.editor.project.markers][-1], (2000, "Marker 3"))

    def test_manage_markers_shows_the_colour_and_the_length(self):
        window = self.window
        shown = {}

        def look(dialog):
            items = dialog.findChild(QListWidget, "marker_list")
            shown["texts"] = [items.item(row).text() for row in range(items.count())]
            shown["icons"] = [not items.item(row).icon().isNull() for row in range(items.count())]
            shown["tips"] = [items.item(row).toolTip() for row in range(items.count())]
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, "exec", new=look):
            window.manage_markers()
        self.assertEqual(len(shown["texts"]), 2)
        self.assertNotIn("range", shown["texts"][0])
        self.assertIn("(range, 1.5 s) - Later", shown["texts"][1])
        self.assertEqual(shown["icons"], [True, True], "Each row has a swatch of its colour")
        self.assertIn("red", shown["tips"][1])
        self.assertIn("Cut here", shown["tips"][1])


if __name__ == "__main__":
    unittest.main()
