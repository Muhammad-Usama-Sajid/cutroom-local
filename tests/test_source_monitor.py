"""The Source monitor beside the Program monitor (UI_GAP_LIST row 8, source_monitor.py).

A Media Bin item double-clicked (list or pictures) opens in its own player in the Source panel; the Program monitor
keeps the sequence. While the panel has the keyboard, I / O mark the item's In / Out (Editor.set_source_range, one
undo step) and "," / "." insert / overwrite it; the Insert and Overwrite buttons use the window's three-point paths
(so an empty new timeline takes the first video's shape). A sound-only file shows its waveform, the timeline's
peaks reused. Dragging the picture carries the Media Bin's drag data, so the timeline's drop places the In to Out.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from media_bin_view import parse_source_ids
from project import Source
from source_monitor import EMPTY_TEXT, RangeStrip, SourceMonitor


def source(folder, source_id, name, kind, duration, video, audio, width=0, height=0, fps=0.0):
    path = Path(folder) / name
    path.write_bytes(b"")
    return Source(source_id, str(path), name, kind, duration, video, audio, width, height, fps)


class RangeStripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_times_and_the_loudest_peak_under_each_column(self):
        strip = RangeStrip()
        strip.resize(100, 40)
        strip.set_range(10_000, 2_000, 6_000)
        self.assertEqual((strip.time_at(0), strip.time_at(50), strip.time_at(500)), (0, 5_000, 10_000))
        self.assertEqual(strip.column_peaks(), [], "No peaks: no columns")
        strip.peaks = bytes([0, 10, 200, 5] * 250)  # 1000 peaks = 10 s at 100 a second: 10 peaks per column.
        columns = strip.column_peaks()
        self.assertEqual(len(columns), 100)
        self.assertEqual(set(columns), {200})
        strip.set_waveform(True)
        self.assertGreaterEqual(strip.minimumHeight(), 64, "A sound's strip takes the picture's place")
        strip.grab()  # Paints the waveform, the In / Out and the playhead from the tokens.
        strip.set_waveform(False)
        self.assertEqual(strip.maximumHeight(), RangeStrip.STRIP_HEIGHT)


class SourceMonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_source_monitor_")
        self.video = source(self.temporary.name, "s-video", "talk.mp4", "Video", 10_000, True, True, 1920, 1080, 25.0)
        self.monitor = SourceMonitor()
        self.ranges, self.inserts, self.overwrites = [], [], []
        self.monitor.rangeRequested.connect(lambda *args: self.ranges.append(args))
        self.monitor.insertRequested.connect(self.inserts.append)
        self.monitor.overwriteRequested.connect(self.overwrites.append)

    def tearDown(self):
        self.monitor.clear()
        self.monitor.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_marks_keep_the_in_before_the_out(self):
        monitor = self.monitor
        self.assertFalse(monitor.mark_in_button.isEnabled() or monitor.insert_button.isEnabled(), "Empty: no buttons")
        self.assertEqual(monitor.preview.title.text(), EMPTY_TEXT)
        monitor.open(self.video)
        self.assertTrue(monitor.mark_in_button.isEnabled() and monitor.insert_button.isEnabled())
        self.assertIn("Out 00:00:10:00", monitor.range_label.text())
        monitor.position_ms = lambda: 2_000
        monitor.mark_in()
        self.assertEqual(self.ranges[-1], ("s-video", 2_000, 0), "An In; the Out stays at the end")
        self.video.source_in_ms, self.video.source_out_ms = 2_000, 6_000
        monitor.show_range(self.video)
        self.assertIn("Duration 00:00:04:00", monitor.range_label.text())
        self.assertEqual((monitor.strip.in_ms, monitor.strip.out_ms), (2_000, 6_000))
        monitor.position_ms = lambda: 8_000
        monitor.mark_in()
        self.assertEqual(self.ranges[-1], ("s-video", 8_000, 0), "An In after the Out: the Out goes")
        monitor.position_ms = lambda: 1_000
        monitor.mark_out()
        self.assertEqual(self.ranges[-1], ("s-video", 0, 1_000), "An Out before the In: the In goes")
        monitor.position_ms = lambda: 10_000
        monitor.mark_out()
        self.assertEqual(self.ranges[-1], ("s-video", 2_000, 0), "An Out at the end is 'to the end'")
        monitor.clear_marks()
        self.assertEqual(self.ranges[-1], ("s-video", 0, 0))
        monitor.insert_button.click()
        monitor.overwrite_button.click()
        self.assertEqual((self.inserts, self.overwrites), (["s-video"], ["s-video"]))

    def test_keys_mark_and_place_while_the_panel_has_the_keyboard(self):
        monitor = self.monitor
        monitor.open(self.video)
        monitor.position_ms = lambda: 3_000
        for key in (Qt.Key.Key_I, Qt.Key.Key_O, Qt.Key.Key_Comma, Qt.Key.Key_Period):
            QTest.keyClick(monitor, key)
        self.assertEqual(self.ranges, [("s-video", 3_000, 0), ("s-video", 0, 3_000)])
        self.assertEqual((self.inserts, self.overwrites), (["s-video"], ["s-video"]))
        QTest.keyClick(monitor, Qt.Key.Key_I, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.ranges), 2, "Ctrl+I is not a mark")

    def test_dragging_the_picture_carries_the_media_bins_drag_data(self):
        monitor = self.monitor
        self.assertEqual(parse_source_ids(monitor.create_drag_mime()), [], "Nothing open: nothing to drag")
        monitor.open(self.video)
        self.assertEqual(parse_source_ids(monitor.create_drag_mime()), ["s-video"])
        viewport = monitor.preview.canvas.viewport()
        with patch.object(monitor, "start_drag") as start:
            for kind, point, buttons in ((QEvent.Type.MouseButtonPress, QPoint(10, 10), Qt.MouseButton.LeftButton),
                                         (QEvent.Type.MouseMove, QPoint(12, 11), Qt.MouseButton.LeftButton)):
                event = QMouseEvent(kind, QPointF(point), QPointF(point), Qt.MouseButton.LeftButton, buttons,
                                    Qt.KeyboardModifier.NoModifier)
                monitor.eventFilter(viewport, event)
            start.assert_not_called()  # Less than the drag distance.
            far = QPoint(10 + QApplication.startDragDistance() + 5, 10)
            monitor.eventFilter(viewport, QMouseEvent(QEvent.Type.MouseMove, QPointF(far), QPointF(far),
                                                      Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                                      Qt.KeyboardModifier.NoModifier))
            start.assert_called_once_with()

    def test_a_sound_only_file_shows_its_waveform_in_the_pictures_place(self):
        monitor = self.monitor
        voice = source(self.temporary.name, "s-voice", "voice.wav", "Audio", 4_000, False, True)
        monitor.open(voice)
        self.assertTrue(monitor.sound_only and monitor.strip.waveform)
        self.assertTrue(monitor.preview.canvas.isHidden(), "No picture area for a sound")
        self.assertTrue(monitor.strip.reading)
        monitor.set_peaks("someone-else", b"\x10" * 400)
        self.assertIsNone(monitor.strip.peaks, "Another file's peaks are ignored")
        monitor.set_peaks("s-voice", b"\x10" * 400)
        self.assertEqual(monitor.strip.peaks, b"\x10" * 400)
        monitor.open(self.video)
        self.assertFalse(monitor.preview.canvas.isHidden() or monitor.strip.waveform, "A video shows its picture")


class SourceMonitorWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_source_window_")
        folder = self.temporary.name
        self.window = window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
        window._error = Mock()
        window.resize(1400, 860)
        window.show()
        window.activateWindow()
        editor = window.editor
        self.phone = editor.add_source(source(folder, "src-phone", "phone.mp4", "Video", 20_000, True, True,
                                              1080, 1920, 25.0))
        self.voice = editor.add_source(source(folder, "src-voice", "voice.wav", "Audio", 8_000, False, True))
        editor.mark_saved()
        window._refresh()
        self.app.processEvents()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def select(self, source_id):
        table = self.window.media_table
        row = next(row for row in range(table.rowCount()) if table.item(row, 0).data(0x0100) == source_id)
        table.clearSelection()
        table.selectRow(row)
        return table.item(row, 0)

    def test_the_source_panel_sits_beside_the_program_monitor_in_editing(self):
        window = self.window
        dock = window.workspaces.dock("source")
        self.assertFalse(dock.isHidden())
        self.assertEqual(window.dockWidgetArea(dock), Qt.DockWidgetArea.LeftDockWidgetArea)
        self.assertNotIn(dock, window.tabifiedDockWidgets(window.workspaces.dock("project")),
                         "Beside the Media Bin, not a tab behind it")
        self.assertGreater(dock.geometry().left(), window.workspaces.dock("project").geometry().left())
        self.assertLess(dock.geometry().right(), window.monitor_panel.geometry().left() + 8, "Left of the Program")
        self.assertIn("Source", [action.text() for action in window.window_menu.actions()])

    def test_a_double_click_opens_the_item_and_i_o_mark_it_in_one_undo_step(self):
        window = self.window
        item = self.select(self.phone)
        self.assertEqual(window.source_monitor.source_id, "", "A click only selects")
        mode = window._mode
        window.media_table.itemDoubleClicked.emit(item)
        self.app.processEvents()
        monitor = window.source_monitor
        self.assertEqual(monitor.source_id, self.phone)
        self.assertEqual(window.editor.project.clips, [], "A double-click no longer adds to the timeline")
        self.assertEqual(window._mode, mode, "The Program monitor keeps the sequence")
        self.assertNotIn("phone", window.preview.title.text())
        self.assertTrue(monitor.has_keyboard(), "The panel gets the keyboard, so I / O work at once")
        depth = len(window.editor._undo)
        marks = (window.editor.project.timeline_in_ms, window.editor.project.timeline_out_ms)
        monitor.position_ms = lambda: 4_000
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_I)
        monitor.position_ms = lambda: 9_000
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_O)
        self.app.processEvents()
        phone = window.editor.project.source(self.phone)
        self.assertEqual((phone.source_in_ms, phone.source_out_ms), (4_000, 9_000))
        self.assertEqual(len(window.editor._undo), depth + 2, "One undo step per mark")
        self.assertEqual((window.editor.project.timeline_in_ms, window.editor.project.timeline_out_ms), marks,
                         "The timeline's own I / O did not run")
        self.assertEqual((monitor.in_ms, monitor.out_ms), (4_000, 9_000), "The panel shows the project's marks")
        self.assertEqual(window.source_out_spin.value(), 9.0, "The typed fields follow")
        window.editor.undo()
        window._refresh()
        self.assertEqual((monitor.in_ms, monitor.out_ms), (4_000, 0), "Undo: the marks follow")
        window._error.assert_not_called()

    def test_insert_places_the_in_to_out_and_gives_an_empty_timeline_its_shape(self):
        window = self.window
        window._edit(lambda: window.editor.set_source_range(self.phone, 2_000, 5_000))
        window.media_browser.grid_button.click()  # The pictures view's double-click opens it too.
        self.select(self.phone)
        window.media_browser.activated.emit()
        self.assertEqual(window.source_monitor.source_id, self.phone)
        self.select(self.voice)  # The bin's selection moves on; the Source monitor's item is what goes in.
        window.track_combo.setCurrentIndex(window.track_combo.findData("v1"))
        window.source_monitor.insert_button.click()
        clips = window.editor.project.clips
        self.assertEqual([(c.source_id, c.in_ms, c.duration_ms) for c in clips], [(self.phone, 2_000, 3_000)])
        project = window.editor.project
        self.assertEqual((project.width, project.height), (1080, 1920), "The first video's shape, as before")
        window._playhead_ms = 1_000
        window.source_monitor.overwrite_button.click()
        self.assertEqual(len(window.editor.project.clips), 2, "Overwrite over the first clip's second half")
        window._error.assert_not_called()

    def test_dropping_the_source_drag_on_the_timeline_places_the_in_to_out(self):
        window = self.window
        window._edit(lambda: window.editor.set_source_range(self.phone, 1_000, 4_000))
        window.media_table.itemDoubleClicked.emit(self.select(self.phone))
        mime = window.source_monitor.create_drag_mime()
        timeline = window.timeline
        y = next(y for y in range(timeline.RULER_HEIGHT, timeline.viewport().height())
                 if (track := timeline._track_at(y)) is not None and track.id == "v1")
        point = QPoint(round(timeline._x_for_time(0)) + 2, y + 10)
        viewport = timeline.viewport()
        for event in (QDragEnterEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                      Qt.KeyboardModifier.NoModifier),
                      QDragMoveEvent(point, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                     Qt.KeyboardModifier.NoModifier),
                      QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                 Qt.KeyboardModifier.NoModifier)):
            QApplication.sendEvent(viewport, event)
        self.app.processEvents()
        clips = window.editor.project.clips
        self.assertEqual([(c.source_id, c.track_id, c.in_ms, c.duration_ms) for c in clips],
                         [(self.phone, "v1", 1_000, 3_000)])

    def test_a_sound_file_shows_the_timelines_waveform_or_reads_it_once(self):
        window = self.window
        monitor = window.source_monitor
        with patch("waveforms.load_or_compute", return_value=b"\x40" * 800) as compute:
            window.media_table.itemDoubleClicked.emit(self.select(self.voice))
            self.assertTrue(monitor.sound_only)
            for _ in range(200):
                if monitor.strip.peaks:
                    break
                QTest.qWait(10)
        compute.assert_called_once()
        self.assertEqual(monitor.strip.peaks, b"\x40" * 800)
        self.assertEqual(window.timeline.waveforms.get(self.voice), b"\x40" * 800, "The timeline has them too")
        monitor.clear()
        with patch("waveforms.load_or_compute") as again:
            window.media_table.itemDoubleClicked.emit(self.select(self.voice))
            self.assertEqual(monitor.strip.peaks, b"\x40" * 800, "Reused at once")
        again.assert_not_called()
        window.track_combo.setCurrentIndex(window.track_combo.findData("v1"))
        monitor.insert_button.click()
        self.assertEqual([c.track_id for c in window.editor.project.clips], ["a1"], "A sound goes to a sound track")

    def test_space_plays_the_monitor_that_has_the_keyboard(self):
        window = self.window
        window.media_table.itemDoubleClicked.emit(self.select(self.phone))
        with patch.object(window.source_monitor, "toggle_play") as source_play, \
                patch.object(window, "toggle_timeline_play") as timeline_play:
            window.source_monitor.setFocus()
            window._play_pause_focused()
            source_play.assert_called_once_with()
            timeline_play.assert_not_called()
            window.timeline.setFocus()
            window._play_pause_focused()
            timeline_play.assert_called_once_with()

    def test_a_new_project_empties_the_source_monitor(self):
        window = self.window
        window.media_table.itemDoubleClicked.emit(self.select(self.phone))
        window.editor.mark_saved()
        window.new_project()
        self.assertEqual(window.source_monitor.source_id, "")


if __name__ == "__main__":
    unittest.main()
