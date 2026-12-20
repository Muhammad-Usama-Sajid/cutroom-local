"""The second ear in the Quran dialog and the quran.captions command (quran_dialog, quran_captions, quran_asr hooks;
decisions X3, X4): agreement makes a certain caption, disagreement an orange marker, the old path without the model,
the download only after the owner agrees, the verified words' times on the captions, and the command's safety from a
plan or an agent. No network; the real model on test_media's Al-Fatiha when it is there."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")

from PySide6.QtWidgets import QApplication, QMessageBox

import command_catalog
import command_layer
from command_fixtures import basic
import quran_asr
import quran_captions
from quran_captions import VERSE_TRACK, captions_of, match_arguments, recited_tokens
import quran_dialog
from quran_dialog import QuranCaptionsDialog
import quran_match
from quran_match import Match
import quran_text
from tests.test_quran_asr import RECITATION, char_vocab, emission, heard_from, real_model_folder

command_catalog.install_commands()
QURAN = quran_text.load()


def ui_apply(editor):
    def apply(operation):
        with command_layer.source(editor, "ui"):
            operation()
        return True
    return apply


def fatiha_words(start: int = 1000, step: int = 250) -> list[list]:
    """[start_ms, end_ms, word] for every verified word of Al-Fatiha 1:1-7, ``step`` ms apart."""
    keys = recited_tokens(QURAN, 1, 1, 7)
    return [[start + step * index, start + step * index + step - 50, QURAN.verse(1, verse).split(" ")[token]]
            for index, (verse, token) in enumerate(keys)]


def verse_graphics(project) -> list:
    """(timeline start, graphic) of each caption on the Quran Verses track, in order."""
    track_ids = {track.id for track in project.tracks if track.name == VERSE_TRACK}
    return sorted(((clip.start_ms, project.source(clip.source_id).graphic) for clip in project.clips
                   if clip.track_id in track_ids), key=lambda pair: pair[0])


def wait_for(app, dialog, timeout_ms: int = 20000) -> None:
    job = dialog.job
    if job is not None:
        job.wait(timeout_ms)
    for _ in range(100):
        app.processEvents()
        if dialog.job is None:
            return


class DialogSecondEarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-quran-ear-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.data_dir = self.folder / "data"
        self.editor, self.refs = basic()
        words = [[1000 + 300 * index, 1250 + 300 * index, token]
                 for index, token in enumerate(" ".join(QURAN.verse(1, v) for v in range(1, 8)).split(" "))]
        self.editor.set_source_transcript("src-talk", [[1000, 9700, "line"]], words)

    def dialog(self, *, installed: bool):
        with mock.patch("quran_asr.installed", return_value=self.folder if installed else None):
            dialog = QuranCaptionsDialog(None, self.editor, self.refs["v1a"], self.data_dir,
                                         apply=ui_apply(self.editor), models=[], has_whisper=False)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def opinions(self):
        agree = Match(1, 1, 7, 1000, 9700, 0.62, True, second="agrees",
                      word_times=[[low, high, word] for low, high, word in fatiha_words(1000, 300)])
        differ = Match(2, 255, 255, 6000, 9000, 0.9, False, reason=quran_match.REASON_DIFFERS, second="differs")
        return [agree, differ]

    def test_with_the_model_find_asks_it_and_the_list_shows_its_answer(self):
        dialog = self.dialog(installed=True)
        self.assertTrue(dialog.ear_ready)
        self.assertTrue(dialog.ear_button.isHidden())
        self.assertIn("is installed", dialog.ear_note.text())
        calls = []

        def fake(path, cues, data_dir, *, start_ms=0, end_ms=None, model=None, cancel_event=None, progress=None):
            calls.append((path, len(cues), data_dir, start_ms, end_ms, cancel_event is not None))
            return self.opinions()
        with mock.patch("quran_asr.match_recitation", fake), mock.patch("quran_match.match") as old_path:
            dialog.find_verses()
            self.assertIn("15-30 s", dialog.status.text())
            wait_for(self.app, dialog)
            old_path.assert_not_called()
        clip = self.editor.project.clip(self.refs["v1a"])
        source = self.editor.project.source("src-talk")
        self.assertEqual(calls, [(source.path, 29, self.data_dir, clip.in_ms, clip.out_ms, True)])
        table = dialog.table
        self.assertEqual(table.horizontalHeaderItem(quran_dialog.SECOND_COLUMN).text(), "Second ear")
        self.assertEqual([table.item(row, quran_dialog.SECOND_COLUMN).text() for row in range(2)],
                         ["agrees", "disagrees"])
        self.assertEqual(table.item(0, quran_dialog.STATUS_COLUMN).text(), "certain")
        self.assertTrue(table.item(1, quran_dialog.STATUS_COLUMN).text().startswith("check - the recitation model"))
        self.assertIn("agreed on 1 of 2", dialog.status.text())

        self.assertTrue(dialog.apply_ticked())
        project = self.editor.project
        verses = [text for _s, _e, track, text in captions_of(project) if track == VERSE_TRACK]
        self.assertEqual(verses, [QURAN.verse(1, verse) for verse in range(1, 8)], "Agreement: certain captions")
        marker = project.markers[-1]
        self.assertEqual((marker.name, marker.color), ("Possible: Al-Baqarah 2:255 - check", "orange"))
        self.assertIn("heard a different verse", marker.comment)
        graphics = verse_graphics(project)
        self.assertTrue(all(len(graphic.word_times) == len(graphic.text.split()) for _start, graphic in graphics),
                        "The model's word times reach every verse caption")
        self.assertEqual(graphics[0][1].word_times[:2], [[0, 250], [300, 550]])

    def test_without_the_model_the_old_path_and_a_note_with_the_download_button(self):
        dialog = self.dialog(installed=False)
        self.assertFalse(dialog.ear_ready)
        self.assertFalse(dialog.ear_button.isHidden())
        self.assertIn("not installed", dialog.ear_note.text())
        with mock.patch("quran_asr.match_recitation") as ear:
            dialog.find_verses()
            ear.assert_not_called()
        self.assertIsNone(dialog.job, "Whisper alone, at once, as before")
        self.assertEqual([item.reference for item in dialog.matches], ["Al-Fatiha 1:1-7"])
        self.assertEqual([item.second for item in dialog.matches], [""])
        self.assertEqual(dialog.table.item(0, quran_dialog.SECOND_COLUMN).text(), "-")
        self.assertNotIn("agreed", dialog.status.text())

    def test_the_model_is_downloaded_only_after_the_owner_agrees(self):
        dialog = self.dialog(installed=False)
        asked, fetched = [], []

        def question(_parent, _title, text, *_args):
            asked.append(text)
            return answer

        def download(data_dir, *, agreed=False, cancel_event=None, progress=None, fetch=None):
            fetched.append((data_dir, agreed))
            progress(quran_asr.MODEL_FILE, 10, 100)
            return self.folder
        with mock.patch("quran_dialog.QMessageBox.question", question), \
                mock.patch("quran_asr.download_model", download):
            answer = QMessageBox.StandardButton.No
            dialog.get_recitation_model()
            self.assertIsNone(dialog.job)
            self.assertEqual(fetched, [])
            answer = QMessageBox.StandardButton.Yes
            with mock.patch("quran_asr.installed", return_value=self.folder):
                dialog.get_recitation_model()
                wait_for(self.app, dialog)
        self.assertEqual(asked, [quran_asr.agreement_text()] * 2)
        self.assertEqual(fetched, [(self.data_dir, True)])
        self.assertTrue(dialog.ear_ready)
        self.assertTrue(dialog.ear_button.isHidden())
        self.assertIn("ready", dialog.status.text())

    def test_a_model_that_cannot_load_leaves_whisper_alone_and_says_so(self):
        dialog = self.dialog(installed=True)
        whisper = [Match(1, 1, 7, 1000, 9700, 0.93, True)]
        with mock.patch("quran_asr.match_recitation", return_value=whisper):
            dialog.find_verses()
            wait_for(self.app, dialog)
        self.assertEqual(dialog.matches, whisper)
        self.assertIn("could not be used", dialog.status.text())


class CaptionWordTimesTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()
        self.clip = self.refs["v1a"]

    def fatiha(self, **extra):
        return {"sura": 1, "first": 1, "last": 7, "start_ms": 1000, "end_ms": 9000, "certain": True, **extra}

    def test_word_times_reach_each_caption_and_each_verse_starts_at_its_first_word(self):
        times = [[low, high] for low, high, _word in fatiha_words(1000, 250)]
        self.editor.add_quran_captions(self.clip, [self.fatiha(word_times=times)])
        graphics = verse_graphics(self.editor.project)
        self.assertEqual(len(graphics), 7)
        keys = recited_tokens(QURAN, 1, 1, 7)
        firsts = [times[keys.index((verse, 0))][0] for verse in range(1, 8)]
        self.assertEqual([start for start, _graphic in graphics], firsts)
        for (start, graphic), verse in zip(graphics, range(1, 8)):
            own = [pair for pair, key in zip(times, keys) if key[0] == verse]
            self.assertEqual(graphic.word_times, [[low - start, high - start] for low, high in own])
        captions = [item for item in captions_of(self.editor.project) if item[2] == VERSE_TRACK]
        self.assertEqual(captions[-1][1], 9000, "The last verse lasts to the end of the match")

    def test_without_word_times_the_timing_is_as_before(self):
        self.editor.add_quran_captions(self.clip, [self.fatiha()])
        graphics = verse_graphics(self.editor.project)
        self.assertTrue(graphics and all(graphic.word_times == [] for _start, graphic in graphics))

    def test_a_long_verse_in_pieces_each_piece_starts_at_its_first_word(self):
        keys = recited_tokens(QURAN, 2, 282, 282)
        times = [[200 + 60 * index, 240 + 60 * index] for index in range(len(keys))]
        span = times[-1][1] + 100
        self.editor.add_quran_captions(self.clip, [{"sura": 2, "first": 282, "last": 282, "start_ms": 100,
                                                    "end_ms": span, "certain": True, "word_times": times}])
        graphics = verse_graphics(self.editor.project)
        self.assertGreater(len(graphics), 2)
        self.assertEqual(" ".join(graphic.text for _start, graphic in graphics), QURAN.verse(2, 282))
        used = 0
        for number, (start, graphic) in enumerate(graphics):
            count = len(graphic.text.split())
            self.assertEqual(len(graphic.word_times), count)
            if number:
                self.assertEqual(start, times[used][0], "A piece shows when its first word is recited")
            used += count

    def test_a_verse_recited_in_part_times_only_its_words(self):
        tokens = QURAN.verse(2, 255).split(" ")
        keys = recited_tokens(QURAN, 2, 255, 255, 0, 5, True)
        self.assertEqual(len(keys), 6)
        times = [[1000 + 300 * index, 1200 + 300 * index] for index in range(6)]
        self.editor.add_quran_captions(self.clip, [{"sura": 2, "first": 255, "last": 255, "start_ms": 1000,
                                                    "end_ms": 4000, "certain": True, "last_word": 5,
                                                    "word_times": times}])
        (_start, graphic), = verse_graphics(self.editor.project)
        self.assertTrue(" ".join(tokens).startswith(graphic.text))
        self.assertEqual(len(graphic.word_times), len(graphic.text.split()))
        self.assertEqual(graphic.word_times[:6], [[300 * index, 200 + 300 * index] for index in range(6)])

    def test_wrong_word_times_are_refused_and_nothing_changes(self):
        from project import clone_data
        before = clone_data(self.editor.project)
        good = [[low, high] for low, high, _word in fatiha_words(1000, 250)]
        for bad in (good[:-1], good[:-1] + [[1.5, 2.0]], good[:-1] + [["a", "b"]], good[:-1] + [[9000, 10]],
                    "words"):
            with self.subTest(bad=str(bad)[-30:]):
                with self.assertRaises(ValueError):
                    self.editor.add_quran_captions(self.clip, [self.fatiha(word_times=bad)])
                self.assertEqual(self.editor.project, before)
        with self.assertRaises(ValueError):
            self.editor.add_quran_captions(self.clip, [self.fatiha(second="sure")])

    def test_match_arguments_carry_the_second_opinion_as_numbers_only(self):
        item = Match(1, 2, 2, 1000, 3000, 0.9, True, second="agrees",
                     word_times=[[1000, 1400, "ٱلْحَمْدُ"], [1500, 2000, "لِلَّهِ"]])
        data = match_arguments(item)
        self.assertEqual(data["second"], "agrees")
        self.assertEqual(data["word_times"], [[1000, 1400], [1500, 2000]])
        self.assertNotIn("الله", str(data))
        self.assertEqual(set(match_arguments(Match(1, 2, 2, 1000, 3000, 0.9, True))),
                         set(Match(1, 2, 2, 1000, 3000, 0.9, True).as_command()))


class CommandSafetyTests(unittest.TestCase):
    """From a plan or an agent every match stays a marker; the second ear only writes what it heard in it."""

    def setUp(self):
        self.editor, self.refs = basic()
        self.clip = self.refs["v1a"]
        self.match = {"sura": 1, "first": 1, "last": 7, "start_ms": 1000, "end_ms": 9000, "certain": True,
                      "second": "agrees",
                      "word_times": [[low, high] for low, high, _word in fatiha_words(1000, 250)]}

    def run_plan(self):
        command_layer.run(self.editor, "quran.captions", {"clip_id": self.clip, "matches": [self.match]},
                          source_name="plan")
        return self.editor.project

    def test_without_the_model_a_plan_s_match_is_a_marker_and_its_own_second_is_not_taken(self):
        project = self.run_plan()
        self.assertEqual(captions_of(project), [])
        self.assertEqual(project.markers[-1].name, "Possible: Al-Fatiha 1:1-7 - check")
        self.assertIn("only the owner", project.markers[-1].comment)
        self.assertNotIn("recitation model", project.markers[-1].comment, "The caller's 'agrees' is not believed")

    def test_with_the_model_the_plan_s_marker_says_what_it_heard_and_stays_a_marker(self):
        asked = []

        def ear(path, matches, duration_ms=None):
            asked.append((path, [(item.sura, item.first_verse, item.last_verse, item.start_ms, item.end_ms)
                                 for item in matches], duration_ms))
            return [{"second": "agrees", "word_times": [], "ear_fit": 0.9}]
        self.editor.quran_ear = ear
        project = self.run_plan()
        self.assertEqual(asked, [(project.source("src-talk").path, [(1, 1, 7, 1000, 9000)], 60000)])
        self.assertEqual(captions_of(project), [], "Never certain captions from a plan, even when the model agrees")
        self.assertIn(quran_captions.SECOND_NOTES["agrees"], project.markers[-1].comment)
        self.assertIn("only the owner", project.markers[-1].comment)
        self.assertEqual(project.source("src-talk").protected_ranges, [[1000, 9000]])

        self.editor.quran_ear = lambda *_args, **_kwargs: [{"second": "differs"}]
        self.run_plan()
        self.assertIn("heard a different verse", self.editor.project.markers[-1].comment)

    def test_an_ear_that_fails_leaves_the_marker_as_before(self):
        def broken(*_args, **_kwargs):
            raise quran_asr.QuranAsrError("damaged")
        self.editor.quran_ear = broken
        project = self.run_plan()
        self.assertEqual(project.markers[-1].name, "Possible: Al-Fatiha 1:1-7 - check")
        self.assertNotIn("recitation model", project.markers[-1].comment)

    def test_the_owner_s_command_does_not_ask_the_model(self):
        self.editor.quran_ear = mock.Mock(side_effect=AssertionError("asked"))
        with command_layer.source(self.editor, "ui"):
            self.editor.add_quran_captions(self.clip, [self.match])
        self.assertEqual(len(verse_graphics(self.editor.project)), 7)

    def test_the_editor_has_no_ear_until_a_host_sets_one(self):
        from project import Editor
        self.assertIsNone(Editor.quran_ear)
        with tempfile.TemporaryDirectory() as data_dir:
            self.assertIsNone(quran_asr.command_ear(data_dir))


class CheckMatchesTests(unittest.TestCase):
    """quran_asr.check_matches with a made-up model: the command's second opinion and the verified words' times."""

    def test_the_model_agrees_and_times_every_verified_word(self):
        keys = [(1, 2), (1, 3), (1, 4)]
        words = [word for sura, verse in keys for word in QURAN.verse(sura, verse).split(" ")
                 if quran_match.fold_word(word)]
        spoken = [quran_asr.model_word(word) for word in words]
        vocab = char_vocab(spoken)
        ear, heard = heard_from(emission(vocab, spoken, frames_per_token=3), vocab)
        span = int(heard.frame_start[-1] + heard.frame_ms)
        with mock.patch("quran_asr.listen_to", return_value=heard):
            answer, = quran_asr.check_matches("recitation.mp3", [Match(1, 2, 4, 0, span, 0.9, True)], ear)
            wrong, = quran_asr.check_matches("recitation.mp3", [Match(2, 3, 4, 0, span, 0.9, True)], ear)
        self.assertEqual(answer["second"], "agrees")
        self.assertEqual(len(answer["word_times"]), len(recited_tokens(QURAN, 1, 2, 4)))
        self.assertTrue(all(type(value) is int for pair in answer["word_times"] for value in pair))
        self.assertGreater(answer["ear_fit"], quran_asr.STRONG_ALIGN)
        self.assertEqual(wrong["second"], "differs")

    def test_a_loaded_model_is_kept_while_its_files_are_unchanged(self):
        with tempfile.TemporaryDirectory() as data_dir, \
                mock.patch("quran_asr.installed", return_value=Path(data_dir)), \
                mock.patch("quran_asr.verify"), mock.patch("onnx_runtime.available", return_value=True), \
                mock.patch("quran_asr.SecondEar", side_effect=lambda folder, threads=0: object()) as made:
            quran_asr._LOADED.clear()
            self.addCleanup(quran_asr._LOADED.clear)
            first = quran_asr.load(data_dir)
            self.assertIs(quran_asr.load(data_dir), first)
            self.assertEqual(made.call_count, 1)


@unittest.skipUnless(real_model_folder(), "the recitation model is not on this PC (set CUTROOM_QURAN_ASR_MODEL to "
                     "its folder or copy it to test_media/models/quran_asr)")
@unittest.skipUnless(RECITATION.is_file(), "test_media has no recitation (commons_al_fatiha_murattal_aaqib_azeez_cc0)")
class RealModelTests(unittest.TestCase):
    """The real recitation model on Al-Fatiha: its matches carry the verified words' times into the captions, and
    the command's check of a match agrees with it."""

    def test_al_fatiha_heard_by_the_model_becomes_word_timed_captions(self):
        import media_engine
        from project import Source
        ear = quran_asr.SecondEar(real_model_folder())
        duration = media_engine.probe_media(RECITATION).duration_ms
        end = min(duration, 25000)  # One chunk of the model (its first verses): light on an 8 GB PC.
        found = quran_asr.match_recitation(RECITATION, [], None, start_ms=0, end_ms=end, model=ear)
        self.assertTrue(found)
        # The reciter starts with the Ta'awwudh (16:98 in part): never certain. Al-Fatiha's verses are.
        self.assertTrue(all(item.second == "alone" for item in found), found)
        self.assertTrue(any(item.sura == 1 and item.certain for item in found), found)
        self.assertTrue(all(item.sura == 1 for item in found if item.certain), found)
        for item in found:
            self.assertEqual(len(item.word_times), len(quran_asr.verse_words(item, QURAN)))
        editor, _refs = basic()
        source = editor.add_source(Source("src-fatiha", str(RECITATION), "fatiha.mp3", "Audio", duration, False,
                                          True))
        clip = editor.add_clip(source, "a2", start_ms=0, in_ms=0, duration_ms=duration)
        certain = [item for item in found if item.certain]
        if certain:
            editor.add_quran_captions(clip, [match_arguments(item) for item in certain])
            graphics = verse_graphics(editor.project)
            self.assertTrue(graphics)
            self.assertTrue(all(len(graphic.word_times) == len(graphic.text.split()) for _s, graphic in graphics))
        fatiha = next(item for item in found if item.sura == 1 and item.certain)
        answer, = quran_asr.check_matches(RECITATION, [fatiha], ear, duration_ms=duration)
        self.assertEqual(answer["second"], "agrees")
        self.assertEqual(len(answer["word_times"]), len(fatiha.word_times))



class HeadlessEarTests(unittest.TestCase):
    """Plans and agents (headless.configure: the CLI, the MCP server) get the second ear only when the recitation
    model is installed, and restore() takes it away again."""

    def test_configure_sets_the_ear_only_with_the_model_and_restore_removes_it(self):
        import tempfile
        from unittest import mock
        import headless
        import quran_asr
        from project import Editor
        with tempfile.TemporaryDirectory() as data_dir:
            before = headless.configure(data_dir, learning=False, seed_templates=False)
            try:
                self.assertIsNone(Editor.__dict__.get("quran_ear"), "no model installed: no ear")
            finally:
                headless.restore(before)
            with mock.patch.object(quran_asr, "installed", return_value=Path(data_dir)):
                before = headless.configure(data_dir, learning=False, seed_templates=False)
                try:
                    self.assertTrue(callable(Editor.__dict__["quran_ear"].__func__), "the model's ear is set")
                finally:
                    headless.restore(before)
            self.assertIsNone(Editor.__dict__.get("quran_ear"))

if __name__ == "__main__":
    unittest.main()
