"""Script and multi-take assembly (script_assembly.py): the script's lines; takes found through whisper-like errors,
Urdu spelling variants and fillers; a clean take ranked above a restart, an unsteady level and clipping; a line
nobody said has no take; word times from line cues; takes never cut into the words beside them or a protected
range; the recordings of a project; the command script.assemble (clips added after the last one, one undo, refusals)
and assemble() as one undo step that replaces an earlier assembly. No files, no network."""

import unittest

import command_catalog
import command_layer
from command_fixtures import basic, _source
from project import Editor, Project, clone_data
import script_assembly as sa
from script_assembly import Line, Recording

command_catalog.install_commands()

LINE = "The message of today is patience."


def words(text, start, step=300, gap=50):
    """Word cues of ``text`` spoken from ``start`` ms, one word every ``step`` + ``gap`` ms."""
    out, cursor = [], start
    for token in text.split():
        out.append((cursor, cursor + step, token))
        cursor += step + gap
    return out


def talk_words():
    """A recording with the line said five ways and another line once."""
    talk = words("okay let us start", 0)
    talk += words("the massage of today is patients", 3000)       # whisper misheard two words
    talk += words("the the message of today is patience", 8000)   # a restart
    talk += words("um the message of today is patience", 13000)   # a filler before it
    talk += words("the message of today is patience", 20000)      # clean, after a pause
    talk += words("hold on to it", 25000)
    return talk


def recording(words_list=None, **extra) -> Recording:
    return Recording("src-talk", "talk.mp4", "", 40000, words_list or talk_words(), **extra)


class ScriptTests(unittest.TestCase):
    def test_one_line_per_line_without_blank_lines(self):
        self.assertEqual(sa.parse_script("First line.\n  Second line  \n\n"), ["First line.", "Second line"])

    def test_one_line_per_paragraph_with_blank_lines_and_numbering_removed(self):
        text = "1. The message of\ntoday is patience.\n\n2) Hold on\nto it.\n\n\n3: Last."
        self.assertEqual(sa.parse_script(text), ["The message of today is patience.", "Hold on to it.", "Last."])

    def test_an_empty_script_has_no_lines(self):
        self.assertEqual(sa.parse_script("  \n\n"), [])


