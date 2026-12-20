"""UI_GAP_LIST row 13: Track Select (A), Ripple Edit (B), Rolling Edit (N), Hand (H) and Zoom (Z).

In the real window on the basic fixture (v1a 0-10 s and v1b 10-20 s on V1, music on A1, a title on V2):
Track Select picks a clip and everything after it (Shift: on every track); a Ripple Edit drag on an edge moves the
clips after it; a Rolling Edit drag moves the cut between two clips and keeps the total; Hand drags the view; Zoom
clicks zoom in and Alt+click out. Each tool has its button, its key and one undo per edit.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeySequence, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from command_fixtures import basic
from main_window import MainWindow


class ToolsStripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_tools_")
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor, self.refs = basic()
        self.window._replace_project(editor.project, saved=True)
        self.app.processEvents()
        self.timeline = self.window.timeline
        self.timeline._missing_sources = set()
        self.timeline.set_zoom(40.0)
        self.timeline.horizontalScrollBar().setValue(0)
        self.app.processEvents()
        self.viewport = self.timeline.viewport()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def clip(self, key):
        return self.window.editor.project.clip(self.refs[key])

    def point(self, time_ms, track_key):
        rect = self.timeline._clip_rect(self.clip(track_key))
        return QPoint(round(self.timeline._x_for_time(time_ms)), round(rect.center().y()))

    def drag(self, start, end, modifiers=Qt.KeyboardModifier.NoModifier):
        QTest.mousePress(self.viewport, Qt.MouseButton.LeftButton, modifiers, start)
        for step in (0.5, 1.0):
            at = QPointF(start.x() + (end.x() - start.x()) * step, start.y() + (end.y() - start.y()) * step)
            QApplication.sendEvent(self.viewport, QMouseEvent(QEvent.Type.MouseMove, at,
                                                              QPointF(self.viewport.mapToGlobal(at.toPoint())),
                                                              Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                                              modifiers))
        QTest.mouseRelease(self.viewport, Qt.MouseButton.LeftButton, modifiers, end)
        self.app.processEvents()

    def test_each_tool_has_a_button_and_a_key(self):
        keys = {action.text(): action.shortcut() for action in self.window.findChildren(type(self.window.open_action))}
        for title, key in (("Track Select Tool", "A"), ("Ripple Edit Tool", "B"), ("Rolling Edit Tool", "N"),
                           ("Hand Tool", "H"), ("Zoom Tool", "Z")):
            self.assertEqual(keys.get(title), QKeySequence(key), title)
        self.window.tool_buttons["hand"].click()
        self.assertEqual(self.timeline.tool, "hand")
        self.assertTrue(self.window.tool_buttons["hand"].isChecked())
        self.timeline.set_tool("select")
        self.assertFalse(self.window.tool_buttons["hand"].isChecked())
        self.assertTrue(self.window.select_button.isChecked())

    def test_track_select_takes_a_clip_and_everything_after_it(self):
        self.timeline.set_tool("track_select")
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=self.point(5000, "v1a"))
        self.assertEqual(self.timeline.selected_ids, [self.refs["v1a"], self.refs["v1b"]])
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                         self.point(12000, "v1b"))
        self.assertEqual(set(self.timeline.selected_ids), {self.refs["v1b"], self.refs["a1clip"]},
                         "Shift: every track; the title ends before 12 s")

    def test_a_ripple_edit_moves_the_clips_after_the_edge(self):
        self.timeline.set_tool("ripple")
        depth = len(self.window.editor._undo)
        edge = self.timeline._clip_rect(self.clip("v1a"))
        start = QPoint(round(edge.right()) - 2, round(edge.center().y()))
        self.drag(start, QPoint(start.x() - 80, start.y()))   # 2 s at 40 px/s
        self.assertEqual(self.clip("v1a").duration_ms, 8000)
        self.assertEqual(self.clip("v1b").start_ms, 8000, "The next clip moved to close the space")
        self.assertEqual(len(self.window.editor._undo), depth + 1, "One undo")
        self.window._error.assert_not_called()

    def test_a_rolling_edit_moves_the_cut_and_keeps_the_total(self):
        self.timeline.set_tool("roll")
        edge = self.timeline._clip_rect(self.clip("v1a"))
        start = QPoint(round(edge.right()) - 2, round(edge.center().y()))
        before_end = self.clip("v1b").end_ms
        self.drag(start, QPoint(start.x() - 40, start.y()))   # 1 s earlier
        self.assertEqual((self.clip("v1a").duration_ms, self.clip("v1b").start_ms), (9000, 9000))
        self.assertEqual(self.clip("v1b").in_ms, 19000, "The second clip shows 1 s more of its media")
        self.assertEqual(self.clip("v1b").end_ms, before_end, "The total stays the same")
        self.window._error.assert_not_called()

    def test_hand_drags_the_view_and_zoom_clicks(self):
        self.timeline.set_zoom(200.0)
        self.app.processEvents()
        bar = self.timeline.horizontalScrollBar()
        bar.setValue(400)
        self.timeline.set_tool("hand")
        start = QPoint(600, 100)
        self.drag(start, QPoint(500, 100))
        self.assertEqual(bar.value(), 500, "Dragging left by 100 px shows what lies to the right")
        self.assertEqual(len(self.window.editor._undo), 0, "The hand changes nothing in the project")
        self.timeline.set_tool("zoom")
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, pos=QPoint(500, 100))
        self.assertAlmostEqual(self.timeline.zoom(), 300.0, delta=0.01, msg="Doubled, held at the most")
        QTest.mouseClick(self.viewport, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier, QPoint(500, 100))
        self.assertAlmostEqual(self.timeline.zoom(), 150.0, delta=0.01)


if __name__ == "__main__":
    unittest.main()
