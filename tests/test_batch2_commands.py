"""The step 16 batch 2 commands (docs/STEP16_BATCH2.md section 1): captions.add, captions.split, captions.merge,
captions.replace_text, captions.set_times, source.sound_type, audio.master_gain and audio.match_loudness, with
schema 14 (Source.sound_type, Project.master_gain_db). Each command is checked on real edits: what changes and by
how much, word timings staying with their words (Urdu and Hindi too), the refusals with their sentences, the
independent validator, one exact undo, and the master volume heard in an export."""

from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import _source, basic
from effects import Graphic
import media_engine as engine
from motion_templates import default_caption
from project import SCHEMA_VERSION, Editor, Project, clone_data, loudness_probe
from project_store import load_project, save_project
from project_validator import check
from subtitles import caption_track_cues

command_catalog.install_commands()

URDU = "آج ہم اردو میں بات کریں گے"  # Seven words: "Today we will talk in Urdu".
URDU_TIMES = [[0, 400], [450, 800], [850, 1300], [1350, 1700], [1750, 2200], [2250, 2800], [2850, 3400]]


class CommandCase(unittest.TestCase):
    def run_once(self, editor, run):
        """Run one command: the validator passes, it is ONE undo step, undo restores the project exactly (the
        history's own check mode compares every byte) and redo gives the same project again."""
        editor.check_history = True
        before, steps = clone_data(editor.project), len(editor.history()[0])
        result = run()
        after = clone_data(editor.project)
        self.assertEqual([str(problem) for problem in check(after)], [], "The independent validator passes")
        self.assertNotEqual(after, before, "The command changed the project")
        self.assertEqual(len(editor.history()[0]), steps + 1, "One undo step")
        editor.undo()
        self.assertEqual(editor.project, before, "Undo restores the project exactly")
        editor.redo()
        self.assertEqual(editor.project, after, "Redo gives the same change")
        return result

    def refused(self, editor, run, words):
        """The command is refused with a sentence holding ``words`` and changes nothing."""
        before, steps = clone_data(editor.project), len(editor.history()[0])
        with self.assertRaises(ValueError) as caught:
            run()
        self.assertIn(words, str(caught.exception))
        self.assertEqual(editor.project, before, "A refused command changes nothing")
        self.assertEqual(len(editor.history()[0]), steps, "and adds no undo step")
        return str(caught.exception)


def caption_editor():
    """(editor, refs): the basic fixture with a caption track holding no captions yet."""
    editor, refs = basic()
    track = editor.add_track("Video")
    editor.rename_track(track, "Captions")
    refs["captions"] = track
    return Editor(editor.project), refs


def add_timed(editor, start, text, times, duration=None):
    """A caption with word timings (graphic time), as Auto Captions makes them."""
    clip_id = editor.add_caption(start, text, duration or (times[-1][1] + 100 if times else 2000))
    clip = editor.project.clip(clip_id)
    graphic = clone_data(editor.project.source(clip.source_id).graphic)
    graphic.word_times = [list(pair) for pair in times]
    editor.update_graphic(clip_id, graphic)
    return clip_id


def caption(project, clip_id):
    """(start, end, text, word_times) of a caption."""
    clip = project.clip(clip_id)
    graphic = project.source(clip.source_id).graphic
    return clip.start_ms, clip.end_ms, graphic.text, graphic.word_times


def spoken(project, clip_id):
    """Each word's [start, end] in sequence time."""
    clip = project.clip(clip_id)
    graphic = project.source(clip.source_id).graphic
    shift = clip.start_ms - clip.in_ms
    return [[start + shift, stop + shift] for start, stop in graphic.word_times]


