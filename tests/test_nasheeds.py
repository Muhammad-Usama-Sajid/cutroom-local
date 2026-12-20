"""Islamic audio (nasheeds.py; decisions R15, Q14, X13, 27; research docs/research/NASHEED_SOURCES.md).

The nasheed library indexes the owner's folders in place with an "owner's own" licence record, keeps the source,
licence and credit of a file from an approved source and refuses a source that is not approved yet. The project's
"Islamic video" setting (schema 16) is automatic, on or off; in an Islamic video ordinary music (kind music, not in
the library) gives one plain warning and is listed as not to be offered. Fit Nasheed writes volume keys: the chosen
level under speech, silence under every protected range as it lies on the timeline, one undo step. The rule "No
music under recitation" no longer counts the recitation itself as music and passes a nasheed that is silent there.
Everything runs in temporary folders; no file is downloaded.
"""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
from command_fixtures import basic
import nasheeds
from nasheeds import (
    MUSIC_WARNING, MUTE_DB, OWNER_SOURCE, NasheedLibrary, is_islamic, level_plan, loudest_db, music_warning,
    nasheed_keys, ordinary_music,
)
from project import SCHEMA_VERSION, Editor, Project, Source
from project_validator import check
import rules_engine
from rules_engine import STARTER, Rule

command_catalog.install_commands()


def _source(source_id, name, media_type, duration_ms, video, audio, **fields):
    return Source(source_id, f"C:/cutroom-fixture/{name}", name, media_type, duration_ms, video, audio, **fields)


def no_music_rule() -> Rule:
    return Rule.from_dict(next(item for item in STARTER if item["action"].get("check") == "protected_music"))


def music_findings(project):
    return [finding.key for finding in rules_engine.findings(project, [no_music_rule()], {})]


