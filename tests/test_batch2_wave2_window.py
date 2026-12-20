"""Step 16 batch 2, wave 2 in the window (docs/STEP16_BATCH2.md sections 3, 5 and 6).

The Transcript, Sound and Meters panels are docked where the workspaces need them and listed in the Window menu. The
Transcript panel follows the project while it shows, and its Delete is ONE undo step that the window runs; Make
captions turns the chosen words into captions in one step. A sound-only clip brings the Sound panel forward, and
Auto-match measures in the background, then sets the gains in one step (and changes nothing when the timeline
changed while measuring). Live playback's levels and loudness reach the Meters panel.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from command_fixtures import basic
from main_window import MainWindow
import timecode

WORDS = [[1000, 1400, "Hello"], [1450, 1800, "there"], [3000, 3400, "friends."], [5000, 5400, "Today"],
         [5450, 5900, "we"], [5950, 6400, "cut."]]
CUES = [[1000, 3400, "Hello there friends."], [5000, 6400, "Today we cut."]]


class Wave2WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_wave2_window_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor, self.refs = basic()
        self.window._replace_project(editor.project, saved=True)
        self.settle()

    def tearDown(self):
        timecode.set_time_display("timecode")
        window = self.window
        QTest.keyRelease(window.timeline, Qt.Key.Key_Shift)
        if window.job is not None:
            window.job.cancel()
            self.wait_for_job()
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

    def wait_for_job(self, limit_ms: int = 10000):
        waited = 0
        while self.window.job is not None and waited < limit_ms:
            QTest.qWait(20)
            waited += 20
        self.assertIsNone(self.window.job, "The background task ended")

    def steps(self):
        return len(self.window.editor.history()[0])

    def in_front(self, key):
        dock = self.window.workspaces.dock(key)
        return not dock.isHidden() and not dock.visibleRegion().isEmpty()

    def picture_length(self):
        return sum(clip.duration_ms for clip in self.window.editor.project.clips if clip.track_id == "v1")

    # ----- the panels' places
    def test_the_transcript_sound_and_meters_panels_are_docked_where_the_workspaces_need_them(self):
        window = self.window
        self.assertIn(window.workspaces.dock("transcript"),
                      window.tabifiedDockWidgets(window.workspaces.dock("properties")),
                      "Editing: Transcript is a tab beside Properties")
        self.assertTrue(self.in_front("meters"), "Editing: the meters beside the timeline")
        self.assertEqual(window.dockWidgetArea(window.workspaces.dock("meters")),
                         window.dockWidgetArea(window.workspaces.dock("timeline")))
        window.switch_workspace("Audio")
        self.settle()
        self.assertTrue(self.in_front("sound"), "Audio: the Sound panel in front")
        self.assertTrue(self.in_front("meters"), "Audio: the meters beside the timeline")
        window.switch_workspace("Captions")
        self.settle()
        self.assertFalse(window.workspaces.dock("transcript").isHidden(), "Captions: the Transcript panel is docked")
        commands = {action.property("cutroom_command") for action in window.window_menu.actions()}
        self.assertTrue({"panel_transcript", "panel_sound", "panel_meters"} <= commands,
                        "Window > Transcript, Sound and Meters")

    # ----- the Transcript panel
    def test_the_transcript_panel_follows_the_project_and_its_delete_is_one_step(self):
        window = self.window
        self.assertTrue(window._edit(lambda: window.editor.set_source_transcript(self.refs["talk"], CUES, WORDS)))
        window.workspaces.show_panel("transcript")
        self.settle()
        panel = window.transcript_panel
        texts = [token.text for token in panel.tokens() if token.kind == "word"]
        self.assertEqual(texts[:3], ["Hello", "there", "friends."], "The panel shows the talk's words")
        length, steps = self.picture_length(), self.steps()
        words = [index for index, token in enumerate(panel.tokens()) if token.kind == "word"]
        panel.select(words[:2])  # "Hello there"
        self.assertTrue(panel.remove_selection())
        self.settle()
        self.assertEqual(self.steps(), steps + 1, "One undo step")
        self.assertLess(self.picture_length(), length, "The words are cut out of the timeline")
        after = [token.text for token in panel.tokens() if token.kind == "word"]
        self.assertNotIn("Hello", after, "The panel follows the timeline")
        window.undo_action.trigger()
        self.settle()
        self.assertEqual(self.picture_length(), length, "One undo puts them back")
        self.assertIn("Hello", [token.text for token in panel.tokens() if token.kind == "word"])
        window._error.assert_not_called()

    def test_make_captions_turns_the_chosen_words_into_captions_in_one_step(self):
        window = self.window
        window._edit(lambda: window.editor.set_source_transcript(self.refs["talk"], CUES, WORDS))
        self.settle()
        before = {clip.id for clip in window.editor.project.clips}
        steps = self.steps()
        window.transcript_panel.makeCaptionsRequested.emit([[1000, 3400]])
        self.settle()
        added = [clip for clip in window.editor.project.clips if clip.id not in before]
        self.assertTrue(added, "Captions were made")
        self.assertEqual(self.steps(), steps + 1, "One undo step")
        tracks = {window.editor.project.track(clip.track_id).name for clip in added}
        self.assertTrue(all(name.startswith("Captions") for name in tracks), "On a captions track")
        window.transcript_panel.makeCaptionsRequested.emit([[40000, 41000]])  # No spoken words there.
        self.settle()
        self.assertEqual(self.steps(), steps + 1, "Nothing spoken: nothing made")
        window._error.assert_not_called()

    # ----- the Sound panel
    def test_a_sound_clip_brings_the_sound_panel_forward(self):
        window = self.window
        window.switch_workspace("Audio")
        window.workspaces.dock("properties").raise_()
        self.settle()
        window.timeline.set_selected(self.refs["a1clip"])
        self.settle()
        self.assertTrue(self.in_front("sound"), "A sound-only clip brings the Sound panel forward")
        window.switch_workspace("Editing")
        self.settle()
        window._clip_double_clicked(self.refs["a1clip"])
        self.settle()
        self.assertFalse(window.workspaces.dock("sound").isHidden(), "A double-clicked sound clip shows its panel")

    def test_auto_match_measures_in_the_background_then_sets_the_gains_in_one_step(self):
        window = self.window
        clip_id = self.refs["a1clip"]
        steps = self.steps()
        with patch("sound_panel.measure_loudness", return_value={clip_id: -20.0}):
            window._match_loudness([clip_id], -16.0)
            self.wait_for_job()
        self.settle()
        self.assertAlmostEqual(window.editor.project.clip(clip_id).audio_gain_db, 4.0)
        self.assertEqual(self.steps(), steps + 1, "One undo step")
        self.assertIn("one undo step", window.sound_panel.match_status.text())
        window.undo_action.trigger()
        self.settle()
        self.assertAlmostEqual(window.editor.project.clip(clip_id).audio_gain_db, 0.0)

        with patch("sound_panel.measure_loudness", return_value={clip_id: -20.0}):
            window._match_loudness([clip_id], -16.0)  # The answer arrives after the edit below.
            window._edit(lambda: window.editor.set_clip_audio(clip_id, gain_db=-3.0))
            self.wait_for_job()
        self.settle()
        self.assertAlmostEqual(window.editor.project.clip(clip_id).audio_gain_db, -3.0,
                               "The timeline changed while measuring: nothing is matched")
        self.assertIn("changed while measuring", window.sound_panel.match_status.text())

    # ----- the meters
    def test_live_playback_levels_and_loudness_reach_the_meters(self):
        window = self.window
        window.live_playback.levels.emit(-6.0, -12.0)
        window.live_playback.loudness.emit(-16.0)
        self.settle()
        left, right = window.meters_panel.bars()
        self.assertAlmostEqual(left, -6.0, delta=0.5)
        self.assertAlmostEqual(right, -12.0, delta=0.5)
        self.assertAlmostEqual(window.meters_panel.loudness(), -16.0)
        self.assertFalse(window.meters_panel.resting())


if __name__ == "__main__":
    unittest.main()
