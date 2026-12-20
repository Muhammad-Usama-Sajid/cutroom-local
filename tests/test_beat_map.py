"""Every planned animation gets its place, and something new comes every few seconds (stage 3.3 / 3.7 of
PLAN_FINISHED_PRODUCT.md).

Proof run 2 (2 Dec 2026, the owner's mark 4/10: "animations not accurate, no motion graphics applied"): the designs
asked for 5 animations in a 50 s talk and the videos got 0-2. The losses:
- a caption line often starts in the pause before its words, the fast pace cuts that pause, and the animation on
  that line was dropped ("had no place or ready piece");
- the story animation covers its beats, and a graphic under a beat was dropped AFTER compiling ("left out: the
  story animation covers this moment") - the beats are known while compiling;
- "Kept clean (no room in the budget ...)" was written in every planned edit, although a planned edit never places
  those moments - a false note.
The owner (18 Nov): "an animation should come every 2nd-3rd second"; (20 Nov) "a graphic only where the words call
for it": the beat map gives a stretch of over 4 s with nothing new one ready piece for the words said there.
"""
import os
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import edit_design  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from project import Editor, Project, Source  # noqa: E402
from tests.test_edit_brain import TALK, talk_project  # noqa: E402

WORDS = "talking head short with motion graphics"
ANIMATIONS = [{"at": "0:04", "kind": "number", "words": "He was ill for eighteen years."},
              {"at": "0:08", "kind": "contrast", "words": "But he never complained."}]
FILLERS = ("title", "closing_line", "lower_third")


