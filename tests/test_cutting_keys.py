"""Keys for cutting talks (step 16, row 10; docs/STEP16_DAILY_TOOLS.md): Q / W ripple-trim to the playhead, Delete on
a gap, Close All Gaps and Cut All Tracks. Each command is checked on real edits: what moves and by how much, linked
picture and sound staying in sync, locked and hidden tracks, protected ranges, fractional frame rates, the refusals
with their sentences, the independent validator, and one exact undo per command."""

from fractions import Fraction
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import _source, basic
from project import Editor, Project, clone_data
from project_validator import check
import rules_engine
from rules_engine import STARTER, Rule

command_catalog.install_commands()

NTSC = "30000/1001"


def frame_ms(frame: int, fps=NTSC) -> int:
    """Where a frame starts, in whole ms (half up), as the timecode fields place the playhead."""
    exact = Fraction(frame) * 1000 / Fraction(fps)
    return int(exact + Fraction(1, 2))


def talk_editor(fps=30):
    """(editor, talk, music, photo): an empty 1920x1080 sequence with a 60 s talk video (picture and sound), a
    60 s music file and a photo in the bin; tracks V1, V2, A1, A2."""
    editor = Editor(Project.new("Cutting keys"))
    editor.set_sequence_settings(width=1920, height=1080, fps=fps)
    talk = editor.add_source(_source("src-talk", "talk.mp4", "Video", 60000, True, True, 1920, 1080, 30.0))
    music = editor.add_source(_source("src-music", "music.mp3", "Audio", 60000, False, True))
    photo = editor.add_source(_source("src-photo", "photo.png", "Image", 5000, True, False, 1280, 720))
    return editor, talk, music, photo


def spans(project, track_id):
    """(start, in, duration) of the clips on a track, in timeline order."""
    return [(clip.start_ms, clip.in_ms, clip.duration_ms)
            for clip in sorted(project.clips, key=lambda clip: clip.start_ms) if clip.track_id == track_id]


def out_of_sync(project):
    """The starter rule "Picture and sound stay together": the separated sounds out of sync with their picture."""
    starter = next(item for item in STARTER if item["action"].get("check") == "linked_in_sync")
    return list(rules_engine.findings(project, [Rule.from_dict(starter)], {}))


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


