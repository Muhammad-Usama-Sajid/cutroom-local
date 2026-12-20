"""The posting note of each made Short (the Nafay 3D study, row 17; shorts_finder.posting_note): a title, a caption
of one or two sentences, 3-6 hashtags and why it works. It goes into the Publishing extension's options of the
Short's sequence (only empty fields: what the owner set stays), the Publish package takes it for the fields left
empty, the offline hashtags drop fillers and keep Urdu in Urdu letters, an Islamic video's note has no music or trend
tag and no invented Quran or hadith reference, the ranking model's caption is used when it passes the checks (a bad
one falls back), and the Find Shorts window shows each note with a Copy posting note button (the clipboard,
offscreen). No network, no model, no app data folder."""

import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import shorts_finder as sf
from shorts_dialog import FindShortsDialog

try:  # The suite (unittest discover -s tests) has the tests folder on the path; a single run has the project's.
    from test_shorts_finder import Model, loud_signals, talk_editor
    from test_shorts_finder_ui import Window
except ImportError:
    from tests.test_shorts_finder import Model, loud_signals, talk_editor
    from tests.test_shorts_finder_ui import Window

APP = QApplication.instance() or QApplication([])
REPO = Path(__file__).resolve().parents[1]
URDU = "زکوٰۃ مال کو پاک کرتی ہے اور زکوٰۃ غریبوں کا حق ہے۔"


def load_publishing():
    """The Publishing extension's module, loaded as its own tests load it (one module object for both)."""
    full = "cutroom_extension_publishing.publishing"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, REPO / "extensions" / "publishing" / "publishing.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def charity(title="Charity"):
    """The charity topic of the test talk (sentences 12-23), as the finder gives it."""
    return sf.Candidate(12 * 5000 - sf.HANDLE_MS, 23 * 5000 + 4500 + sf.HANDLE_MS, title, "One topic, 1:00 to 2:00.",
                        80, 12, 23)


class KeptForPublishingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cutroom-posting-note-")
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)             # Stands for Cutroom's data folder.
        self.folder = self.data / "extensions-data" / "publishing"   # The extension's own data folder.
        self.publishing = load_publishing()

    def make(self):
        editor, _talk = talk_editor()
        postings = []
        made, failed = sf.make_shorts(editor, [charity()], postings=postings)
        self.assertEqual((made, failed), (["Short - Charity"], []))
        return editor, postings

    def test_a_made_short_has_title_description_and_hashtags_in_its_publishing_options(self):
        editor, postings = self.make()
        self.assertEqual(len(postings), 1)
        note = postings[0]
        self.assertEqual((note.sequence, note.title), ("Short - Charity", "Charity"))
        self.assertTrue(note.caption.startswith("Charity teaches zakat through orphans."), note.caption)
        self.assertLessEqual(len(note.caption), sf.CAPTION_CHARS)
        self.assertEqual(note.why, "One topic, 1:00 to 2:00.")
        self.assertFalse(note.model_caption or note.model_hashtags, "No model: the offline note")
        changed = sf.save_posting_notes(self.data, editor.project.id, postings)
        self.assertEqual(changed, ["Short - Charity"])
        self.assertTrue((self.folder / self.publishing.SEQUENCE_OPTIONS_FILE).is_file())
        kept = self.publishing.sequence_options(self.folder, editor.project.id, "Short - Charity")
        self.assertEqual(kept["title"], "Charity")
        self.assertEqual(kept["description"], note.caption)
        self.assertEqual(kept["hashtags"], note.hashtags)
        self.assertTrue(3 <= len(kept["hashtags"]) <= 6, kept["hashtags"])
        self.assertIn("#Zakat", kept["hashtags"])
        self.assertTrue(all(tag.startswith("#") for tag in kept["hashtags"]))
        self.assertNotIn("#Through", kept["hashtags"], "A word that says nothing alone")
        self.assertEqual(kept["why"], note.why)
        self.assertEqual(self.publishing.sequence_options(self.folder, editor.project.id, "Sequence 1")["title"], "",
                         "The main edit gets nothing")
        lines = note.text().splitlines()
        self.assertEqual(lines[0], "Title: Charity")
        self.assertEqual(lines[1], f"Caption: {note.caption}")
        self.assertEqual(lines[2], "Hashtags: " + " ".join(note.hashtags))
        self.assertEqual(lines[3], "Why it works: One topic, 1:00 to 2:00.")

    def test_an_option_the_owner_already_set_is_kept(self):
        editor, postings = self.make()
        project_id = editor.project.id
        self.publishing.set_sequence_options(self.folder, project_id, "Short - Charity",
                                             {"title": "My own title", "hashtags": ["mine"]})
        sf.save_posting_notes(self.data, project_id, postings)
        kept = self.publishing.sequence_options(self.folder, project_id, "Short - Charity")
        self.assertEqual(kept["title"], "My own title", "What the owner set stays")
        self.assertEqual(kept["hashtags"], ["#mine"])
        self.assertEqual(kept["description"], postings[0].caption, "An empty field is filled")
        self.publishing.set_sequence_options(self.folder, project_id, "Short - Charity", {"description": "Mine."})
        self.assertEqual(sf.save_posting_notes(self.data, project_id, postings), [], "Nothing left to fill")
        self.assertEqual(self.publishing.sequence_options(self.folder, project_id, "Short - Charity")["description"],
                         "Mine.")
        with self.assertRaises(self.publishing.PublishError):
            self.publishing.set_sequence_options(self.folder, project_id, "Short - Charity", {"privacy": "public"})

    def test_a_damaged_options_file_is_kept_aside_and_never_saved_over(self):
        editor, postings = self.make()
        project_id = editor.project.id
        self.publishing.set_sequence_options(self.folder, project_id, "Short - Other", {"title": "His own title"})
        self.publishing.set_sequence_options(self.folder, project_id, "Short - Other", {"description": "His text."})
        path = self.folder / self.publishing.SEQUENCE_OPTIONS_FILE
        path.write_text('{"format": "cutroom-publish-sequence-options", "sequ', encoding="utf-8")  # A power-off.
        with self.assertLogs("cutroom", "WARNING"):
            sf.save_posting_notes(self.data, project_id, postings)
        aside = list(self.folder.glob("sequence_options.damaged-*.json"))
        self.assertEqual(len(aside), 1, "The damaged file is kept aside")
        kept = self.publishing.sequence_options(self.folder, project_id, "Short - Other")
        self.assertEqual(kept["title"], "His own title", "The last good copy came back; his title is not lost")
        self.assertEqual(self.publishing.sequence_options(self.folder, project_id, "Short - Charity")["title"],
                         "Charity")
        path.write_text("not json", encoding="utf-8")
        with self.assertLogs("cutroom", "WARNING"):
            self.publishing.set_sequence_options(self.folder, project_id, "Short - Charity", {"title": "New"})
        self.assertEqual(len(list(self.folder.glob("sequence_options.damaged-*.json"))), 2)
        self.assertEqual(self.publishing.sequence_options(self.folder, project_id, "Short - Other")["title"],
                         "His own title", "The Publishing side restores the backup too")

    def test_the_publish_package_takes_the_kept_options_for_the_fields_left_empty(self):
        publishing = self.publishing
        api = types.SimpleNamespace(data_dir=self.folder, settings={}, log=logging.getLogger("test.posting"))
        pub = publishing.Publisher(api)
        editor, _refs = pub.fixture_editor()
        project = editor.project
        publishing.set_sequence_options(editor.publishing_data, project.id, project.sequence_name,
                                        {"title": "Zakat cleans wealth", "description": "Why zakat matters.",
                                         "hashtags": ["#Zakat", "Charity"]})
        package = pub.prepare("folder", {}, editor=editor)
        self.assertEqual((package["title"], package["description"]), ("Zakat cleans wealth", "Why zakat matters."))
        self.assertEqual(package["hashtags"], ["#Zakat", "#Charity"])
        typed = pub.prepare("folder", {"title": "Typed", "description": "Typed text.", "hashtags": ["#Own"]},
                            editor=editor)
        self.assertEqual((typed["title"], typed["description"], typed["hashtags"]),
                         ("Typed", "Typed text.", ["#Own"]), "What the owner typed wins")
        self.assertIn("#Zakat", publishing.final_description(package), "The folder package's text has them")