class SchemaTests(unittest.TestCase):
    def test_schema_14_saves_and_reopens_the_kind_of_sound_and_the_master_volume(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 14, "Schema 14 introduced these two fields")
        editor, refs = basic()
        editor.set_source_sound_type([refs["talk"]], "dialogue")
        editor.set_master_gain(-4.5)
        with tempfile.TemporaryDirectory(prefix="cutroom-batch2-") as folder:
            path = Path(folder) / "talk.cutroom"
            save_project(editor.project, path)
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema_version"], SCHEMA_VERSION)
            self.assertEqual(data["master_gain_db"], -4.5)
            reopened = load_project(path)
        self.assertEqual(reopened.source(refs["talk"]).sound_type, "dialogue")
        self.assertEqual(reopened.source(refs["music"]).sound_type, "")
        self.assertEqual(reopened.master_gain_db, -4.5)

    def test_an_old_schema_13_project_opens_with_the_defaults(self):
        editor, refs = basic()
        old = editor.project.to_dict()
        old["schema_version"] = 13
        del old["master_gain_db"]
        for source in old["sources"]:
            del source["sound_type"]
        with tempfile.TemporaryDirectory(prefix="cutroom-batch2-") as folder:
            path = Path(folder) / "old.cutroom"
            path.write_text(json.dumps(old), encoding="utf-8")
            project = load_project(path)
        self.assertEqual(project.master_gain_db, 0.0)
        self.assertEqual({source.sound_type for source in project.sources}, {""})
        self.assertEqual([str(problem) for problem in check(project)], [])
        self.assertEqual(project.to_dict()["schema_version"], SCHEMA_VERSION, "It is saved in the newest schema")
        self.assertEqual(Project.from_dict(old).clips, editor.project.clips)

    def test_invalid_values_are_refused_on_open(self):
        editor, refs = basic()
        for change, words in ((lambda data: data["sources"][0].update(sound_type="speech"), "kind of sound"),
                              (lambda data: data["sources"][2].update(sound_type="music"), "with sound"),
                              (lambda data: data.update(master_gain_db=20.0), "master volume"),
                              (lambda data: data.update(master_gain_db=True), "master volume")):
            data = editor.project.to_dict()
            change(data)
            with self.subTest(words=words), self.assertRaisesRegex(ValueError, words):
                Project.from_dict(data)

    def test_the_independent_validator_checks_schema_14(self):
        editor, refs = basic()
        project = clone_data(editor.project)
        project.source(refs["photo"]).sound_type = "music"
        project.master_gain_db = 30.0
        codes = {problem.code for problem in check(project)}
        self.assertIn("sound-type", codes)
        self.assertIn("master-gain", codes)

    def test_each_sequence_keeps_its_own_master_volume(self):
        editor, _refs = basic()
        editor.set_master_gain(-6.0)
        editor.add_sequence("Short", width=1080, height=1920)
        self.assertEqual(editor.project.master_gain_db, 0.0, "A new sequence starts at 0 dB")
        editor.set_master_gain(3.0)
        editor.switch_sequence("Sequence 1")
        self.assertEqual(editor.project.master_gain_db, -6.0)
        editor.switch_sequence("Short")
        self.assertEqual(editor.project.master_gain_db, 3.0)
        # A sequence stored by an older version has no master volume: it opens at 0 dB, not at the active one's.
        data = editor.project.to_dict()
        data["schema_version"] = 13
        del data["other_sequences"]["Sequence 1"]["master_gain_db"]
        older = Editor(Project.from_dict(data))
        older.switch_sequence("Sequence 1")
        self.assertEqual(older.project.master_gain_db, 0.0)


