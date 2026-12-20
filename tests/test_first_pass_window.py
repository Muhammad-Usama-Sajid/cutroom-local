"""Editing Tools > Cut Black and Speed Up Frozen Parts (plan v2 B5 row 8): the window runs planner.still_parts as a
job, asks once, and applies planner.first_pass in one undo; nothing changes when the owner says no or the timeline
changed while the clip was analysed. The analysis itself is tested in test_scene_first_pass."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from command_fixtures import _source
from main_window import MainWindow
from ui_command_catalog import UI_COMMANDS

PARTS = {"black": [(0, 1000)], "frozen": [(4000, 10000)]}


class FirstPassWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_first_pass_")
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "appdata", offer_recovery=False)
        self.window._error = Mock()
        editor = self.window.editor
        source = editor.add_source(_source("src-screen", "screen.mp4", "Video", 20000, True, True, 1920, 1080, 30.0))
        self.window._timeline_sources_dropped([source], 0, "v1")
        self.clip = self.window.editor.project.clips[0]
        self.window._selected_clip = lambda: self.window.editor.project.clip(self.clip.id)
        self.jobs = []
        # The job runs the work at once on this thread (the real Job runs it in the background).
        self.window._start_job = lambda work, done, label, kind: self.jobs.append(kind) or done(work(None, None))
        self.app.processEvents()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def run_pass(self, answer):
        with patch("planner.still_parts", return_value=PARTS), \
                patch.object(QMessageBox, "question", return_value=answer) as asked:
            self.window.first_pass_dialog()
        return asked

    def test_yes_cuts_the_black_and_speeds_up_the_frozen_part_in_one_undo(self):
        editor = self.window.editor
        before, depth = editor.project.to_dict(), len(editor._undo)
        asked = self.run_pass(QMessageBox.Yes)
        self.assertEqual(self.jobs, ["first_pass"])
        self.assertIn("4 times faster", asked.call_args[0][2])
        self.assertEqual(len(editor._undo), depth + 1, "the cuts and the speed-ups are one undo step")
        self.assertTrue(any(abs(clip.speed - 4.0) < 1e-9 for clip in editor.project.clips))
        self.assertLess(max(clip.end_ms for clip in editor.project.clips), 20000)
        self.assertIn("First pass", self.window.statusBar().currentMessage())
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_no_changes_nothing(self):
        before = self.window.editor.project.to_dict()
        self.run_pass(QMessageBox.No)
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertEqual(self.window.statusBar().currentMessage(), "Nothing was changed.")

    def test_a_timeline_changed_during_the_analysis_is_left_alone(self):
        def changed(_path, _cancel=None):
            self.window.editor.rename_project("Changed meanwhile") if hasattr(self.window.editor, "rename_project") \
                else setattr(self.window.editor, "revision", self.window.editor.revision + 1)
            return PARTS
        with patch("planner.still_parts", side_effect=changed), patch.object(QMessageBox, "question") as asked:
            self.window.first_pass_dialog()
        asked.assert_not_called()
        self.assertIn("changed while", self.window.statusBar().currentMessage())

    def test_a_clip_without_picture_is_refused_before_any_job(self):
        voice = self.window.editor.add_source(_source("src-voice", "voice.wav", "Audio", 5000, False, True))
        self.window._timeline_sources_dropped([voice], 0, "a1")
        audio = next(clip for clip in self.window.editor.project.clips if clip.source_id == voice)
        self.window._selected_clip = lambda: audio
        self.window.first_pass_dialog()
        self.assertEqual(self.jobs, [])
        self.assertIn("Select a video clip", self.window.statusBar().currentMessage())

    def test_the_menu_action_has_its_words_in_the_catalog(self):
        self.assertIn("cut_black_and_speed_up_frozen_parts", UI_COMMANDS)


if __name__ == "__main__":
    unittest.main()
