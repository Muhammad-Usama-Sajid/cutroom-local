"""Where a sound is from, and its credit (OWNER_REQUESTS 94; docs/research/youtube-audio-library-credits.md):
asset_library's register remembers each sound file's origin and credit text - word for word - by its SHA-256 in
<data>/library/sound_credits.json; the licence comes from the origin, the owner's pick or the pasted credit; a
credit-needed sound, a no-derivatives licence and a non-commercial one on the monetised channel are told apart; the
asset library shares what it knows with the register; the import asks "Where is this sound from?" once a file (in a
real window; never on the offscreen platform). Publishing's side: extensions/publishing/tests/test_music_credits.py.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow  # noqa: E402

import asset_library  # noqa: E402
from asset_library import AssetLibrary, SoundCredits  # noqa: E402
from project import Source  # noqa: E402

YOUTUBE_CREDIT = ("Merry Go - Silent Film Light by Kevin MacLeod is licensed under a Creative Commons Attribution 4.0 "
                  "license. https://creativecommons.org/licenses/by/4.0/\r\nSource: http://incompetech.com/\r\n"
                  "Artist: http://incompetech.com/")


class LicenceTests(unittest.TestCase):
    def test_the_licence_a_pasted_credit_names(self):
        self.assertEqual(asset_library.licence_from_credit(YOUTUBE_CREDIT), "CC BY")
        self.assertEqual(asset_library.licence_from_credit(
            "Song by A, Creative Commons Attribution-NonCommercial-ShareAlike 4.0"), "CC BY-NC-SA")
        self.assertEqual(asset_library.licence_from_credit("http://creativecommons.org/licenses/by-nd/3.0/"),
                         "CC BY-ND")
        self.assertEqual(asset_library.licence_from_credit("https://creativecommons.org/publicdomain/zero/1.0/"),
                         "CC0")
        self.assertEqual(asset_library.licence_from_credit(
            'Music "cafe connection" by morgantj\nUnder CC BY license http://creativecommons.org/licenses/by/3.0/'),
            "CC BY")
        self.assertEqual(asset_library.licence_from_credit("Recorded by me in the mosque"), "")

    def test_the_licence_of_each_origin(self):
        licence = asset_library.sound_licence
        self.assertEqual(licence("own"), "Own recording")
        self.assertEqual(licence("youtube_free"), "YouTube Audio Library license")
        self.assertEqual(licence("pixabay", "CC BY"), "Pixabay Content License")
        self.assertEqual(licence("youtube_credit"), "CC BY", "Credit needed: CC BY when the text names none")
        self.assertEqual(licence("youtube_credit", "", "... Attribution-NoDerivatives 4.0 ... Creative Commons"),
                         "CC BY-ND")
        self.assertEqual(licence("fma", "CC BY-NC"), "CC BY-NC")
        self.assertEqual(licence("ccmixter", "Not sure", YOUTUBE_CREDIT), "CC BY")
        self.assertEqual(licence("other"), "Not sure")

    def test_what_needs_a_credit_and_what_is_refused(self):
        self.assertTrue(asset_library.credit_needed({"origin": "youtube_credit", "licence": "CC BY"}))
        self.assertTrue(asset_library.credit_needed({"origin": "fma", "licence": "CC BY-SA"}))
        self.assertFalse(asset_library.credit_needed({"origin": "pixabay", "licence": "Pixabay Content License"}))
        self.assertFalse(asset_library.credit_needed({"origin": "fma", "licence": "CC0"}))
        refusal = asset_library.licence_refusal
        self.assertIn("monetised", refusal({"licence": "CC BY-NC", "name": "Calm"}))
        self.assertEqual(refusal({"licence": "CC BY-NC", "name": "Calm"}, monetised=False), "")
        self.assertIn("no-derivatives", refusal({"licence": "CC BY-ND", "name": "Calm"}, monetised=False))
        self.assertIn("no-derivatives", refusal({"licence": "CC BY-NC-ND"}))
        self.assertEqual(refusal({"licence": "CC BY"}), "")
        self.assertTrue(asset_library.MONETISED, "The owner's channel is monetised (decision 59)")
        self.assertTrue(asset_library.needs_origin(None))
        self.assertTrue(asset_library.needs_origin({"origin": "youtube_credit", "licence": "CC BY", "credit": " "}))
        self.assertFalse(asset_library.needs_origin({"origin": "own", "licence": "Own recording", "credit": ""}))

    def test_credit_lines_for_the_description(self):
        lines = asset_library.credit_lines([
            {"origin": "youtube_credit", "licence": "CC BY", "credit": "Song A by B is licensed..."},
            {"origin": "pixabay", "licence": "Pixabay Content License", "credit": "Music by C from Pixabay"},
            {"origin": "youtube_credit", "licence": "CC BY", "credit": "Song A by B is licensed..."},
            {"origin": "own", "licence": "Own recording", "credit": "My voice"}, None])
        self.assertEqual(lines, ["Song A by B is licensed...", "Music by C from Pixabay", asset_library.CC_BY_EDITED])
        self.assertEqual(asset_library.credit_lines([{"origin": "pixabay", "credit": "Music by C"}]), ["Music by C"])


class RegisterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-sound-credits-"))
        self.data = self.root / "data"
        self.sound = self.root / "Silent Film Light.mp3"
        self.sound.write_bytes(b"ID3 not really an mp3 " * 100)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_remembered_by_content_word_for_word(self):
        credits = SoundCredits(self.data)
        self.assertIsNone(credits.for_file(self.sound))
        record = credits.remember_file(self.sound, "youtube_credit", credit=f"\n{YOUTUBE_CREDIT}\n\n")
        self.assertEqual(record["credit"], YOUTUBE_CREDIT.replace("\r\n", "\n"), "Kept exactly as pasted")
        self.assertEqual((record["licence"], record["name"]), ("CC BY", "Silent Film Light.mp3"))
        copy = self.root / "elsewhere" / "renamed.mp3"
        copy.parent.mkdir()
        shutil.copyfile(self.sound, copy)
        self.assertEqual(SoundCredits(self.data).for_file(copy)["credit"], record["credit"], "Known by its content")
        self.assertEqual(credits.path, self.data / "library" / "sound_credits.json")
        with self.assertRaisesRegex(ValueError, "Where a sound is from"):
            credits.remember_file(self.sound, "radio")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            credits.remember("abc", "own")

    def test_a_changed_file_is_hashed_again(self):
        credits = SoundCredits(self.data)
        first = credits.sha_of(self.sound)
        with mock.patch("checksums.file_sha256", side_effect=AssertionError("read again")):
            self.assertEqual(credits.sha_of(self.sound), first, "Remembered by path, size and time")
        self.sound.write_bytes(b"another sound entirely")
        self.assertNotEqual(credits.sha_of(self.sound), first)

    def test_the_asset_library_shares_what_it_knows(self):
        library = AssetLibrary(self.data)
        library.import_file(self.sound, "audio", provenance={"source": "Free Music Archive", "license": "CC BY",
                                                              "credit": "Calm by D (CC BY)", "author": "D"})
        record = SoundCredits(self.data).for_file(self.sound)
        self.assertEqual((record["origin"], record["licence"], record["credit"]), ("fma", "CC BY", "Calm by D (CC BY)"))
        other = self.root / "nasheed bed.wav"
        other.write_bytes(b"RIFF a sound the owner described at import")
        SoundCredits(self.data).remember_file(other, "youtube_credit", credit=YOUTUBE_CREDIT)
        added = library.import_file(other, "audio")
        self.assertEqual(added["provenance"]["source"], asset_library.SOUND_ORIGINS["youtube_credit"])
        self.assertEqual(added["provenance"]["license"], "CC BY")
        self.assertTrue(added["provenance"]["credit"].startswith("Merry Go"), "The library keeps the credit")


class AskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_question_and_its_answers(self):
        def answer(dialog):
            self.assertEqual(dialog.windowTitle(), "Where Is This Sound From?")
            self.assertEqual(dialog.origin_box.count(), len(asset_library.SOUND_ORIGINS))
            dialog.origin_box.setCurrentIndex(list(asset_library.SOUND_ORIGINS).index("youtube_credit"))
            self.assertFalse(dialog.credit_box.isHidden(), "The credit box shows for 'credit needed'")
            self.assertTrue(dialog.licence_box.isHidden())
            dialog.credit_box.setPlainText(YOUTUBE_CREDIT)
            return QDialog.DialogCode.Accepted
        with mock.patch.object(QDialog, "exec", answer):
            self.assertEqual(asset_library.ask_sound_origin(None, "song.mp3"),
                             {"origin": "youtube_credit", "licence": "", "credit": YOUTUBE_CREDIT.replace("\r", "")})

        def own(dialog):
            self.assertTrue(dialog.credit_box.isHidden(), "My own recording: no credit box")
            return QDialog.DialogCode.Accepted
        with mock.patch.object(QDialog, "exec", own):
            self.assertEqual(asset_library.ask_sound_origin(None, "voice.wav")["origin"], "own")
        with mock.patch.object(QDialog, "exec", lambda dialog: QDialog.DialogCode.Rejected):
            self.assertIsNone(asset_library.ask_sound_origin(None, "song.mp3"), "Not Now")


class ImportHookTests(unittest.TestCase):
    """MainWindow.ask_sound_origins_after_import on a small stand-in window (the real methods, borrowed)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import main_window

        class Window(QMainWindow):
            ASK_SOUND_ORIGINS = True
            ask_sound_origins_after_import = main_window.MainWindow.ask_sound_origins_after_import
            _ask_sound_origins = main_window.MainWindow._ask_sound_origins
        cls.Window = Window
        cls.main_window = main_window

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-sound-origin-"))
        self.window = self.Window()
        self.window.data_dir = self.root / "data"
        self.song = self.root / "song.mp3"
        self.song.write_bytes(b"a library song " * 50)
        self.talk = self.root / "talk.mp4"
        self.talk.write_bytes(b"a video")

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        shutil.rmtree(self.root, ignore_errors=True)

    def sources(self):
        return [Source("s1", str(self.song), "song.mp3", "Audio", 60000, False, True),
                Source("s2", str(self.song), "song.mp3", "Audio", 60000, False, True),
                Source("v1", str(self.talk), "talk.mp4", "Video", 60000, True, True)]

    def settle(self):
        for _turn in range(200):
            if not self.main_window._ECHO_RUNNING:
                break
            QTest.qWait(20)
        QTest.qWait(20)

    def test_asked_once_a_file_and_remembered(self):
        asked = []

        def answer(parent, name):
            asked.append(name)
            return {"origin": "youtube_credit", "licence": "", "credit": "Song by E is licensed under CC BY"}
        with mock.patch.object(asset_library, "ask_sound_origin", answer):
            self.window.ask_sound_origins_after_import(self.sources())
            self.settle()
            self.assertEqual(asked, ["song.mp3"], "Once for the file; never for a video")
            self.assertEqual(SoundCredits(self.window.data_dir).for_file(self.song)["origin"], "youtube_credit")
            self.window.ask_sound_origins_after_import(self.sources())
            self.settle()
            self.assertEqual(asked, ["song.mp3"], "Known: not asked again")

    def test_a_refused_licence_is_said_at_once(self):
        warned = []
        with mock.patch.object(asset_library, "ask_sound_origin",
                               lambda parent, name: {"origin": "fma", "licence": "CC BY-NC", "credit": "Calm by F"}), \
                mock.patch.object(self.main_window.QMessageBox, "warning",
                                  lambda parent, title, text: warned.append(text)):
            self.window.ask_sound_origins_after_import(self.sources()[:1])
            self.settle()
        self.assertEqual(len(warned), 1)
        self.assertIn("monetised", warned[0])

    def test_never_asked_on_the_offscreen_platform(self):
        self.window.ASK_SOUND_ORIGINS = None
        with mock.patch.object(asset_library, "ask_sound_origin", side_effect=AssertionError("asked")):
            self.window.ask_sound_origins_after_import(self.sources())
            self.settle()
        self.assertFalse((self.window.data_dir / "library" / "sound_credits.json").exists())


if __name__ == "__main__":
    unittest.main()