class AddCaptionTests(CommandCase):
    def test_without_a_caption_track_one_is_made_with_the_default_look(self):
        editor, refs = basic()
        clip_id = self.run_once(editor, lambda: editor.add_caption(6000, "Welcome to the talk"))
        project = editor.project
        clip = project.clip(clip_id)
        track = project.track(clip.track_id)
        self.assertEqual((track.name, track.kind), ("Captions", "Video"))
        self.assertEqual([item.id for item in project.tracks], ["v1", "v2", track.id, "a1", "a2"],
                         "Above the other picture tracks, below the sound")
        self.assertEqual((clip.start_ms, clip.duration_ms, clip.in_ms), (6000, 2000, 0))
        source = project.source(clip.source_id)
        self.assertEqual(asdict(source.graphic), {**default_caption(project)["graphic"], "text": "Welcome to the talk"})
        self.assertEqual(source.name, "Welcome to the talk")
        self.assertEqual(caption_track_cues(project), [(6000, 8000, "Welcome to the talk")])
        self.assertEqual(editor.history()[0][-1], "Add caption")

    def test_a_new_caption_takes_its_neighbours_look_and_ends_at_the_next_caption(self):
        editor, refs = caption_editor()
        first = editor.add_caption(1000, "First")
        styled = clone_data(editor.project.source(editor.project.clip(first).source_id).graphic)
        styled.color, styled.font_size, styled.highlight_color = "#ffd400", 80.0, "#00ff00"
        editor.update_graphic(first, styled)
        editor.add_caption(6000, "Third")
        second = self.run_once(editor, lambda: editor.add_caption(4000, "Second", 3000))
        project = editor.project
        clip = project.clip(second)
        self.assertEqual((clip.track_id, clip.start_ms, clip.end_ms), (refs["captions"], 4000, 6000),
                         "Shortened to where the next caption starts")
        graphic = project.source(clip.source_id).graphic
        self.assertEqual((graphic.color, graphic.font_size, graphic.highlight_color), ("#ffd400", 80.0, "#00ff00"))
        self.assertEqual((graphic.text, graphic.word_times), ("Second", []))
        empty = editor.add_caption(9000)
        self.assertEqual(editor.project.source(editor.project.clip(empty).source_id).name, "Caption",
                         "A caption without words is named Caption in the Media Bin")

    def test_refused_where_there_is_a_caption_or_too_little_room(self):
        editor, refs = caption_editor()
        editor.add_caption(0, "One", 1000)
        editor.add_caption(1010, "Two", 990)
        message = self.refused(editor, lambda: editor.add_caption(1000, "Squeezed"), "no room for a caption")
        self.assertIn("10 ms", message)
        self.refused(editor, lambda: editor.add_caption(500, "Over"), "already a caption")
        editor.set_track_state(refs["captions"], locked=True)
        self.refused(editor, lambda: editor.add_caption(5000, "Locked"), "locked")
        self.refused(editor, lambda: editor.add_caption(-5, "Before"), "Caption start")
        self.refused(editor, lambda: editor.add_caption(5000, "x" * 2001), "2000 characters")