def spoken_project(lines=TALK, lead_ms=600):
    """A 60 s vertical talk like talk_project, each line's words said one by one and beginning ``lead_ms`` after
    the caption line starts (a caption line that starts in the pause before its words)."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    cues, words, at = [], [], 0
    for text in lines:
        if text:
            cues.append([at, at + 3500, text])
            parts = text.split()
            step = (3500 - lead_ms) // len(parts)
            for index, word in enumerate(parts):
                words.append([at + lead_ms + index * step, at + lead_ms + (index + 1) * step - 20, word])
        at += 4000
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 60000, True, True, 1080, 1920, 30.0,
                    transcript=cues, transcript_words=words, protected_ranges=[])
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=60000)
    return editor


def compiled(editor, animations=ANIMATIONS, *, graphics="heavy", story=None, stock=(), words=WORDS):
    brief = edit_brief.build_brief(editor.project, parse_instruction(words))
    playbook = edit_compile.load_playbook(brief.style)
    design = edit_design.Design("A talk.", brief.style, graphics, animations=[dict(item) for item in animations],
                                story=dict(story or {}))
    return edit_compile.compile_plan(editor.project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                     design=design, stock=list(stock))


def beat_slots(made) -> list:
    return [slot for slot in made.slots if slot.reason == "the beat map: what is said there"]


def overlaps(slot, low, high) -> bool:
    return slot.start_ms < high and low < slot.end_ms


class PlannedPlaceTests(unittest.TestCase):
    def test_an_animation_whose_line_starts_in_a_cut_pause_is_placed_where_its_words_begin(self):
        # IMG_7188: three of five planned animations were lost so (their line's start was cut by the fast pace).
        made = compiled(spoken_project())
        planned = [slot for slot in made.slots if slot.reason.startswith("the plan:")]
        self.assertEqual(len(planned), 2, (made.notes, [(slot.move, slot.start_ms) for slot in made.slots]))
        self.assertFalse(any("had no place" in note for note in made.notes), made.notes)
        first_word = edit_compile.remap(4600, made.removed, 0)  # "He" of "He was ill for eighteen years."
        self.assertGreaterEqual(planned[0].start_ms, first_word, "never before its words begin")
        self.assertLessEqual(planned[0].start_ms, first_word + 400)

    def test_an_animation_comes_on_its_own_words_not_at_the_start_of_its_line(self):
        # Proof run 7 (4 Dec 2026): the 30-day grid came at the start of its long line, 2.6 s before he said
        # "dedicate next 30 days"; the review spent a round moving it.
        made = compiled(spoken_project(), [{"at": "0:04", "kind": "number", "words": "eighteen years"}])
        planned = [slot for slot in made.slots if slot.reason.startswith("the plan:")]
        self.assertEqual(len(planned), 1, made.notes)
        step = (3500 - 600) // 6
        said = edit_compile.remap(4000 + 600 + 4 * step, made.removed, 0)  # "eighteen", the line's 5th word
        self.assertGreaterEqual(planned[0].start_ms, said, "never before its own words")
        self.assertLessEqual(planned[0].start_ms, said + 400)
        # A short first word alone is no proof: "the" may be said anywhere in the line.
        line = (0, 3500, "x")
        words = [(100, 200, "The"), (300, 400, "real"), (900, 1000, "the"), (1100, 1200, "secret")]
        self.assertEqual(edit_compile.said_at("the secret", line, words, []), 900)
        self.assertIsNone(edit_compile.said_at("the answer", line, words, []))
        self.assertEqual(edit_compile.said_at("secret plan", line, words, []), 1100)

    def test_a_designed_edit_never_ends_on_the_bank_s_closing_line(self):
        # Proof run 7 (4 Dec 2026, an Islamic talk): "Share it with your family" came while he said "be sure to
        # follow me"; the self-check and the review both had to remove it. The editor plans the end.
        editor = spoken_project()
        brief = edit_brief.build_brief(editor.project, parse_instruction(WORDS))
        playbook = edit_compile.load_playbook(brief.style)
        choices = edit_compile.default_choices(brief, playbook)
        self.assertTrue(choices.closing, "the style's phrase bank has a closing line")
        design = edit_design.Design("A talk.", brief.style, "light", animations=[])
        for islamic in (True, False):
            made = edit_compile.compile_plan(editor.project, brief, playbook, choices, design=design,
                                             islamic=islamic)
            self.assertNotIn("closing_line", [slot.move for slot in made.slots], islamic)
        own = edit_compile.compile_plan(editor.project, brief, playbook, choices, islamic=True)
        self.assertIn("closing_line", [slot.move for slot in own.slots], "Cutroom's own edit, no design: as before")

    def test_an_animation_timed_in_the_pause_before_a_line_goes_on_that_line(self):
        # IMG_7188's 0:28: its time fell in a cut pause between two caption lines; it was lost.
        made = compiled(talk_project(protected=None), [{"at": "0:03.8", "kind": "number", "words": ""}])
        planned = [slot for slot in made.slots if slot.reason.startswith("the plan:")]
        self.assertEqual(len(planned), 1, made.notes)
        self.assertEqual(planned[0].words[""], "He was ill for eighteen years.")
        self.assertGreaterEqual(planned[0].start_ms, edit_compile.remap(4000, made.removed))

    def test_an_animation_on_a_story_beat_comes_right_after_the_beat(self):
        story = {"style": "34-swiss-grid", "beats": [{"start": 4.0, "end": 7.5, "words": ANIMATIONS[0]["words"],
                                                      "what": "18 years"}]}
        made = compiled(talk_project(protected=None), story=story)
        low, high = edit_compile.remap(4000, made.removed), edit_compile.remap(7500, made.removed)
        planned = [slot for slot in made.slots if slot.reason.startswith("the plan:")]
        self.assertEqual(len(planned), 2, made.notes)
        for slot in made.slots:
            self.assertFalse(overlaps(slot, low, high), (slot.move, slot.start_ms, slot.end_ms, low, high))
        number = next(slot for slot in planned if "eighteen" in slot.words.get("", ""))
        self.assertGreaterEqual(number.start_ms, high)
        self.assertLessEqual(number.start_ms, edit_compile.remap(7500, made.removed) + edit_compile.LINE_LATE_MS)

    def test_an_animation_left_out_under_a_story_beat_says_which_beat(self):
        story = {"style": "34-swiss-grid", "beats": [{"start": 4.0, "end": 12.5, "words": "", "what": "the story"}]}
        made = compiled(talk_project(protected=None), [ANIMATIONS[0]], story=story)
        low, high = edit_compile.remap(4000, made.removed), edit_compile.remap(12500, made.removed)
        self.assertFalse(any(overlaps(slot, low, high) for slot in made.slots))
        note = next((note for note in made.notes if "had no place" in note), "")
        self.assertIn(f"0:04 number: the story beat {edit_compile.clock(low)}-{edit_compile.clock(high)} covers its "
                      "line", note)

    def test_story_spans_are_found_by_their_words_after_the_cut(self):
        editor = spoken_project(lead_ms=0)
        removed = [(0, 2000)]
        design = edit_design.Design("A talk.", "talking_head_motion_short", "heavy",
                                    story={"style": "x", "beats": [{"start": 30.0, "end": 31.0, "words":
                                                                    "But he never complained.", "what": "x"}]})
        (start, end), = edit_compile.story_spans(editor.project, design, removed)
        self.assertEqual(start, 8000 - 2000, "where the words are said, not the design's time")
        self.assertGreater(end, start)
        self.assertEqual(edit_compile.story_spans(editor.project, edit_design.Design("x", "y", "heavy"), removed), [])

    def test_the_opening_title_keeps_off_the_first_story_beat(self):
        # Proof run 2, IMG_7188: the title at 0.3 s was dropped under the story's first beat (1.8 s).
        editor = talk_project(protected=None)
        brief = edit_brief.build_brief(editor.project, parse_instruction(WORDS))
        playbook = edit_compile.load_playbook(brief.style)
        for beat_at, after in ((1.8, False), (0.8, True)):
            with self.subTest(beat_at=beat_at):
                story = {"style": "34-swiss-grid", "beats": [{"start": beat_at, "end": beat_at + 3.0, "words": "",
                                                              "what": "x"}]}
                design = edit_design.Design("A talk.", brief.style, "heavy", animations=[], story=story)
                choices = edit_compile.default_choices(brief, playbook)
                choices.title = {"en": "Eighteen years"}
                made = edit_compile.compile_plan(editor.project, brief, playbook, choices, design=design)
                (low, high), = edit_compile.story_spans(editor.project, design, made.removed)
                title = next((slot for slot in made.slots if slot.move == "title"), None)
                self.assertIsNotNone(title, made.notes)
                self.assertFalse(overlaps(title, low, high), (title.start_ms, title.end_ms, low, high))
                self.assertGreaterEqual(title.end_ms - title.start_ms, edit_compile.MIN_GRAPHIC_MS)
                self.assertEqual(title.start_ms >= high, after, (title.start_ms, low, high))

    def test_a_planned_edit_has_no_kept_clean_note(self):
        # A planned edit never places the style's emphasis moments, so the note was false in every edit.
        made = compiled(talk_project(protected=None))
        self.assertFalse(any(note.startswith("Kept clean") for note in made.notes), made.notes)


class BeatMapTests(unittest.TestCase):
    def assert_no_long_stretch(self, made, limit, extra=()):
        busy = edit_compile._merge([(slot.start_ms, slot.end_ms) for slot in made.slots] + list(extra))
        edges = [(0, 0), *busy, (made.duration_ms, made.duration_ms)]
        long = [(low, high) for (_a, low), (high, _b) in zip(edges, edges[1:]) if high - low > limit]
        plain = next((note for note in made.notes if "stay plain" in note), "")
        self.assertEqual(len(long), int(plain.split()[0]) if plain else 0, (long, made.notes))
        return long

    def test_a_heavy_plan_gets_a_piece_where_the_words_show_something(self):
        # The owner, 4 Dec 2026 ("things were put in, but not smartly"): a quiet stretch gets a piece only where its
        # words name something to show (people, a list, a turn, a number). A line that is only a key phrase ("That
        # is the lesson of patience for us") stays plain - the captions and a punch-in carry it; the old beat map
        # put that sentence on a full-screen stage. (Pieces may come back after 10 s here: the short test talk has
        # few pieces, and the minute without a repeat is checked in test_beat_pieces_are_content_pieces_...)
        with mock.patch.object(edit_compile, "BEAT_REPEAT_MS", 10000):
            made = compiled(talk_project(protected=None))
        beats = beat_slots(made)
        self.assertGreaterEqual(len(beats), 3, [(slot.move, slot.start_ms, slot.reason) for slot in made.slots])
        self.assertEqual([slot.asset for slot in beats if slot.asset.endswith("#key_phrase")], [])
        said = {slot.words[""] for slot in beats}
        self.assertNotIn("That is the lesson of patience for us.", said)
        self.assertIn("His wealth was gone, his children were gone.", said, "a list is pictured")
        long = self.assert_no_long_stretch(made, edit_compile.BEAT_GAP_MS["heavy"])
        self.assertLessEqual(len(long), 2, "only the key-phrase lines and the silent end stay plain")
        self.assertTrue(any(note.startswith("The beat map:") for note in made.notes), made.notes)

    def test_beat_pieces_are_content_pieces_on_their_own_words(self):
        made = compiled(talk_project(protected=None))
        beats = beat_slots(made)
        self.assertTrue(beats)
        spoken = set(TALK)
        for slot in beats:
            piece = slot.asset.partition("#")[0]
            self.assertTrue(edit_compile.design_piece(piece), piece)
            self.assertNotIn(piece, edit_compile.GENERIC_PIECES)
            self.assertIn(slot.words[""], spoken, "the words said there")
        pieces = [slot for slot in made.slots if slot.move == "preset"]
        for one in beats:  # Never a piece shown within a minute (proof run 7: the clients rows came back at 31 s).
            for other in pieces:
                if one is not other and one.asset.partition("#")[0] == other.asset.partition("#")[0]:
                    self.assertGreaterEqual(abs(one.start_ms - other.start_ms), edit_compile.BEAT_REPEAT_MS,
                                            (one.asset, one.start_ms, other.start_ms))
        self.assertEqual(edit_compile.BEAT_REPEAT_MS, 60000)
        texts = [slot.words[""] for slot in made.slots if slot.words.get("")]
        self.assertEqual(len([text for text in texts if text in spoken]),
                         len({text for text in texts if text in spoken}), "at most one piece a line")

    def test_a_light_plan_waits_7_s_and_none_gets_no_beat_map(self):
        with mock.patch.object(edit_compile, "BEAT_REPEAT_MS", 10000):  # The short talk has few pieces (see above).
            heavy = compiled(talk_project(protected=None))
            light = compiled(talk_project(protected=None), graphics="light")
        self.assertTrue(beat_slots(light))
        self.assertLess(len(beat_slots(light)), len(beat_slots(heavy)))
        self.assert_no_long_stretch(light, edit_compile.BEAT_GAP_MS["light"])
        self.assertEqual(beat_slots(compiled(talk_project(protected=None), graphics="none")), [])
        calm = compiled(talk_project(protected=None), [], words="calm minimal")  # max_quiet_ms 0: a calm style
        self.assertEqual(beat_slots(calm), [])

    def test_story_beats_and_broll_count_as_something_new(self):
        story = {"style": "34-swiss-grid", "beats": [{"start": 28.0, "end": 36.0, "words": "", "what": "x"}]}
        stock = [{"at_ms": 43000, "query": "hands", "origin": "openverse", "licence": "CC0", "asset_id": "a1",
                  "credit": "c", "source": {"id": "stock1", "path": "C:/no/stock.jpg", "duration_ms": 5000,
                                            "media_type": "Image"}}]
        made = compiled(talk_project(protected=None), story=story, stock=stock)
        beat = (edit_compile.remap(28000, made.removed), edit_compile.remap(36000, made.removed))
        broll = (edit_compile.remap(43000, made.removed), edit_compile.remap(43000, made.removed)
                 + edit_compile.STOCK_MS)
        for slot in beat_slots(made):
            self.assertFalse(overlaps(slot, *beat), (slot.start_ms, beat))
            self.assertFalse(overlaps(slot, *broll), (slot.start_ms, broll))
        self.assert_no_long_stretch(made, edit_compile.BEAT_GAP_MS["heavy"], extra=[beat, broll])

    def test_a_broll_moment_timed_in_a_cut_pause_starts_where_the_talk_goes_on(self):
        # Proof run 4, IMG_7188: "video editing timeline computer" at 0:12.0 (a line's start, in a pause the pace
        # cut) was dropped with no note. Now it starts where the talk goes on; one in a long cut part is noted.
        item = {"at_ms": 12000, "query": "editing", "origin": "pixabay", "licence": "x", "asset_id": "a",
                "credit": "c", "source": {"id": "s1", "duration_ms": 9000, "media_type": "Video"}}
        gone = dict(item, at_ms=30000, query="gone")
        removed = [(11500, 12600), (29000, 36000)]
        left = []
        placed = edit_compile.stock_places([item, gone], removed, 0, [], 60000, left=left)
        self.assertEqual([(entry["query"], at) for entry, at in placed],
                         [("editing", edit_compile.remap(12600, removed))])
        self.assertEqual([(entry["query"], why) for entry, why in left], [("gone", "its line was cut out")])

    def test_never_on_a_verse(self):
        lines = list(TALK)
        lines[7:10] = ["إِنَّ مَعَ الْعُسْرِ يُسْرًا"] * 3
        made = compiled(spoken_project(lines, lead_ms=0))
        self.assertTrue(beat_slots(made), "the other lines still get pieces")
        for slot in beat_slots(made):
            self.assertNotIn("الْعُسْرِ", slot.words[""])

    def test_in_an_islamic_video_the_lines_around_a_verse_stay_plain(self):
        # IMG_7230 rebuilt: a beat piece came on his own Urdu words for 94:5 ("ہر مشکل کے بعد آسانی ہے"), said
        # right after the verse. In an Islamic video the lines within SACRED_NEAR_MS of a verse get no beat piece.
        editor = spoken_project(lead_ms=0)
        brief = edit_brief.build_brief(editor.project, parse_instruction(WORDS))
        playbook = edit_compile.load_playbook(brief.style)
        after = "Yet his heart was full of gratitude."   # Said 4 s after the verse's line (28-31.5 s).
        made = {}
        for islamic in (False, True):
            design = edit_design.Design("A talk.", brief.style, "heavy", animations=[],
                                        sacred=[{"at": "0:28", "kind": "verse", "words": TALK[7]}])
            made[islamic] = edit_compile.compile_plan(editor.project, brief, playbook,
                                                      edit_compile.default_choices(brief, playbook), design=design,
                                                      islamic=islamic)
        self.assertIn(after, [slot.words[""] for slot in beat_slots(made[False])], "a general talk: a piece there")
        self.assertTrue(beat_slots(made[True]), "the other lines still get pieces")
        for slot in beat_slots(made[True]):
            self.assertNotIn(slot.words[""], (TALK[7], after), slot.start_ms)


if __name__ == "__main__":
    unittest.main()