class OfflineNoteTests(unittest.TestCase):
    def test_the_offline_hashtags_drop_fillers_and_keep_urdu(self):
        tags = sf.offline_hashtags(["Um, basically the zakat purifies wealth through giving.", URDU])
        self.assertEqual(tags[0], "#زکوۃ", "Said twice, in Urdu letters (marks dropped, never transliterated)")
        self.assertEqual(tags[1:], ["#Zakat", "#Purifies", "#Wealth", "#Giving"])
        for filler in ("#Um", "#Basically", "#The", "#Through", "#ہے", "#اور", "#کرتی"):
            self.assertNotIn(filler, tags)
        urdu_only = sf.offline_hashtags([URDU])
        self.assertEqual(urdu_only[:3], ["#زکوۃ", "#مال", "#پاک"])
        self.assertTrue(all(not any("a" <= c.casefold() <= "z" for c in tag) for tag in urdu_only))

    def test_the_offline_caption_is_the_first_sentences_without_fillers(self):
        self.assertEqual(sf.offline_caption(["So um, zakat cleans wealth.", "It is a right of the poor.", "More."]),
                         "Zakat cleans wealth. It is a right of the poor.")
        long_first = "Zakat " + "cleans the wealth of the giver and the heart of the one who gives " * 4 + "."
        caption = sf.offline_caption([long_first, "Second."])
        self.assertLessEqual(len(caption), sf.CAPTION_CHARS + 3)
        self.assertTrue(caption.endswith("..."), caption)
        self.assertNotIn("Second", caption)

    def test_an_islamic_videos_note_has_no_music_tag(self):
        words = ["Music and song pull the heart away. Music is loud, a song is a trend, the heart wants music.",
                 "Patience brings the heart back to patience."]
        self.assertIn("#Music", sf.offline_hashtags(words), "Another video may have it")
        tags = sf.offline_hashtags(words, islamic=True)
        for banned in ("#Music", "#Song", "#Trend"):
            self.assertNotIn(banned, tags)
        self.assertIn("#Patience", tags)
        candidate = sf.Candidate(0, 30000, "Patience", "why.", 70, text=" ".join(words),
                                 hashtags=["Music", "Viral", "Trending", "LofiBeats", "Patience", "SurahBaqarah"])
        note = sf.posting_note(candidate, words, " ".join(words), islamic=True, sequence="Short - Patience")
        self.assertNotIn("#Music", note.hashtags)
        self.assertNotIn("#Viral", note.hashtags)
        self.assertNotIn("#SurahBaqarah", note.hashtags, "A surah the passage does not say is never named")
        self.assertIn("#Patience", note.hashtags)
        self.assertTrue(3 <= len(note.hashtags) <= 6, note.hashtags)

    def test_a_made_shorts_note_never_quotes_a_protected_part(self):
        """A recitation's words come only from a verified source: the note's caption and tags skip them."""
        editor, _talk = talk_editor({12: "Bismillah hir rahman nir raheem recited here."},
                                    protected=[[60000, 64500]])
        postings = []
        sf.make_shorts(editor, [charity()], postings=postings)
        note = postings[0]
        self.assertNotIn("Bismillah", note.caption)
        self.assertNotIn("#Bismillah", note.hashtags)
        self.assertTrue(note.caption.startswith("Zakat teaches orphans through giving."), note.caption)


