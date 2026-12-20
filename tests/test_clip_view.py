"""UI_GAP row 12: clips show a head thumbnail and an "fx" badge, and the wrench chooses what clips show.

The badge appears only while an effect of the clip is on, and a click on it asks the window to open the clip's
effects (the clip is selected and Picture and Motion shows) instead of starting a drag. A thumbnail from the Media
Bin's cache is drawn at the head of picture clips. Each view option switches its part off.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from command_fixtures import basic
from main_window import MainWindow

THUMB_COLOUR = "#c83c1e"


class ClipViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_clip_view_")
        self.window = MainWindow(data_dir=Path(self.temporary.name) / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 860)
        self.window.show()
        editor, self.refs = basic()
        self.window._replace_project(editor.project, saved=True)
        self.app.processEvents()
        self.timeline = self.window.timeline
        self.timeline._missing_sources = set()  # The fixture's files do not exist: draw the clips as present.
        self.timeline.set_zoom(60.0)
        self.timeline.horizontalScrollBar().setValue(0)
        self.app.processEvents()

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

    def test_the_fx_badge_shows_only_while_an_effect_is_on(self):
        self.assertIsNotNone(self.timeline.fx_badge_rect(self.clip("v1a")), "v1a has a colour effect")
        self.assertIsNone(self.timeline.fx_badge_rect(self.clip("a1clip")), "No effect, no badge")
        clip = self.clip("v1a")
        for effect in clip.effects:
            effect.enabled = False
        self.assertIsNone(self.timeline.fx_badge_rect(clip), "Every effect off: no badge")
        for effect in clip.effects:
            effect.enabled = True
        self.timeline.set_view_option("fx", False)
        self.assertIsNone(self.timeline.fx_badge_rect(clip))

    def test_clicking_the_badge_opens_the_clips_effects(self):
        clicked = []
        self.timeline.effectsBadgeClicked.connect(clicked.append)
        badge = self.timeline.fx_badge_rect(self.clip("v1b"))
        QTest.mouseClick(self.timeline.viewport(), Qt.MouseButton.LeftButton, pos=badge.center().toPoint())
        self.app.processEvents()
        self.assertEqual(clicked, [self.refs["v1b"]])
        self.assertEqual(self.timeline.selected_ids, [self.refs["v1b"]], "The clip is selected")
        self.assertFalse(self.window.workspaces.dock("inspector").isHidden(), "Picture and Motion shows")
        self.assertEqual(self.clip("v1b").start_ms, 10000, "A click on the badge moves nothing")
        self.window._error.assert_not_called()

    def test_a_thumbnail_is_drawn_at_the_head_of_picture_clips(self):
        picture = Path(self.temporary.name) / "thumb.png"
        image = QImage(128, 72, QImage.Format.Format_RGB32)
        image.fill(QColor(THUMB_COLOUR))
        self.assertTrue(image.save(str(picture)))
        self.assertIsNone(self.timeline.thumbnail_rect(self.clip("v1a")), "No thumbnail before the cache has one")
        self.timeline.set_thumbnail(self.refs["talk"], picture)
        rect = self.timeline.thumbnail_rect(self.clip("v1a"))
        self.assertIsNotNone(rect)
        self.app.processEvents()
        shot = self.timeline.viewport().grab().toImage()
        centre = rect.center().toPoint()
        self.assertEqual(shot.pixelColor(centre).name(), THUMB_COLOUR)
        self.timeline.set_view_option("thumbnails", False)
        self.assertIsNone(self.timeline.thumbnail_rect(self.clip("v1a")))
        self.app.processEvents()
        self.assertNotEqual(self.timeline.viewport().grab().toImage().pixelColor(centre).name(), THUMB_COLOUR)

    def test_a_key_chosen_in_effect_controls_moves_the_playhead(self):
        """Rows 21-22: the Effect Controls lanes and their arrows ask for a time; the window moves the playhead."""
        self.window.effects_panel.seekRequested.emit(4321)
        self.app.processEvents()
        self.assertEqual(self.window._playhead_ms, 4321)

    def test_a_key_chosen_in_effect_controls_moves_the_playhead(self):
        """Rows 21-22: the Effect Controls lanes and their arrows ask for a time; the window moves the playhead."""
        self.window.effects_panel.seekRequested.emit(4321)
        self.app.processEvents()
        self.assertEqual(self.window._playhead_ms, 4321)

    def test_the_wrench_menu_switches_each_part(self):
        menu = self.timeline.view_menu()
        actions = {action.text(): action for action in menu.actions()}
        self.assertEqual(list(actions), [words for _key, words in self.timeline.VIEW_OPTIONS])
        self.assertTrue(all(action.isCheckable() and action.isChecked() for action in actions.values()))
        actions["Markers"].setChecked(False)
        self.assertFalse(self.timeline.view["markers"])
        actions["Effects Badges (fx)"].trigger()
        self.assertIsNone(self.timeline.fx_badge_rect(self.clip("v1a")))
        with self.assertRaises(KeyError):
            self.timeline.set_view_option("no-such-part", True)
        self.assertEqual(self.window.clip_view_button.icon_name, "wrench")
        self.assertIn("thumbnails", self.window.clip_view_button.toolTip())


if __name__ == "__main__":
    unittest.main()