class RippleTrimToPlayheadTests(CommandCase):
    def test_q_removes_from_the_cut_before_the_playhead_on_every_track(self):
        editor, refs = basic()
        later = editor.add_marker(15000, "Later")
        removed = self.run_once(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=13000))
        project = editor.project
        self.assertEqual(removed, 3000)
        self.assertEqual(spans(project, "v1"), [(0, 0, 10000), (10000, 23000, 7000)], "v1b lost its first 3 s")
        self.assertEqual(spans(project, "a1"), [(0, 0, 10000), (10000, 13000, 7000)], "The music lost the same 3 s")
        self.assertEqual(spans(project, "v2"), [(0, 0, 5000)], "The title before the cut stays")
        self.assertEqual(project.clip(refs["v1b"]).effect_offset_ms, 3000, "Its animation keeps its place")
        self.assertEqual({marker.id: marker.position_ms for marker in project.markers},
                         {refs["marker"]: 5000, later: 12000}, "A later marker moves left with the clips")
        self.assertEqual(editor.history()[0][-1], "Ripple trim to playhead")

    def test_w_removes_from_the_playhead_to_the_next_cut_of_the_targeted_tracks(self):
        editor, refs = basic()
        removed = self.run_once(editor, lambda: editor.ripple_trim_to_playhead("end", ["v1"], at_ms=4000))
        project = editor.project
        self.assertEqual(removed, 6000, "From the playhead to v1's next cut at 10 s")
        self.assertEqual(spans(project, "v1"), [(0, 0, 4000), (4000, 20000, 10000)])
        self.assertEqual(spans(project, "a1"), [(0, 0, 4000), (4000, 10000, 10000)])
        self.assertEqual(spans(project, "v2"), [(0, 0, 4000)], "The title loses its part after the playhead")
        self.assertEqual(project.markers[0].position_ms, 4000, "The marker inside the removed part moves to the cut")
        editor, _refs = basic()
        removed = self.run_once(editor, lambda: editor.ripple_trim_to_playhead("end", at_ms=4000))
        self.assertEqual(removed, 1000, "Every unlocked track: the title's end at 5 s is the next cut")
        self.assertEqual(spans(editor.project, "v1"), [(0, 0, 4000), (4000, 5000, 5000), (9000, 20000, 10000)],
                         "v1a loses 4-5 s: a cut where the second went")

    def test_linked_picture_and_sound_trim_together(self):
        editor, refs = basic()
        sound = editor.unlink_audio(refs["v1b"])
        self.assertEqual(out_of_sync(editor.project), [])
        self.run_once(editor, lambda: editor.ripple_trim_to_playhead("start", ["v1"], at_ms=13000))
        project = editor.project
        picture, separated = project.clip(refs["v1b"]), project.clip(sound)
        self.assertEqual((separated.start_ms, separated.in_ms, separated.duration_ms),
                         (picture.start_ms, picture.in_ms, picture.duration_ms), "The separated sound trims too")
        self.assertEqual((picture.start_ms, picture.in_ms, picture.duration_ms), (10000, 23000, 7000))
        self.assertEqual(out_of_sync(project), [], "Picture and sound stay in sync")

    def test_a_playhead_on_a_cut_between_clips_or_on_a_locked_track_is_refused(self):
        editor, _refs = basic()
        message = self.refused(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=10000), "on a cut")
        self.assertIn("V1", message, "The sentence names the track")
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("end", at_ms=10010), "on a cut")
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=25000), "no clip under the playhead")
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("middle", at_ms=13000), 'Side must be "start"')
        between, talk, _music, _photo = talk_editor()
        between.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        between.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=4000)
        self.refused(between, lambda: between.ripple_trim_to_playhead("start", at_ms=6000),
                     "no clip under the playhead")
        editor.set_track_state("v1", locked=True)
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("start", ["v1"], at_ms=13000),
                     "Every chosen track is locked")
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=13000), "locked track")

    def test_a_protected_range_is_never_cut(self):
        editor, refs = basic()
        editor.set_source_protected_ranges(refs["talk"], [[21000, 22000]])  # Inside v1b's first 3 s.
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=13000), "protected part of talk.mp4")
        self.run_once(editor, lambda: editor.ripple_trim_to_playhead("end", at_ms=15000))
        self.assertEqual(spans(editor.project, "v1"), [(0, 0, 10000), (10000, 20000, 5000)],
                         "The part after the playhead holds no protected range")

    def test_fractional_frame_rate_removes_whole_frames_and_keeps_sync(self):
        editor, talk, music, _photo = talk_editor(NTSC)
        first = editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=frame_ms(300))
        second = editor.add_clip(talk, "v1", start_ms=frame_ms(300), in_ms=20000,
                                 duration_ms=frame_ms(600) - frame_ms(300))
        editor.add_clip(music, "a2", start_ms=0, in_ms=0, duration_ms=frame_ms(600))
        sound = editor.unlink_audio(second)
        self.refused(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=frame_ms(300) + 1), "on a cut")
        removed = self.run_once(editor, lambda: editor.ripple_trim_to_playhead("start", at_ms=frame_ms(390)))
        self.assertEqual(removed, frame_ms(390) - frame_ms(300), "Exactly 90 frames")
        project = editor.project
        self.assertEqual(project.clip(first).end_ms, frame_ms(300))
        self.assertEqual((project.clip(second).start_ms, project.clip(sound).start_ms), (frame_ms(300),) * 2)
        self.assertEqual(project.clip(second).in_ms, 20000 + removed)
        self.assertEqual(out_of_sync(project), [])

    def test_the_command_layer_checks_json_arguments(self):
        editor, _refs = basic()
        removed = command_layer.run(editor, "timeline.ripple_trim_to_playhead", {"side": "end", "at_ms": 13000})
        self.assertEqual(removed, 7000)
        with self.assertRaisesRegex(command_layer.CommandError, "must be one of start, end"):
            command_layer.run(editor, "timeline.ripple_trim_to_playhead", {"side": "both", "at_ms": 3000})
        with self.assertRaisesRegex(command_layer.CommandError, "'at_ms' is required"):
            command_layer.run(editor, "timeline.ripple_trim_to_playhead", {"side": "start"})


