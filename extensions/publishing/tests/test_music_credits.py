"""Music credits (OWNER_REQUESTS 94): the credits Cutroom remembered for the timeline's sound files (the core's
asset_library.SoundCredits, by SHA-256) go into the description word for word, and the music_credits check blocks an
upload whose sound needs a credit that is missing (or not in the description), or whose licence the monetised channel
may not use (non-commercial) or no video may use (no-derivatives); YouTube Audio Library music on another platform is
a warning only.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import asset_library  # noqa: E402
from project import Editor, Project, Source  # noqa: E402


def load_module(name: str):
    full = f"cutroom_extension_publishing.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


publishing = load_module("publishing")
checks = publishing.checks
CREDIT = ("Merry Go - Silent Film Light by Kevin MacLeod is licensed under a Creative Commons Attribution 4.0 license."
          "\nhttps://creativecommons.org/licenses/by/4.0/")
SOUND = {"id": "m1", "name": "Silent Film Light.mp3", "media_type": "Audio", "path": "C:/f/s.mp3", "at_ms": 4000}


def context(record, *, description="", platform="youtube", sounds=(SOUND,)):
    facts = {"sources": [dict(item) for item in sounds],
             "sound_credits": None if record == "unreadable" else {SOUND["id"]: record}}
    return checks.Context(package={"title": "A talk", "description": description}, facts=facts, platform=platform)


class MusicCreditsCheckTests(unittest.TestCase):
    def test_a_missing_credit_blocks_the_upload(self):
        found = checks.music_credits(context({"origin": "youtube_credit", "licence": "CC BY", "credit": ""}))
        self.assertEqual([item["id"] for item in found], ["credit:m1"])
        self.assertFalse(found[0]["overridable"], "Upload anyway cannot pass it")
        self.assertIn("needs a credit line", found[0]["message"])
        self.assertIn("YouTube Audio Library", found[0]["fix"])
        self.assertEqual(checks.blocking(found, ["credit:m1"]), found)
        self.assertEqual(found[0]["at_ms"], 4000)

    def test_the_credit_must_be_in_the_description(self):
        record = {"origin": "youtube_credit", "licence": "CC BY", "credit": CREDIT}
        found = checks.music_credits(context(record, description="About the talk."))
        self.assertEqual([item["id"] for item in found], ["credit_missing:m1"])
        found = checks.music_credits(context(record, description=f"About the talk.\n\nCredits:\n{CREDIT}"))
        self.assertTrue(all(item.get("ok") for item in found), found)

    def test_licences_the_channel_may_not_use(self):
        for licence, words in (("CC BY-NC", "monetised"), ("CC BY-ND", "no-derivatives")):
            found = checks.music_credits(context({"origin": "fma", "licence": licence, "credit": "Calm by D"},
                                                 description="Calm by D"))
            self.assertEqual([item["id"] for item in found], ["credit_licence:m1"], licence)
            self.assertIn(words, found[0]["message"])
            self.assertFalse(found[0]["overridable"])

    def test_youtube_music_elsewhere_is_a_warning(self):
        record = {"origin": "youtube_free", "licence": "YouTube Audio Library license", "credit": ""}
        self.assertTrue(all(item.get("ok") for item in checks.music_credits(context(record))))
        found = checks.music_credits(context(record, platform="tiktok"))
        self.assertEqual([item["id"] for item in found], ["youtube_only:m1"])
        self.assertTrue(found[0]["overridable"], "He may upload anyway")

    def test_unknown_and_unreadable(self):
        found = checks.music_credits(context(None))
        self.assertTrue(found[0]["ok"])
        self.assertIn("Not known where 1 sound(s) are from", found[0]["message"])
        self.assertIn("cannot be read", checks.music_credits(context("unreadable"))[0]["message"])
        self.assertIn("No sound file", checks.music_credits(context(None, sounds=()))[0]["message"])
        self.assertEqual(checks.music_credits(checks.Context(package={}, facts={})), [])
        self.assertIn("music_credits", checks.CHECKS)
        self.assertEqual(checks.CHECKS.index("music_credits"), checks.CHECKS.index("music_licence") + 1)
        self.assertEqual(checks.TITLES["music_credits"], "Music credits")


class FakeView:
    def __init__(self, project, folder, lines=()):
        self._project, self.core_data_dir, self.lines = project, folder, list(lines)

    def project(self):
        return self._project

    def asset_command(self, name, args):
        return list(self.lines) if name == "asset.credits" else None


class CreditLinesTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="publishing-music-credits-"))
        self.data = self.root / "data"
        self.song = self.root / "song.mp3"
        self.song.write_bytes(b"a song from the audio library " * 40)
        self.unused = self.root / "unused.mp3"
        self.unused.write_bytes(b"a song not on the timeline " * 40)
        editor = Editor(Project.new())
        for ident, path in (("song", self.song), ("unused", self.unused)):
            editor.add_source(Source(ident, str(path), path.name, "Audio", 60000, False, True))
        editor.add_clip("song", "a1", start_ms=0, in_ms=0, duration_ms=5000)
        self.project = editor.project
        credits = asset_library.SoundCredits(self.data)
        credits.remember_file(self.song, "youtube_credit", credit=CREDIT)
        credits.remember_file(self.unused, "youtube_credit", credit="Not used by this video")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_the_used_sounds_credits_join_the_asset_credits(self):
        publisher = object.__new__(publishing.Publisher)
        view = FakeView(self.project, self.data, ["Photo by G (Pexels)"])
        lines = publisher.credits_lines(view=view)
        self.assertEqual(lines, ["Photo by G (Pexels)", CREDIT, asset_library.CC_BY_EDITED])
        description = publishing.final_description({"description": "About the talk.", "credits": lines})
        self.assertIn(f"Credits:\nPhoto by G (Pexels)\n{CREDIT}\n{asset_library.CC_BY_EDITED}", description)
        records = publishing.Publisher.sound_records(view)
        self.assertEqual(list(records), ["song"], "Only the sounds the timeline uses")
        self.assertEqual(publisher.credits_lines(view=FakeView(self.project, None, ["Photo by G"])), ["Photo by G"])

    def test_the_core_data_folder(self):
        class Plain:
            data_dir = Path("C:/Users/x/AppData/Local/Cutroom Local/extensions-data/publishing")
        self.assertEqual(publishing.core_data_dir(Plain()), Path("C:/Users/x/AppData/Local/Cutroom Local"))
        Plain.data_dir = self.root / "fixture-data"
        self.assertIsNone(publishing.core_data_dir(Plain()), "A fixture's own data folder: not known")
        self.assertEqual(publishing.core_data_dir(FakeView(self.project, self.data)), self.data)


if __name__ == "__main__":
    unittest.main()
