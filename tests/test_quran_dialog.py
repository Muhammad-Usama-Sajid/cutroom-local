"""The Quran Verse Captions dialog (quran_dialog.py): the list of matches, the owner's correction, Apply as one
command and one undo, and Kanzul Iman's import and download (no network: a fake fetch, sockets off)."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

import command_catalog
import command_layer
from command_fixtures import basic
from quran_captions import TRANSLATION_TRACK, VERSE_TRACK, captions_of
from quran_dialog import QuranCaptionsDialog
from quran_match import Match
import quran_text
from tests.test_quran_text import NoNetwork, fake_kanzul_iman

command_catalog.install_commands()
QURAN = quran_text.load()


def ui_apply(editor):
    """What the window's _edit does for the dialog: the owner's "ui" source."""
    def apply(operation):
        with command_layer.source(editor, "ui"):
            operation()
        return True
    return apply


class QuranDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-quran-dialog-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.editor, self.refs = basic()
        self.dialog = QuranCaptionsDialog(None, self.editor, self.refs["v1a"], self.folder / "data",
                                          apply=ui_apply(self.editor), models=[], has_whisper=False)
        self.addCleanup(self.dialog.deleteLater)

    def matches(self):
        return [Match(1, 1, 7, 1000, 5000, 0.93, True, verse_times=[[1000 + 500 * i, 1500 + 500 * i]
                                                                     for i in range(7)]),
                Match(2, 255, 255, 6000, 9000, 0.52, False, reason="the recognised words differ from the verse")]

    def test_the_list_shows_reference_confidence_and_certain_or_check(self):
        self.dialog.set_matches(self.matches())
        table = self.dialog.table
        self.assertEqual(table.rowCount(), 2)
        self.assertEqual([table.item(row, 2).text() for row in range(2)], ["Al-Fatiha 1:1-7", "Al-Baqarah 2:255"])
        self.assertEqual([table.item(row, 3).text() for row in range(2)], ["93 %", "52 %"])
        self.assertEqual(table.item(0, 4).text(), "certain")
        self.assertTrue(table.item(1, 4).text().startswith("check - the recognised words differ"))
        self.assertEqual(table.item(0, 1).text(), "0:01.0")
        self.assertIn("1 certain, 1 to check", self.dialog.status.text())
        self.assertFalse(self.dialog.find_button.isEnabled(), "No speech model and no transcript here")

    def test_apply_makes_captions_and_a_marker_in_one_undo_step(self):
        self.dialog.set_matches(self.matches())
        self.assertTrue(self.dialog.apply_ticked())
        project = self.editor.project
        verses = [text for _s, _e, track, text in captions_of(project) if track == VERSE_TRACK]
        self.assertEqual(verses, [QURAN.verse(1, verse) for verse in range(1, 8)])
        self.assertEqual(project.markers[-1].name, "Possible: Al-Baqarah 2:255 - check")
        self.assertEqual(project.source("src-talk").protected_ranges, [[1000, 5000], [6000, 9000]])
        _labels, index = self.editor.history()
        self.assertEqual(index, 1)
        self.editor.undo()
        self.assertEqual(captions_of(self.editor.project), [])

    def test_an_unticked_match_is_left_out(self):
        self.dialog.set_matches(self.matches())
        self.dialog.table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        self.dialog.apply_ticked()
        self.assertEqual([marker.name for marker in self.editor.project.markers], ["Chapter 1"])

    def test_the_owner_corrects_or_confirms_a_match(self):
        self.dialog.set_matches(self.matches())
        self.dialog.table.selectRow(1)
        self.dialog.sura_combo.setCurrentIndex(111)  # Al-Ikhlas
        self.dialog.first_spin.setValue(1)
        self.dialog.last_spin.setValue(4)
        self.dialog.use_chosen_verses()
        self.assertEqual(self.dialog.table.item(1, 2).text(), "Al-Ikhlas 112:1-4")
        self.assertEqual(self.dialog.table.item(1, 4).text(), "certain (chosen by you)")
        self.dialog.apply_ticked()
        verses = [text for _s, _e, track, text in captions_of(self.editor.project) if track == VERSE_TRACK]
        self.assertEqual(verses[-4:], [QURAN.verse(112, verse) for verse in range(1, 5)])
        self.assertEqual([marker.name for marker in self.editor.project.markers], ["Chapter 1"])

        dialog = QuranCaptionsDialog(None, self.editor, self.refs["v1b"], self.folder / "data",
                                     apply=ui_apply(self.editor), models=[], has_whisper=False)
        self.addCleanup(dialog.deleteLater)
        dialog.set_matches([Match(1, 1, 7, 20000, 26000, 0.6, False, reason="the recognised words differ")])
        dialog.table.selectRow(0)
        dialog.confirm_selected()
        self.assertTrue(dialog.matches[0].certain)
        dialog.add_for_whole_clip()
        self.assertEqual((dialog.matches[1].start_ms, dialog.matches[1].end_ms), (20000, 30000))

    def test_verses_from_the_transcript_already_on_the_media(self):
        words = [[1000 + 300 * index, 1250 + 300 * index, token]  # 29 words, all inside the clip (media 0-10 s)
                 for index, token in enumerate(" ".join(QURAN.verse(1, v) for v in range(1, 8)).split(" "))]
        self.editor.set_source_transcript("src-talk", [[1000, 9700, "line"]], words)
        dialog = QuranCaptionsDialog(None, self.editor, self.refs["v1a"], self.folder / "data",
                                     apply=ui_apply(self.editor), models=[], has_whisper=False)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.words_combo.currentData(), ("transcript", ""))
        dialog.find_verses()
        self.assertEqual([item.reference for item in dialog.matches], ["Al-Fatiha 1:1-7"])

    def test_kanzul_iman_is_imported_and_its_line_is_applied(self):
        copy = self.folder / "kanzul.txt"
        copy.write_bytes(fake_kanzul_iman())
        with mock.patch("quran_dialog.QFileDialog.getOpenFileName", return_value=(str(copy), "")):
            self.dialog.import_kanzul_iman()
        self.assertIn("ready (your copy", self.dialog.kanzul_status.text())
        self.dialog.set_matches(self.matches()[:1])
        self.dialog.apply_ticked()
        lines = [text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK]
        self.assertEqual(lines[1], "ترجمہ 1:2 آزمائشی سطر\nAl-Fatiha 1:2")

    def test_only_the_recited_part_unticks_words_of_the_kanzul_iman_line(self):
        """Decision R22: the whole line by default; the owner unticks words (only removing), one undo each."""
        copy = self.folder / "kanzul.txt"
        copy.write_bytes(fake_kanzul_iman())
        with mock.patch("quran_dialog.QFileDialog.getOpenFileName", return_value=(str(copy), "")):
            self.dialog.import_kanzul_iman()
        self.assertFalse(self.dialog.keep_button.isEnabled(), "No Kanzul Iman caption yet")
        self.dialog.set_matches([Match(1, 2, 2, 1000, 5000, 0.93, True)])
        self.dialog.apply_ticked()
        dialog = self.dialog
        self.assertEqual(dialog.line_combo.count(), 1)
        self.assertIn("Al-Fatiha 1:2", dialog.line_combo.currentText())
        words = ["ترجمہ", "1:2", "آزمائشی", "سطر"]
        self.assertEqual([dialog.word_list.item(row).text() for row in range(dialog.word_list.count())], words)
        self.assertEqual(dialog.ticked_words(), [0, 1, 2, 3], "The whole line by default")
        dialog.word_list.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.assertTrue(dialog.keep_ticked_words())
        lines = [text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK]
        self.assertEqual(lines, ["ترجمہ آزمائشی سطر\nAl-Fatiha 1:2"])
        self.assertEqual(dialog.ticked_words(), [0, 2, 3], "The list shows what the caption keeps")
        self.assertEqual(self.editor.history()[1], 2, "Apply, then Keep: two undo steps")
        for row in range(dialog.word_list.count()):
            dialog.word_list.item(row).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(dialog.keep_ticked_words())
        self.assertIn("at least one word", dialog.status.text())
        self.assertTrue(dialog.show_whole_line())
        lines = [text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK]
        self.assertEqual(lines, ["ترجمہ 1:2 آزمائشی سطر\nAl-Fatiha 1:2"])

    def test_the_english_kanz_ul_iman_is_used_only_after_its_permission_is_recorded(self):
        """Decision 63 (question 115): the English line only with the permission (who, when) AND the checked
        text; until then English tracks show the reference only. Nothing is downloaded."""
        from project import Editor
        dialog = self.dialog
        self.assertIsNone(self.editor.quran_translation_english)
        self.assertIn("no permission recorded", dialog.english_status.text())
        english = self.folder / "english.txt"
        english.write_bytes(fake_kanzul_iman(basmala="In the name of Allah, the Most Gracious").replace(
            "ترجمہ".encode("utf-8"), b"English"))
        with mock.patch("quran_dialog.QFileDialog.getOpenFileName", return_value=(str(english), "")):
            self.assertTrue(dialog.import_english())
        self.assertIsNone(self.editor.quran_translation_english, "The text alone is not enough")
        self.assertIn("the English text is imported", dialog.english_status.text())
        dialog.permission_who.setText("   ")
        self.assertFalse(dialog.record_english_permission())
        self.assertIn("who gave the permission", dialog.status.text())
        dialog.permission_who.setText("The translator's publisher")
        dialog.permission_date.setDate(QDate(2026, 11, 14))
        self.assertTrue(dialog.record_english_permission())
        self.assertIn("permission from The translator's publisher on 2026-11-14", dialog.english_status.text())
        self.assertIs(self.editor.quran_translation_english, dialog.english)
        record = json.loads((self.folder / "data" / "quran" / "en.kanzuliman.permission.json").read_text("utf-8"))
        self.assertEqual((record["who"], record["when"]), ("The translator's publisher", "2026-11-14"))
        self.editor.add_quran_captions(self.refs["v1a"], [{"sura": 1, "first": 2, "last": 2, "start_ms": 1000,
                                                           "end_ms": 3000, "certain": True}])
        self.editor.translate_captions("en", engine="fake")
        project = self.editor.project
        lines = [project.source(clip.source_id).graphic.text for clip in project.clips
                 if project.track(clip.track_id).name == "Captions (English)"]
        self.assertEqual(lines, ["English 1:2 آزمائشی سطر\nAl-Fatiha 1:2"])
        with self.assertRaisesRegex(ValueError, "not downloaded"):
            dialog.english.download()
        with self.assertRaisesRegex(ValueError, "future"):
            dialog.english.record_permission("Someone", "2999-01-01")
        again = QuranCaptionsDialog(None, Editor(self.editor.project), self.refs["v1a"], self.folder / "data",
                                    apply=ui_apply(self.editor), models=[], has_whisper=False)
        self.addCleanup(again.deleteLater)
        self.assertEqual(again.permission_who.text(), "The translator's publisher", "Kept on this PC")
        self.assertIsNotNone(again.editor.quran_translation_english)

    def test_kanzul_iman_is_downloaded_only_after_the_owner_agrees(self):
        fetched = []

        def fake_fetch(url, *, cancel_event=None):
            fetched.append(url)
            return fake_kanzul_iman()
        with NoNetwork(), mock.patch("quran_text.fetch_url", fake_fetch):
            with mock.patch("quran_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                self.dialog.get_kanzul_iman()
            self.assertIsNone(self.dialog.job)
            self.assertEqual(fetched, [])
            with mock.patch("quran_dialog.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
                self.dialog.get_kanzul_iman()
            job = self.dialog.job
            self.assertIsNotNone(job)
            job.wait(10000)
            for _ in range(50):
                self.app.processEvents()
                if self.dialog.job is None:
                    break
        self.assertEqual(fetched, [quran_text.KANZUL_IMAN_URL])
        self.assertTrue(self.dialog.kanzul.available())
        self.assertIn("ready", self.dialog.kanzul_status.text())


class WindowEnglishKanzulImanTests(unittest.TestCase):
    """Decision 63: the window gives its editor the English Kanz ul Iman when it starts, so captions.translate (the
    menu, Auto Edit, MCP) uses it without the Quran Verse Captions dialog being opened first."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self, data):
        import main_window
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)

        def close():
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()
        self.addCleanup(close)
        return window

    def test_the_window_sets_the_english_translation_only_when_it_may_be_used(self):
        from quran_dialog import EnglishKanzulIman
        folder = Path(tempfile.mkdtemp(prefix="cutroom-quran-window-"))
        self.addCleanup(shutil.rmtree, folder, True)
        self.assertIsNone(self.window(folder / "none").editor.quran_translation_english, "Nothing recorded")
        data = folder / "data"
        english = folder / "english.txt"
        english.write_bytes(fake_kanzul_iman(basmala="In the name of Allah, the Most Gracious").replace(
            "ترجمہ".encode("utf-8"), b"English"))
        store = EnglishKanzulIman(data)
        store.import_file(english)
        self.assertIsNone(self.window(data).editor.quran_translation_english, "The text alone is not enough")
        store.record_permission("The translator's publisher", "2026-11-14")
        given = self.window(data).editor.quran_translation_english
        self.assertIsInstance(given, EnglishKanzulIman)
        self.assertEqual(given.line(1, 2), "English 1:2 آزمائشی سطر")


if __name__ == "__main__":
    unittest.main()