class RemoveGapTests(CommandCase):
    def test_delete_on_a_gap_moves_the_later_clips_of_that_track_left(self):
        editor, refs = basic()
        first = editor.add_clip(refs["photo"], "v2", start_ms=8000, duration_ms=3000)
        second = editor.add_clip(refs["photo"], "v2", start_ms=12000, duration_ms=2000)
        removed = self.run_once(editor, lambda: editor.remove_gap(6000, "v2"))
        project = editor.project
        self.assertEqual(removed, 3000)
        self.assertEqual((project.clip(first).start_ms, project.clip(second).start_ms), (5000, 9000))
        self.assertEqual(spans(project, "v1"), [(0, 0, 10000), (10000, 20000, 10000)], "Other tracks stay")
        self.assertEqual(spans(project, "a1"), [(0, 0, 20000)])
        self.assertEqual(project.markers[0].position_ms, 5000, "Markers stay")

    def test_the_space_before_the_first_clip_is_a_gap_too(self):
        editor, refs = basic()
        late = editor.add_clip(refs["music"], "a2", start_ms=4000, in_ms=0, duration_ms=3000)
        self.assertEqual(self.run_once(editor, lambda: editor.remove_gap(1000, "a2")), 4000)
        self.assertEqual(editor.project.clip(late).start_ms, 0)

    def test_a_clip_the_end_of_a_track_or_a_locked_track_is_refused(self):
        editor, refs = basic()
        self.refused(editor, lambda: editor.remove_gap(3000, "v2"), "There is a clip on V2 at that time")
        self.refused(editor, lambda: editor.remove_gap(9000, "v2"), "Nothing comes after this empty space on V2")
        editor.add_clip(refs["photo"], "v2", start_ms=8000, duration_ms=3000)
        editor.set_track_state("v2", locked=True)
        self.refused(editor, lambda: editor.remove_gap(6000, "v2"), "locked")

    def test_linked_sound_moves_with_its_picture_when_its_track_has_the_same_gap(self):
        editor, talk, music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        picture = editor.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=5000)
        sound = editor.unlink_audio(picture)
        self.assertEqual(editor.project.clip(sound).track_id, "a1")
        sting = editor.add_clip(music, "a1", start_ms=20000, in_ms=0, duration_ms=2000)
        bed = editor.add_clip(music, "a2", start_ms=0, in_ms=0, duration_ms=30000)
        self.assertEqual(self.run_once(editor, lambda: editor.remove_gap(6000, "v1")), 3000)
        project = editor.project
        self.assertEqual((project.clip(picture).start_ms, project.clip(sound).start_ms), (5000, 5000))
        self.assertEqual(project.clip(sting).start_ms, 17000, "The same gap goes on the sound's track")
        self.assertEqual(project.clip(bed).start_ms, 0, "An unlinked track stays")
        self.assertEqual(out_of_sync(project), [])

    def test_a_gap_whose_removal_would_put_linked_clips_out_of_sync_is_refused(self):
        editor, talk, music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        picture = editor.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=5000)
        editor.unlink_audio(picture)
        editor.add_clip(music, "a1", start_ms=4000, in_ms=0, duration_ms=3000)  # Fills the sound track's gap.
        self.refused(editor, lambda: editor.remove_gap(6000, "v1"),
                     "would put linked picture and sound out of sync: their other track A1 has no gap there")
        editor, talk, _music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        picture = editor.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=5000)
        editor.unlink_audio(picture)
        editor.set_track_state("a1", locked=True)
        self.refused(editor, lambda: editor.remove_gap(6000, "v1"), "their other track A1 is locked")

    def test_a_picture_with_its_own_sound_needs_no_partner(self):
        editor, talk, _music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        picture = editor.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=5000)
        other = editor.add_clip(talk, "a1", start_ms=4000, in_ms=8000, duration_ms=9000)  # Same media, not linked.
        self.run_once(editor, lambda: editor.remove_gap(6000, "v1"))
        self.assertEqual((editor.project.clip(picture).start_ms, editor.project.clip(other).start_ms), (5000, 4000))


