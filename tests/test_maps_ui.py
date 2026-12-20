"""The Map dialog (generator_dialogs.MapDialog; Picture and Motion > Map...): the pins are shown as a table before
anything is placed, spec() gives map.insert's arguments, a bad line is explained and never accepted, a selected
map reopens with its places and Replace is one undo, run() places the map at the playhead, Cancel changes nothing;
the menu action and its UI command entry exist. A stub window, offscreen, no network."""

from pathlib import Path
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import command_catalog
from command_fixtures import fixture_template_store
import fonts
import generator_dialogs as gd
from project import Editor, Project
from ui_command_catalog import UI_COMMANDS

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()
_FONTS = []


def setUpModule():
    _FONTS.append(fonts.state())


def tearDownModule():
    # An Urdu map's labels are drawn in Noto Nastaliq Urdu, which graphics_renderer registers by itself (fonts.py):
    # Qt's font list goes back as this module found it (the leak guard counts it).
    fonts.restore(_FONTS.pop())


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
    """The main window as the dialogs use it: the editor, the selection, the playhead, the one edit path."""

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


class MapDialogTests(unittest.TestCase):
    def test_the_pins_show_as_a_table_and_become_the_command_arguments(self):
        dialog = gd.MapDialog(Window())
        self.assertEqual(dialog.windowTitle(), "Map")
        self.assertEqual(dialog.region_box.currentData(), "arabia")
        self.assertFalse(dialog.replace_box.isVisible())
        dialog.pins_edit.setPlainText("Makkah\nGhar-e-Hira; 21.4576; 39.8592")
        self.assertEqual(dialog.table.rowCount(), 2)
        # The owner's decision 46 (14 Nov): place names in English by default (they were Urdu).
        self.assertEqual(dialog.language_box.currentData(), "en")
        self.assertEqual(dialog.table.item(0, 0).text(), "Makkah", "English labels by default")
        self.assertEqual(dialog.table.item(1, 1).text(), "21.4576")
        dialog.language_box.setCurrentIndex(dialog.language_box.findData("ur"))
        self.assertEqual(dialog.table.item(0, 0).text(), "مکہ مکرمہ")
        dialog.language_box.setCurrentIndex(dialog.language_box.findData("en"))
        self.assertEqual(dialog.table.item(0, 0).text(), "Makkah")
        dialog.routes_edit.setPlainText("Makkah > Madinah")
        dialog.highlight_edit.setText("Saudi Arabia, Yemen")
        dialog.title_edit.setText("Hijrah")
        dialog.route_spin.setValue(2.5)
        spec = dialog.spec()
        self.assertEqual(spec, {"region": "arabia", "frame_countries": [], "highlight": ["Saudi Arabia", "Yemen"],
                                "pins": ["Makkah", {"label": "Ghar-e-Hira", "lat": 21.4576, "lon": 39.8592}],
                                "routes": [["Makkah", "Madinah"]], "camera_to": "route", "route_kind": "great_circle",
                                "easing": "Move", "language": "en", "title": "Hijrah", "duration_ms": 8000,
                                "route_ms": 2500, "style": "dark"})

    def test_a_bad_line_is_explained_and_never_accepted(self):
        dialog = gd.MapDialog(Window())
        dialog.pins_edit.setPlainText("Atlantis")
        self.assertIn("not a known place", dialog.hint.text())
        dialog._accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        dialog.pins_edit.setPlainText("Makkah")
        dialog.highlight_edit.setText("Narnia")
        dialog._accept()
        self.assertIn("No country named", dialog.hint.text())
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        dialog.highlight_edit.setText("")
        dialog.camera_box.setCurrentIndex(dialog.camera_box.findData("route"))
        dialog.pins_edit.setPlainText("")
        dialog._accept()
        self.assertIn("has none", dialog.hint.text(), "The camera needs something to move in to")

    def test_run_places_the_map_at_the_playhead_and_cancel_changes_nothing(self):
        window = Window()
        with mock.patch.object(gd.MapDialog, "exec", lambda self: QDialog.DialogCode.Rejected):
            self.assertIsNone(gd.run(window, "map"))
        self.assertEqual(len(window.editor._undo), 0)
        spec = {"region": "hejaz", "pins": ["Makkah", "Madinah"], "routes": [["Makkah", "Madinah"]],
                "camera_to": "", "language": "ar"}
        with mock.patch.object(gd.MapDialog, "exec", lambda self: QDialog.DialogCode.Accepted), \
                mock.patch.object(gd.MapDialog, "spec", lambda self: dict(spec)):
            clip_id = gd.run(window, "map")
        self.assertEqual(window.errors, [])
        self.assertEqual(window.editor.project.clip(clip_id).start_ms, 2000, "At the playhead")
        self.assertEqual(len(window.editor._undo), 1, "One undo")
        self.assertEqual(window.timeline.selected, [clip_id])
        self.assertIn("Map placed", window.status.messages[-1])

    def test_a_selected_map_reopens_with_its_places_and_replace_is_one_undo(self):
        window = Window()
        clip_id = window.editor.insert_map(region="arabia", highlight=["Saudi Arabia"], pins=["Makkah", "Madinah"],
                                           routes=[["Makkah", "Madinah"]], camera_to="route", language="ur",
                                           title="Hijrah", route_ms=2500, start_ms=1000)
        window.editor.set_template_values(clip_id, {"pin_2": "یثرب"})
        window.timeline.selected_clip_id = clip_id
        dialog = gd.MapDialog(window)
        self.assertIsNotNone(dialog.existing)
        self.assertTrue(dialog.replace_box.isChecked())
        self.assertEqual(dialog.region_box.currentData(), "arabia")
        self.assertEqual(dialog.highlight_edit.text(), "Saudi Arabia")
        self.assertEqual(dialog.pins_edit.toPlainText(), "Makkah\nیثرب; 24.4672; 39.6111", "The edited label is kept")
        self.assertEqual(dialog.routes_edit.toPlainText(), "Makkah > Madinah")
        self.assertEqual(dialog.camera_box.currentData(), "route")
        self.assertEqual(dialog.title_edit.text(), "Hijrah")
        self.assertEqual(dialog.route_spin.value(), 2.5)
        dialog.pins_edit.setPlainText("Makkah\nMadinah\nBadr")
        spec = dialog.spec()
        self.assertEqual(spec["replace_clip_id"], clip_id)
        steps = len(window.editor._undo)
        with mock.patch.object(gd.MapDialog, "exec", lambda self: QDialog.DialogCode.Accepted), \
                mock.patch.object(gd.MapDialog, "spec", lambda self: dict(spec)):
            new_id = gd.run(window, "map")
        self.assertEqual(len(window.editor._undo), steps + 1, "Replace is one undo")
        self.assertEqual(window.editor.project.clip(new_id).start_ms, 1000, "It keeps the old map's place")
        self.assertFalse(any(clip.id == clip_id for clip in window.editor.project.clips))

    def test_a_chart_is_not_opened_as_a_map(self):
        window = Window()
        window.timeline.selected_clip_id = window.editor.insert_chart("bar", ["a"], [1], start_ms=0)
        self.assertIsNone(gd.MapDialog(window).existing)

    def test_the_menu_action_and_its_ui_command_exist(self):
        self.assertIn("map", UI_COMMANDS)
        self.assertIn("map", gd.DIALOGS)
        source = (Path(__file__).resolve().parent.parent / "main_window.py").read_text(encoding="utf-8")
        self.assertIn('("Map...", self.map_dialog, None)', source)
        self.assertIn('generator_dialogs.run(self, "map")', source)


if __name__ == "__main__":
    unittest.main()
