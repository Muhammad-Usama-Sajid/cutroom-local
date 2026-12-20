"""Track header menu: add / rename / move / delete tracks (empty only, never the last of a
kind, never a ducking key or matte source), each one undo; the timeline emits the header
menu signal on a right-click over a track name."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from project import Clip, Editor, Project, Source


class TrackEditorTests(unittest.TestCase):
    def setUp(self):
        project = Project.new()
        project.sources = [Source("s", "clip.mp4", "clip", "Video", 5000, True, True, 64, 36, 30)]
        project.clips = [Clip("c", "s", "v1", 0, 0, 1000)]
        self.editor = Editor(project)

    def test_remove_rename_and_refusals(self):
        editor = self.editor
        with self.assertRaises(ValueError):
            editor.remove_track("v1")  # Holds a clip.
        editor.remove_track("v2")
        self.assertEqual([t.id for t in editor.project.tracks], ["v1", "a1", "a2"])
        with self.assertRaises(ValueError):
            editor.remove_track("v1")  # Now the last video track (and still has a clip).
        editor.set_track_state("a2", duck_under="a1", duck_ratio=4.0)
        with self.assertRaises(ValueError):
            editor.remove_track("a1")  # a2 ducks under it.
        editor.set_track_state("a2", duck_under="", duck_ratio=0.0)
        editor.remove_track("a2")
        with self.assertRaises(ValueError):
            editor.remove_track("a1")  # Last audio track.
        editor.rename_track("v1", "  Talk  ")
        self.assertEqual(editor.project.track("v1").name, "Talk")
        for bad in ("", "x" * 41, "a\0b"):
            with self.assertRaises(ValueError):
                editor.rename_track("v1", bad)
        depth = len(editor._undo)
        new_id = editor.add_track("Video")
        self.assertEqual(editor.project.track(new_id).name, "V2")
        editor.remove_track(new_id)
        self.assertEqual(len(editor._undo), depth + 2, "One undo per step")
        editor.undo()
        self.assertEqual([t.id for t in editor.project.tracks][-1], new_id)
        # A matte source cannot be deleted while the track above uses it.
        project = editor.project
        project.tracks.append(project.tracks.pop(project.tracks.index(project.track(new_id))))  # Keep order: v1, a1, new
        editor.reset(project)
        upper = editor.add_track("Video")
        editor.set_track_matte(upper, "alpha")
        matte_source = [t.id for t in editor.project.tracks if t.kind == "Video"][-2]
        with self.assertRaises(ValueError):
            editor.remove_track(matte_source)


class TrackMenuWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_header_right_click_and_menu_actions(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom_track_menu_") as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            window._error = Mock()
            window.show()
            self.app.processEvents()
            modal = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
            modal.start()
            try:
                timeline = window.timeline
                requested = []
                timeline.trackMenuRequested.connect(lambda track_id, _pos: requested.append(track_id))
                point = QPoint(timeline.HEADER_WIDTH // 2, timeline.RULER_HEIGHT + timeline.TRACK_HEIGHT // 2)
                event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, timeline.viewport().mapToGlobal(point))
                timeline.contextMenuEvent(event)
                self.app.processEvents()
                self.assertEqual(requested, ["v1"], "The first track header asks for the track menu")
                self.assertIsNotNone(window._context_menu)
                window._context_menu.close()
                window.add_track_of("Video", above="v1")
                tracks = [t.id for t in window.editor.project.tracks]
                self.assertEqual(tracks.index("v1") + 1, tracks.index([t for t in tracks if t not in ("v1", "v2", "a1", "a2")][0]),
                                 "The new video track sits right above V1")
                window.add_track_of("Audio")
                self.assertEqual(sum(t.kind == "Audio" for t in window.editor.project.tracks), 3)
                with patch.object(QInputDialog, "getText", return_value=("Music bed", True)):
                    window.rename_track_dialog("a2")
                self.assertEqual(window.editor.project.track("a2").name, "Music bed")
                window._move_track("a2", 1)
                self.assertEqual([t.id for t in window.editor.project.tracks].index("a2"), 5)
                newest = window.editor.project.tracks[-1].id
                window.delete_track(newest)
                self.assertNotIn(newest, [t.id for t in window.editor.project.tracks])
                window.delete_track("v1")  # Empty and not the last video track: it goes.
                self.assertNotIn("v1", [t.id for t in window.editor.project.tracks])
                window._error.reset_mock()
                remaining_video = [t.id for t in window.editor.project.tracks if t.kind == "Video"]
                for track_id in remaining_video[:-1]:
                    window.delete_track(track_id)
                window.delete_track(remaining_video[-1])
                self.assertTrue(window._error.called, "The last video track is refused with a message")
            finally:
                modal.stop()
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
