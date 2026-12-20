"""Cutroom's own background beds (bed_library.py, resources/music; the owner's overnight edits of 18 Nov 2026 had
no music or nasheed because this PC had no bed at all).

- The library ships 8-12 music beds and 3-5 voice-only beds, each a CC0 file with its source, author and SHA-256,
  listed in DEPENDENCIES.md; each was measured: 30 s - 3 min, about -22 LUFS, no clipping, no silence inside, cut
  points every 2-4.5 s.
- pick() gives the same bed for the same mood, a voice-only bed for a nasheed and never a music bed for one.
- mood_for() follows the owner's words or the design, then the style.
- A shipped voice-only bed is a nasheed, never "ordinary music" (the Islamic video guard); a shipped music bed is
  music.
No network, no app data.
"""

import hashlib
import os
from pathlib import Path
import unittest
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import bed_library  # noqa: E402
import nasheeds  # noqa: E402
from edit_brief import Instruction  # noqa: E402
from project import Editor, Project, Source  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.beds = bed_library.load()

    def test_the_library_ships_music_and_voice_only_beds(self):
        music = [bed for bed in self.beds if bed["kind"] == "music"]
        voice = [bed for bed in self.beds if bed["kind"] == "nasheed"]
        self.assertTrue(8 <= len(music) <= 12, len(music))
        self.assertTrue(3 <= len(voice) <= 5, len(voice))
        self.assertTrue(all(bed["voice"] == "voice only" for bed in voice), "No instruments in a nasheed bed")
        for mood in bed_library.MOODS:
            self.assertTrue(any(bed["moods"][0] == mood for bed in music), f"A music bed for {mood}")
        self.assertEqual(len({bed["id"] for bed in self.beds}), len(self.beds))

    def test_every_bed_is_cc0_with_its_record_and_its_file(self):
        listed = (ROOT / "DEPENDENCIES.md").read_text(encoding="utf-8")
        for bed in self.beds:
            with self.subTest(bed=bed["id"]):
                path = bed_library.path_of(bed)
                self.assertTrue(path.is_file())
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), bed["sha256"])
                self.assertEqual(bed["licence"], "CC0-1.0")
                self.assertTrue(bed["source_url"].startswith("https://freesound.org/"))
                self.assertTrue(bed["author"] and bed["source_sha256"])
                self.assertIn(bed["file"], listed, "Every bed is in DEPENDENCIES.md")
                self.assertLess(path.stat().st_size, 4_000_000, "Small files (mp3 160 kbps)")

    def test_every_bed_was_measured(self):
        for bed in self.beds:
            with self.subTest(bed=bed["id"]):
                self.assertTrue(30_000 <= bed["length_ms"] <= 180_500, bed["length_ms"])
                self.assertLessEqual(abs(bed["loudness_lufs"] - bed_library.BED_LUFS), 1.5, "One level for all")
                self.assertLessEqual(bed["peak_db"], -1.0, "No clipping")
                self.assertLess(bed["longest_silence_ms"], 1500, "No silence inside a bed")
                ends = bed["phrase_ends_ms"]
                self.assertTrue(ends and all(0 < at < bed["length_ms"] for at in ends))
                gaps = [b - a for a, b in zip([0, *ends], ends)]
                self.assertTrue(all(2000 <= gap <= 6500 for gap in gaps), gaps)  # No piece under 2 s (the command).
                self.assertGreater(ends[-1], bed["length_ms"] - 6000, "Cut points to the end")

    def test_pick_is_steady_and_a_nasheed_is_never_music(self):
        for mood in (*bed_library.MOODS, "unknown"):
            first = bed_library.pick("music", mood)
            self.assertEqual(first, bed_library.pick("music", mood))
            self.assertEqual(first["kind"], "music")
            if mood in bed_library.MOODS:
                self.assertIn(mood, first["moods"])
            voice = bed_library.pick("nasheed", mood)
            self.assertEqual((voice["kind"], voice["voice"]), ("nasheed", "voice only"))
        self.assertIsNone(bed_library.pick("music", "calm", beds=[]))
        played = [dict(bed, voice="instruments") for bed in self.beds if bed["kind"] == "nasheed"]
        self.assertIsNone(bed_library.pick("nasheed", "calm", beds=played), "Never a bed with instruments")

    def test_the_mood_follows_the_words_then_the_style(self):
        self.assertEqual(bed_library.mood_for(Instruction(mood="serious"), "lively")[0], "serious")
        self.assertEqual(bed_library.mood_for(Instruction(mood="joyful"))[0], "lively")
        self.assertEqual(bed_library.mood_for(Instruction(energy="high"), "calm")[0], "lively")
        self.assertEqual(bed_library.mood_for(Instruction(), "tech", "Talking-Head")[0], "tech")
        self.assertEqual(bed_library.mood_for(None)[0], "calm")


class GuardTests(unittest.TestCase):
    def test_a_shipped_voice_bed_is_a_nasheed_and_a_music_bed_is_music(self):
        editor = Editor(Project.new("Talk"))
        voice = bed_library.pick("nasheed", "calm")
        music = bed_library.pick("music", "calm")
        ids = []
        for bed in (voice, music):
            source = Source(uuid.uuid4().hex, str(bed_library.path_of(bed)), bed["title"], "Audio", bed["length_ms"],
                            False, True, sound_type="music")
            ids.append(editor.add_source(source))
        self.assertTrue(bed_library.is_shipped_nasheed(bed_library.path_of(voice)))
        self.assertFalse(bed_library.is_shipped_nasheed(bed_library.path_of(music)))
        self.assertFalse(bed_library.is_shipped_nasheed(ROOT / "talk.mp4"))
        self.assertEqual(nasheeds.ordinary_music(editor.project), [ids[1]], "The voice bed is not ordinary music")


