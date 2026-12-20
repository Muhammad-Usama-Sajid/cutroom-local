"""Several clips at once on the timeline (owner: Premiere basics).

Ctrl-click toggles, Shift-click adds, a plain click selects one, Ctrl+A selects all,
dragging on empty space draws a marquee, a click there still seeks and deselects.
Dragging any selected clip moves the whole selection in one undo (refused as a
whole when any clip would overlap); Delete, Alt+Left/Right and Shift+E act on all."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow


class MultiSelectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_multi_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=2",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_multi_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1300, 860)
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.window.import_files([self.media])
        self.wait_idle()
        source_id = self.window.editor.project.sources[0].id
        editor = self.window.editor
        # Three 1 s clips on V1 at 0 / 2 / 4 s and one on V2 at 2 s.
        self.a = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        self.b = editor.add_clip(source_id, "v1", start_ms=2000, in_ms=0, duration_ms=1000)
        self.c = editor.add_clip(source_id, "v1", start_ms=4000, in_ms=0, duration_ms=1000)
        self.d = editor.add_clip(source_id, "v2", start_ms=2000, in_ms=0, duration_ms=1000)
        editor.reset(editor.project)
        self.window._refresh()
        self.window.timeline.set_zoom(100)
        self.app.processEvents()
        self.timeline = self.window.timeline

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()

    def clip_point(self, clip_id):
        return self.timeline._clip_rect(self.window.editor.project.clip(clip_id)).center().toPoint()

    def click(self, point, modifier=Qt.KeyboardModifier.NoModifier):
        QTest.mouseClick(self.timeline.viewport(), Qt.MouseButton.LeftButton, modifier, point)
        self.app.processEvents()

    def move_to(self, point):
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(self.timeline.viewport().mapToGlobal(point)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.timeline.viewport(), event)
        self.app.processEvents()

    def drag(self, start, end, steps=4):
        QTest.mousePress(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=start)
        for step in range(1, steps + 1):
            self.move_to(QPoint(start.x() + (end.x() - start.x()) * step // steps,
                                start.y() + (end.y() - start.y()) * step // steps))
        QTest.mouseRelease(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=end)
        self.app.processEvents()

    def starts(self):
        project = self.window.editor.project
        return {clip_id: project.clip(clip_id).start_ms for clip_id in (self.a, self.b, self.c, self.d)}

    def test_click_modifiers_marquee_and_select_all(self):
        timeline = self.timeline
        self.click(self.clip_point(self.a))
        self.assertEqual(timeline.selected_ids, [self.a])
        self.click(self.clip_point(self.b), Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(timeline.selected_ids, [self.a, self.b])
        self.assertEqual(timeline.selected_clip_id, self.b, "The last clicked clip is the primary one")
        self.click(self.clip_point(self.a), Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(timeline.selected_ids, [self.b], "Ctrl-click toggles off")
        self.click(self.clip_point(self.d), Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(set(timeline.selected_ids), {self.b, self.d})
        self.click(self.clip_point(self.c))
        self.assertEqual(timeline.selected_ids, [self.c], "A plain click selects just that clip")
        # Marquee from empty space on V2 across V1 catches b, c and d (not a).
        top_left = QPoint(timeline._clip_rect(self.window.editor.project.clip(self.b)).left() - 10,
                          timeline.RULER_HEIGHT + 1 * timeline.TRACK_HEIGHT + 8)
        bottom_right = QPoint(round(timeline._x_for_time(4500)), timeline.RULER_HEIGHT + 20)
        playhead_before = self.window._playhead_ms
        self.drag(top_left, bottom_right)
        self.assertEqual(set(timeline.selected_ids), {self.b, self.c, self.d})
        self.assertEqual(self.window._playhead_ms, playhead_before, "A marquee does not move the playhead")
        # A plain click on empty space still seeks there and clears the selection.
        empty = QPoint(round(timeline._x_for_time(1500)), timeline.RULER_HEIGHT + 2 * timeline.TRACK_HEIGHT + 20)
        self.click(empty)
        self.assertEqual(timeline.selected_ids, [])
        self.assertEqual(self.window._playhead_ms, 1500)
        timeline.setFocus()
        QTest.keyClick(timeline, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(set(timeline.selected_ids), {self.a, self.b, self.c, self.d})
        self.window._error.assert_not_called()

    def test_dragging_one_selected_clip_moves_all_in_one_undo_and_overlap_refuses_all(self):
        timeline = self.timeline
        self.click(self.clip_point(self.b))
        self.click(self.clip_point(self.d), Qt.KeyboardModifier.ControlModifier)
        history = self.window.editor.history()[1]
        start = self.clip_point(self.b)
        self.drag(start, QPoint(start.x() + 100, start.y()))  # 100 px = 1 s at zoom 100.
        self.assertEqual(self.starts()[self.b], 3000)
        self.assertEqual(self.starts()[self.d], 3000, "The other selected clip moved by the same amount")
        self.assertEqual(self.starts()[self.a], 0)
        self.assertEqual(self.window.editor.history()[1], history + 1, "One undo step for the whole move")
        self.window.editor.undo()
        self.window._refresh()
        self.assertEqual(self.starts()[self.b], 2000)
        self.assertEqual(self.starts()[self.d], 2000)
        # Moving the pair onto c on V1 is refused as a whole: nothing changes.
        timeline.set_selection([self.b, self.d], self.b)
        before = self.window.editor.project.to_dict()
        start = self.clip_point(self.b)
        self.drag(start, QPoint(start.x() + 200, start.y()))  # b would land on c.
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertIn("overlap", self.window.statusBar().currentMessage().lower())

    def test_delete_nudge_and_disable_act_on_every_selected_clip(self):
        timeline = self.timeline
        timeline.set_selection([self.a, self.c], self.c)
        self.window.nudge_selected(1)
        self.assertEqual((self.starts()[self.a], self.starts()[self.c]), (100, 4100))
        self.assertEqual(self.starts()[self.b], 2000)
        history = self.window.editor.history()[1]
        self.window.toggle_selected_enabled()
        project = self.window.editor.project
        self.assertFalse(project.clip(self.a).enabled)
        self.assertFalse(project.clip(self.c).enabled)
        self.assertTrue(project.clip(self.b).enabled)
        self.assertEqual(self.window.editor.history()[1], history + 1)
        self.window.delete_selected(False)
        ids = {clip.id for clip in self.window.editor.project.clips}
        self.assertEqual(ids, {self.b, self.d})
        self.assertEqual(self.window.editor.history()[1], history + 2, "Deleting several clips is one undo")
        self.assertEqual(timeline.selected_ids, [])
        self.window.editor.undo()
        self.window._refresh()
        self.assertEqual({clip.id for clip in self.window.editor.project.clips}, {self.a, self.b, self.c, self.d})
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
