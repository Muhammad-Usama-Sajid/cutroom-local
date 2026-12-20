"""Step 16, batch 1 in the window (docs/STEP16_DAILY_TOOLS.md; UI_GAP_LIST.md rows 3, 5, 7, 9 and 10).

The Properties panel docks right of the monitor in Editing and follows the selection; its finished changes are ONE
undo step each (several clips together too, taken back whole when one is refused). The playhead is a timecode
field and Preferences > Time display switches every time field to seconds. The Program monitor has its button row
(the menus' own actions). Q / W, Ctrl+Shift+K, a clicked gap with Delete and Close All Gaps edit the timeline, a
key pressed in the wrong place says why in the status bar, and Loop plays the marked range again and again.
Selecting a clip brings the Properties panel to the front only when it is docked behind another tab.
"""

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QToolButton

import command_layer
from command_fixtures import basic
from main_window import MainWindow
import onnx_runtime
from project import clone_data
import timecode
from timecode import TimecodeEdit

# The Program monitor's one bar (Premiere's layout, owner 1 Dec 2026): the marks, the transport, Lift / Extract and
# saving the frame as icon buttons; Loop moved to the bar's wrench menu.
BUTTONS = ["Marker", "Mark In", "Mark Out", "Go to In", "Step Back", "Play", "Step Forward", "Go to Out", "Lift",
           "Extract", "Save Frame"]


class DailyToolsWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_daily_tools_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor, self.refs = basic()
        self.window._replace_project(editor.project, saved=True)
        self.settle()
        # Every status-bar sentence (the fixture's media files do not exist, so a paused-frame notice can follow).
        self.messages = []
        self.window.statusBar().messageChanged.connect(self.messages.append)

    def tearDown(self):
        timecode.set_time_display("timecode")  # The display is shared by every field: back to the default.
        window = self.window
        # Ctrl+Shift+K leaves Qt's application-wide modifier state held; a plain key release resets it, so later
        # tests' clicks are not Ctrl / Shift-clicks.
        QTest.keyRelease(window.timeline, Qt.Key.Key_Shift)
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    # ----- helpers
    def settle(self):
        for _round in range(3):
            self.app.processEvents()

    def clip(self, name):
        return self.window.editor.project.clip(self.refs[name])

    def select(self, *names):
        ids = [self.refs[name] for name in names]
        self.window.timeline.set_selection(ids, ids[-1] if ids else "")
        self.settle()

    def steps(self):
        return len(self.window.editor.history()[0])

    def seek(self, ms):
        self.window._seek_timeline(ms)
        self.settle()

    def said(self, text):
        """A status-bar sentence since the start of the test contains ``text``."""
        return any(text in message for message in self.messages)

    def press(self, key, modifiers=Qt.KeyboardModifier.NoModifier):
        """A key on the focused timeline, as the owner presses it (the menu action's shortcut runs)."""
        self.window.activateWindow()
        self.window.timeline.setFocus()
        self.settle()
        self.assertTrue(self.window.timeline.hasFocus())
        QTest.keyClick(self.window.timeline, key, modifiers)
        self.settle()

    def type_number(self, widget, text):
        """Click a drag-number (it opens its typing box), type and press Enter."""
        number = getattr(widget, "number", widget)
        QTest.mouseClick(number, Qt.MouseButton.LeftButton, pos=QPoint(8, number.height() // 2))
        number.editor.selectAll()
        QTest.keyClicks(number.editor, text)
        QTest.keyClick(number.editor, Qt.Key.Key_Return)
        self.settle()

    def dock_in_front(self, key):
        dock = self.window.workspaces.dock(key)
        return not dock.isHidden() and not dock.visibleRegion().isEmpty()

    # ----- row 9: the Properties panel
    def test_the_properties_panel_docks_right_of_the_monitor_and_follows_the_selection(self):
        window = self.window
        dock = window.workspaces.dock("properties")
        self.assertEqual(window.workspaces.current, "Editing")
        self.assertEqual(window.dockWidgetArea(dock).name, "RightDockWidgetArea")
        self.assertTrue(self.dock_in_front("properties"))
        self.assertTrue(window.legacy_clip_row.isHidden(), "The Apply Move / Apply Trim row is gone")
        self.assertTrue(window.playhead_spin.isHidden(), "The seconds playhead box is replaced by timecode")
        panel = window.properties_panel
        self.select("v1a")
        self.assertEqual(panel.clip_ids, [self.refs["v1a"]])
        self.assertFalse(panel.empty_label.isVisibleTo(panel))
        self.select("v1a", "v1b")
        self.assertEqual(panel.clip_ids, [self.refs["v1a"], self.refs["v1b"]], "Several clips show together")
        self.select()
        self.assertEqual(panel.clip_ids, [])
        self.assertTrue(panel.empty_label.isVisibleTo(panel), "Nothing selected: the hint shows")
        toggle = dock.toggleViewAction()
        self.assertEqual(toggle.property("cutroom_command"), "panel_properties")
        self.assertIn(toggle, window.window_menu.actions(), "Window > Properties")

    def test_a_typed_start_runs_one_command_and_one_undo_step(self):
        self.select("v1b")
        steps = self.steps()
        edit = self.window.properties_panel.times["start"]
        edit.selectAll()
        QTest.keyClicks(edit, "00:00:25:00")
        QTest.keyClick(edit, Qt.Key.Key_Return)
        self.settle()
        self.assertEqual(self.clip("v1b").start_ms, 25000)
        self.assertEqual(self.steps(), steps + 1)
        self.assertEqual(self.window.editor.command_history[-1].id, "clip.move")
        self.window.undo_action.trigger()
        self.settle()
        self.assertEqual(self.clip("v1b").start_ms, 10000, "One undo puts it back")
        self.assertEqual(self.window.properties_panel.times["start"].ms(), 10000, "The panel shows the undone value")
        self.window._error.assert_not_called()

    def test_several_clips_change_together_in_one_undo_step(self):
        self.select("v1a", "v1b")
        steps = self.steps()
        self.type_number(self.window.properties_panel.numbers["gain"], "-6")
        self.assertEqual((self.clip("v1a").audio_gain_db, self.clip("v1b").audio_gain_db), (-6.0, -6.0))
        self.assertEqual(self.steps(), steps + 1, "Both clips in one step")
        self.window.undo_action.trigger()
        self.settle()
        self.assertEqual((self.clip("v1a").audio_gain_db, self.clip("v1b").audio_gain_db), (0.0, 0.0))

    def test_a_refused_command_takes_the_whole_group_back(self):
        before, steps = clone_data(self.window.editor.project), self.steps()
        self.window._run_panel_commands("Name of 2 clips", [
            ("clip.rename", {"clip_id": self.refs["v1a"], "name": "First"}),
            ("clip.trim", {"clip_id": self.refs["v1b"], "in_ms": 5000, "out_ms": 1000}),  # Out before In: refused.
        ])
        self.settle()
        self.assertEqual(self.window.editor.project, before, "The rename that ran is taken back too")
        self.assertEqual(self.steps(), steps)
        self.assertFalse(self.window.editor.can_redo, "Nothing half-done waits on Redo")
        self.window._error.assert_called_once()

    def test_dragging_a_picture_value_only_previews(self):
        self.select("v1a")
        before, steps = clone_data(self.window.editor.project), self.steps()
        with patch.object(self.window, "_request_live_frame") as frame:
            self.window.properties_panel.numbers["scale"].valueChanged.emit(150.0)  # The number while dragged.
        frame.assert_called_once()
        shown = frame.call_args.args[0]
        transform = next(effect for effect in shown.clip(self.refs["v1a"]).effects if effect.kind == "transform")
        self.assertAlmostEqual(transform.params["scale"], 1.5, msg="The monitor shows the dragged scale")
        self.assertEqual(self.window.editor.project, before, "A drag changes nothing until it is let go")
        self.assertEqual(self.steps(), steps)

    # ----- row 5: timecode
    def test_the_playhead_is_timecode_and_takes_typed_times(self):
        window = self.window
        self.seek(1500)
        self.assertEqual(window.playhead_edit.text(), "00:00:01:15", "1.5 s at 30 frames per second")
        self.assertEqual(window.preview._time(1500), "00:00:01:15", "The monitor shows timecode too")
        window.playhead_edit.setFocus()
        window.playhead_edit.selectAll()
        QTest.keyClicks(window.playhead_edit, "2:00")
        QTest.keyClick(window.playhead_edit, Qt.Key.Key_Return)
        self.settle()
        self.assertEqual(window._playhead_ms, 2000)
        self.assertEqual(window.timeline._playhead, 2000)
        window.playhead_edit.selectAll()
        QTest.keyClicks(window.playhead_edit, "soon")
        QTest.keyClick(window.playhead_edit, Qt.Key.Key_Return)
        self.settle()
        self.assertEqual(window._playhead_ms, 2000, "A time it cannot read changes nothing")
        self.assertTrue(self.said("soon"), "and says why in the status bar")

    def test_preferences_switch_every_time_field_to_seconds_and_keep_the_choice(self):
        window = self.window
        self.seek(1500)

        def answer(dialog):
            combo = dialog.findChild(QComboBox, "time_display")
            combo.setCurrentIndex(combo.findData("seconds"))
            dialog.findChild(QCheckBox, "auto_open_panels").setChecked(False)
            # Review First is gone (the owner's decisions P18, Q5, X2 of 12 November 2026): no tick box offers it.
            self.assertEqual([box.text() for box in dialog.findChildren(QCheckBox) if "Review" in box.text()], [])
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", answer):
            window.show_preferences()
        self.settle()
        self.assertEqual((window.preferences.time_display, window.preferences.auto_open_panels), ("seconds", False))
        self.assertEqual(timecode.time_display(), "seconds")
        self.assertEqual(window.playhead_edit.text(), "1.500 s")
        self.select("v1b")
        self.assertEqual(window.properties_panel.times["start"].text(), "10.000 s", "The panel's times follow")
        saved = json.loads((self.root / "appdata" / "preferences.json").read_text(encoding="utf-8"))["values"]
        self.assertEqual((saved["time_display"], saved["auto_open_panels"]), ("seconds", False))

    def test_ai_models_on_the_processor_only_is_a_preference_the_app_follows(self):
        """R42: the window lets AI models use the graphics card unless Preferences says the processor only; closing
        the window puts the process back on the CPU (as it starts)."""
        window = self.window
        self.assertEqual(onnx_runtime._DEVICE["device"], "auto", "The default: the graphics card where it works")

        def tick(dialog):
            box = dialog.findChild(QCheckBox, "ai_cpu_only")
            self.assertIn("processor only", box.text())
            self.assertFalse(box.isChecked())
            box.setChecked(True)
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", tick):
            window.show_preferences()
        self.settle()
        self.assertTrue(window.preferences.ai_cpu_only)
        self.assertEqual(onnx_runtime._DEVICE["device"], "cpu", "Applied at once")
        saved = json.loads((self.root / "appdata" / "preferences.json").read_text(encoding="utf-8"))["values"]
        self.assertIs(saved["ai_cpu_only"], True)

        def restore(dialog):
            box = dialog.findChild(QCheckBox, "ai_cpu_only")
            self.assertTrue(box.isChecked(), "The dialog shows the saved choice")
            buttons = dialog.findChild(QDialogButtonBox)
            buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).click()
            self.assertFalse(box.isChecked(), "Restore Defaults lets the graphics card work again")
            return QDialog.DialogCode.Accepted

        with patch.object(QDialog, "exec", restore):
            window.show_preferences()
        self.settle()
        self.assertEqual(onnx_runtime._DEVICE["device"], "auto")
        window.editor.mark_saved()
        window.close()
        self.settle()
        self.assertEqual(onnx_runtime._DEVICE["device"], "cpu", "Later work in this process keeps the CPU's results")

    def test_the_in_and_out_fields_are_timecode_too(self):
        window = self.window
        self.assertTrue(window.timeline_in_spin.isHidden() and window.source_in_spin.isHidden(), "Seconds boxes gone")
        self.assertEqual(window.timeline_out_edit.text(), "00:00:20:00", "No range marked: the sequence's end")
        window.timeline_in_edit.setFocus()
        window.timeline_in_edit.selectAll()
        QTest.keyClicks(window.timeline_in_edit, "1:15")
        QTest.keyClick(window.timeline_in_edit, Qt.Key.Key_Return)
        self.settle()
        self.assertEqual(window.editor.project.timeline_in_ms, 1500, "Typed timecode marks the timeline In")
        window._edit(lambda: window.editor.set_timeline_range(3000, 9000))
        self.settle()
        self.assertEqual((window.timeline_in_edit.text(), window.timeline_out_edit.text()),
                         ("00:00:03:00", "00:00:09:00"), "The fields follow the project")
        talk = window.editor.project.source(self.refs["talk"])
        window._selected_source = talk.id
        window._show_source_range(talk)
        window.source_out_edit.setFocus()
        window.source_out_edit.selectAll()
        QTest.keyClicks(window.source_out_edit, "4:00")
        QTest.keyClick(window.source_out_edit, Qt.Key.Key_Return)
        self.settle()
        self.assertEqual(window.source_out_spin.value(), 4.0, "The source's Out, in frames of its own rate")
        window.apply_source_range()
        self.settle()
        self.assertEqual(window.editor.project.source(talk.id).source_out_ms, 4000)

    def test_the_ruler_counts_frames_when_zoomed_in(self):
        timeline = self.window.timeline
        self.assertEqual(timeline.ruler_label(2000, 1000), "00:02", "Whole seconds: minutes and seconds")
        self.assertEqual(timeline.ruler_label(2500, 500), "00:02:15", "Closer: minutes, seconds and frames")
        timecode.set_time_display("seconds")
        self.assertEqual(timeline.ruler_label(2500, 500), "00:02.5")

    # ----- row 7: the Program monitor's buttons
    def test_the_monitor_buttons_reuse_the_menu_actions(self):
        window = self.window
        self.select("v1a")  # The monitor shows the sequence.
        self.assertTrue(window.monitor_buttons.isVisible())
        buttons = {button.text(): button for button in window.monitor_buttons.findChildren(QToolButton)}
        self.assertEqual(sorted(buttons), sorted(BUTTONS))
        for name, button in buttons.items():
            self.assertTrue(button.toolTip(), name)
            self.assertRegex(button.toolTip(), r"\(.+\)\.$", f"{name}'s tooltip names its key")
            self.assertFalse(button.icon().isNull(), f"{name} is an icon button")
        self.assertIs(buttons["Save Frame"].defaultAction(), window.export_frame_action)
        for name in BUTTONS:  # The marks and the edits are the Sequence / File menus' own actions.
            if name not in ("Step Back", "Play", "Step Forward"):
                self.assertIsNotNone(buttons[name].defaultAction(), name)
        self.seek(7000)
        steps, markers = self.steps(), len(window.editor.project.markers)
        QTest.mouseClick(buttons["Marker"], Qt.MouseButton.LeftButton)
        self.settle()
        self.assertEqual(len(window.editor.project.markers), markers + 1)
        self.assertEqual((window.editor.project.markers[-1].position_ms, window.editor.project.markers[-1].name),
                         (7000, "Marker 2"))
        self.assertEqual(self.steps(), steps + 1)
        self.seek(2000)
        QTest.mouseClick(buttons["Mark In"], Qt.MouseButton.LeftButton)
        self.seek(8000)
        QTest.mouseClick(buttons["Mark Out"], Qt.MouseButton.LeftButton)
        self.settle()
        self.assertEqual((window.editor.project.timeline_in_ms, window.editor.project.timeline_out_ms), (2000, 8000))
        QTest.mouseClick(buttons["Go to In"], Qt.MouseButton.LeftButton)
        self.settle()
        self.assertEqual(window._playhead_ms, 2000)
        QTest.mouseClick(buttons["Go to Out"], Qt.MouseButton.LeftButton)
        self.settle()
        self.assertEqual(window._playhead_ms, 8000)
        menu = window.preview.build_settings_menu()  # Loop is in the bar's wrench menu (Premiere: the wrench).
        self.assertIn(window.loop_action, menu.actions())
        window.loop_action.trigger()
        self.assertTrue(window.loop_action.isChecked() and window._loop_bounds() == (2000, 8000))
        menu.deleteLater()
        window._mode = "source"
        self.assertTrue(window.monitor_buttons.isVisible(), "Premiere's bar: always there, like the picture")

    def test_loop_plays_the_marked_range_again_and_again(self):
        window = self.window
        window._edit(lambda: window.editor.set_timeline_range(2000, 4000))
        window.set_loop_playback(True)
        self.seek(6000)
        with patch.object(window, "_start_live_playback") as start:
            window.toggle_timeline_play()
            self.assertEqual(window._playhead_ms, 2000, "Playing starts at the In")
            start.assert_called_once_with()
            start.reset_mock()
            window.live_playback.playing = True
            window._live_playback_frame(QImage(8, 8, QImage.Format.Format_RGB32), 4033)
            self.assertEqual(window._playhead_ms, 2000, "Past the Out it goes back to the In")
            start.assert_called_once_with(delay_ms=80)
            start.reset_mock()
            window.live_playback.playing = False
            window._live_playback_ended(4000)
            self.assertEqual(window._playhead_ms, 2000, "A range ending with the sequence repeats too")
            start.assert_called_once_with()
        window.set_loop_playback(False)
        self.assertIsNone(window._loop_bounds())
        self.assertFalse(window.loop_action.isChecked())

    # ----- row 10: the cutting keys
    def test_q_and_w_ripple_trim_to_the_playhead(self):
        window = self.window
        self.seek(4000)
        steps = self.steps()
        self.press(Qt.Key.Key_Q)
        v1a = self.clip("v1a")
        self.assertEqual((v1a.start_ms, v1a.in_ms, v1a.duration_ms), (0, 4000, 6000), "The first 4 s went")
        self.assertEqual(self.clip("a1clip").duration_ms, 16000, "from every unlocked track")
        self.assertEqual(self.clip("v1b").start_ms, 6000, "and what follows moved left")
        self.assertEqual(window._playhead_ms, 0, "The playhead stays on the same picture: the new cut")
        self.assertEqual(self.steps(), steps + 1)
        self.seek(3000)
        self.press(Qt.Key.Key_W)
        v1a = self.clip("v1a")
        self.assertEqual((v1a.in_ms, v1a.duration_ms), (4000, 3000), "From the playhead to the next cut (6 s)")
        self.assertEqual(self.clip("v1b").start_ms, 3000)
        self.assertEqual(window._playhead_ms, 3000)
        self.assertEqual(self.steps(), steps + 2)
        before = clone_data(window.editor.project)
        self.seek(3000)  # On the cut between the two talk clips now.
        self.press(Qt.Key.Key_Q)
        self.assertEqual(window.editor.project, before, "Refused on a cut")
        self.assertTrue(self.said("The playhead is on a cut"), "The reason shows in the status bar")
        window._error.assert_not_called()

    def test_cut_all_tracks_at_the_playhead(self):
        window = self.window
        self.seek(2500)
        clips, steps = len(window.editor.project.clips), self.steps()
        self.press(Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(len(window.editor.project.clips), clips + 3, "The talk, the music and the title are cut")
        self.assertTrue(self.said("Cut 3 clips at the playhead."))
        self.assertEqual(self.steps(), steps + 1)
        self.assertEqual(sorted(clip.start_ms for clip in window.editor.project.clips if clip.track_id == "v1"),
                         [0, 2500, 10000])
        window.timeline.set_selected(None)
        self.seek(window.editor.project.duration_ms)
        before = clone_data(window.editor.project)
        window.cut_all_action.trigger()
        self.settle()
        self.assertEqual(window.editor.project, before)
        self.assertTrue(self.said("There is no clip under the playhead"))
        window._error.assert_not_called()

    def test_a_clicked_gap_closes_with_delete(self):
        window = self.window
        window._edit(lambda: command_layer.run(window.editor, "clip.move",
                                               {"clip_id": self.refs["v1b"], "start_ms": 12000}, source_name="ui"))
        self.settle()
        timeline = window.timeline
        x = round(timeline._x_for_time(11000))
        y = timeline.RULER_HEIGHT + timeline._track_index("v1") * timeline.TRACK_HEIGHT + timeline.TRACK_HEIGHT // 2
        QTest.mouseClick(timeline.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, y))
        self.settle()
        self.assertEqual(timeline.selected_gap, ("v1", 10000, 12000), "A click between the clips selects the gap")
        self.assertTrue(self.said("Gap selected"))
        steps = self.steps()
        self.press(Qt.Key.Key_Delete)
        self.assertEqual(self.clip("v1b").start_ms, 10000, "Delete closed it")
        self.assertEqual(self.clip("a1clip").start_ms, 0, "Other tracks stay")
        self.assertIsNone(timeline.selected_gap)
        self.assertEqual(self.steps(), steps + 1)
        self.select("v1a")
        self.assertIsNone(timeline.selected_gap, "Selecting a clip forgets a gap")

    def test_close_all_gaps(self):
        window = self.window
        window._edit(lambda: command_layer.run(window.editor, "clip.move",
                                               {"clip_id": self.refs["v1b"], "start_ms": 25000}, source_name="ui"))
        window.close_gaps_action.trigger()
        self.settle()
        self.assertEqual(self.clip("v1b").start_ms, 20000, "The stretch where every track was empty went")
        self.assertTrue(self.said("Closed gaps: 5.0 s removed."))
        before = clone_data(window.editor.project)
        window.close_gaps_action.trigger()
        self.settle()
        self.assertTrue(self.said("No gaps to close."))
        self.assertEqual(window.editor.project, before)

    def test_ripple_trim_to_in_out_asks_in_timecode(self):
        window = self.window
        self.select("v1a")
        action = next(action for menu in window.menuBar().actions() if menu.text() == "Editing Tools"
                      for action in menu.menu().actions() if action.text() == "Ripple Trim to In / Out...")

        def answer(dialog):
            for name, text in (("ripple_in", "1:00"), ("ripple_out", "8:00")):
                edit = dialog.findChild(TimecodeEdit, name)
                edit.selectAll()
                QTest.keyClicks(edit, text)
                QTest.keyClick(edit, Qt.Key.Key_Return)
            return QDialog.DialogCode.Accepted

        steps = self.steps()
        with patch.object(QDialog, "exec", answer):
            action.trigger()
        self.settle()
        v1a = self.clip("v1a")
        self.assertEqual((v1a.start_ms, v1a.in_ms, v1a.duration_ms), (0, 1000, 7000))
        self.assertEqual(self.clip("v1b").start_ms, 7000, "The next clip follows the new end")
        self.assertEqual(self.steps(), steps + 1)
        window._error.assert_not_called()

    # ----- row 3: panels open by themselves
    def test_selecting_a_clip_brings_properties_forward_only_from_behind_a_tab(self):
        window = self.window
        window.switch_workspace("Graphics")  # Text in front; Picture and Motion, Properties, Templates behind.
        self.settle()
        self.assertTrue(self.dock_in_front("text"))
        window.workspaces.dock("inspector").raise_()
        self.settle()
        self.assertTrue(self.dock_in_front("inspector"))
        self.select("v1a")
        self.assertFalse(self.dock_in_front("properties"), "Picture and Motion shows the clip already")
        window.workspaces.dock("templates").raise_()
        self.settle()
        self.select("v1b")
        self.assertTrue(self.dock_in_front("properties"), "Behind Templates: it comes to the front")
        self.assertEqual(window.dockWidgetArea(window.workspaces.dock("properties")).name, "RightDockWidgetArea",
                         "It is raised where it is docked, never moved")
        window.workspaces.dock("templates").raise_()
        self.settle()
        window.preferences = replace(window.preferences, auto_open_panels=False)
        self.select("v1a")
        self.assertFalse(self.dock_in_front("properties"), "Preferences > Open panels automatically is off")
        window.preferences = replace(window.preferences, auto_open_panels=True)
        window.workspaces.dock("properties").close()
        self.select("v1b")
        self.assertTrue(window.workspaces.dock("properties").isHidden(), "A closed panel stays closed")

    def test_a_title_opens_the_text_part(self):
        panel = self.window.properties_panel
        panel.sections["text"].set_open(False)
        self.select("title")
        self.assertTrue(panel.sections["text"].is_open(), "A title: its Text part opens")


if __name__ == "__main__":
    unittest.main()
