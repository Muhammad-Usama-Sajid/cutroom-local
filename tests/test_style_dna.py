"""Style DNA (style_dna.py, style_dna_panel.py, the Learn panel; plan version 2, A6).

The DNA is validated data with defaults; pace maps to a typical shot length both ways; music level maps to dB.
Derived from a measured style, the pace follows its median shot. Saving edited DNA makes a NEW version of the style
(the old one stays - owner's decision P10), and "Auto Edit follows this style" puts the DNA and the notes into the
planner's instructions (they never reached the planner before).
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import style_dna
from style_profiles import StyleProfileStore, profile_from_cuts


def reference(median_s: float = 2.4) -> dict:
    """A measured style whose shots all last ``median_s`` seconds."""
    step = round(median_s * 1000)
    return profile_from_cuts([step * index for index in range(1, 30)], step * 30)


class StyleDnaDataTests(unittest.TestCase):
    def test_defaults_validate_and_unknown_or_out_of_range_values_are_refused(self):
        self.assertEqual(style_dna.validate({}), style_dna.defaults())
        clean = style_dna.validate({"pace": 61.6, "fillers": "remove", "hook": True})
        self.assertEqual((clean["pace"], clean["fillers"], clean["hook"]), (62, "remove", True))
        for bad, words in (({"pace": 101}, "between 0 and 100"), ({"fillers": "cut"}, "one of"),
                           ({"hook": "yes"}, "on or off"), ({"colour": 1}, "does not know"),
                           ({"pauses_ms": True}, "a number")):
            with self.assertRaisesRegex(ValueError, words):
                style_dna.validate(bad)

    def test_pace_and_shot_length_map_both_ways_and_music_maps_to_db(self):
        self.assertEqual(style_dna.target_shot_ms(0), 12000)
        self.assertEqual(style_dna.target_shot_ms(100), 900)
        self.assertAlmostEqual(style_dna.target_shot_ms(62) / 1000, 2.4, delta=0.1)
        for pace in (0, 25, 62, 100):
            self.assertEqual(style_dna.pace_for_shot(style_dna.target_shot_ms(pace)), pace)
        self.assertEqual((style_dna.music_db(0), style_dna.music_db(25), style_dna.music_db(100)),
                         (-40.0, -33.0, -12.0))

    def test_derived_from_a_reference_the_pace_follows_its_shots(self):
        fast, slow = style_dna.derive(reference(1.2)), style_dna.derive(reference(8.0))
        self.assertGreater(fast["pace"], slow["pace"])
        self.assertAlmostEqual(style_dna.target_shot_ms(fast["pace"]), 1200, delta=120)

    def test_the_summary_says_what_auto_edit_aims_for_and_keeps_the_recitation_rule(self):
        text = style_dna.describe({"pace": 62, "broll_share": 20, "zoom_percent": 10, "zooms_per_minute": 3})
        self.assertIn("about 2.", text)
        self.assertIn("B-roll over about 20 %", text)
        self.assertIn("Never: B-roll, zooms or music over Quran recitation or a dua.", text)


class StyleDnaStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_dna_")
        self.store = StyleProfileStore(Path(self.temporary.name) / "style_profiles")
        self.store.learn("Calm Bayan", reference(6.0), note="reference video")

    def tearDown(self):
        self.temporary.cleanup()

    def test_saving_dna_makes_a_new_version_and_the_old_one_stays(self):
        derived = self.store.style_dna("Calm Bayan")
        self.assertEqual(derived, style_dna.derive(self.store.active("Calm Bayan")["profile"]))
        edited = dict(derived, pace=30, music_level=10)
        number = self.store.save_style_dna("Calm Bayan", edited)
        self.assertEqual(number, 2)
        self.assertEqual(self.store.style_dna("Calm Bayan")["pace"], 30)
        self.assertNotIn("style_dna", self.store.versions("Calm Bayan")[0]["profile"], "Version 1 unchanged")
        self.store.rollback("Calm Bayan", 1)
        self.assertEqual(self.store.style_dna("Calm Bayan"), derived)
        with self.assertRaises(ValueError):
            self.store.save_style_dna("Calm Bayan", {"pace": 500})

    def test_auto_edit_follows_one_style_or_none(self):
        self.assertIsNone(self.store.auto_edit_style())
        self.store.set_auto_edit_style("Calm Bayan")
        self.assertEqual(self.store.auto_edit_style(), "Calm Bayan")
        self.store.set_auto_edit_style(None)
        self.assertIsNone(self.store.auto_edit_style())
        with self.assertRaises(ValueError):
            self.store.set_auto_edit_style("No such style")


class StyleDnaPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_dna_panel_")
        self.folder = Path(self.temporary.name) / "style_profiles"
        StyleProfileStore(self.folder).learn("Calm Bayan", reference(6.0), note="reference video")
        from learn_panel import LearnPanel
        self.panel = LearnPanel(lambda: StyleProfileStore(self.folder))
        self.messages = []
        self.panel.statusMessage.connect(self.messages.append)

    def tearDown(self):
        self.panel.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_the_editor_shows_edits_and_saves_a_new_version(self):
        editor = self.panel.dna_editor
        self.assertTrue(editor.isEnabled())
        self.assertEqual(editor.dna(), StyleProfileStore(self.folder).style_dna("Calm Bayan"))
        editor.controls["pace"].setValue(70)
        editor.controls["fillers"].setCurrentIndex(editor.controls["fillers"].findData("remove"))
        self.assertIn("70: shots of about", editor.pace_words.text())
        editor.save_button.click()
        store = StyleProfileStore(self.folder)
        self.assertEqual(len(store.versions("Calm Bayan")), 2)
        self.assertEqual((store.style_dna("Calm Bayan")["pace"], store.style_dna("Calm Bayan")["fillers"]),
                         (70, "remove"))
        self.assertIn("Saved as version 2", editor.message.text())

    def test_from_the_reference_refills_and_follow_reaches_auto_edit(self):
        editor = self.panel.dna_editor
        editor.controls["pace"].setValue(100)
        editor.derive_button.click()
        self.assertEqual(editor.dna()["pace"], style_dna.derive(reference(6.0))["pace"])
        editor.follow_box.setChecked(True)
        self.assertEqual(StyleProfileStore(self.folder).auto_edit_style(), "Calm Bayan")
        from auto_edit_window import AutoEditController as AutoEdit
        window = Mock()
        window.data_dir = self.folder.parent
        text = AutoEdit.style_text(Mock(window=window))
        self.assertIn("Follow the editor's style 'Calm Bayan'", text)
        self.assertIn("Never: B-roll, zooms or music over Quran recitation", text)
        editor.follow_box.setChecked(False)
        self.assertEqual(AutoEdit.style_text(Mock(window=window)), "")


if __name__ == "__main__":
    unittest.main()