class MatchingTests(unittest.TestCase):
    def test_whisper_like_errors_still_find_the_line(self):
        takes, note = sa.find_takes(LINE, [recording(words("the massage of today is patients", 3000))])
        self.assertEqual(len(takes), 1)
        self.assertEqual(note, "")
        self.assertGreaterEqual(takes[0].match, 0.85)
        self.assertEqual(takes[0].text, "the massage of today is patients")
        self.assertIn("some words differ", takes[0].why)

    def test_the_takes_are_found_and_the_clean_one_ranks_first(self):
        takes, note = sa.find_takes(LINE, [recording()])
        self.assertEqual(note, "")
        self.assertEqual(len(takes), 4, [take.text for take in takes])
        self.assertEqual(takes[0].in_ms, 19850)
        self.assertEqual(takes[0].flags, [])
        self.assertIn("No filler or restart.", takes[0].why)
        self.assertEqual(sorted(takes[0].score >= take.score for take in takes), [True] * 4)

    def test_a_restart_ranks_below_the_clean_take_and_says_so(self):
        takes, _note = sa.find_takes(LINE, [recording()])
        restart = next(take for take in takes if "restart before" in take.flags)
        self.assertLess(restart.score, takes[0].score)
        self.assertIn('A restart just before it ("the")', restart.why)
        self.assertEqual(restart.text, "the message of today is patience")
        self.assertGreaterEqual(restart.in_ms, 8325, "The take starts after the stutter")

    def test_a_restart_inside_the_take_is_named(self):
        takes, _note = sa.find_takes("Today we will start now",
                                     [recording(words("today we will we will start now", 0))])
        self.assertEqual(takes[0].flags, ["restart", "extra words"])
        self.assertIn('A restart inside: "we will". 2 extra words not in the script.', takes[0].why)

    def test_a_filler_before_the_take_is_named_and_costs(self):
        takes, _note = sa.find_takes(LINE, [recording()])
        filler = next(take for take in takes if "filler before" in take.flags)
        self.assertIn('A filler just before it ("um")', filler.why)
        self.assertLess(filler.score, takes[0].score)

    def test_a_line_nobody_said_has_no_take(self):
        takes, note = sa.find_takes("Nobody said this sentence at all", [recording()])
        self.assertEqual(takes, [])
        self.assertEqual(note, "No recording says this line.")
        takes, note = sa.find_takes("hold on to it tightly forever", [recording()])
        self.assertEqual(takes, [])
        self.assertTrue(note.startswith("No recording says this line. The closest is "), note)
        self.assertIn("too different to use", note)

    def test_urdu_spelling_variants_match(self):
        said = words("آج كا پيغام صبر هے", 0)  # Arabic kaf, yeh and heh for the Urdu letters.
        takes, _note = sa.find_takes("آج کا پیغام صبر ہے", [recording(said)])
        self.assertEqual(len(takes), 1)
        self.assertEqual(takes[0].match, 1.0)

    def test_fillers_in_the_transcript_do_not_break_the_match(self):
        takes, _note = sa.find_takes(LINE, [recording(words("the message um of today is patience", 0))])
        self.assertEqual(len(takes), 1)
        self.assertEqual(takes[0].flags, ["filler"])
        self.assertIn('A filler inside: "um".', takes[0].why)

    def test_a_steadier_level_and_no_clipping_rank_higher(self):
        talk = words("the message of today is patience", 1000) + words("the message of today is patience", 6000) \
            + words("the message of today is patience", 11000)
        levels = [-20.0] * 400
        for index in range(120, 170):   # 6 - 8.5 s: louder and softer parts
            levels[index] = -8.0 if index % 2 else -30.0
        for index in range(220, 260):   # 11 - 13 s: clipping
            levels[index] = 0.0
        takes, _note = sa.find_takes(LINE, [recording(talk, levels=levels)])
        self.assertEqual([take.in_ms for take in takes], [850, 5850, 10850])
        self.assertIn("Steady level.", takes[0].why)
        self.assertIn("The level changes by", takes[1].why)
        self.assertEqual(takes[2].flags, ["clipping"])
        self.assertIn("The sound clips", takes[2].why)

    def test_a_shorter_pause_before_the_first_word_ranks_higher_all_else_equal(self):
        talk = words("ready", 0) + words("the message of today is patience", 4000) + words("ready", 8000) \
            + words("the message of today is patience", 8700)
        takes, _note = sa.find_takes(LINE, [recording(talk)])
        self.assertEqual(takes[0].word_start_ms, 8700)
        self.assertIn("Starts 0.4 s after the words before it.", takes[0].why)
        self.assertIn("Starts 3.7 s after the words before it.", takes[1].why)

    def test_a_voice_before_the_first_word_is_an_unwritten_um(self):
        talk = words("ready", 0) + words("the message of today is patience", 4000)
        runs = [(0, 300), (3200, 6000)]  # A voice from 3.2 s, the first word at 4.0 s.
        takes, _note = sa.find_takes(LINE, [recording(talk, speech_runs=runs)])
        self.assertIn("voice before", takes[0].flags)
        self.assertIn("whisper did not write", takes[0].why)

    def test_the_take_keeps_a_handle_but_never_the_words_beside_it(self):
        talk = words("ready", 0) + words("the message of today is patience", 400) + words("next", 2600)
        takes, _note = sa.find_takes(LINE, [recording(talk)])
        take = takes[0]
        self.assertEqual((take.word_start_ms, take.word_end_ms), (400, 2450))
        self.assertEqual(take.in_ms, 350, "Half way to the word before (closer than the handle)")
        self.assertEqual(take.out_ms, 2525, "Half way to the word after")
        alone = sa.find_takes(LINE, [recording(words("the message of today is patience", 1000))])[0][0]
        self.assertEqual((alone.in_ms, alone.out_ms), (1000 - sa.HANDLE_MS, 3050 + sa.HANDLE_MS))

    def test_a_take_with_part_of_a_protected_range_is_left_out(self):
        takes, note = sa.find_takes(LINE, [recording(words("the message of today is patience", 1000),
                                                     protected=[(2500, 6000)])])
        self.assertEqual(takes, [])
        self.assertIn("1 take left out: it would show only part of a protected range.", note)
        whole = sa.find_takes(LINE, [recording(words("the message of today is patience", 1000),
                                               protected=[(1500, 2000)])])[0]
        self.assertEqual(len(whole), 1, "A protected range inside the take, whole, is fine")

    def test_words_from_line_cues_share_the_lines_time(self):
        spread = sa.words_from_cues([[1000, 2000, "the message"], [2000, 2600, "of today"]])
        self.assertEqual(spread, [(1000, 1333, "the"), (1333, 2000, "message"), (2000, 2200, "of"),
                                  (2200, 2600, "today")])

    def test_plan_gives_every_line_its_takes_and_note(self):
        lines = sa.plan([LINE, "Hold on to it.", "Nothing like this"], [recording()])
        self.assertEqual([(line.number, len(line.takes), line.chosen) for line in lines],
                         [(1, 4, 0), (2, 1, 0), (3, 0, 0)])
        self.assertIsNone(lines[2].take)
        self.assertEqual(lines[2].note, "No recording says this line.")
        self.assertEqual(lines[1].take.text, "hold on to it")

    def test_many_takes_keep_only_the_best_five(self):
        talk = []
        for number in range(8):
            talk += words("the message of today is patience", number * 3000)
        takes, _note = sa.find_takes(LINE, [recording(talk)])
        self.assertEqual(len(takes), sa.MAX_TAKES)


