"""Step 16 batch 2, wave 1 in the window (docs/STEP16_BATCH2.md sections 1, 2, 4 and 7).

The Captions and Text panels are docked where the contract puts them and run their commands as one undo step each.
The track headers drive the window: the target tab follows the target track, a renamed track goes through the
window's dialog, the Master row sets the sequence's master volume, and row heights are kept per sequence. A caption
selected or double-clicked opens the Captions panel on its row, and a caption's play button plays that line and
stops at its end. The Type tool turns words typed on the monitor into a title at the playhead, on a free picture
track, lasting Preferences > Default title length - one undo.
"""

from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import command_layer
from command_fixtures import basic
from main_window import MainWindow
import timecode


class Batch2WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_batch2_window_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor, self.refs = basic()
        self.window._replace_project(editor.project, saved=True)
        self.settle()
        self.messages = []
        self.window.statusBar().messageChanged.connect(self.messages.append)

    def tearDown(self):
        timecode.set_time_display("timecode")
        window = self.window
        QTest.keyRelease(window.timeline, Qt.Key.Key_Shift)  # No modifier left held for later tests.
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def settle(self):
        for _round in range(3):
            self.app.processEvents()

    def steps(self):
        return len(self.window.editor.history()[0])

    def in_front(self, key):
        dock = self.window.workspaces.dock(key)
        return not dock.isHidden() and not dock.visibleRegion().isEmpty()

    def add_caption(self, at_ms):
        """A caption through the Captions panel's + (the window runs captions.add); returns its clip id."""
        window = self.window
        before = {clip.id for clip in window.editor.project.clips}
        window.captions_panel.commandRequested.emit("captions.add", {"at_ms": at_ms})
        self.settle()
        added = [clip.id for clip in window.editor.project.clips if clip.id not in before]
        self.assertEqual(len(added), 1, "One caption added")
        return added[0]

    # ----- the panels' places
    def test_the_captions_and_text_panels_are_docked_where_the_workspaces_need_them(self):
        window = self.window
        self.assertEqual(window.dockWidgetArea(window.workspaces.dock("text")).name, "RightDockWidgetArea")
        self.assertIn(window.workspaces.dock("text"), window.tabifiedDockWidgets(window.workspaces.dock("properties")),
                      "Editing: Text is a tab beside Properties")
        window.switch_workspace("Graphics")
        self.settle()
        self.assertTrue(self.in_front("text"), "Graphics: the Text panel in front")
        window.switch_workspace("Captions")
        self.settle()
        self.assertTrue(self.in_front("captions"), "Captions: the Captions panel in front")
        commands = {action.property("cutroom_command") for action in window.window_menu.actions()}
        self.assertTrue({"panel_captions", "panel_text"} <= commands, "Window > Captions and Window > Text")
        self.assertTrue(window.lock_box.isHidden() and window.track_gain_spin.isHidden()
                        and window.track_combo.isHidden(), "The headers replace the toolbar's ticks and boxes")

    # ----- the track headers
    def test_the_track_headers_drive_the_target_rename_and_master_volume(self):
        window = self.window
        window._choose_target_track("v2")
        self.settle()
        self.assertEqual(window.timeline.target_track, "v2", "The header's target tab follows the target track")
        window.timeline.trackChosen.emit("a1")  # A click on A1's tab.
        self.settle()
        self.assertEqual((window.track_combo.currentData(), window.timeline.target_track), ("a1", "a1"))
        with patch("main_window.QInputDialog.getText", return_value=("Talk", True)):
            window.timeline.renameRequested.emit("v1")
            QTest.qWait(20)
            self.settle()
        self.assertEqual(window.editor.project.track("v1").name, "Talk", "A double-clicked name renames the track")
        steps = self.steps()
        window.timeline.masterGainRequested.emit(-6.0)
        self.settle()
        self.assertEqual(window.editor.project.master_gain_db, -6.0)
        self.assertEqual(window.timeline.master_gain(), -6.0, "The Master row shows the project's value")
        self.assertEqual(self.steps(), steps + 1)
        window.undo_action.trigger()
        self.settle()
        self.assertEqual((window.editor.project.master_gain_db, window.timeline.master_gain()), (0.0, 0.0))

    def test_row_heights_are_kept_per_sequence(self):
        window = self.window
        window.timeline.set_track_height("v1", 120)
        first = window.editor.project.sequence_name
        window._edit(lambda: window.editor.add_sequence("Short", width=1080, height=1920, fps=30))
        self.settle()
        self.assertNotEqual(window.editor.project.sequence_name, first)
        self.assertNotEqual(window.timeline.track_heights().get("v1"), 120, "Another sequence: its own heights")
        window._switch_sequence(first)
        self.settle()
        self.assertEqual(window.timeline.track_heights()["v1"], 120, "Back: the heights the owner set")

    # ----- the Captions panel
    def test_captions_are_added_selected_and_played_line_by_line(self):
        window = self.window
        window.switch_workspace("Captions")
        self.settle()
        steps = self.steps()
        first = self.add_caption(1000)
        self.assertEqual(self.steps(), steps + 1, "One undo step")
        self.assertTrue(any(track.name.startswith("Captions") for track in window.editor.project.tracks))
        self.assertEqual([row.clip_id for row in window.captions_panel.rows()], [first], "The panel lists it")
        window.switch_workspace("Editing")
        self.settle()
        window._clip_double_clicked(first)
        self.settle()
        self.assertTrue(self.in_front("captions"), "A double-clicked caption shows the Captions panel")
        self.assertEqual(window.captions_panel.current_caption(), first, "on its row")
        clip = window.editor.project.clip(first)
        with patch.object(window, "_start_live_playback") as start:
            window.play_range(clip.start_ms, clip.end_ms)
            start.assert_called_once_with()
            self.assertEqual(window._playhead_ms, clip.start_ms)
            window.live_playback.playing = True
            with patch.object(window.live_playback, "pause") as pause:
                window._live_playback_frame(QImage(8, 8, QImage.Format.Format_RGB32), clip.end_ms + 20)
                pause.assert_called_once()
            window.live_playback.playing = False
        self.assertEqual(window._playhead_ms, clip.end_ms, "The line's play stops at its end")
        with patch.object(window, "export_sidecar") as sidecar:
            window.captions_panel.exportRequested.emit("srt")
        sidecar.assert_called_once_with("srt")

    def test_selecting_a_caption_brings_its_panel_and_row_forward(self):
        window = self.window
        caption = self.add_caption(6000)
        later = self.add_caption(9000)
        window.switch_workspace("Captions")
        window.workspaces.dock("properties").raise_()  # The Captions panel behind another tab.
        self.settle()
        self.assertFalse(self.in_front("captions"))
        window.timeline.set_selected(caption)
        self.settle()
        self.assertTrue(self.in_front("captions"), "A selected caption brings the Captions panel forward")
        self.assertEqual(window.captions_panel.current_caption(), caption, "on its row")
        window.timeline.set_selected(later)
        self.settle()
        self.assertEqual(window.captions_panel.current_caption(), later)
        window.switch_workspace("Editing")  # The Captions panel is not docked here: nothing moves.
        self.settle()
        window.timeline.set_selected(caption)
        self.settle()
        self.assertTrue(window.workspaces.dock("captions").isHidden(), "A panel not docked here stays closed")

    # ----- the Text panel and the Type tool
    def test_a_selected_title_opens_the_text_panel_and_its_change_is_one_step(self):
        window = self.window
        self.assertTrue(self.in_front("properties"))
        window.timeline.set_selection([self.refs["title"]], self.refs["title"])
        self.settle()
        self.assertTrue(self.in_front("text"), "A title brings the Text panel forward")
        graphic = window.editor.project.source(window.editor.project.clip(self.refs["title"]).source_id).graphic
        steps = self.steps()
        window.text_panel.commandRequested.emit("graphic.update", {"clip_id": self.refs["title"],
                                                                  "graphic": replace(graphic, font_size=96)})
        self.settle()
        source = window.editor.project.source(window.editor.project.clip(self.refs["title"]).source_id)
        self.assertEqual(source.graphic.font_size, 96)
        self.assertEqual(self.steps(), steps + 1)

    def test_the_type_tool_puts_a_title_at_the_playhead_on_a_free_picture_track(self):
        window = self.window
        window.preferences = replace(window.preferences, default_title_ms=3000)
        window._choose_target_track("v1")
        window.activateWindow()
        window.timeline.setFocus()
        self.settle()
        QTest.keyClick(window.timeline, Qt.Key.Key_T)
        self.settle()
        self.assertTrue(window.type_button.isChecked() and window.canvas_tools.type_mode, "T picks the Type tool")
        window._seek_timeline(8000)  # V2 holds the title from 0 to 5 s: free at 8 s.
        self.settle()
        tracks, steps = len(window.editor.project.tracks), self.steps()
        window.canvas_tools.typeRequested.emit("Hello", 200.0, 300.0)
        self.settle()
        clip = window.editor.project.clip(window.timeline.selected_clip_id)
        source = window.editor.project.source(clip.source_id)
        self.assertEqual((source.graphic.text, clip.track_id, clip.start_ms, clip.duration_ms),
                         ("Hello", "v2", 8000, 3000))
        self.assertEqual((round(source.graphic.x), round(source.graphic.y)), (200, 300), "Where the owner clicked")
        self.assertEqual((len(window.editor.project.tracks), self.steps()), (tracks, steps + 1))
        window._seek_timeline(2000)  # V2 is taken at 2 s: a new picture track.
        self.settle()
        window.canvas_tools.typeRequested.emit("Second", 50.0, 60.0)
        self.settle()
        self.assertEqual(len(window.editor.project.tracks), tracks + 1)
        self.assertEqual(self.steps(), steps + 2, "The new track and the title: one step")
        window.undo_action.trigger()
        self.settle()
        self.assertEqual(len(window.editor.project.tracks), tracks, "One undo takes both back")
        before = window.editor.history()
        window.canvas_tools.typeRequested.emit("", 50.0, 60.0)
        self.settle()
        self.assertEqual(window.editor.history(), before, "Nothing typed: nothing added")
        QTest.keyClick(window.timeline, Qt.Key.Key_V)
        self.settle()
        self.assertFalse(window.canvas_tools.type_mode, "V ends the Type tool")
        window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
