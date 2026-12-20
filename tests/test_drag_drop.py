"""App-level Qt drag/drop checks; physical Explorer dragging remains manual."""

import hashlib
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTableWidgetItem

from media_bin_view import MEDIA_SOURCE_MIME, MediaBinTable, parse_source_ids, source_ids_mime
from project import Editor, Source
from timeline_widget import TimelineWidget


class DragDropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_drag_")
        self.root = Path(self.temporary.name)
        self.paths = [self.root / "clip one.mp4", self.root / "b-roll.mov", self.root / "voice.wav"]
        for index, path in enumerate(self.paths):
            path.write_bytes(f"read-only view fixture {index}".encode())
        self.editor = Editor()
        self.video = Source("video", str(self.paths[0]), self.paths[0].name, "Video", 6000, True, True, 320, 180, 30)
        self.picture = Source("picture", str(self.paths[1]), self.paths[1].name, "Video", 4000, True, False, 320, 180, 30)
        self.audio = Source("audio", str(self.paths[2]), self.paths[2].name, "Audio", 4000, False, True)
        for source in (self.video, self.picture, self.audio):
            self.editor.add_source(source)
        self.clip_id = self.editor.add_clip("video", "v1", start_ms=1000, in_ms=500, duration_ms=2000)
        self.editor.reset(self.editor.project)
        self.timeline = TimelineWidget()
        self.timeline.resize(1000, 380)
        self.timeline.set_project(self.editor.project)
        self.timeline.show()
        self.bin = MediaBinTable(0, 2)
        self.bin.resize(500, 300)
        self.bin.show()
        self.app.processEvents()

    def tearDown(self):
        for widget in (self.bin, self.timeline):
            widget.close()
            widget.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def drop(self, widget, mime, point):
        viewport = widget.viewport()
        enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, enter)
        move = QDragMoveEvent(point, Qt.DropAction.CopyAction, mime,
                             Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, move)
        event = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
        self.app.processEvents()
        return enter, move, event

    def track_point(self, time_ms, track_id):
        index = next(index for index, track in enumerate(self.editor.project.tracks) if track.id == track_id)
        return QPoint(round(self.timeline._x_for_time(time_ms)),
                      self.timeline.RULER_HEIGHT + index * self.timeline.TRACK_HEIGHT + 30)

    def mouse_move(self, point):
        viewport = self.timeline.viewport()
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(viewport.mapToGlobal(point)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, event)
        self.app.processEvents()

    def test_explorer_local_urls_import_once_without_modifying_files_or_rows(self):
        received = []
        self.bin.filesDropped.connect(received.append)
        before = {path: hashlib.sha256(path.read_bytes()).digest() for path in self.paths}
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in self.paths])
        enter, move, drop = self.drop(self.bin, mime, QPoint(50, 50))
        self.assertTrue(enter.isAccepted())
        self.assertTrue(move.isAccepted())
        self.assertTrue(drop.isAccepted())
        self.assertEqual([[Path(path) for path in batch] for batch in received], [self.paths])
        self.assertEqual(self.bin.rowCount(), 0, "The importer/controller owns rows; drops never insert or reorder table rows.")
        self.assertEqual(before, {path: hashlib.sha256(path.read_bytes()).digest() for path in self.paths})
        remote = QMimeData()
        remote.setUrls([QUrl("https://example.invalid/video.mp4")])
        _, _, rejected = self.drop(self.bin, remote, QPoint(50, 50))
        self.assertFalse(rejected.isAccepted())
        self.assertEqual(len(received), 1)

    def test_media_drag_contains_ordered_ids_and_never_reorders_bin(self):
        self.bin.setRowCount(3)
        for row, source in enumerate((self.video, self.picture, self.audio)):
            item = QTableWidgetItem(source.name)
            item.setData(Qt.ItemDataRole.UserRole, source.id)
            self.bin.setItem(row, 0, item)
        self.bin.selectAll()
        self.assertEqual(parse_source_ids(self.bin.create_drag_mime()), ["video", "picture", "audio"])
        self.assertEqual(self.bin.editTriggers(), MediaBinTable.EditTrigger.NoEditTriggers)
        received = []
        self.bin.filesDropped.connect(received.append)
        _, _, event = self.drop(self.bin, self.bin.create_drag_mime(), QPoint(40, 40))
        self.assertFalse(event.isAccepted())
        self.assertEqual(received, [])
        self.assertEqual([self.bin.item(row, 0).text() for row in range(3)], [source.name for source in (self.video, self.picture, self.audio)])

    def test_batch_timeline_drop_has_snapped_ghost_then_one_command(self):
        requests, messages = [], []
        self.timeline.sourcesDropRequested.connect(lambda *args: requests.append(args))
        self.timeline.statusMessage.connect(messages.append)
        mime = source_ids_mime(["video", "picture"])
        point = self.track_point(2900, "v2")
        enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.timeline.viewport(), enter)
        self.assertTrue(enter.isAccepted())
        self.assertTrue(self.timeline._drop.valid)
        self.assertEqual(self.timeline._drop.start_ms, 3000)
        self.assertEqual(self.timeline._snap_guide, 3000)
        self.assertEqual(requests, [], "Showing a ghost must not apply an edit.")
        self.assertEqual(len(self.editor.project.clips), 1)
        self.assertFalse(self.timeline.grab().isNull())
        event = QDropEvent(QPointF(point), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.timeline.viewport(), event)
        self.assertTrue(event.isAccepted())
        self.assertEqual(requests, [(["video", "picture"], 3000, "v2")])
        self.assertTrue(any("Snapped" in message and "V2" in message for message in messages))
        self.assertIsNone(self.timeline._drop)

    def test_invalid_locked_incompatible_overlap_and_foreign_drops_do_not_edit(self):
        requests, messages = [], []
        self.timeline.sourcesDropRequested.connect(lambda *args: requests.append(args))
        self.timeline.statusMessage.connect(messages.append)
        before = self.editor.project.to_dict()
        _, _, overlap = self.drop(self.timeline, source_ids_mime(["picture"]), self.track_point(1500, "v1"))
        self.assertFalse(overlap.isAccepted())
        self.assertIn("overlaps", messages[-1])
        _, _, incompatible = self.drop(self.timeline, source_ids_mime(["audio"]), self.track_point(1000, "v2"))
        self.assertFalse(incompatible.isAccepted())
        self.assertIn("not compatible", messages[-1])
        self.editor.set_track_state("v2", locked=True)
        self.timeline.set_project(self.editor.project)
        locked_state = self.editor.project.to_dict()
        _, move, locked = self.drop(self.timeline, source_ids_mime(["picture"]), self.track_point(1000, "v2"))
        self.assertFalse(move.isAccepted())
        self.assertFalse(locked.isAccepted())
        self.assertIn("locked", messages[-1])
        _, _, foreign = self.drop(self.timeline, source_ids_mime(["other-project-source"]), self.track_point(1000, "v1"))
        self.assertFalse(foreign.isAccepted())
        self.assertEqual(requests, [])
        self.assertEqual(self.editor.project.to_dict(), locked_state)
        self.assertNotEqual(before, locked_state)  # Only the explicit lock command changed data.

    def test_move_across_tracks_and_edge_trim_each_commit_once_and_undo(self):
        moves, trims = [], []
        def move(clip_id, start, track_id):
            moves.append((clip_id, start, track_id))
            self.editor.move_clip(clip_id, start, track_id)
            self.timeline.set_project(self.editor.project)
        def trim(clip_id, source_in, source_out):
            trims.append((clip_id, source_in, source_out))
            self.editor.trim_clip(clip_id, source_in, source_out, keep_end=True)
            self.timeline.set_project(self.editor.project)
        self.timeline.moveRequested.connect(move)
        self.timeline.trimRequested.connect(trim)
        baseline = self.editor.project.to_dict()
        start, end = self.track_point(2000, "v1"), self.track_point(3000, "v2")
        QTest.mousePress(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=start)
        self.mouse_move(end)
        self.assertEqual(self.editor.project.to_dict(), baseline)
        self.assertTrue(self.timeline._drag.valid)
        QTest.mouseRelease(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(moves, [(self.clip_id, 2000, "v2")])
        self.editor.undo()
        self.timeline.set_project(self.editor.project)
        self.assertEqual(self.editor.project.to_dict(), baseline)
        self.assertFalse(self.editor.can_undo)
        left = self.track_point(1000, "v1")
        left.setX(left.x() + 2)
        end = QPoint(left.x() + 40, left.y())
        QTest.mousePress(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=left)
        self.mouse_move(end)
        QTest.mouseRelease(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(len(trims), 1)
        self.assertEqual(self.editor.project.clip(self.clip_id).in_ms, 1000)
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), baseline)
        self.assertFalse(self.editor.can_undo)

    def test_playhead_drags_from_ruler_line_and_empty_area_without_editing(self):
        """Owner report: clicking moved the playhead but dragging it did nothing."""
        seeks, moves = [], []
        self.timeline.seekRequested.connect(seeks.append)
        self.timeline.moveRequested.connect(lambda *args: moves.append(args))
        baseline = self.editor.project.to_dict()
        viewport = self.timeline.viewport()
        x = lambda ms: round(self.timeline._x_for_time(ms))
        # 1. Drag in the ruler, across the clip's time span: seeks follow the pointer.
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=QPoint(x(500), 10))
        for ms in (1000, 1500, 2500):
            self.mouse_move(QPoint(x(ms), 10))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=QPoint(x(2500), 10))
        self.assertEqual(seeks[0], 500)
        self.assertEqual(seeks[-1], 2500)
        self.assertGreaterEqual(len(seeks), 4)
        self.assertEqual(self.timeline._playhead, 2500)
        # 2. Grab the playhead LINE where it crosses the clip: scrub, not a clip move.
        self.timeline.set_playhead(2000)
        seeks.clear()
        on_clip = self.track_point(2000, "v1")
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=on_clip)
        self.assertIsNone(self.timeline._drag)
        self.mouse_move(QPoint(x(2600), on_clip.y()))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=QPoint(x(2600), on_clip.y()))
        self.assertEqual(seeks[-1], 2600)
        # 3. Empty track area: a plain click seeks there (clamped to the sequence end);
        #    a drag draws a selection marquee and never moves the playhead.
        seeks.clear()
        empty = self.track_point(400, "v2")
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=empty)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(x(9000), empty.y()))
        self.assertEqual(seeks, [400, self.editor.project.duration_ms])
        seeks.clear()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=empty)
        self.mouse_move(QPoint(x(2800), empty.y()))
        self.assertTrue(self.timeline._marquee and self.timeline._marquee["active"])
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=QPoint(x(2800), empty.y()))
        self.assertEqual(seeks, [], "A marquee drag never moves the playhead")
        self.assertEqual(moves, [])
        self.assertEqual(self.editor.project.to_dict(), baseline, "Scrubbing never edits")
        # 4. A clip's trim handle sitting on the playhead still trims (trim-to-playhead stays possible).
        self.timeline.set_playhead(1000)
        trims = []
        self.timeline.trimRequested.connect(lambda *args: trims.append(args))
        edge = self.track_point(1000, "v1")
        edge.setX(edge.x() + 2)
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=edge)
        self.assertIsNotNone(self.timeline._drag)
        self.mouse_move(QPoint(edge.x() + 40, edge.y()))
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=QPoint(edge.x() + 40, edge.y()))
        self.assertEqual(len(trims), 1)

    def test_escape_and_leave_cancel_without_commands_or_data_changes(self):
        moves, requests, finished = [], [], []
        self.timeline.moveRequested.connect(lambda *args: moves.append(args))
        self.timeline.sourcesDropRequested.connect(lambda *args: requests.append(args))
        self.timeline.interactionFinished.connect(lambda: finished.append(True))
        baseline = self.editor.project.to_dict()
        start, end = self.track_point(2000, "v1"), self.track_point(4000, "v2")
        QTest.mousePress(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=start)
        self.mouse_move(end)
        QTest.keyClick(self.timeline, Qt.Key.Key_Escape)
        QTest.mouseRelease(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.assertEqual(moves, [])
        mime = source_ids_mime(["picture"])
        point = self.track_point(1000, "v2")
        enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.timeline.viewport(), enter)
        self.assertIsNotNone(self.timeline._drop)
        QApplication.sendEvent(self.timeline.viewport(), QDragLeaveEvent())
        self.assertIsNone(self.timeline._drop)
        self.assertIsNone(self.timeline._snap_guide)
        self.assertEqual(requests, [])
        self.assertEqual(self.editor.project.to_dict(), baseline)
        self.assertGreaterEqual(len(finished), 2)

    def test_source_selection_ranges_and_malformed_payloads_are_respected(self):
        self.editor.set_source_range("picture", 250, 1250)
        self.timeline.set_project(self.editor.project)
        requests = []
        self.timeline.sourcesDropRequested.connect(lambda *args: requests.append(args))
        point = self.track_point(1000, "v2")
        mime = source_ids_mime(["picture"])
        enter = QDragEnterEvent(point, Qt.DropAction.CopyAction, mime,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.timeline.viewport(), enter)
        self.assertEqual(self.timeline._drop.durations, [1000])
        QApplication.sendEvent(self.timeline.viewport(), QDragLeaveEvent())
        for payload in (b"not-json", b'[1,2]', b'[]', b'"source"'):
            malformed = QMimeData()
            malformed.setData(MEDIA_SOURCE_MIME, payload)
            self.assertEqual(parse_source_ids(malformed), [])
            _, _, event = self.drop(self.timeline, malformed, point)
            self.assertFalse(event.isAccepted())
        self.assertEqual(requests, [])


if __name__ == "__main__":
    unittest.main()
