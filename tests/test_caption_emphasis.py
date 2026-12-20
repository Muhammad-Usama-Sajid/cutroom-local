"""Key-word emphasis in word-by-word captions (caption_emphasis.py; Phase E rank 9) and the Captions panel's
"Translate..." and "Emphasise key words" buttons (offscreen). The marks live in the caption's word data
(Graphic.emphasis_words / emphasis_color); emphasised_indices is what the renderer reads."""

import os
import unittest
from unittest import mock

os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

import caption_emphasis
from caption_emphasis import DEFAULT_COLOR, emphasised_indices, pick_words, topic_counts
from caption_translate import load_glossary
import captions_panel
from captions_panel import LOOK_FIELDS, CaptionsPanel, TranslateDialog, look_of
import command_catalog
import command_layer
from command_fixtures import basic, brand_kit_fixture
from effects import Graphic, validate_graphic
import motion_templates
from project import clone_data
from quran_captions import VERSE_TRACK

command_catalog.install_commands()
GLOSSARY = load_glossary()


def graphics_on(project, name_start="caption"):
    tracks = {t.id for t in project.tracks if t.name.casefold().startswith(name_start)}
    return [project.source(c.source_id).graphic for c in sorted(project.clips, key=lambda c: c.start_ms)
            if c.track_id in tracks]


class PickWordsTests(unittest.TestCase):
    def test_english_numbers_names_terms_and_topics(self):
        self.assertEqual(pick_words("Pray five times every day", glossary=GLOSSARY), ["five"])
        self.assertEqual(pick_words("We visited Madinah with Ahmed last year", glossary=GLOSSARY),
                         ["Madinah", "Ahmed"])
        self.assertEqual(pick_words("Zakat purifies wealth, so give zakat", glossary=GLOSSARY), ["Zakat"])
        topics = topic_counts(["Patience brings ease", "patience is a light", "keep patience always"])
        self.assertEqual(pick_words("keep patience always", topics=topics, glossary=GLOSSARY), ["patience"])
        self.assertEqual(pick_words("He gave 2,500 rupees to the poor", glossary=GLOSSARY)[0], "2,500")

    def test_names_of_allah_honorifics_stop_words_and_quotations_are_never_chosen(self):
        self.assertNotIn("Allah", pick_words("Allah is the Most Merciful to us", glossary=GLOSSARY))
        self.assertEqual(pick_words("Allah is with us", glossary=GLOSSARY, count=2), [])
        self.assertEqual(pick_words("it is and the of", glossary=GLOSSARY), [])
        chosen = pick_words("The Prophet ﷺ said إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ to Umar", glossary=GLOSSARY)
        self.assertTrue(chosen)
        self.assertFalse({"ﷺ", "إِنَّمَا", "الْأَعْمَالُ", "بِالنِّيَّاتِ"} & set(chosen), chosen)
        self.assertEqual(pick_words("", glossary=GLOSSARY), [])

    def test_urdu_terms_numbers_and_never_allah(self):
        self.assertEqual(pick_words("اللہ نے ہمیں صبر کا حکم دیا", glossary=GLOSSARY)[0], "صبر")
        self.assertNotIn("اللہ", pick_words("اللہ نے ہمیں صبر کا حکم دیا", glossary=GLOSSARY))
        self.assertEqual(pick_words("ہم نے ۵ نمازیں پڑھیں اور زکوٰۃ دی", glossary=GLOSSARY)[:2], ["۵", "زکوٰۃ"])
        self.assertEqual(pick_words("یہ بات تو ہے", glossary=GLOSSARY), [])

    def test_the_renderer_reads_the_positions_of_the_marked_words(self):
        graphic = Graphic(kind="text", text="Zakat purifies wealth, so give zakat.", emphasis_words=["Zakat"])
        self.assertEqual(emphasised_indices(graphic), [0, 5])
        graphic.text = "Give charity"
        self.assertEqual(emphasised_indices(graphic), [], "A word taken out loses its mark")
        self.assertEqual(emphasised_indices(Graphic(kind="text", text="No marks")), [])
        validate_graphic(Graphic(kind="text", text="a b", emphasis_words=["a"], emphasis_color="#ffd400"))
        for bad in ({"emphasis_words": ["two words"]}, {"emphasis_words": [""]}, {"emphasis_color": "yellow"},
                    {"emphasis_words": ["w"] * 51}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_graphic(Graphic(kind="text", text="a b", **bad))

    def test_marks_are_the_words_not_the_look(self):
        self.assertNotIn("emphasis_words", LOOK_FIELDS)
        self.assertIn("emphasis_color", LOOK_FIELDS)
        one = Graphic(kind="text", text="a b", emphasis_words=["a"])
        self.assertEqual(look_of(one), look_of(Graphic(kind="text", text="c d")))


class EmphasiseCommandTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()

    def captions(self, cues):
        payload = motion_templates.default_caption(self.editor.project)
        return self.editor.insert_caption_template(payload, cues)

    def test_marks_every_caption_in_one_undo_and_count_zero_takes_them_away(self):
        self.captions([[20000, 21500, "Pray five times every day"], [22000, 24000, "Zakat purifies wealth"],
                       [25000, 27000, "اللہ نے ہمیں صبر کا حکم دیا"]])
        before = clone_data(self.editor.project)
        marked = command_layer.run(self.editor, "captions.emphasise", {})
        self.assertEqual(marked, 3)
        graphics = graphics_on(self.editor.project)
        self.assertEqual([g.emphasis_words for g in graphics], [["five"], ["Zakat"], ["صبر"]])
        self.assertEqual({g.emphasis_color for g in graphics}, {DEFAULT_COLOR})
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before.to_dict())
        self.editor.redo()
        self.assertEqual(self.editor.emphasise_captions(count=0), 0)
        self.assertEqual([g.emphasis_words for g in graphics_on(self.editor.project)], [[], [], []])
        with self.assertRaisesRegex(ValueError, "No caption has marked words"):
            self.editor.emphasise_captions(count=0)

    def test_colour_from_the_brand_kit_and_only_the_chosen_captions(self):
        ids = self.captions([[20000, 21500, "Pray five times every day"], [22000, 24000, "Zakat purifies wealth"]])
        self.assertEqual(self.editor.emphasise_captions(clip_ids=[ids[1]], color="#1F6FEB"), 1)
        graphics = graphics_on(self.editor.project)
        self.assertEqual(graphics[0].emphasis_words, [])
        self.assertEqual((graphics[1].emphasis_words, graphics[1].emphasis_color), (["Zakat"], "#1f6feb"))
        with self.assertRaisesRegex(ValueError, "already have these key words"):
            self.editor.emphasise_captions(clip_ids=[ids[1]], color="#1f6feb")
        with self.assertRaisesRegex(ValueError, "colour"):
            self.editor.emphasise_captions(color="gold")

    def test_never_inside_a_quran_verse_or_over_recitation(self):
        self.editor.add_quran_captions(self.refs["v1a"], [{"sura": 1, "first": 1, "last": 1, "start_ms": 1000,
                                                           "end_ms": 3000, "certain": True}])
        self.editor.set_source_protected_ranges("src-talk", [[1000, 9000]])
        self.captions([[5000, 7000, "He recited five verses about patience"],
                       [22000, 24000, "Pray five times every day"]])
        verse_before = [g.text for g in graphics_on(self.editor.project, "quran")]
        self.assertEqual(self.editor.emphasise_captions(), 1)
        graphics = graphics_on(self.editor.project)
        self.assertEqual([g.emphasis_words for g in graphics], [[], ["five"]], "Over recitation: no marks")
        self.assertTrue(all(not g.emphasis_words for g in graphics_on(self.editor.project, "quran")))
        self.assertEqual([g.text for g in graphics_on(self.editor.project, "quran")], verse_before)
        verse_clip = next(c for c in self.editor.project.clips
                          if self.editor.project.track(c.track_id).name == VERSE_TRACK)
        with self.assertRaisesRegex(ValueError, "Quran verse captions are never emphasised"):
            self.editor.emphasise_captions(clip_ids=[verse_clip.id])


class CaptionsPanelButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor, self.refs = basic()
        self.panel = CaptionsPanel()
        self.panel.resize(320, 700)
        self.sent, self.groups = [], []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.commandsRequested.connect(lambda label, commands: self.groups.append((label, commands)))
        self.panel.show()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def show(self):
        self.panel.set_context(self.editor.project, 0, self.editor.project.fps)

    def add(self, cues):
        payload = motion_templates.default_caption(self.editor.project)
        return self.editor.insert_caption_template(payload, cues)

    def test_buttons_are_off_without_captions(self):
        self.show()
        self.assertFalse(self.panel.translate_button.isEnabled())
        self.assertFalse(self.panel.emphasise_button.isEnabled())
        self.assertEqual(self.panel.translate_button.text(), "Translate...")
        self.assertEqual(self.panel.emphasise_button.text(), "Emphasise key words")

    def test_emphasise_asks_for_one_command_in_the_brand_kit_accent_and_it_runs(self):
        self.add([[20000, 21500, "Pray five times every day"]])
        self.show()
        self.panel.set_brand_kit(brand_kit_fixture())
        self.assertTrue(self.panel.emphasise_button.isEnabled())
        QTest.mouseClick(self.panel.emphasise_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(self.sent), 1)
        command_id, args = self.sent[0]
        self.assertEqual(command_id, "captions.emphasise")
        accent = brand_kit_fixture()["colors"]["accent"].lower()
        self.assertEqual(args, {"color": accent})
        self.assertEqual(command_layer.run(self.editor, command_id, args, source_name="ui"), 1)
        self.assertEqual(graphics_on(self.editor.project)[0].emphasis_color, accent)

    def test_translate_dialog_and_command(self):
        ids = self.add([[20000, 21500, "صبر بہت اہم ہے"], [22000, 24000, "آج نماز پڑھو"]])
        self.show()
        dialog = TranslateDialog(self.panel, has_open=True, target="en")
        self.assertEqual(dialog.choice(), {"language": "en", "scope": "all", "position": "above"})
        dialog.scope_combo.setCurrentIndex(1)
        dialog.place_combo.setCurrentIndex(1)
        self.assertEqual(dialog.choice(), {"language": "en", "scope": "open", "position": "below"})
        dialog.deleteLater()
        with mock.patch.object(captions_panel.TranslateDialog, "exec",
                                        return_value=QDialog.DialogCode.Accepted):
            QTest.mouseClick(self.panel.translate_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.sent, [("captions.translate", {"language": "en", "position": "above"})])
        self.assertTrue(self.panel.select_caption(ids[1]))
        self.assertTrue(self.panel.send_translate({"language": "en", "scope": "open", "position": "same"}))
        command_id, args = self.sent[-1]
        self.assertEqual(args["clip_ids"], [ids[1]])
        args["engine"] = "fake"  # The window's engine for this video; the test's word list here.
        result = command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(result["captions"], 1)
        self.show()
        self.assertEqual(len(self.panel.rows()), 3, "The translation is a caption track the panel lists")


if __name__ == "__main__":
    unittest.main()
