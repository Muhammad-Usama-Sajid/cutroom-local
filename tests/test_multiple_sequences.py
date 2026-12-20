"""Several sequences in one project (shared bin): add / switch / rename / delete with undo,
file round trip (schema 8), older projects open as one sequence, and the tabs above the
timeline in the real window."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox

from project import Editor, Project, SCHEMA_VERSION, Source


def fake_source(name):
    return Source(name, f"C:/media/{name}.mp4", name, "Video", 10_000, True, True, 1920, 1080, 30.0)


class SequenceEditorTests(unittest.TestCase):
    def editor(self):
        project = Project.new("Film")
        editor = Editor(project)
        source_id = editor.add_source(fake_source("cam"))
        editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        return editor, source_id

    def test_add_switch_rename_delete_with_undo(self):
        editor, source_id = self.editor()
        self.assertEqual(editor.project.sequence_names, ["Sequence 1"])
        editor.add_sequence("Shorts", width=1080, height=1920, fps=30)
        project = editor.project
        self.assertEqual((project.sequence_name, project.sequence_names), ("Shorts", ["Sequence 1", "Shorts"]))
        self.assertEqual((project.width, project.height, project.clips), (1080, 1920, []))
        self.assertEqual(len(project.sources), 1, "The bin is shared")
        self.assertEqual(len(project.tracks), 4)
        editor.add_clip(source_id, "v1", start_ms=500, in_ms=0, duration_ms=1000)
        editor.switch_sequence("Sequence 1")
        project = editor.project
        self.assertEqual((project.sequence_name, project.width, len(project.clips)), ("Sequence 1", 1920, 1))
        self.assertEqual(project.clips[0].duration_ms, 3000)
        self.assertEqual(project.other_sequences["Shorts"]["clips"][0]["start_ms"], 500)
        editor.rename_sequence("Shorts", "Reels")
        self.assertEqual(editor.project.sequence_names, ["Sequence 1", "Reels"])
        editor.switch_sequence("Reels")
        self.assertEqual(editor.project.clips[0].start_ms, 500)
        editor.undo()
        self.assertEqual(editor.project.sequence_name, "Sequence 1")
        editor.redo()
        self.assertEqual(editor.project.sequence_name, "Reels")
        editor.delete_sequence("Reels")  # Active: switches to the neighbour first.
        self.assertEqual((editor.project.sequence_name, editor.project.sequence_names), ("Sequence 1", ["Sequence 1"]))
        self.assertEqual(editor.project.other_sequences, {})
        editor.undo()
        self.assertEqual(editor.project.sequence_name, "Reels")
        with self.assertRaises(ValueError):
            editor.add_sequence("Reels")  # Duplicate name.
        with self.assertRaises(ValueError):
            editor.switch_sequence("Nope")
        editor.delete_sequence("Sequence 1")
        with self.assertRaises(ValueError):
            editor.delete_sequence("Reels")  # The last one stays.

    def test_file_round_trip_and_old_projects(self):
        editor, source_id = self.editor()
        editor.add_sequence("Second", switch=False)
        data = editor.project.to_dict()
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        self.assertEqual(data["sequence_order"], ["Sequence 1", "Second"])
        reopened = Project.from_dict(data)
        self.assertEqual(reopened.sequence_names, ["Sequence 1", "Second"])
        self.assertEqual(reopened.other_sequences["Second"]["width"], 1920)
        again = Editor(reopened)
        again.switch_sequence("Second")
        self.assertEqual(again.project.clips, [])
        again.switch_sequence("Sequence 1")
        self.assertEqual(len(again.project.clips), 1)
        old = Project.new("Old").to_dict()
        old["schema_version"] = 7
        for key in ("sequence_name", "sequence_order", "other_sequences"):
            del old[key]
        loaded = Project.from_dict(old)
        self.assertEqual((loaded.sequence_name, loaded.sequence_names, loaded.other_sequences), ("Sequence 1", ["Sequence 1"], {}))
        broken = editor.project.to_dict()
        broken["sequence_order"] = ["Sequence 1"]  # Does not list "Second".
        with self.assertRaises(ValueError):
            Project.from_dict(broken)


class SequenceTabsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_sequences_media_")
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
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_sequences_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.window.import_files([self.media])
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def tab_names(self):
        tabs = self.window.sequence_tabs
        return [tabs.tabText(i) for i in range(tabs.count())]

    def test_tabs_add_switch_remember_playhead_rename_and_delete(self):
        self.assertEqual(self.tab_names(), ["Sequence 1"])
        self.assertEqual(len(self.window.editor.project.clips), 1)
        self.window._seek_timeline(1200)

        def accept(dialog):
            _d, name, width, height, _fps = self.window._new_sequence_dialog
            name.setText("Shorts")
            width.setValue(1080)
            height.setValue(1920)
            return QDialog.DialogCode.Accepted
        with patch.object(QDialog, "exec", new=accept):
            self.window.new_sequence_dialog()
        self.app.processEvents()
        self.assertEqual(self.tab_names(), ["Sequence 1", "Shorts"])
        self.assertEqual(self.window.sequence_tabs.currentIndex(), 1)
        project = self.window.editor.project
        self.assertEqual((project.sequence_name, project.width, project.height, project.clips), ("Shorts", 1080, 1920, []))
        self.assertEqual(self.window._playhead_ms, 0)
        self.assertEqual(self.window.timeline._project.clips, [], "The timeline shows the new, empty sequence")
        self.window.sequence_tabs.setCurrentIndex(0)
        self.app.processEvents()
        project = self.window.editor.project
        self.assertEqual((project.sequence_name, len(project.clips), project.width), ("Sequence 1", 1, 160))
        self.assertEqual(self.window._playhead_ms, 1200, "Each sequence remembers its playhead")
        self.assertEqual(len(self.window.timeline._project.clips), 1)
        with patch.object(QInputDialog, "getText", return_value=("Reels", True)):
            self.window.rename_sequence_dialog("Shorts")
        self.assertEqual(self.tab_names(), ["Sequence 1", "Reels"])
        self.window.delete_sequence("Reels")
        self.assertEqual(self.tab_names(), ["Sequence 1"])
        self.window.editor.undo()
        self.window._refresh()
        self.assertEqual(self.tab_names(), ["Sequence 1", "Reels"])
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