class SplitCaptionTests(CommandCase):
    def test_urdu_with_word_timings_splits_where_the_next_word_is_spoken(self):
        editor, refs = caption_editor()
        clip_id = add_timed(editor, 10000, URDU, URDU_TIMES, 3500)
        before = spoken(editor.project, clip_id)
        at_char = len(" ".join(URDU.split()[:3]))
        new_id = self.run_once(editor, lambda: editor.split_caption(clip_id, at_char))
        project = editor.project
        # The fourth word is spoken at 11 350 ms; at 30 fps the nearest frame (340.5, the even one) starts at 11 333.
        self.assertEqual(caption(project, clip_id), (10000, 11333, "آج ہم اردو", URDU_TIMES[:3]))
        start, end, text, times = caption(project, new_id)
        self.assertEqual((start, end, text), (11333, 13500, "میں بات کریں گے"))
        self.assertEqual(times, [[17, 367], [417, 867], [917, 1467], [1517, 2067]])
        self.assertEqual(spoken(project, clip_id) + spoken(project, new_id), before,
                         "Every word is still spoken at the same moment of the sequence")
        self.assertNotEqual(project.clip(new_id).source_id, project.clip(clip_id).source_id)
        self.assertEqual(project.source(project.clip(new_id).source_id).name, "میں بات کریں گے")
        self.assertEqual(editor.history()[0][-1], "Split caption")

    def test_a_word_the_cursor_is_inside_goes_into_both_parts(self):
        editor, refs = caption_editor()
        clip_id = add_timed(editor, 0, "alpha beta gamma", [[0, 500], [600, 1000], [1100, 1500]], 1600)
        new_id = self.run_once(editor, lambda: editor.split_caption(clip_id, 8, at_ms=800))
        self.assertEqual(caption(editor.project, clip_id), (0, 800, "alpha be", [[0, 500], [600, 800]]))
        self.assertEqual(caption(editor.project, new_id), (800, 1600, "ta gamma", [[0, 200], [300, 700]]))

    def test_without_word_timings_it_splits_at_the_share_of_the_characters_on_a_frame(self):
        editor, refs = caption_editor()
        clip_id = editor.add_caption(0, "Hello world again", 3000)
        new_id = self.run_once(editor, lambda: editor.split_caption(clip_id, 11))
        # 11 of 17 characters of 3000 ms is 1941 ms, frame 58.2; frame 58 starts at 1933 ms.
        self.assertEqual(caption(editor.project, clip_id)[:3], (0, 1933, "Hello world"))
        self.assertEqual(caption(editor.project, new_id)[:3], (1933, 3000, "again"))
        editor.set_sequence_settings(width=1920, height=1080, fps="30000/1001")
        third = editor.split_caption(clip_id, 5)
        start = editor.project.clip(third).start_ms
        frame = round(start * 30000 / 1001 / 1000)
        self.assertEqual(start, (2 * frame * 1000 * 1001 + 30000) // 60000, "On a 29.97 fps frame")

    def test_the_second_caption_keeps_the_animation_clock_and_a_shared_text_stays(self):
        editor, refs = caption_editor()
        clip_id = editor.add_caption(0, "One two", 2000)
        editor.add_effect(clip_id, "fade")
        copy = editor.paste_clips(editor.copy_clips([clip_id]), 5000)[0]
        self.assertEqual(editor.project.clip(copy).source_id, editor.project.clip(clip_id).source_id)
        new_id = self.run_once(editor, lambda: editor.split_caption(clip_id, 3, at_ms=1000))
        project = editor.project
        self.assertEqual(project.clip(new_id).effect_offset_ms, 1000, "Its animation runs on from the cut")
        self.assertEqual(project.source(project.clip(copy).source_id).graphic.text, "One two",
                         "A caption sharing the same text graphic keeps its words")

    def test_refusals(self):
        editor, refs = caption_editor()
        clip_id = editor.add_caption(0, "Hello world", 2000)
        self.refused(editor, lambda: editor.split_caption(clip_id, 0), "inside the caption's text")
        self.refused(editor, lambda: editor.split_caption(clip_id, 11), "inside the caption's text")
        spaced = editor.add_caption(3000, "Hello   ", 2000)
        self.refused(editor, lambda: editor.split_caption(spaced, 6), "both parts")
        self.refused(editor, lambda: editor.split_caption(clip_id, 5, at_ms=20), "at least one frame")
        self.refused(editor, lambda: editor.split_caption(clip_id, 5, at_ms=4000), "at least one frame")
        self.refused(editor, lambda: editor.split_caption(refs["title"], 2), "Choose a caption")


class MergeCaptionTests(CommandCase):
    def test_merging_joins_the_texts_and_keeps_every_word_at_its_spoken_time(self):
        editor, refs = caption_editor()
        first = add_timed(editor, 1000, "Hello world", [[0, 400], [500, 900]], 1000)
        second = add_timed(editor, 2500, URDU, URDU_TIMES, 3500)
        words = spoken(editor.project, first) + spoken(editor.project, second)
        bin_size = len(editor.project.sources)
        merged = self.run_once(editor, lambda: editor.merge_caption(first))
        project = editor.project
        self.assertEqual(merged, first)
        start, end, text, _times = caption(project, first)
        self.assertEqual((start, end, text), (1000, 6000, "Hello world " + URDU))
        self.assertEqual(spoken(project, first), words)
        self.assertNotIn(second, {clip.id for clip in project.clips})
        self.assertEqual(len(project.sources), bin_size - 1, "The merged caption's text graphic leaves the bin")
        self.assertEqual(caption_track_cues(project), [(1000, 6000, "Hello world " + URDU)])

    def test_a_caption_without_word_timings_shares_its_time_when_merged_with_a_timed_one(self):
        editor, refs = caption_editor()
        first = editor.add_caption(0, "ab cd", 1000)
        second = add_timed(editor, 1000, "next words", [[100, 400], [500, 900]], 1000)
        self.run_once(editor, lambda: editor.merge_caption(first))
        start, end, text, times = caption(editor.project, first)
        self.assertEqual((start, end, text), (0, 2000, "ab cd next words"))
        self.assertEqual(times, [[0, 500], [500, 1000], [1100, 1400], [1500, 1900]])

    def test_the_last_caption_and_a_non_caption_neighbour_are_refused(self):
        editor, refs = caption_editor()
        first = editor.add_caption(0, "Only one", 1000)
        self.refused(editor, lambda: editor.merge_caption(first), "last caption")
        editor.add_clip(refs["photo"], refs["captions"], start_ms=2000, duration_ms=1000)
        self.refused(editor, lambda: editor.merge_caption(first), "not a caption")
        self.refused(editor, lambda: editor.merge_caption(refs["v1a"]), "Choose a caption")


class ReplaceTextTests(CommandCase):
    def make(self, *texts):
        editor, refs = caption_editor()
        ids = [editor.add_caption(index * 2000, text, 1500) for index, text in enumerate(texts)]
        return editor, refs, ids

    def texts(self, editor, ids):
        return [caption(editor.project, clip_id)[2] for clip_id in ids]

    def test_without_options_letters_match_without_regard_to_capitals(self):
        editor, refs, ids = self.make("Hello world", "hello again", "Othello", "Nothing here")
        changed = self.run_once(editor, lambda: editor.replace_caption_text("hello", "Salaam"))
        self.assertEqual(changed, 3)
        self.assertEqual(self.texts(editor, ids), ["Salaam world", "Salaam again", "OtSalaam", "Nothing here"])
        self.assertEqual(editor.history()[0][-1], "Replace caption text")

    def test_whole_words_and_match_case(self):
        editor, refs, ids = self.make("Hello world", "hello again", "Othello")
        self.assertEqual(self.run_once(editor, lambda: editor.replace_caption_text("hello", "Hi", whole_words=True)),
                         2)
        self.assertEqual(self.texts(editor, ids), ["Hi world", "Hi again", "Othello"])
        editor, refs, ids = self.make("Hello world", "hello again", "Othello")
        self.run_once(editor, lambda: editor.replace_caption_text("hello", "Hi", match_case=True, whole_words=True))
        self.assertEqual(self.texts(editor, ids), ["Hello world", "Hi again", "Othello"])

    def test_urdu_spelling_variants_match_unless_match_case_and_vowel_signs_belong_to_the_word(self):
        editor, refs, ids = self.make("ہم آج ہمیں بتائیں گے", "कम और कमी", "کتاب اور كتاب")
        changed = self.run_once(editor, lambda: editor.replace_caption_text("ہم", "ہم سب", whole_words=True))
        self.assertEqual(changed, 1)
        self.assertEqual(self.texts(editor, ids)[0], "ہم سب آج ہمیں بتائیں گے", "Not inside ہمیں")
        self.run_once(editor, lambda: editor.replace_caption_text("कम", "ज़्यादा", whole_words=True))
        self.assertEqual(self.texts(editor, ids)[1], "ज़्यादा और कमी", "The matra of कमी is part of the word")
        # Urdu keheh (U+06A9) and Arabic kaf (U+0643) look the same to a reader, and Whisper writes either. With
        # "match case" the words are compared exactly as written; without it one replace fixes every spelling
        # (plan version 2, section 6.2: Find works across spelling variants - text_fold).
        self.run_once(editor, lambda: editor.replace_caption_text("کتاب", "قرآن", match_case=True))
        self.assertEqual(self.texts(editor, ids)[2], "قرآن اور كتاب", "Match case: exactly as written")
        self.run_once(editor, lambda: editor.replace_caption_text("کتاب", "قرآن"))
        self.assertEqual(self.texts(editor, ids)[2], "قرآن اور قرآن", "Without it: the Arabic-kaf spelling too")

    def test_word_timings_follow_their_words_when_the_number_of_words_changes(self):
        editor, refs = caption_editor()
        clip_id = add_timed(editor, 0, "gonna go", [[0, 500], [600, 900]], 1000)
        self.run_once(editor, lambda: editor.replace_caption_text("gonna", "going to"))
        self.assertEqual(caption(editor.project, clip_id)[2:], ("going to go", [[0, 312], [375, 500], [600, 900]]))
        self.run_once(editor, lambda: editor.replace_caption_text("going to ", ""))
        self.assertEqual(caption(editor.project, clip_id)[2:], ("go", [[600, 900]]))
        urdu = add_timed(editor, 2000, URDU, URDU_TIMES, 3500)
        self.run_once(editor, lambda: editor.replace_caption_text("اردو", "اپنی زبان", whole_words=True))
        start, end, text, times = caption(editor.project, urdu)
        self.assertEqual(text, "آج ہم اپنی زبان میں بات کریں گے")
        self.assertEqual(times[:2] + times[4:], URDU_TIMES[:2] + URDU_TIMES[3:], "The other words keep their times")
        self.assertEqual([times[2][0], times[3][1]], [850, 1300], "The two new words share the old word's time")

    def test_refusals(self):
        editor, refs, ids = self.make("Hello world")
        self.refused(editor, lambda: editor.replace_caption_text("absent", "x"), 'No caption contains "absent"')
        self.refused(editor, lambda: editor.replace_caption_text("", "x"), "text to find")
        self.refused(editor, lambda: editor.replace_caption_text("Title", "x"), "No caption contains",)
        editor.set_track_state(refs["captions"], locked=True)
        self.refused(editor, lambda: editor.replace_caption_text("Hello", "Hi"), "locked")


class SetTimesTests(CommandCase):
    def test_in_and_out_change_together_and_the_words_stay_where_they_are_spoken(self):
        editor, refs = caption_editor()
        clip_id = add_timed(editor, 2000, "one two three", [[100, 400], [500, 900], [1000, 1400]], 1500)
        words = spoken(editor.project, clip_id)
        self.run_once(editor, lambda: editor.set_caption_times(clip_id, 1500, 4000))
        project = editor.project
        self.assertEqual(caption(project, clip_id)[:2], (1500, 4000))
        self.assertEqual(spoken(project, clip_id), words)
        self.assertEqual(project.source(project.clip(clip_id).source_id).duration_ms, 2500)
        self.run_once(editor, lambda: editor.set_caption_times(clip_id, 2600, 3000))
        self.assertEqual(spoken(editor.project, clip_id), [[2600, 2600], [2600, 2900], [3000, 3400]],
                         "A word spoken before the new In is kept at the In; the others keep their times")
        self.assertEqual(editor.history()[0][-1], "Set caption times")

    def test_refused_when_it_overlaps_a_neighbour_or_lasts_less_than_a_frame(self):
        editor, refs = caption_editor()
        editor.add_caption(0, "Before", 1000)
        middle = editor.add_caption(2000, "Middle", 1000)
        editor.add_caption(4000, "After", 1000)
        message = self.refused(editor, lambda: editor.set_caption_times(middle, 900, 3000), "overlap")
        self.assertIn('("Before")', message)
        self.assertIn("ends at 1 s", message)
        message = self.refused(editor, lambda: editor.set_caption_times(middle, 2000, 4500), "overlap")
        self.assertIn("starts at 4 s", message)
        self.refused(editor, lambda: editor.set_caption_times(middle, 2000, 2020), "at least one frame")
        self.refused(editor, lambda: editor.set_caption_times(middle, 2000, 1000), "at least one frame")
        self.run_once(editor, lambda: editor.set_caption_times(middle, 1000, 4000))


class SoundTypeTests(CommandCase):
    def test_several_media_get_their_kind_and_it_can_be_cleared(self):
        editor, refs = basic()
        self.run_once(editor, lambda: editor.set_source_sound_type([refs["talk"], refs["music"], refs["talk"]],
                                                                   "music"))
        project = editor.project
        self.assertEqual((project.source(refs["talk"]).sound_type, project.source(refs["music"]).sound_type),
                         ("music", "music"))
        self.run_once(editor, lambda: editor.set_source_sound_type([refs["talk"]], ""))
        self.assertEqual(editor.project.source(refs["talk"]).sound_type, "")
        self.assertEqual(editor.history()[0][-1], "Set source sound type")

    def test_refused_for_a_generated_graphic_media_without_sound_and_an_unknown_kind(self):
        editor, refs = basic()
        title = editor.project.clip(refs["title"]).source_id
        self.refused(editor, lambda: editor.set_source_sound_type([refs["talk"], title], "dialogue"),
                     "generated graphic")
        self.refused(editor, lambda: editor.set_source_sound_type([refs["photo"]], "effects"), "has no sound")
        self.refused(editor, lambda: editor.set_source_sound_type([refs["talk"]], "speech"), "kind of sound is")
        self.refused(editor, lambda: editor.set_source_sound_type([], "music"), "Choose the media")

    def test_the_kind_stays_with_the_media_when_it_is_relinked(self):
        editor, refs = basic()
        editor.set_source_sound_type([refs["talk"]], "dialogue")
        moved = _source("other-id", "moved/talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)
        editor.relink_source(refs["talk"], moved)
        self.assertEqual(editor.project.source(refs["talk"]).sound_type, "dialogue")


class MasterGainTests(CommandCase):
    def test_the_master_volume_is_clamped_and_one_undo(self):
        editor, refs = basic()
        self.assertEqual(self.run_once(editor, lambda: editor.set_master_gain(-6)), -6.0)
        self.assertIs(type(editor.project.master_gain_db), float)
        self.assertEqual(self.run_once(editor, lambda: editor.set_master_gain(20.0)), 12.0)
        self.assertEqual(editor.set_master_gain(-80.0), -60.0)
        for bad in (math.nan, math.inf, True, "loud"):
            self.refused(editor, lambda bad=bad: editor.set_master_gain(bad), "number of dB")
        self.assertEqual(command_layer.run(editor, "audio.master_gain", {"gain_db": 99}), 12.0,
                         "A JSON run is clamped the same way")
        self.assertEqual(editor.history()[0][-1], "Set master gain")

    def test_it_is_in_every_mix_the_preview_and_the_export_build(self):
        editor, refs = basic()
        plain = engine._build_graph(editor.project, 64, 36, include_video=False)[1]
        self.assertNotIn("dB,alimiter", plain, "At 0 dB the graph is unchanged")
        editor.set_master_gain(-6.5)
        editor.add_audio_bus("Music")
        editor.set_track_bus("a1", "Music")
        for options in ({}, {"merged_audio": True}, {"stem_track": "a1"}):
            graph = engine._build_graph(editor.project, 64, 36, include_video=False, **options)[1]
            with self.subTest(**options):
                mix = next(line for line in graph.split(";\n") if line.endswith("[audio]"))
                self.assertIn("normalize=0,volume=-6.5000dB,alimiter", mix, "After the buses, before the limiter")
        self.assertIn("[bus0]", engine._build_graph(editor.project, 64, 36, include_video=False)[1])


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class MasterGainExportTests(unittest.TestCase):
    def test_an_export_is_louder_or_quieter_by_the_master_volume(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-master-") as folder:
            root = Path(folder)
            tone = root / "tone.wav"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=3", "-ac", "2", str(tone)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
            project = Project.new()
            project.width, project.height, project.fps = 64, 36, 10
            editor = Editor(project)
            source_id = editor.add_source(engine.probe_media(tone))
            editor.add_clip(source_id, "a1", start_ms=0, in_ms=0, duration_ms=3000)
            levels = {}
            for gain in (0.0, -6.0, 6.0):
                editor.set_master_gain(gain)
                path = root / f"mix{gain:+.0f}.nut"
                engine.render_project(editor.project, path, intermediate=True)
                levels[gain] = engine.analyze_loudness(path)["integrated_lufs"]
        self.assertAlmostEqual(levels[-6.0] - levels[0.0], -6.0, delta=0.3, msg=levels)
        self.assertAlmostEqual(levels[6.0] - levels[0.0], 6.0, delta=0.3, msg=levels)


class MatchLoudnessTests(CommandCase):
    def test_each_clip_gets_the_gain_that_reaches_the_target(self):
        editor, refs = basic()
        editor.set_clip_audio(refs["v1a"], gain_db=5.0)
        gains = self.run_once(editor, lambda: editor.match_loudness([refs["v1a"], refs["a1clip"]], -16.0,
                                                                    {refs["v1a"]: -23.5, refs["a1clip"]: -12.25}))
        self.assertEqual(gains, {refs["v1a"]: 7.5, refs["a1clip"]: -3.75})
        project = editor.project
        self.assertEqual((project.clip(refs["v1a"]).audio_gain_db, project.clip(refs["a1clip"]).audio_gain_db),
                         (7.5, -3.75), "Measured at 0 dB clip gain: the earlier gain does not count")
        self.assertEqual(editor.history()[0][-1], "Match loudness")
        again = editor.match_loudness([refs["v1a"]], -14.0, {refs["v1a"]: -23.5})
        self.assertEqual(again, {refs["v1a"]: 9.5}, "A new target needs no new measurement")

    def test_the_gain_is_clamped(self):
        editor, refs = basic()
        gains = self.run_once(editor, lambda: editor.match_loudness([refs["v1a"], refs["a1clip"]], -14.0,
                                                                    {refs["v1a"]: -50.0, refs["a1clip"]: 50.0}))
        self.assertEqual(gains, {refs["v1a"]: 24.0, refs["a1clip"]: -60.0})
        self.assertIs(type(editor.project.clip(refs["v1a"]).audio_gain_db), float)

    def test_refusals(self):
        editor, refs = basic()
        message = self.refused(editor, lambda: editor.match_loudness([refs["v1a"], refs["a1clip"]], -16.0,
                                                                     {refs["v1a"]: -20.0}), "was not measured")
        self.assertIn("music.mp3", message)
        self.refused(editor, lambda: editor.match_loudness([refs["a1clip"]], -16.0, {refs["a1clip"]: -999.0}),
                     "too quiet to measure")
        self.refused(editor, lambda: editor.match_loudness([refs["a1clip"]], -50.0, {refs["a1clip"]: -20.0}),
                     "between -36 and -6 LUFS")
        self.refused(editor, lambda: editor.match_loudness([refs["title"]], -16.0, {refs["title"]: -20.0}),
                     "plays no sound")
        self.refused(editor, lambda: editor.match_loudness([], -16.0, {}), "Choose the clips")
        sound = editor.unlink_audio(refs["v1a"])
        self.refused(editor, lambda: editor.match_loudness([refs["v1a"]], -16.0, {refs["v1a"]: -20.0}),
                     "plays no sound")
        self.run_once(editor, lambda: editor.match_loudness([sound], -16.0, {sound: -20.0}))

    def test_a_json_run_through_the_command_layer(self):
        editor, refs = basic()
        result = command_layer.run(editor, "audio.match_loudness",
                                   {"clip_ids": [refs["a1clip"]], "target_lufs": -14,
                                    "measured": {refs["a1clip"]: -20}})
        self.assertEqual(result, {refs["a1clip"]: 6.0})
        with self.assertRaisesRegex(command_layer.CommandError, "at least -36"):
            command_layer.run(editor, "audio.match_loudness",
                              {"clip_ids": [refs["a1clip"]], "target_lufs": -40, "measured": {}})


class LoudnessProbeTests(unittest.TestCase):
    def test_the_probe_holds_only_the_clip_at_0_db_and_changes_nothing(self):
        editor, refs = basic()
        editor.set_clip_audio(refs["a1clip"], gain_db=5.0, fade_in_ms=500)
        editor.set_volume_key(refs["a1clip"], 1000, -12.0)
        editor.set_track_state("a1", gain_db=-3.0, pan=0.5, muted=True)
        editor.set_master_gain(4.0)
        editor.move_clip(refs["a1clip"], 3000)
        before = clone_data(editor.project)
        probe = loudness_probe(editor.project, refs["a1clip"])
        self.assertEqual(editor.project, before, "The project is not changed")
        clip = probe.clip(refs["a1clip"])
        self.assertEqual([item.id for item in probe.clips], [refs["a1clip"]])
        self.assertEqual((clip.start_ms, clip.in_ms, clip.duration_ms), (0, 0, 20000))
        self.assertEqual((clip.audio_gain_db, clip.volume_keys, clip.audio_fade_in_ms), (0.0, [], 0))
        track = probe.track("a1")
        self.assertEqual((track.gain_db, track.pan, track.muted, probe.master_gain_db), (0.0, 0.0, False, 0.0))
        self.assertEqual([source.id for source in probe.sources], [refs["music"]])
        with self.assertRaisesRegex(ValueError, "plays no sound"):
            loudness_probe(editor.project, refs["title"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
    def test_measured_through_the_probe_a_matched_clip_reaches_the_target(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-match-") as folder:
            root = Path(folder)
            tone = root / "tone.wav"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=48000:duration=4", "-ac", "2", str(tone)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
            project = Project.new()
            project.width, project.height, project.fps = 64, 36, 10
            editor = Editor(project)
            source_id = editor.add_source(engine.probe_media(tone))
            clip_id = editor.add_clip(source_id, "a1", start_ms=1000, in_ms=500, duration_ms=3000)
            editor.set_clip_audio(clip_id, gain_db=7.0)
            editor.set_track_state("a1", gain_db=-9.0)
            editor.set_master_gain(3.0)

            def measure(probe, name):
                path = engine.render_project(probe, root / name, picture=False, audio_codec="wav")
                return engine.analyze_loudness(path)["integrated_lufs"]
            measured = measure(loudness_probe(editor.project, clip_id), "before.wav")
            gains = editor.match_loudness([clip_id], -16.0, {clip_id: measured})
            probe = loudness_probe(editor.project, clip_id)
            self.assertAlmostEqual(measure(probe, "zero.wav"), measured, delta=0.1,
                                   msg="The measurement does not depend on the gain the clip had")
            probe.clip(clip_id).audio_gain_db = gains[clip_id]
            self.assertAlmostEqual(measure(probe, "matched.wav"), -16.0, delta=0.3,
                                   msg="With its new gain the clip plays at the target")


if __name__ == "__main__":
    unittest.main()