class FakeHttp:
    """Openverse as fetch_online sees it: one search answer, files by URL; every call is counted."""

    def __init__(self, results, files):
        self.results, self.files, self.calls = results, files, []

    def get_json(self, url, headers=None, params=None):
        self.calls.append(("search", dict(params or {})))
        return {"results": self.results}

    def get(self, url, headers=None, params=None, limit=0):
        self.calls.append(("file", url))
        return self.files[url]


def answer(key, licence, seconds, **more):
    return {"id": key + "-0000-0000", "title": f"Track {key}", "creator": f"Author {key}", "license": licence,
            "license_version": "4.0" if licence == "by" else "1.0", "license_url": f"https://example.org/{licence}",
            "provider": "freesound", "foreign_landing_url": f"https://freesound.org/s/{key}",
            "url": f"https://cdn.example.org/{key}.mp3", "filetype": "mp3", "duration": int(seconds * 1000),
            "attribution": f"\"Track {key}\" by Author {key} is licensed under CC BY 4.0." if licence == "by" else "",
            **more}


class OnlineTests(unittest.TestCase):
    """20 Nov 2026: the owner wants Cutroom to take music and sounds from free online libraries by itself (Openverse:
    CC0 / CC BY, no key), the licence and credit recorded; the shipped beds stay the offline fallback."""

    def setUp(self):
        import tempfile
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-beds-"))
        self.addCleanup(__import__("shutil").rmtree, self.folder, True)

    def test_a_music_bed_is_downloaded_once_with_its_licence_and_credit(self):
        http = FakeHttp([answer("short", "cc0", 10), answer("adult", "cc0", 90, mature=True),
                         answer("byok", "by", 95)], {"https://cdn.example.org/byok.mp3": b"ID3 fake bed"})
        record = bed_library.fetch_online("music", "serious", self.folder, http=http, measure=lambda _p: [2500, 5000])
        self.assertEqual(record["licence"], "CC-BY 4.0")
        self.assertTrue(record["needs_credit"] and "Author byok" in record["credit"])
        self.assertEqual(record["moods"], ["serious"])
        self.assertEqual(record["phrase_ends_ms"], [2500, 5000])
        self.assertEqual(record["sha256"], hashlib.sha256(b"ID3 fake bed").hexdigest())
        self.assertIn("cc0", http.calls[0][1]["license"])
        self.assertTrue((self.folder / record["file"]).is_file())
        again = bed_library.fetch_online("music", "serious", self.folder, http=http)
        self.assertEqual(again["id"], record["id"])
        self.assertEqual(len(http.calls), 2, "Used again, never downloaded twice")
        picked = bed_library.online_pick("music", "serious", self.folder)
        self.assertEqual(Path(picked["path"]), self.folder / record["file"])
        self.assertIsNone(bed_library.online_pick("nasheed", "serious", self.folder), "Never a nasheed from a search")

    def test_a_sound_is_cc0_only_and_short(self):
        http = FakeHttp([answer("long", "cc0", 4), answer("credit", "by", 0.5), answer("ok", "cc0", 0.6)],
                        {"https://cdn.example.org/ok.mp3": b"ID3 whoosh"})
        record = bed_library.fetch_online("whoosh", folder=self.folder, http=http)
        self.assertEqual((record["kind"], record["sound"], record["licence"]), ("sound", "whoosh", "CC0-1.0"))
        self.assertNotIn("by", http.calls[0][1]["license"].split(","), "A sound accent needs no credit line")
        self.assertIsNone(bed_library.fetch_online("whoosh", folder=self.folder / "empty",
                                                   http=FakeHttp([answer("long", "cc0", 4)], {})))
        with self.assertRaises(ValueError):
            bed_library.fetch_online("music", folder=None, http=http)

    def test_the_edit_uses_the_downloaded_bed_and_says_its_credit(self):
        import craft_steps
        from tests.test_craft_steps import all_crafts, talk
        from unittest import mock
        music = bed_library.pick("music", "calm")
        copy = self.folder / "music-calm-test.mp3"
        copy.write_bytes(bed_library.path_of(music).read_bytes())
        bed_library._write_online(self.folder, {
            "id": "music-calm-test", "file": copy.name, "kind": "music", "moods": ["calm"], "title": "Online Calm",
            "creator": "Someone", "licence": "CC-BY 4.0", "needs_credit": True, "credit": "Online Calm by Someone",
            "phrase_ends_ms": music["phrase_ends_ms"]})
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        with mock.patch.object(bed_library, "ONLINE_DIR", self.folder):
            crafted = all_crafts(talk(seconds=60), "calm_bayan", "add background music")[4]
        record = next(step.args["source"] for step in crafted.last if step.cmd == "media.add")
        self.assertEqual(Path(record["path"]), copy.resolve())
        self.assertTrue(any("Online Calm by Someone" in note for note in crafted.notes), "The credit is said")
        self.assertIn("audio.background_nasheed", [step.cmd for step in crafted.last])
        self.assertTrue(craft_steps.bed_library is bed_library)


if __name__ == "__main__":
    unittest.main()