def recitation_project():
    """(editor, recitation clip id, nasheed source id): a SOUND-ONLY recitation (a WAV with its protected range at
    2-4 s, as Protected Source Ranges marks it) on A1 from 0 to 10 s, and a nasheed file in the bin."""
    editor = Editor(Project.new("Bayan"))
    recitation = _source("src-recite", "recitation.wav", "Audio", 60000, False, True)
    recitation.protected_ranges = [[2000, 4000]]
    recite_id = editor.add_source(recitation)
    clip = editor.add_clip(recite_id, "a1", start_ms=0, in_ms=0, duration_ms=10000)
    nasheed = editor.add_source(_source("src-nasheed", "nasheed.mp3", "Audio", 60000, False, True))
    return editor, clip, nasheed


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-nasheeds-")
        self.root = Path(self.temporary.name)
        self.folder = self.root / "My nasheeds"
        (self.folder / "Naat").mkdir(parents=True)
        (self.folder / "tala al badru.mp3").write_bytes(b"ID3 first")
        (self.folder / "Naat" / "voice only.wav").write_bytes(b"RIFF second")
        (self.folder / "notes.txt").write_text("not audio", encoding="utf-8")
        self.library = NasheedLibrary(self.root / "data")

    def tearDown(self):
        self.temporary.cleanup()

    def test_a_folder_is_indexed_in_place_as_the_owners_own(self):
        self.assertFalse((self.root / "data" / "nasheeds").exists(), "Reading creates nothing")
        self.assertEqual(self.library.tracks(), [])
        counts = self.library.add_folder(self.folder)
        self.assertEqual(counts, {"added": 2, "updated": 0, "missing": 0})
        tracks = self.library.tracks()
        self.assertEqual([track["name"] for track in tracks], ["tala al badru", "voice only"])
        for track in tracks:
            self.assertEqual(track["provenance"]["source"], OWNER_SOURCE)
            self.assertEqual(track["provenance"]["license"], OWNER_SOURCE)
            self.assertEqual(set(track["provenance"]), set(nasheeds.PROVENANCE_FIELDS), "The asset library's shape")
            self.assertRegex(track["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(Path(track["path"]).is_file(), "Indexed where it is")
        self.assertEqual(sorted(path.name for path in (self.root / "data" / "nasheeds").iterdir()), ["library.json"],
                         "Nothing is copied into the data folder")
        self.assertTrue(self.library.is_nasheed(self.folder / "Naat" / "voice only.wav"))
        self.assertFalse(self.library.is_nasheed(self.folder / "notes.txt"))
        self.assertEqual(len(self.library.tracks("naat voice")), 1, "Search by folder and name words")
        self.assertEqual(self.library.add_folder(self.folder)["added"], 0, "Adding it again adds nothing")
        self.assertEqual(len(self.library.folders()), 1)

    def test_refresh_adds_new_files_and_keeps_the_record_of_a_missing_one(self):
        self.library.add_folder(self.folder)
        first = self.library.find(self.folder / "tala al badru.mp3")
        self.library.update(first["id"], voice="voice and daff")
        (self.folder / "tala al badru.mp3").unlink()
        (self.folder / "new.ogg").write_bytes(b"OggS")
        counts = self.library.refresh()
        self.assertEqual((counts["added"], counts["missing"]), (1, 1))
        self.assertFalse(self.library.is_nasheed(self.folder / "tala al badru.mp3"))
        kept = next(track for track in self.library.tracks(include_missing=True) if track["id"] == first["id"])
        self.assertEqual((kept["missing"], kept["voice"]), (True, "voice and daff"), "The owner's note stays")
        with self.assertRaisesRegex(ValueError, "voice only"):
            self.library.update(first["id"], voice="loud")
        self.assertEqual(self.library.remove_folder(self.folder), 3)
        self.assertEqual(self.library.tracks(include_missing=True), [])

    def test_a_file_from_any_source_keeps_its_licence(self):
        """Question 46 (14 November): any source whose licence allows it (was: approved sources only)."""
        outside = self.root / "downloads" / "aswati 1.mp3"
        outside.parent.mkdir()
        outside.write_bytes(b"ID3 aswati")
        record = {"source": "Aswati", "license": "Aswati Content License", "url": "https://aswati.co/vocals",
                  "credit": "", "licence_url": "https://aswati.co/license", "use": "commercial"}
        with self.assertRaisesRegex(ValueError, "where the file comes from"):
            self.library.add_file(outside, {"license": "CC0"})
        self.assertEqual(self.library.approved_sources(), [], "No online source is approved by itself")
        self.library.approve_source("Aswati")
        track = self.library.add_file(outside, record, voice="voice only")
        self.assertEqual(track["licence_check"]["verdict"], "ok")
        self.assertEqual(track["origin"], "source")
        self.assertEqual({key: track["provenance"][key] for key in record}, record)
        self.assertTrue(self.library.is_nasheed(outside))
        data = json.loads(self.library.index.read_text(encoding="utf-8"))
        self.assertEqual(data["approved_sources"], ["Aswati"])
        self.library.withdraw_source("aswati")
        self.assertEqual(self.library.approved_sources(), [])
        self.assertTrue(self.library.is_nasheed(outside), "A file already recorded keeps its record")
        names = [name for name, _url, _note in nasheeds.CANDIDATE_SOURCES]
        self.assertEqual(names, ["Aswati", "YouTube Audio Library", "Pixabay Music"], "The research's list")

    def test_the_licence_decides_refused_credit_warning_and_his_folders_first(self):
        """Question 46: CC0, CC BY, the YouTube Audio Library and Pixabay allowed; non-commercial or no-derivatives
        refused; an unknown licence warned; a required credit recorded; his own folders first."""
        downloads = self.root / "downloads"
        downloads.mkdir()

        def add(name, record):
            path = downloads / f"{name}.mp3"
            path.write_bytes(b"ID3 " + name.encode())
            return self.library.add_file(path, record, voice="voice only", name=name)
        for licence, why in (("CC BY-NC 4.0", "non-commercial"), ("CC BY-NC-SA 4.0", "non-commercial"),
                             ("Creative Commons Attribution-NoDerivatives 4.0", "no derivatives"),
                             ("CC BY-ND", "no derivatives"), ("Personal use only", "non-commercial")):
            with self.subTest(licence=licence), self.assertRaisesRegex(ValueError, why):
                add("refused", {"source": "Free Music Archive", "license": licence, "author": "A"})
        self.assertEqual(self.library.tracks(), [], "A refused track is not added")
        with self.assertRaisesRegex(ValueError, "author"):
            add("no author", {"source": "ccMixter", "license": "CC BY 4.0"})
        cc_by = add("Tala al Badru", {"source": "ccMixter", "license": "CC BY 4.0", "author": "Nasheed Group",
                                      "url": "https://ccmixter.org/x"})
        self.assertEqual(cc_by["licence_check"]["verdict"], "credit")
        self.assertEqual(cc_by["provenance"]["credit"],
                         "\"Tala al Badru\" by Nasheed Group, CC BY 4.0, https://ccmixter.org/x")
        given = add("Given", {"source": "YouTube Audio Library", "license": "YouTube Audio Library, attribution "
                              "required", "credit": "Calm by Someone (YouTube Audio Library)"})
        self.assertEqual((given["licence_check"]["verdict"], given["provenance"]["credit"]),
                         ("credit", "Calm by Someone (YouTube Audio Library)"), "A credit he wrote is kept")
        for name, record in (("Zero", {"source": "Freesound", "license": "CC0 1.0"}),
                             ("Pix", {"source": "Pixabay Music", "license": "Pixabay Content License"}),
                             ("YT", {"source": "YouTube Audio Library", "license": "YouTube Audio Library"})):
            self.assertEqual(add(name, record)["licence_check"]["verdict"], "ok", name)
        unknown = add("Unknown", {"source": "a friend's phone"})
        self.assertEqual(unknown["licence_check"]["verdict"], "warning")
        self.assertIn("not known", unknown["licence_check"]["note"])
        self.library.add_folder(self.folder)
        tracks = self.library.tracks()
        self.assertEqual([track["origin"] for track in tracks[:2]], ["owner", "owner"], "His own folders first")
        self.assertEqual({track["licence_check"]["verdict"] for track in tracks[:2]}, {"ok"})
        with self.assertRaisesRegex(ValueError, "non-commercial"):
            self.library.update(unknown["id"], provenance={"source": "a friend's phone", "license": "CC BY-NC"})


class IslamicSettingTests(unittest.TestCase):
    def test_automatic_on_off_and_the_saved_project(self):
        editor, refs = basic()
        project = editor.project
        self.assertEqual(project.islamic_video, "")
        self.assertFalse(is_islamic(project))
        self.assertTrue(is_islamic(project, goal="bayan_clean"), "A Bayan goal")
        self.assertTrue(is_islamic(project, skills=["bayan-etiquette"]), "The Bayan skill")
        editor.set_source_protected_ranges(refs["talk"], [[1000, 3000]])
        self.assertTrue(is_islamic(editor.project), "Protected recitation in the bin")
        command_layer.run(editor, "project.islamic_video", {"mode": "off"})
        self.assertFalse(is_islamic(editor.project, goal="bayan"), "The owner's Off wins")
        command_layer.run(editor, "project.islamic_video", {"mode": "on"})
        editor.set_source_protected_ranges(refs["talk"], [])
        self.assertTrue(is_islamic(editor.project))
        with self.assertRaises(command_layer.CommandError):
            command_layer.run(editor, "project.islamic_video", {"mode": "maybe"})
        data = editor.project.to_dict()
        self.assertGreaterEqual(SCHEMA_VERSION, 16, "Schema 16 introduced islamic_video")
        self.assertEqual((data["schema_version"], data["islamic_video"]), (SCHEMA_VERSION, "on"))
        self.assertEqual(Project.from_dict(data).islamic_video, "on")
        old = dict(data, schema_version=15)
        del old["islamic_video"]
        self.assertEqual(Project.from_dict(old).islamic_video, "", "A schema 15 project opens as automatic")
        editor.undo()
        self.assertEqual(editor.project.islamic_video, "on", "Undo goes back one step (the ranges)")
        editor.undo()
        self.assertEqual(editor.project.islamic_video, "off")

    def test_ordinary_music_gives_a_warning_and_a_nasheed_does_not(self):
        editor, refs = basic()
        with tempfile.TemporaryDirectory(prefix="cutroom-nasheeds-") as folder:
            library = NasheedLibrary(Path(folder) / "data")
            self.assertEqual(ordinary_music(editor.project, library), [], "Untagged media is not called music")
            editor.set_source_sound_type([refs["music"]], "music")
            self.assertEqual(ordinary_music(editor.project, library), [refs["music"]])
            self.assertEqual(music_warning(editor.project, [refs["music"]], library), "", "Not an Islamic video")
            editor.set_islamic_video("on")
            self.assertEqual(music_warning(editor.project, [refs["music"]], library), MUSIC_WARNING)
            self.assertEqual(music_warning(editor.project, [refs["talk"]], library), "", "Only the music placed")
            nasheed_folder = Path(folder) / "own"
            nasheed_folder.mkdir()
            own = nasheed_folder / "music.mp3"
            own.write_bytes(b"ID3")
            library.add_folder(nasheed_folder)
            editor.project.source(refs["music"]).path = str(own)  # The bin's file is now one of his nasheeds.
            self.assertEqual(ordinary_music(editor.project, library), [])
            self.assertEqual(music_warning(editor.project, None, library), "")


class FitNasheedTests(unittest.TestCase):
    def test_under_speech_and_silent_under_the_recitation(self):
        editor, refs = basic()  # A talk video on V1 from 0 to 20 s (its own sound is the speech), music on A1.
        editor.set_source_protected_ranges(refs["talk"], [[2000, 4000]])
        clip = editor.project.clip(refs["a1clip"])
        self.assertEqual(level_plan(editor.project, clip), [(0, 2000, -12.0), (2000, 4000, MUTE_DB),
                                                            (4000, 20000, -12.0)])
        steps = len(editor._undo)
        result = command_layer.run(editor, "audio.fit_nasheed", {"clip_ids": [refs["a1clip"]]})
        self.assertEqual(len(editor._undo), steps + 1, "One undo step")
        keys = editor.project.clip(refs["a1clip"]).volume_keys
        self.assertEqual(result, {refs["a1clip"]: len(keys)})
        self.assertEqual(keys, [[0, -12.0], [1700, -12.0], [2000, -60.0], [4000, -60.0], [4600, -12.0],
                                [20000, -12.0]], "Down before the verse, up after it")
        fitted = editor.project.clip(refs["a1clip"])
        self.assertEqual(loudest_db(editor.project, fitted, 2000, 4000), -60.0, "Silent through the whole verse")
        self.assertEqual(loudest_db(editor.project, fitted, 8000, 9000), -12.0)
        self.assertEqual([str(problem) for problem in check(editor.project)], [])
        command_layer.run(editor, "audio.fit_nasheed", {"clip_ids": [refs["a1clip"]], "under_speech_db": -18.0})
        self.assertEqual(editor.project.clip(refs["a1clip"]).volume_keys[0], [0, -18.0], "The -18 dB preset")
        editor.undo()
        editor.undo()
        self.assertEqual(editor.project.clip(refs["a1clip"]).volume_keys, [], "Undo takes the keys away")
        with self.assertRaisesRegex(command_layer.CommandError, "at least -40"):
            command_layer.run(editor, "audio.fit_nasheed", {"clip_ids": [refs["a1clip"]], "under_speech_db": -70.0})
        with self.assertRaisesRegex(ValueError, "-40 and 0"):
            editor.fit_nasheed([refs["a1clip"]], 3.0)

    def test_words_give_the_speech_and_the_nasheed_comes_back_in_a_long_pause(self):
        editor, refs = basic()
        words = [[0, 3000, "one"], [3500, 5000, "two"], [9000, 10000, "three"]]  # A 4 s pause after "two".
        editor.set_source_transcript(refs["talk"], [[0, 10000, "one two three"]], words)
        self.assertEqual(editor.project.source(refs["talk"]).transcript_words, words)
        clip = editor.project.clip(refs["a1clip"])
        plan = level_plan(editor.project, clip)
        self.assertEqual(plan[:3], [(0, 5000, -12.0), (5000, 9000, 0.0), (9000, 10000, -12.0)],
                         "Short pauses stay under the voice; the long pause gets the nasheed's own level")
        self.assertEqual(plan[3], (10000, 20000, 0.0), "V1's second clip shows source 20-30 s: no words there")
        keys = nasheed_keys(editor.project, clip)
        self.assertEqual(keys[:4], [[0, -12.0], [5000, -12.0], [5600, 0.0], [8700, 0.0]])


MINUTE = 60_000


def long_talk(recitation=(305_000, 365_000)):
    """(editor, talk id, nasheed id): a 15-minute Bayan video on V1 (its own sound is the speech) with a protected
    recitation, and a 4-minute nasheed in the bin whose phrases end every 10 s."""
    editor = Editor(Project.new("Long Bayan"))
    talk = editor.add_source(_source("src-bayan", "bayan.mp4", "Video", 15 * MINUTE, True, True, width=1920,
                                     height=1080, fps=30.0))
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=15 * MINUTE)
    editor.set_source_protected_ranges(talk, [list(recitation)])
    nasheed = editor.add_source(_source("src-bed", "tala al badru.mp3", "Audio", 4 * MINUTE, False, True))
    return Editor(editor.project), talk, nasheed


PHRASES = list(range(10_000, 4 * MINUTE, 10_000))


def background(project):
    track = next(t for t in project.tracks if t.name == nasheeds.BACKGROUND_TRACK)
    return sorted((c for c in project.clips if c.track_id == track.id), key=lambda clip: clip.start_ms)


class BackgroundNasheedTests(unittest.TestCase):
    """Decision 51 / question 58: on a long talk a background nasheed plays very low and PAUSES during recitation;
    R39: cut or looped only at phrase ends; kept up to date by itself."""

    def test_it_pauses_for_the_recitation_and_resumes_where_it_stopped(self):
        editor, _talk, nasheed = long_talk()
        self.assertTrue(nasheeds.is_long_talk(editor.project))
        steps = len(editor._undo)
        result = command_layer.run(editor, "audio.background_nasheed",
                                   {"source_id": nasheed, "phrase_ends_ms": PHRASES}, source_name="ui")
        self.assertEqual(len(editor._undo), steps + 1, "One undo step")
        self.assertEqual((result["level_db"], result["paused"], result["notes"]), (-20.0, 1, []))
        clips = background(editor.project)
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms) for c in clips],
                         [(0, 0, 240_000), (240_000, 0, 60_000), (365_000, 60_000, 180_000),
                          (545_000, 0, 240_000), (785_000, 0, 110_000)])
        # Stops at its last phrase end before the recitation (300 s, the recitation starts at 305 s) and resumes
        # after it (365 s) from that same point of the nasheed (60 s) - not muted while it plays on.
        self.assertFalse(any(c.start_ms < 365_000 and c.end_ms > 305_000 for c in clips), "Nothing during it")
        self.assertEqual(clips[1].in_ms + clips[1].duration_ms, clips[2].in_ms)
        for clip in clips:  # Every cut is at a phrase end (or the track's start / end: the loop).
            self.assertIn(clip.in_ms, [0] + PHRASES)
            self.assertIn(clip.in_ms + clip.duration_ms, PHRASES + [4 * MINUTE])
        self.assertEqual((clips[1].audio_fade_out_ms, clips[2].audio_fade_in_ms), (300, 300), "Soft stop and start")
        self.assertEqual(clips[0].audio_fade_in_ms, 0)
        for clip in clips:
            self.assertEqual(loudest_db(editor.project, clip, clip.start_ms, clip.end_ms), -20.0, "Very low")
        self.assertEqual(music_findings(editor.project), [], "No music under recitation")
        self.assertEqual([str(problem) for problem in check(editor.project)], [])
        editor.undo()
        self.assertFalse(any(t.name == nasheeds.BACKGROUND_TRACK for t in editor.project.tracks))

    def test_after_an_edit_of_the_talk_it_is_laid_again_in_the_same_undo_step(self):
        editor, talk, nasheed = long_talk()
        editor.lay_background_nasheed(nasheed, PHRASES)
        before = [(c.start_ms, c.in_ms, c.duration_ms) for c in background(editor.project)]
        steps = len(editor._undo)
        editor.set_source_protected_ranges(talk, [[305_000, 365_000], [600_000, 630_000]])  # A second recitation.
        self.assertEqual(len(editor._undo), steps + 1, "The edit and the new layout are one step")
        clips = background(editor.project)
        self.assertFalse(any(c.start_ms < 630_000 and c.end_ms > 600_000 for c in clips), "Paused there too")
        resumed = next(c for c in clips if c.start_ms == 630_000)
        stopped = max((c for c in clips if c.end_ms <= 600_000), key=lambda clip: clip.end_ms)
        self.assertEqual(stopped.in_ms + stopped.duration_ms, resumed.in_ms, "Resumes where it stopped")
        self.assertEqual(music_findings(editor.project), [])
        editor.undo()
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms) for c in background(editor.project)], before)
        # The owner's own change of the nasheed's clips is not undone by the keeper.
        first = background(editor.project)[0]
        editor.set_clip_audio(first.id, gain_db=-6.0)
        self.assertEqual(editor.project.clip(first.id).audio_gain_db, -6.0)
        self.assertEqual(len(background(editor.project)), len(before))

    def test_only_at_phrase_ends_without_them_it_plays_only_whole(self):
        editor, _talk, nasheed = long_talk()
        result = editor.lay_background_nasheed(nasheed)
        clips = background(editor.project)
        self.assertEqual([(c.start_ms, c.in_ms, c.duration_ms) for c in clips],
                         [(0, 0, 240_000), (365_000, 0, 240_000), (605_000, 0, 240_000)],
                         "Whole plays and loops only: never a cut inside a phrase")
        self.assertIn("phrase ends are not known", result["notes"][0])

    def test_phrase_ends_are_the_rests_of_the_voice(self):
        from speech_map import QUIET, SPEECH

        class Map:
            frame_ms = 10
            classes = [SPEECH] * 300 + [QUIET] * 40 + [SPEECH] * 200 + [QUIET] * 10 + [SPEECH] * 100 + [QUIET] * 50
        self.assertEqual(nasheeds.phrase_ends(Map()), [3200, 6750], "Rests of 250 ms or more; a short one is not")

    def test_a_short_video_is_said_and_a_recitation_is_never_a_background(self):
        editor, refs = basic()  # A 20 s video: not a long talk.
        result = editor.lay_background_nasheed(refs["music"], [5000, 10000])
        self.assertIn("not a long Islamic talk", " ".join(result["notes"]))
        editor, _talk, nasheed = long_talk()
        with self.assertRaisesRegex(ValueError, "holds protected recitation"):
            editor.lay_background_nasheed("src-bayan", PHRASES)
        with self.assertRaisesRegex(ValueError, "between -40 and 0"):
            editor.lay_background_nasheed(nasheed, PHRASES, under_speech_db=-70.0)