class CloseGapsTests(CommandCase):
    def test_every_gap_across_the_unlocked_tracks_goes_in_one_step(self):
        editor, talk, music, photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=2000, in_ms=0, duration_ms=3000)
        editor.add_clip(talk, "v1", start_ms=7000, in_ms=10000, duration_ms=2000)
        editor.add_clip(music, "a1", start_ms=7000, in_ms=0, duration_ms=1000)
        editor.add_clip(photo, "v2", start_ms=10000, duration_ms=2000)
        editor.add_marker(11000, "On the photo")
        self.assertEqual(self.run_once(editor, editor.close_gaps), 2000 + 2000 + 1000)
        project = editor.project
        self.assertEqual(spans(project, "v1"), [(0, 0, 3000), (3000, 10000, 2000)])
        self.assertEqual(spans(project, "a1"), [(3000, 0, 1000)])
        self.assertEqual(spans(project, "v2"), [(5000, 0, 2000)])
        self.assertEqual(project.markers[0].position_ms, 6000)
        self.assertEqual(editor.history()[0][-1], "Close gaps")

    def test_no_gap_changes_nothing(self):
        editor, _refs = basic()
        before = clone_data(editor.project)
        self.assertEqual(editor.close_gaps(), 0)
        self.assertEqual(editor.project, before)
        self.assertFalse(editor.can_undo, "No undo step for nothing")

    def test_chosen_tracks_set_the_gaps_and_the_other_tracks_lose_the_same_stretch(self):
        editor, talk, music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
        editor.add_clip(talk, "v1", start_ms=15000, in_ms=20000, duration_ms=10000)
        editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=30000)
        self.assertEqual(editor.close_gaps(), 0, "The music fills the gap: no timeline-wide gap")
        self.assertEqual(self.run_once(editor, lambda: editor.close_gaps(["v1"])), 5000)
        self.assertEqual(spans(editor.project, "v1"), [(0, 0, 10000), (10000, 20000, 10000)])
        self.assertEqual(spans(editor.project, "a1"), [(0, 0, 10000), (10000, 15000, 15000)])

    def test_locked_tracks_and_protected_ranges_refuse(self):
        editor, talk, music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        editor.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=5000)
        editor.add_clip(music, "a1", start_ms=10000, in_ms=0, duration_ms=3000)
        editor.set_track_state("a1", locked=True)
        self.refused(editor, editor.close_gaps, "locked track")
        editor, talk, _music, _photo = talk_editor()
        editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=5000)
        editor.add_clip(talk, "v1", start_ms=8000, in_ms=8000, duration_ms=5000)
        editor.add_clip(talk, "v2", start_ms=0, in_ms=30000, duration_ms=13000)
        editor.set_source_protected_ranges(talk, [[35500, 36500]])  # V2 shows it between 5.5 and 6.5 s.
        self.refused(editor, lambda: editor.close_gaps(["v1"]), "protected part of talk.mp4")


