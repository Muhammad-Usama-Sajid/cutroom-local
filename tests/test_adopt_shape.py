"""The timeline takes the shape of the first video added to it (owner's request, 12 November 2026 evening): no
"16:9 or 9:16?" first.

While the open timeline is empty and still has a new project's settings (1920 x 1080, 30 fps), the first video put on
it - dropped, Add to Timeline, Insert or Overwrite - gives the timeline its size and frame rate, in the SAME undo step
as the clip. A second video, a size chosen on purpose and a sound file change nothing. The Home page no longer opens by
itself.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from command_fixtures import _source
from main_window import MainWindow
from preferences import Preferences


class AdoptShapeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_adopt_")
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        editor = self.window.editor
        self.phone = editor.add_source(_source("src-phone", "phone.mp4", "Video", 20000, True, True, 1080, 1920, 29.97))
        self.camera = editor.add_source(_source("src-cam", "camera.mp4", "Video", 20000, True, True, 3840, 2160, 25.0))
        self.voice = editor.add_source(_source("src-voice", "voice.wav", "Audio", 20000, False, True))
        editor.mark_saved()
        self.app.processEvents()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def shape(self):
        project = self.window.editor.project
        return project.width, project.height, project.fps

    def test_a_vertical_video_makes_a_new_timeline_vertical_in_one_undo_step(self):
        depth = len(self.window.editor._undo)
        self.window._timeline_sources_dropped([self.phone], 0, "v1")
        self.assertEqual(self.shape(), (1080, 1920, "30000/1001"))
        self.assertEqual(len(self.window.editor.project.clips), 1)
        self.assertEqual(len(self.window.editor._undo), depth + 1, "The shape and the clip are one undo step")
        self.assertIn("1080 x 1920", self.window.statusBar().currentMessage())
        self.window.editor.undo()
        self.assertEqual(self.shape(), (1920, 1080, 30))
        self.assertEqual(self.window.editor.project.clips, [])
        self.window._error.assert_not_called()

    def test_a_second_video_does_not_change_the_shape(self):
        self.window._timeline_sources_dropped([self.camera], 0, "v1")
        self.assertEqual(self.shape(), (3840, 2160, 25))
        self.window._timeline_sources_dropped([self.phone], 20000, "v1")
        self.assertEqual(self.shape(), (3840, 2160, 25), "Only the first video decides")

    def test_a_shape_chosen_on_purpose_and_a_sound_file_change_nothing(self):
        self.window._timeline_sources_dropped([self.voice], 0, "a1")
        self.assertEqual(self.shape(), (1920, 1080, 30), "Sound has no shape")
        self.window.editor.undo()
        self.window.editor.set_sequence_settings(width=1080, height=1080, fps=30)
        self.window._timeline_sources_dropped([self.phone], 0, "v1")
        self.assertEqual(self.shape(), (1080, 1080, 30), "A square chosen on purpose stays square")

    def test_add_to_timeline_and_insert_adapt_too(self):
        self.window._selected_source = self.phone
        self.window.track_combo.setCurrentIndex(self.window.track_combo.findData("v1"))
        self.window.three_point_edit("insert")
        self.assertEqual(self.shape(), (1080, 1920, "30000/1001"), "Insert")
        self.window.editor.undo()
        rows = [row for row in range(self.window.media_table.rowCount())
                if self.window.media_table.item(row, 0).data(0x0100) == self.camera]
        self.window.media_table.clearSelection()
        self.window.media_table.selectRow(rows[0])
        self.window.add_selected_media()
        self.assertEqual(self.shape(), (3840, 2160, 25), "Add to Timeline")

    def test_ordinary_music_in_an_islamic_video_gets_a_warning_and_is_still_placed(self):
        """B14 in the window: a plain warning in the status line, never a refusal."""
        editor = self.window.editor
        editor.set_source_sound_type([self.voice], "music")
        self.window._timeline_sources_dropped([self.voice], 0, "a1")
        self.assertNotIn("nasheed", self.window.statusBar().currentMessage(), "Not an Islamic video: no warning")
        editor.undo()
        editor.set_islamic_video("on")
        self.window._timeline_sources_dropped([self.voice], 0, "a1")
        self.assertEqual(len(editor.project.clips), 1, "Placed all the same")
        self.assertIn("use a nasheed instead", self.window.statusBar().currentMessage())
        self.assertIs(self.window.sound_panel.nasheed_library, self.window.nasheed_library)

    def test_the_home_page_no_longer_opens_by_itself(self):
        self.assertFalse(Preferences().show_home_at_start)


if __name__ == "__main__":
    unittest.main()