class RecordingsOfTests(unittest.TestCase):
    def test_the_recordings_with_a_transcript_and_the_ones_without(self):
        editor = Editor(Project.new("Takes"))
        timed = _source("src-a", "a.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)
        timed.transcript = [[0, 2000, "the message of today"]]
        timed.transcript_words = [[0, 500, "the"], [500, 1200, "message"], [1200, 1600, "of"], [1600, 2000, "today"]]
        timed.protected_ranges = [[10000, 12000]]
        lined = _source("src-b", "b.wav", "Audio", 60000, False, True)
        lined.transcript = [[0, 2000, "hold on to it"]]
        silent = _source("src-c", "c.mp4", "Video", 60000, True, True, 1920, 1080, 30.0)
        photo = _source("src-d", "d.png", "Image", 5000, True, False, 1280, 720)
        for source in (timed, lined, silent, photo):
            editor.add_source(source)
        found, missing = sa.recordings_of(editor.project)
        self.assertEqual([(item.source_id, item.has_video, item.protected) for item in found],
                         [("src-a", True, [(10000, 12000)]), ("src-b", False, [])])
        self.assertEqual(found[0].words[1], (500, 1200, "message"))
        self.assertEqual([word for _s, _e, word in found[1].words], ["hold", "on", "to", "it"])
        self.assertEqual(missing, [("src-c", "c.mp4")])
        only, missing = sa.recordings_of(editor.project, ["src-b", "src-c"])
        self.assertEqual([item.source_id for item in only], ["src-b"])
        self.assertEqual(missing, [("src-c", "c.mp4")])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()
        self.talk = self.refs["talk"]

    def test_takes_go_after_the_last_clip_in_order_with_the_gap_as_one_undo(self):
        before = clone_data(self.editor.project)
        ids = self.editor.assemble_from_script([[self.talk, 1000, 4000, "1. Welcome"], [self.talk, 30000, 33000]],
                                               gap_ms=250)
        clips = [self.editor.project.clip(clip_id) for clip_id in ids]
        self.assertEqual([(clip.track_id, clip.start_ms, clip.in_ms, clip.duration_ms, clip.label) for clip in clips],
                         [("v1", 20000, 1000, 3000, "1. Welcome"), ("v1", 23250, 30000, 3000, "")])
        self.assertEqual(len(self.editor.project.clips), len(before.clips) + 2)
        self.assertEqual(self.editor.command_history[-1].id, "script.assemble")
        self.editor.undo()
        self.assertEqual(self.editor.project, before)

    def test_sound_only_media_goes_on_an_audio_track_and_video_on_a_video_track(self):
        ids = self.editor.assemble_from_script([[self.refs["music"], 0, 2000], [self.talk, 0, 1000]], start_ms=40000)
        clips = [self.editor.project.clip(clip_id) for clip_id in ids]
        self.assertEqual([(clip.track_id, clip.start_ms) for clip in clips], [("a1", 40000), ("v1", 42000)])

    def test_a_chosen_track_is_used_and_the_wrong_kind_is_refused(self):
        ids = self.editor.assemble_from_script([[self.talk, 0, 1000]], track_id="v2", start_ms=50000)
        self.assertEqual(self.editor.project.clip(ids[0]).track_id, "v2")
        with self.assertRaisesRegex(ValueError, "Sound-only media goes on an Audio track"):
            self.editor.assemble_from_script([[self.refs["music"], 0, 1000]], track_id="v2")
        with self.assertRaisesRegex(ValueError, "Video goes on a Video track"):
            self.editor.assemble_from_script([[self.talk, 0, 1000]], track_id="a1")

    def test_a_start_over_a_clip_is_refused_and_nothing_is_cut(self):
        before = clone_data(self.editor.project)
        words = "A clip already sits at 0 s on that track; the takes need 9.5 to 10.5 s"
        with self.assertRaisesRegex(ValueError, words):
            self.editor.assemble_from_script([[self.talk, 0, 1000]], start_ms=9500)
        self.assertEqual(self.editor.project, before)
        self.assertFalse(self.editor.can_undo)

    def test_a_take_with_part_of_a_protected_range_is_refused(self):
        self.editor.set_source_protected_ranges(self.talk, [[2000, 4000]])
        with self.assertRaisesRegex(ValueError, "shows only part of a protected range of talk.mp4"):
            self.editor.assemble_from_script([[self.talk, 1000, 3000]])
        ids = self.editor.assemble_from_script([[self.talk, 1000, 5000]])
        self.assertEqual(len(ids), 1, "The whole protected range inside a take is fine")

    def test_bad_takes_and_values_are_refused_in_plain_words(self):
        for takes, words in (([], "Give 1 to 500 takes"), ([[self.talk, 1000]], "Each take is"),
                             ([[self.talk, "1", 2000]], "whole number"), ([[self.talk, 3000, 2000]], "ends after"),
                             ([[self.talk, 1000, 70000]], "past the end"),
                             ([[self.refs["photo"], 0, 1000]], "not a recording"),
                             ([[self.talk, 0, 1000, 7]], "label is text")):
            with self.subTest(takes=takes), self.assertRaisesRegex(ValueError, words):
                self.editor.assemble_from_script(takes)
        with self.assertRaisesRegex(ValueError, "The gap is a whole number"):
            self.editor.assemble_from_script([[self.talk, 0, 1000]], gap_ms=-1)
        with self.assertRaisesRegex(ValueError, "start_ms is a whole number"):
            self.editor.assemble_from_script([[self.talk, 0, 1000]], start_ms=-5)

    def test_the_catalog_entry_runs_as_a_plan_step_and_is_offered_for_clean_talk(self):
        import auto_plan
        spec = command_layer.get("script.assemble")
        self.assertEqual(spec.method, "assemble_from_script")
        self.assertIn("script.assemble", [item.id for item in auto_plan.commands_for("clean_talk")])
        ids = command_layer.run(self.editor, "script.assemble",
                                {"takes": [[self.talk, 1000, 2000]], "gap_ms": 0}, source_name="plan")
        self.assertEqual(len(ids), 1)
        preview = command_layer.dry_run(self.editor, "script.assemble", {"takes": [[self.talk, 5000, 6000]]})
        self.assertTrue(preview["ok"], preview)


class AssembleTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()
        self.talk = self.refs["talk"]
        def take(in_ms, out_ms, text, match, score):
            return sa.Take(self.talk, "talk.mp4", in_ms, out_ms, in_ms + 150, out_ms - 150, text, match, score, "ok")
        self.lines = [Line(1, LINE, [take(1000, 4000, "the message", 1.0, 0.9),
                                     take(30000, 33000, "the message", 0.9, 0.8)]),
                      Line(2, "Nothing", []),
                      Line(3, "Hold on to it.", [take(40000, 42000, "hold on", 1.0, 0.9)])]

    def test_the_chosen_takes_are_one_undo_step_with_the_label(self):
        before = clone_data(self.editor.project)
        result = sa.assemble(self.editor, self.lines, gap_ms=100)
        self.assertEqual((result["placed"], result["skipped"], result["start_ms"]), (2, [2], 20000))
        clips = [self.editor.project.clip(clip_id) for clip_id in result["clip_ids"]]
        self.assertEqual([(clip.start_ms, clip.in_ms, clip.label) for clip in clips],
                         [(20000, 1000, "1. The message of today is patience."), (23100, 40000, "3. Hold on to it.")])
        labels, index = self.editor.history()
        self.assertEqual(labels[index], sa.LABEL)
        self.editor.undo()
        self.assertEqual(self.editor.project, before)

    def test_assembling_again_replaces_the_earlier_clips_in_one_step(self):
        first = sa.assemble(self.editor, self.lines, gap_ms=100)
        count = len(self.editor.project.clips)
        self.lines[0].chosen = 1
        again = sa.assemble(self.editor, self.lines, gap_ms=100, start_ms=first["start_ms"], replace=first["clip_ids"])
        self.assertEqual(len(self.editor.project.clips), count, "The old clips went, the new ones came")
        ids = {clip.id for clip in self.editor.project.clips}
        self.assertFalse(set(first["clip_ids"]) & ids)
        self.assertEqual(self.editor.project.clip(again["clip_ids"][0]).in_ms, 30000)
        self.assertEqual(again["start_ms"], first["start_ms"])
        labels, index = self.editor.history()
        self.assertEqual(labels[index - 1:index + 1], [sa.LABEL, sa.LABEL])
        self.editor.undo()
        self.assertTrue(set(first["clip_ids"]) <= {clip.id for clip in self.editor.project.clips},
                        "One undo brings the earlier clips back")

    def test_a_failure_undoes_everything_and_leaves_nothing_on_redo(self):
        first = sa.assemble(self.editor, self.lines, gap_ms=100)
        before = clone_data(self.editor.project)
        depth = len(self.editor._undo)
        self.editor.set_source_protected_ranges(self.talk, [[31000, 35000]])
        after_protect = clone_data(self.editor.project)
        self.lines[0].chosen = 1  # Shows part of the protected range: refused after the old clips went.
        with self.assertRaisesRegex(ValueError, "protected"):
            sa.assemble(self.editor, self.lines, gap_ms=100, start_ms=first["start_ms"], replace=first["clip_ids"])
        self.assertEqual(self.editor.project, after_protect)
        self.assertEqual(len(self.editor._undo), depth + 1)
        self.assertFalse(self.editor.can_redo)
        self.assertNotEqual(before, after_protect)

    def test_no_take_at_all_is_refused_and_a_group_is_refused(self):
        with self.assertRaisesRegex(ValueError, "No line has a take"):
            sa.assemble(self.editor, [Line(1, "x", [])])
        with command_layer.group(self.editor, "Other"):
            with self.assertRaisesRegex(ValueError, "inside another undo group"):
                sa.assemble(self.editor, self.lines)

    def test_where_a_take_plays_on_the_timeline(self):
        take = self.lines[0].takes[0]
        self.assertEqual(sa.timeline_position(self.editor.project, take), 1150, "v1a shows source 0-10 s at 0")
        result = sa.assemble(self.editor, self.lines)
        self.assertEqual(sa.timeline_position(self.editor.project, take, result["clip_ids"]), 20150)
        far = sa.Take(self.talk, "talk.mp4", 50000, 51000, 50100, 50900, "x", 1.0, 1.0, "")
        self.assertIsNone(sa.timeline_position(self.editor.project, far))


if __name__ == "__main__":
    unittest.main()