class ModelNoteTests(unittest.TestCase):
    def ranked(self, row, islamic=False):
        candidates = [sf.Candidate(0, 30000, "Title one", "why.", 60, id=1, text="Zakat cleans wealth and the heart."),
                      sf.Candidate(40000, 70000, "Title two", "why.", 50, id=2, text="Patience is light.")]
        ranker = Model({"ranked": [{"id": 1, "title": "Zakat cleans", "why": "A clear promise.", **row}]})
        ordered, _words = sf.rank_candidates(candidates, ranker=ranker, islamic=islamic)
        return ordered, ranker

    def test_the_models_caption_and_hashtags_are_used_when_given(self):
        ordered, ranker = self.ranked({"caption": "Zakat cleans your wealth and your heart.",
                                       "hashtags": ["#Zakat", "Charity", "Sadaqah", "zakat"]})
        best = ordered[0]
        self.assertEqual(best.caption, "Zakat cleans your wealth and your heart.")
        self.assertEqual(ordered[1].caption, "", "Only the ranked ones carry the model's note")
        prompt = ranker.prompts[0][1]
        self.assertIn("a caption for posting it", prompt)
        self.assertIn("3 to 6 hashtags", prompt)
        self.assertNotIn("Islamic talk", prompt)
        items = sf.rank_schema()["properties"]["ranked"]["items"]
        self.assertIn("caption", items["required"])
        self.assertIn("hashtags", items["required"])
        note = sf.posting_note(best, sequence="Short - Zakat cleans")
        self.assertTrue(note.model_caption and note.model_hashtags)
        self.assertEqual(note.caption, "Zakat cleans your wealth and your heart.")
        self.assertEqual(note.hashtags, ["#Zakat", "#Charity", "#Sadaqah"], "Each once")
        self.assertEqual(note.why, "A clear promise. why.")
        _ordered, ranker = self.ranked({"caption": "c.", "hashtags": []}, islamic=True)
        self.assertIn(sf.ISLAMIC_NOTE_RULE.strip(), ranker.prompts[0][1])

    def test_a_bad_caption_or_bad_hashtags_fall_back_to_the_offline_note(self):
        offline = sf.posting_note(sf.Candidate(0, 30000, "Zakat", "why.", 60,
                                               text="Zakat cleans wealth and the heart."))
        for caption in ("#Zakat cleans wealth.", "x" * (sf.MODEL_CAPTION_CHARS + 1), "One. Two. Three. Four.",
                        "As Surah Baqarah 2:261 says, giving grows.", "See https://example.org now.", 42, None, ""):
            ordered, _ranker = self.ranked({"caption": caption, "hashtags": "not a list"})
            note = sf.posting_note(ordered[0])
            self.assertFalse(note.model_caption, caption)
            self.assertEqual(note.caption, offline.caption, caption)
            self.assertFalse(note.model_hashtags)
            self.assertEqual(note.hashtags, offline.hashtags)
        ordered, _ranker = self.ranked({"caption": "Giving with music in the heart.", "hashtags": []}, islamic=True)
        self.assertFalse(sf.posting_note(ordered[0], islamic=True).model_caption, "No music word in an Islamic note")
        said = sf.Candidate(0, 30000, "Zakat", "why.", 60, text="In Surah Baqarah 2:261 Allah speaks of giving.",
                            caption="Surah Baqarah 2:261 on giving.")
        self.assertTrue(sf.posting_note(said).model_caption, "A reference the passage says is fine")
        ordered, _ranker = self.ranked({})   # Fields missing: the offline note.
        self.assertEqual(sf.posting_note(ordered[0]).caption, offline.caption)


class DialogNoteTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(FindShortsDialog, "synchronous", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        temporary = tempfile.TemporaryDirectory(prefix="cutroom-posting-dialog-")
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name)

    def test_the_dialog_shows_each_note_and_copies_it(self):
        editor = talk_editor()[0]
        window = Window(editor)
        window.data_dir = self.data
        with mock.patch.object(sf, "measure", return_value=loud_signals(editor.project.duration_ms)):
            dialog = FindShortsDialog(window)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.notes_area.isHidden())
        dialog.make()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(len(dialog.postings), 1)
        note = dialog.postings[0]
        self.assertEqual(note.sequence, editor.project.sequence_name)
        self.assertFalse(dialog.notes_area.isHidden(), "The notes show in place of the list")
        self.assertTrue(dialog.table.isHidden())
        shown = [label.text() for label in dialog.notes_box.findChildren(type(dialog.note))]
        self.assertIn(note.text(), shown)
        self.assertIn(note.sequence, shown)
        self.assertIn("Hashtags: #", note.text())
        self.assertFalse(dialog.make_button.isEnabled(), "Made: nothing more to make here")
        self.assertIn("ready in the Publish panel", dialog.status.text())
        stored = json.loads((self.data / "extensions-data" / "publishing" / "sequence_options.json")
                            .read_text(encoding="utf-8"))
        record = stored["sequences"][f"{editor.project.id}::{note.sequence}"]
        self.assertEqual(record["options"]["title"], note.title)
        clipboard = QApplication.clipboard()
        self.addCleanup(clipboard.clear)
        self.assertEqual([button.text() for button in dialog.copy_buttons], ["Copy posting note"])
        dialog.copy_buttons[0].click()
        self.assertEqual(clipboard.text(), note.text())
        self.assertEqual(dialog.status.text(), f"Copied the posting note of '{note.sequence}'.")

    def test_without_a_data_folder_the_note_still_shows(self):
        editor = talk_editor()[0]
        with mock.patch.object(sf, "measure", return_value=loud_signals(editor.project.duration_ms)):
            dialog = FindShortsDialog(Window(editor))
        self.addCleanup(dialog.deleteLater)
        dialog.make()
        self.assertEqual(len(dialog.copy_buttons), 1)
        self.assertEqual(dialog.status.text(), "")


if __name__ == "__main__":
    unittest.main()