class NoMusicUnderRecitationTests(unittest.TestCase):
    def test_a_sound_only_recitation_is_not_music_under_itself(self):
        editor, _clip, _nasheed = recitation_project()
        self.assertEqual(music_findings(editor.project), [], "The recitation alone breaks no rule")

    def test_a_nasheed_over_the_recitation_fails_until_it_is_fitted(self):
        editor, _clip, nasheed = recitation_project()
        under = editor.add_clip(nasheed, "a2", start_ms=0, in_ms=0, duration_ms=10000)
        self.assertEqual(music_findings(editor.project), [f"music:{under}:2000"])
        editor.set_source_sound_type([nasheed], "music")
        self.assertEqual(music_findings(editor.project), [f"music:{under}:2000"], "Tagged as music: still music")
        editor.fit_nasheed([under])
        self.assertEqual(music_findings(editor.project), [], "Silent under the recitation: the rule passes")
        editor.set_volume_key(under, 3000, -6.0)  # The owner raises it inside the verse by hand.
        self.assertEqual(music_findings(editor.project), [f"music:{under}:2000"])

    def test_dialogue_and_music_in_a_video_file(self):
        editor, _clip, nasheed = recitation_project()
        voice = editor.add_source(_source("src-voice", "voice.wav", "Audio", 60000, False, True))
        editor.set_source_sound_type([voice], "dialogue")
        editor.add_clip(voice, "a2", start_ms=0, in_ms=0, duration_ms=10000)
        self.assertEqual(music_findings(editor.project), [], "A second voice is not music")
        clip_video = editor.add_source(_source("src-clip", "song.mp4", "Video", 60000, True, True, width=1920,
                                               height=1080, fps=30.0))
        editor.set_source_sound_type([clip_video], "music")
        song = editor.add_clip(clip_video, "v1", start_ms=1000, in_ms=0, duration_ms=5000)
        self.assertEqual(music_findings(editor.project), [f"music:{song}:2000"], "Music is music in a video file")


class SoundPanelNasheedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from sound_panel import SoundPanel
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-nasheeds-")
        self.editor, self.refs = basic()
        self.editor.set_source_sound_type([self.refs["music"]], "music")
        self.panel = SoundPanel()
        self.panel.resize(320, 1000)
        self.panel.set_nasheed_library(NasheedLibrary(Path(self.temporary.name) / "data"))
        self.sent = []
        self.panel.commandRequested.connect(lambda command_id, args: self.sent.append((command_id, args)))
        self.panel.show()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def select(self):
        self.panel.set_context(self.editor.project, [self.refs["a1clip"]], 0, self.editor.project.fps)
        self.app.processEvents()

    def run_sent(self):
        self.assertEqual(len(self.sent), 1, self.sent)
        steps = len(self.editor._undo)
        command_id, args = self.sent.pop()
        command_layer.run(self.editor, command_id, args, source_name="ui")
        self.assertEqual(len(self.editor._undo), steps + 1, "One undo step")
        self.select()
        return command_id, args

    def test_the_setting_and_the_warning(self):
        self.select()
        form = self.panel.sections["level"].form
        self.assertTrue(form.isRowVisible(self.panel.islamic_combo))
        self.assertEqual(self.panel.islamic_note.text(), "Now off.")
        self.assertEqual(self.panel.islamic_warning(), "", "Not an Islamic video: no warning")
        self.panel.islamic_combo.setCurrentIndex(self.panel.islamic_combo.findData("on"))
        self.panel.islamic_combo.activated.emit(self.panel.islamic_combo.currentIndex())
        self.assertEqual(self.run_sent(), ("project.islamic_video", {"mode": "on"}))
        self.assertEqual(self.panel.islamic_warning(), MUSIC_WARNING)
        self.assertEqual(self.panel.islamic_combo.currentData(), "on")
        folder = Path(self.temporary.name) / "own"
        folder.mkdir()
        (folder / "music.mp3").write_bytes(b"ID3")
        with patch("sound_panel.QFileDialog.getExistingDirectory", return_value=str(folder)):
            self.panel.folder_button.click()
        self.assertIn("1 new nasheed file added", self.panel.folder_status.text())
        self.editor.project.source(self.refs["music"]).path = str(folder / "music.mp3")
        self.select()
        self.assertEqual(self.panel.islamic_warning(), "", "A nasheed from his folder: no warning")
        self.assertEqual(self.sent, [], "Adding a folder changes no project")

    def test_fit_is_one_command(self):
        self.editor.set_source_protected_ranges(self.refs["talk"], [[2000, 4000]])
        self.select()
        self.panel.under_speech_combo.setCurrentIndex(self.panel.under_speech_combo.findData(-6.0))
        self.panel.fit_button.click()
        command_id, args = self.run_sent()
        self.assertEqual((command_id, args), ("audio.fit_nasheed", {"clip_ids": [self.refs["a1clip"]],
                                                                     "under_speech_db": -6.0}))
        self.assertEqual(self.editor.project.clip(self.refs["a1clip"]).volume_keys[0], [0, -6.0])
        self.editor.set_track_state("a1", locked=True)
        self.select()
        self.panel.fit_button.click()
        self.assertEqual(self.sent, [])
        self.assertIn("locked", self.panel.message())


if __name__ == "__main__":
    unittest.main()