class CutAllTests(CommandCase):
    def test_every_clip_under_the_playhead_is_split(self):
        editor, refs = basic()
        pieces = self.run_once(editor, lambda: editor.cut_all(3000))
        project = editor.project
        self.assertEqual(len(pieces), 3)
        self.assertEqual(spans(project, "v1"), [(0, 0, 3000), (3000, 3000, 7000), (10000, 20000, 10000)])
        self.assertEqual(spans(project, "a1"), [(0, 0, 3000), (3000, 3000, 17000)])
        self.assertEqual(spans(project, "v2"), [(0, 0, 3000), (3000, 3000, 2000)])
        self.assertEqual({project.clip(piece).start_ms for piece in pieces}, {3000}, "It returns the new pieces")
        right = next(project.clip(piece) for piece in pieces if project.clip(piece).track_id == "v1")
        self.assertEqual([effect.kind for effect in right.effects], ["color"], "The piece keeps the clip's look")
        self.assertEqual(right.effect_offset_ms, 3000)
        self.assertEqual(editor.history()[0][-1], "Cut all")

    def test_locked_and_hidden_tracks_are_skipped(self):
        editor, refs = basic()
        editor.set_track_state("a1", locked=True)
        editor.set_track_state("v2", hidden=True)
        pieces = self.run_once(editor, lambda: editor.cut_all(3000))
        self.assertEqual([editor.project.clip(piece).track_id for piece in pieces], ["v1"])
        self.assertEqual(spans(editor.project, "a1"), [(0, 0, 20000)])
        self.assertEqual(spans(editor.project, "v2"), [(0, 0, 5000)])
        editor.set_track_state("v1", locked=True)
        self.refused(editor, lambda: editor.cut_all(13000), "no clip under the playhead on an unlocked, visible track")

    def test_a_playhead_on_a_cut_or_in_a_gap(self):
        editor, refs = basic()
        pieces = self.run_once(editor, lambda: editor.cut_all(10005))
        self.assertEqual([editor.project.clip(piece).track_id for piece in pieces], ["a1"],
                         "V1 is already cut on that frame: no sliver is made")
        self.assertEqual(spans(editor.project, "v1"), [(0, 0, 10000), (10000, 20000, 10000)])
        self.refused(editor, lambda: editor.cut_all(25000), "no clip under the playhead")

    def test_protected_ranges_are_never_cut(self):
        editor, refs = basic()
        editor.set_source_protected_ranges(refs["talk"], [[2000, 4000]])
        pieces = self.run_once(editor, lambda: editor.cut_all(3000))
        self.assertEqual(sorted(editor.project.clip(piece).track_id for piece in pieces), ["a1", "v2"])
        self.assertEqual(spans(editor.project, "v1")[0], (0, 0, 10000), "The recitation stays whole")
        alone, talk, _music, _photo = talk_editor()
        alone.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=10000)
        alone.set_source_protected_ranges(talk, [[2000, 4000]])
        self.refused(alone, lambda: alone.cut_all(3000), "protected part of the media")

    def test_fractional_frame_rate(self):
        editor, talk, music, _photo = talk_editor(NTSC)
        clip = editor.add_clip(talk, "v1", start_ms=frame_ms(30), in_ms=5000, duration_ms=frame_ms(300))
        editor.add_clip(music, "a1", start_ms=0, in_ms=0, duration_ms=frame_ms(400))
        at = frame_ms(131)  # 4370.7 ms -> 4371
        pieces = self.run_once(editor, lambda: editor.cut_all(at))
        project = editor.project
        right = next(project.clip(piece) for piece in pieces if project.clip(piece).track_id == "v1")
        self.assertEqual(project.clip(clip).end_ms, at)
        self.assertEqual((right.start_ms, right.in_ms), (at, 5000 + at - frame_ms(30)))
        self.assertEqual(right.end_ms, frame_ms(30) + frame_ms(300), "The pieces end where the clip ended")


class CatalogTests(unittest.TestCase):
    def test_the_four_commands_are_registered_with_examples_for_cutting_goals(self):
        for command_id in ("timeline.ripple_trim_to_playhead", "timeline.remove_gap", "timeline.close_gaps",
                           "timeline.cut_all"):
            with self.subTest(command=command_id):
                spec = command_layer.get(command_id)
                self.assertIn("cutting", spec.goals)
                self.assertTrue(spec.reversible)
                self.assertEqual(spec.example["fixture"], "basic")
                self.assertEqual(spec.example["expect"], "change")


if __name__ == "__main__":
    unittest.main()
