"""Offscreen interaction checks for the command-only timeline view."""

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from timeline_widget import TimelineWidget


class TimelineWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.fixture_dir = tempfile.TemporaryDirectory(prefix="cutroom_timeline_")
        source_path = Path(self.fixture_dir.name) / "clip.mp4"
        source_path.write_bytes(b"not decoded by the view")
        self.source = SimpleNamespace(
            id="source", name="clip.mp4", path=str(source_path), media_type="Video", duration_ms=10_000
        )
        self.tracks = [
            SimpleNamespace(id="v1", name="Video 1", kind="Video", locked=False, muted=False, hidden=False),
            SimpleNamespace(id="a1", name="Audio 1", kind="Audio", locked=False, muted=False, hidden=False),
        ]
        self.clip = SimpleNamespace(
            id="clip", source_id="source", track_id="v1", start_ms=1_000,
            in_ms=500, duration_ms=2_000, end_ms=3_000, out_ms=2_500,
        )
        self.project = SimpleNamespace(
            sources=[self.source], tracks=self.tracks, clips=[self.clip],
            duration_ms=3_000, fps=30,
            source=lambda _: self.source,
            track=lambda track_id: next(track for track in self.tracks if track.id == track_id),
        )
        self.widget = TimelineWidget()
        self.widget.resize(900, 300)
        self.widget.set_project(self.project)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.fixture_dir.cleanup()

    def _drag(self, start, end):
        viewport = self.widget.viewport()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        move = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(viewport, move)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)

    def test_paints_and_selects_without_changing_project(self):
        selected = []
        self.widget.selectionChanged.connect(selected.append)
        QTest.mouseClick(self.widget.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(292, 60))
        self.assertEqual(selected, ["clip"])
        self.assertEqual(self.widget.selected_clip_id, "clip")
        self.assertFalse(self.widget.grab().toImage().isNull())
        self.assertEqual((self.clip.start_ms, self.clip.in_ms, self.clip.duration_ms), (1_000, 500, 2_000))

    def test_blank_ruler_click_and_keyboard_seek(self):
        seeks = []
        self.widget.seekRequested.connect(seeks.append)
        QTest.mouseClick(self.widget.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(212, 12))
        self.assertEqual(seeks[-1], 1_000)
        self.widget.set_playhead(1_000)
        QTest.keyClick(self.widget, Qt.Key.Key_Right)
        self.assertEqual(seeks[-1], 1_033)
        QTest.keyClick(self.widget, Qt.Key.Key_Home)
        self.assertEqual(seeks[-1], 0)

    def test_drag_moves_once_and_keeps_model_unchanged(self):
        moves = []
        self.widget.moveRequested.connect(lambda *args: moves.append(args))
        self._drag(QPoint(292, 60), QPoint(372, 60))
        self.assertEqual(moves, [("clip", 2_000, "v1")])
        self.assertEqual(self.clip.start_ms, 1_000)

    def test_edge_drag_trims_source_range_once(self):
        trims = []
        self.widget.trimRequested.connect(lambda *args: trims.append(args))
        self._drag(QPoint(214, 60), QPoint(254, 60))
        self.assertEqual(trims, [("clip", 1_000, 2_500)])
        self.assertEqual(self.clip.in_ms, 500)
        self._drag(QPoint(370, 60), QPoint(410, 60))
        self.assertEqual(trims[-1], ("clip", 500, 3_000))

    def test_locked_track_prevents_edit_commands(self):
        self.tracks[0].locked = True
        self.widget.set_project(self.project)
        moves = []
        self.widget.moveRequested.connect(lambda *args: moves.append(args))
        self._drag(QPoint(292, 60), QPoint(372, 60))
        self.assertEqual(moves, [])

    def test_move_and_trim_snap_to_playhead_and_can_be_disabled(self):
        moves, trims = [], []
        self.widget.moveRequested.connect(lambda *args: moves.append(args))
        self.widget.trimRequested.connect(lambda *args: trims.append(args))
        self.widget.set_playhead(2_100)
        self._drag(QPoint(292, 60), QPoint(372, 60))
        self.assertEqual(moves[-1], ("clip", 2_100, "v1"))
        self.widget.set_snapping(False)
        self._drag(QPoint(292, 60), QPoint(372, 60))
        self.assertEqual(moves[-1], ("clip", 2_000, "v1"))
        self.widget.set_snapping(True)
        self.widget.set_playhead(1_600)
        self._drag(QPoint(214, 60), QPoint(254, 60))
        self.assertEqual(trims[-1], ("clip", 1_100, 2_500))

    def test_missing_source_placeholder_and_zoom_scrolling(self):
        Path(self.source.path).unlink()
        self.widget.set_project(self.project)
        self.assertIn(self.source.id, self.widget._missing_sources)
        self.widget.set_zoom(300)
        self.assertGreater(self.widget.horizontalScrollBar().maximum(), 0)
        self.assertFalse(self.widget.grab().toImage().isNull())
        self.widget.set_selected("clip")
        self.project.clips.clear()
        self.widget.set_project(self.project)
        self.assertEqual(self.widget.selected_clip_id, "")


if __name__ == "__main__":
    unittest.main()
