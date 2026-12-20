"""The Learn panel grouped by the job (plan v2 B7, section 6.6): folding groups that remember their state, the
buttons' words from ui_command_catalog, the Learn report in plain words under the selected style (what to keep,
what carries over, the limits of the evidence), the empty state's one button, and the first group visible without
scrolling at the size a docked panel has on a 1366 x 768 screen."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

import ui_kit
from learn_panel import CATALOG_IDS, LearnPanel, catalog_tip, learn_report
from style_profiles import StyleProfileStore
from ui_command_catalog import UI_COMMANDS

REFERENCE = {"kind": "reference_video", "source": "talk.mp4", "duration_ms": 60000, "cuts_per_minute": 12.0,
             "shots": {"count": 13, "mean_ms": 4600, "median_ms": 4000, "p10_ms": 1500, "p90_ms": 9000, "spread": 0.6},
             "shot_lengths_ms": [500, 1500, 2500, 4000, 4000, 6000, 9000, 14000]}
LIBRARY = {"kind": "creator_library", "source": "Bayans", "videos": 4, "duration_ms": 1_800_000,
           "cuts_per_minute": 24.0, "consistency": 0.7,
           "shots": {"count": 700, "median_ms": 2200, "p10_ms": 800, "p90_ms": 6000, "spread": 0.9},
           "usage": {"transitions_per_cut": 0.5, "speed_changed_share": 0.0, "color_effect_share": 0.1,
                     "audio_cleanup_share": 0.0, "ducking_tracks": 1},
           "look": {"kind": "look", "pictures": 3, "orientation": "vertical", "brightness": 30, "contrast": 20,
                    "saturation": 30, "warmth": 10, "palette": [], "detail_x": 0.5, "detail_y": 0.5},
           "failures": {"bad.mp4": "could not be read"}}


class LearnReportTests(unittest.TestCase):
    def test_one_reference_video_names_its_pace_and_its_limits(self):
        words = learn_report(REFERENCE)
        lines = words.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("What to keep: "))
        self.assertIn("a steady pace: 12.0 cuts a minute and a typical shot of 4.0 s", lines[0])
        self.assertIn("a mixed rhythm", lines[0])
        self.assertTrue(lines[1].startswith("What carries over: "))
        self.assertIn("the pace and the shot length carry to any talk of the same kind", lines[1])
        self.assertTrue(lines[2].startswith("The limits of the evidence: "))
        self.assertIn("measured from one video of 1.0 min: one video shows one mood, not a whole style", lines[2])
        self.assertNotIn("version", lines[2])

    def test_a_creators_library_names_the_tools_the_look_and_every_weakness(self):
        words = learn_report(LIBRARY, versions=3, notes="No B-roll.\nFast cuts.", failures=1)
        keep, carry, limits = words.splitlines()
        self.assertIn("your notes come first (No B-roll.)", keep)
        self.assertIn("a fast pace: 24.0 cuts a minute", keep)
        self.assertIn("a varied rhythm", keep)
        self.assertIn("the tools: fades at most cuts, music ducked under the voice", keep)
        self.assertIn("the look of the pictures: vertical pictures; dark", keep)
        self.assertIn("your notes carry to every video", carry)
        self.assertIn("the tools carry as they are", carry)
        self.assertIn("the look carries only where your pictures are lit and framed the same way", carry)
        self.assertIn("measured from 4 videos (30 min in all)", limits)
        self.assertIn("fewer than 10 videos", limits)
        self.assertIn("differ a lot from each other (consistency 0.70)", limits)
        self.assertIn("1 file could not be read", limits)
        self.assertIn("this is version 3 of the style", limits)
        self.assertNotIn("no pictures were given", limits, "A look was given")

    def test_nothing_measured_says_so_in_plain_words(self):
        words = learn_report({"kind": "references", "videos": 2, "duration_ms": 0, "usage": {}})
        self.assertIn("What to keep: few effects: the cuts do the work.", words)
        self.assertIn("What carries over: nothing yet: learn from more videos, or write notes.", words)
        self.assertIn("no shots could be measured", words)
        self.assertIn("no pictures were given, so the look is not part of this style", words)
        for line in words.splitlines():
            self.assertTrue(line.endswith("."), line)


class LearnPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_learn_panel_b7_")
        self.folder = Path(self.temporary.name) / "style_profiles"
        self.store = lambda: StyleProfileStore(self.folder)

    def tearDown(self):
        self.app.processEvents()
        self.temporary.cleanup()

    def panel(self, memory=None) -> LearnPanel:
        panel = LearnPanel(self.store, memory=memory or ui_kit.PanelMemory())
        self.addCleanup(panel.deleteLater)
        return panel

    def test_the_groups_follow_the_job_and_every_button_has_its_catalog_words(self):
        panel = self.panel()
        self.assertEqual(list(panel.groups), ["learn", "style", "dna", "notes", "share"])
        self.assertEqual([group.title for group in panel.groups.values()],
                         ["Learn a style", "This style", "Style DNA", "Your notes and rules", "Share"])
        learn = panel.groups["learn"]
        for button in (panel.references_button, panel.video_button, panel.timeline_button, panel.folder_button):
            self.assertTrue(learn.body.isAncestorOf(button), button.text())
        share = panel.groups["share"]
        for button in (panel.export_button, panel.import_button, panel.fonts_button):
            self.assertTrue(share.body.isAncestorOf(button), button.text())
        self.assertTrue(panel.groups["dna"].body.isAncestorOf(panel.dna_editor))
        self.assertTrue(panel.groups["dna"].body.isAncestorOf(panel.version_combo))
        self.assertTrue(panel.groups["style"].body.isAncestorOf(panel.report))
        for key, command_id in CATALOG_IDS.items():
            self.assertIn(command_id, UI_COMMANDS, key)
            self.assertEqual(panel.buttons[key].toolTip(), catalog_tip(command_id), key)
        self.assertIs(panel.references_button.property("primary"), True)

    def test_the_groups_remember_their_state(self):
        memory = ui_kit.PanelMemory()
        first = self.panel(memory)
        first.groups["share"].header.click()
        self.assertFalse(first.groups["share"].is_open())
        self.assertEqual(memory.get("learn.share"), False)
        second = self.panel(memory)
        self.assertFalse(second.groups["share"].is_open())
        self.assertTrue(second.groups["learn"].is_open())

    def test_the_learn_report_sits_under_the_selected_style_and_the_empty_state_learns(self):
        panel = self.panel()
        self.assertTrue(panel.empty_hint.isVisibleTo(panel))
        self.assertEqual(panel.empty_hint.button.text(), "Learn from Many Videos…")
        asked = []
        panel.learnReferencesRequested.connect(lambda: asked.append(1))
        panel.empty_hint.button.click()
        self.assertEqual(asked, [1])
        self.assertEqual(panel.report.text(), "")
        self.store().learn("Bayan", REFERENCE, note="first")
        self.store().learn("Bayan", dict(REFERENCE, cuts_per_minute=15.0), note="second")
        self.store().set_notes("Bayan", "Jump cut every sentence.")
        panel.refresh()
        self.assertEqual(panel.selected(), "Bayan")
        self.assertFalse(panel.empty_hint.isVisibleTo(panel))
        words = panel.report.text()
        self.assertEqual(words, learn_report(dict(REFERENCE, cuts_per_minute=15.0), versions=2,
                                             notes="Jump cut every sentence."))
        self.assertIn("your notes come first (Jump cut every sentence.)", words)
        self.assertIn("this is version 2 of the style", words)
        self.assertEqual(panel.version_combo.count(), 2)

    def test_the_first_group_is_visible_without_scrolling_in_a_dock_on_a_1366_by_768_screen(self):
        panel = self.panel()
        panel.resize(560, 520)
        panel.show()
        self.app.processEvents()
        learn = panel.groups["learn"]
        shown = QRect(learn.mapTo(panel, learn.rect().topLeft()), learn.size())
        self.assertTrue(panel.rect().contains(shown), f"Learn a style at {shown} in {panel.rect()}")
        self.assertTrue(learn.body.isVisible())
        buttons = [panel.references_button, panel.video_button, panel.timeline_button, panel.folder_button]
        rects = [QRect(button.mapTo(panel, button.rect().topLeft()), button.size()) for button in buttons]
        for index, first in enumerate(rects):
            self.assertTrue(panel.rect().contains(first), (buttons[index].text(), first))
            for second in rects[index + 1:]:
                self.assertFalse(first.intersects(second), (first, second))
        self.assertLessEqual(panel.minimumSizeHint().width(), 560)


if __name__ == "__main__":
    unittest.main()
