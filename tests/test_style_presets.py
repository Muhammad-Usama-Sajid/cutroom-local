"""Shorts looks as Style DNA presets (style_presets.py, the Style DNA panel's preset list; plan version 2, Phase C).

Every look is valid Style DNA within the Islamic music rule (R15) with the hook on; applying a look keeps the
owner's other settings (the caption look) and saves nothing; a saved style never changes until Save as Style makes
a new one (P10); "Edit mine like this reel" turns one measured reference into a new style Auto Edit follows and
refuses an existing name; the panel lists the looks, fills the controls on Apply Look without saving, and asks for
a reel with the chosen look."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import style_dna
import style_presets
from style_profiles import StyleProfileStore, profile_from_cuts


def reference(median_s: float = 2.4) -> dict:
    """A measured style whose shots all last ``median_s`` seconds."""
    step = round(median_s * 1000)
    return profile_from_cuts([step * index for index in range(1, 30)], step * 30)


class LookDataTests(unittest.TestCase):
    def test_every_look_is_valid_dna_within_the_music_rule_with_the_hook_on(self):
        self.assertEqual(style_presets.names(), ["clean", "editorial", "cinematic", "energetic", "calm", "documentary"])
        for name in style_presets.names():
            with self.subTest(look=name):
                look = style_presets.get(name)
                self.assertEqual(look["dna"], style_dna.validate(style_presets.LOOKS[name]["dna"]))
                self.assertTrue(style_presets.music_rule_ok(look["dna"]))
                self.assertLessEqual(style_dna.music_db(look["dna"]["music_level"]), style_presets.MUSIC_RULE_DB)
                self.assertTrue(look["dna"]["hook"], "A Shorts look opens with a hook")
                self.assertTrue(look["words"] and look["colour"])
                self.assertNotIn("caption_preset", style_presets.LOOKS[name]["dna"], "The caption look is the owner's")
        self.assertGreater(style_presets.get("energetic")["dna"]["pace"], style_presets.get("calm")["dna"]["pace"])

    def test_apply_keeps_the_owner_s_other_settings_and_refuses_an_unknown_look(self):
        mine = style_dna.validate({"caption_preset": "Brand yellow", "pace": 10})
        out = style_presets.apply("Energetic", mine)
        self.assertEqual((out["caption_preset"], out["pace"], out["words_per_line"]), ("Brand yellow", 75, 2))
        self.assertEqual(style_presets.apply("calm")["pace"], 25, "Over the defaults when no DNA is given")
        with self.assertRaisesRegex(ValueError, "No look named 'loud'"):
            style_presets.apply("loud")

    def test_the_words_describe_the_look_and_the_colour_note_never_decides_a_setting(self):
        for name in style_presets.names():
            text = style_presets.describe(name)
            self.assertIn("Shots of about", text)
            self.assertIn("dB under speech", text)
            self.assertEqual(style_dna.comment_overrides(style_presets.notes_for(name)), {}, name)
        self.assertIn("teal shadows", style_presets.notes_for("cinematic"))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_presets_")
        self.store = StyleProfileStore(Path(self.temporary.name) / "style_profiles")
        self.store.learn("Calm Bayan", reference(6.0), note="reference video")

    def tearDown(self):
        self.temporary.cleanup()

    def test_a_look_never_changes_a_saved_style_until_save_as_style_makes_a_new_one(self):
        versions_before = self.store.versions("Calm Bayan")
        dna_before = self.store.style_dna("Calm Bayan")
        applied = style_presets.apply("cinematic", dna_before)
        self.assertEqual(self.store.versions("Calm Bayan"), versions_before, "Applying a look saves nothing")
        self.assertEqual(self.store.style_dna("Calm Bayan"), dna_before)
        created = self.store.save_as_style("Calm Bayan", "Calm Bayan cinematic", applied)
        self.assertEqual(self.store.style_dna(created)["pace"], 30)
        self.assertEqual(self.store.style_dna(created)["transitions"], "soft")
        self.assertEqual(self.store.style_dna("Calm Bayan"), dna_before, "The source style did not change")
        self.assertEqual(len(self.store.versions("Calm Bayan")), len(versions_before))

    def test_edit_mine_like_this_reel_makes_a_new_style_that_auto_edit_follows(self):
        reel = reference(1.5)
        version = style_presets.learn_reel(self.store, "Like this reel", reel, look="energetic")
        self.assertEqual(version, 1)
        dna = self.store.style_dna("Like this reel")
        self.assertEqual(dna["pace"], style_dna.derive(reel)["pace"], "The reel's measured rhythm wins")
        self.assertEqual((dna["zoom_percent"], dna["words_per_line"], dna["hook"]), (15, 2, True))
        self.assertEqual(self.store.auto_edit_style(), "Like this reel")
        self.assertEqual(self.store.notes("Like this reel"), "Colour look: strong colours and contrast, bright.")
        self.assertEqual(self.store.active("Like this reel")["profile"]["look_name"], "energetic")
        self.assertEqual(len(self.store.versions("Calm Bayan")), 1, "Other styles are untouched")
        plain = style_presets.learn_reel(self.store, "Plain reel", reference(3.0))
        self.assertEqual(plain, 1)
        self.assertTrue(self.store.style_dna("Plain reel")["hook"])
        self.assertEqual(self.store.notes("Plain reel"), "")
        with self.assertRaisesRegex(ValueError, "exists already"):
            style_presets.learn_reel(self.store, "Calm Bayan", reel)
        with self.assertRaisesRegex(ValueError, "could not be measured"):
            style_presets.learn_reel(self.store, "Empty reel", {"shots": {"count": 0}})
        with self.assertRaisesRegex(ValueError, "Name the style"):
            style_presets.learn_reel(self.store, "  ", reel)
        self.assertEqual(self.store.versions("Calm Bayan")[0]["profile"].get("style_dna"), None)


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from style_dna_panel import StyleDnaEditor
        self.editor = StyleDnaEditor()

    def tearDown(self):
        self.editor.deleteLater()
        self.app.processEvents()

    def test_the_preset_list_fills_the_controls_without_saving(self):
        combo = self.editor.look_combo
        self.assertEqual([combo.itemData(i) for i in range(combo.count())], [""] + style_presets.names())
        saved, saved_as = [], []
        self.editor.saveRequested.connect(saved.append)
        self.editor.saveAsStyleRequested.connect(saved_as.append)
        self.editor.apply_look_button.click()
        self.assertIn("Choose a look first", self.editor.message.text())
        self.editor.controls["caption_preset"].setText("Brand yellow")
        combo.setCurrentIndex(combo.findData("energetic"))
        self.editor.apply_look_button.click()
        dna = self.editor.dna()
        self.assertEqual((dna["pace"], dna["words_per_line"], dna["caption_preset"]), (75, 2, "Brand yellow"))
        self.assertIn("Nothing is saved yet", self.editor.message.text())
        self.assertIn("75: shots of about", self.editor.pace_words.text())
        self.assertEqual((saved, saved_as), ([], []), "A look never saves by itself")

    def test_the_reel_button_asks_with_the_chosen_look(self):
        asked = []
        self.editor.reelRequested.connect(asked.append)
        self.editor.reel_button.click()
        self.editor.look_combo.setCurrentIndex(self.editor.look_combo.findData("calm"))
        self.editor.reel_button.click()
        self.assertEqual(asked, ["", "calm"])


if __name__ == "__main__":
    unittest.main()
