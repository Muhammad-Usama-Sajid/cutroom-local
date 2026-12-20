"""Chapters and quotes for long talks (chapters.py; Phase E wave 1, batch D): chapters from the transcript's topic
boundaries by YouTube's rules (the first at 0:00, at least three, each 10 s or longer), never inside a protected part,
each recognised recitation its own chapter named by sura and verse numbers, model-free titles from the topic words
(a model's titles optional, a recitation never renamed), the "0:00 Title" lines, the markers in one undo step that
replace only the markers Make Chapters wrote, the commands chapters.make / chapters.text, and the quotes: whole
sentences that stand alone and never touch a verse or a protected part (R17). No network, fake providers only."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import chapters as ch
import command_catalog
import command_layer
from command_fixtures import _source
from effects import Graphic
from project import Editor, Project, Track, new_id
import shorts_finder as sf

command_catalog.install_commands()

TOPICS = (["prayer", "salah", "mosque", "wudu", "qibla", "sujood"],
          ["charity", "zakat", "orphans", "giving", "wealth", "poor"],
          ["patience", "hardship", "trial", "sabr", "reward", "loss"],
          ["fasting", "ramadan", "suhoor", "iftar", "taraweeh", "dates"])


def talk_cues(topics=3, changes=None):
    """``topics`` topics of 12 sentences, 4.5 s each with 0.5 s between them (a minute a topic)."""
    cues, at = [], 0
    for words in TOPICS[:topics]:
        for k in range(12):
            cues.append([at, at + 4500, f"{words[k % 6].capitalize()} teaches {words[(k + 1) % 6]} through "
                                        f"{words[(k + 2) % 6]}."])
            at += 5000
    for index, text in (changes or {}).items():
        cues[index][2] = text
    return cues


def sentences(topics=3, changes=None):
    return sf.sentences_from_cues([tuple(cue) for cue in talk_cues(topics, changes)])[0]


def talk_editor(topics=3, changes=None, protected=None):
    """(editor, source id): a 1920x1080 project whose V1 holds the whole talk with its transcript."""
    duration = topics * 60000
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    source = _source("src-talk", "talk.mp4", "Video", duration, True, True, 1920, 1080, 30.0)
    source.transcript = talk_cues(topics, changes)
    talk = editor.add_source(source)
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=duration)
    if protected:
        editor.set_source_protected_ranges(talk, protected)
    return Editor(editor.project), talk


def add_verse_captions(editor, pieces):
    """Verse captions as quran_captions writes them: clips on the "Quran Verses" track labelled with references."""
    project = editor.project
    track = Track(new_id(), "Quran Verses", "Video")
    project.tracks.insert(0, track)
    for start, end, label in pieces:
        clip_id = editor.add_graphic(Graphic(kind="text", text="..."), track.id, start, end - start, name=label)
        editor.project.clip(clip_id).label = label
    return Editor(editor.project)


def assert_youtube_rules(test, found, duration):
    starts = [item.start_ms for item in found]
    test.assertGreaterEqual(len(found), 3)
    test.assertEqual(starts[0], 0)
    test.assertEqual(starts, sorted(starts))
    for before, after in zip(starts, starts[1:] + [duration]):
        test.assertGreaterEqual(after - before, ch.CHAPTER_MIN_MS)
    test.assertTrue(all(item.title.strip() for item in found))


class Model:
    """A scripted provider (no network): answers in order, or raises."""

    def __init__(self, *answers, model="fake-model"):
        self.answers = list(answers)
        self.model = model
        self.prompts = []

    def complete_json(self, system, prompt, schema, **options):
        self.prompts.append((system, prompt))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class ChapterTests(unittest.TestCase):
    def test_topics_become_chapters_by_youtubes_rules_with_topic_word_titles(self):
        found = ch.chapters(sentences(3), 180000)
        assert_youtube_rules(self, found, 180000)
        self.assertEqual([item.start_ms for item in found], [0, 60000, 120000])
        for item, words in zip(found, TOPICS):
            self.assertTrue(any(word in item.title.casefold() for word in words), item.title)
            self.assertEqual(item.kind, "topic")
        text = ch.description_text(found)
        self.assertEqual(text.splitlines()[0].split(" ")[0], "0:00")
        self.assertEqual([line.split(" ")[0] for line in text.splitlines()], ["0:00", "1:00", "2:00"])

    def test_too_short_or_one_topic_makes_no_chapters(self):
        self.assertEqual(ch.chapters(sentences(3), 25000), [])
        one = sf.sentences_from_cues([(k * 5000, k * 5000 + 4500, "Prayer teaches salah through mosque.")
                                      for k in range(36)])[0]
        self.assertEqual(ch.chapters(one, 180000), [])

    def test_no_chapter_starts_inside_a_protected_part(self):
        found = ch.chapters(sentences(3), 180000, protected=[(55000, 70000, "a protected part")])
        assert_youtube_rules(self, found, 180000)
        self.assertFalse(any(55000 < item.start_ms < 70000 for item in found), ch.description_text(found))
        self.assertIn(70000, [item.start_ms for item in found], "the topic change moves to the part's end")

    def test_a_recitation_is_its_own_chapter_named_by_its_verses(self):
        recitation = ch.Recitation(90000, 105000, 67, 1, 5)
        found = ch.chapters(sentences(3), 180000, recitations=[recitation])
        assert_youtube_rules(self, found, 180000)
        named = [item for item in found if item.kind == "recitation"]
        self.assertEqual([(item.start_ms, item.title) for item in named], [(90000, "Surah Al-Mulk 67:1-5")])
        self.assertIn(105000, [item.start_ms for item in found], "the talk after the recitation starts a chapter")
        self.assertFalse(any(90000 < item.start_ms < 105000 for item in found))

    def test_a_recitation_at_the_start_is_the_first_chapter(self):
        found = ch.chapters(sentences(3), 180000, recitations=[ch.Recitation(2000, 9000, 1, 1, 7)])
        self.assertEqual((found[0].start_ms, found[0].title, found[0].kind), (0, "Surah Al-Fatiha 1:1-7", "recitation"))
        assert_youtube_rules(self, found, 180000)

    def test_verse_captions_on_the_timeline_are_read_as_recitations(self):
        editor, _talk = talk_editor(3)
        editor = add_verse_captions(editor, [(88000, 90000, "Bismillah (Al-Mulk)"), (90000, 93000, "Al-Mulk 67:1"),
                                             (93000, 96000, "Al-Mulk 67:2 (part)"), (96000, 99000, "Al-Mulk 67:2"),
                                             (99000, 104000, "Al-Mulk 67:3"), (150000, 155000, "Al-Ikhlas 112:1")])
        found = ch.recitations_of(editor.project)
        self.assertEqual([(item.start_ms, item.end_ms, item.sura, item.first, item.last) for item in found],
                         [(88000, 104000, 67, 1, 3), (150000, 155000, 112, 1, 1)])
        self.assertEqual(found[0].title, "Surah Al-Mulk 67:1-3")
        matches = ch.recitations_from_matches([{"sura": 2, "first": 255, "last": 255, "start_ms": 1000,
                                                "end_ms": 9000, "certain": True},
                                               {"sura": 1, "first": 1, "last": 2, "start_ms": 0, "end_ms": 1,
                                                "certain": False}], at=lambda ms: ms + 500)
        self.assertEqual([(item.start_ms, item.title) for item in matches], [(1500, "Surah Al-Baqarah 2:255")])

    def test_titles_keep_names_and_read_urdu_script(self):
        spans = [(0, 10000), (10000, 20000)]
        rows = sf.sentences_from_cues([(0, 4000, "Allah loves patience. "), (4500, 9000, "Patience pleases Allah."),
                                       (10000, 14000, "روزہ صبر سکھاتا ہے۔"), (14500, 19000, "روزہ اور صبر۔")])[0]
        titles = ch.topic_titles(spans, rows)
        self.assertIn("Allah", titles[0])
        self.assertIn("روزہ", titles[1])

    def test_more_topics_than_wanted_keeps_the_deepest(self):
        found = ch.chapters(sentences(4), 240000, most=3)
        self.assertEqual(len(found), 3)
        assert_youtube_rules(self, found, 240000)
        self.assertEqual(ch.target_count(2 * 3600 * 1000), ch.MAX_CHAPTERS)
        self.assertEqual(ch.target_count(60 * 60 * 1000), 10)

    def test_clock_rounds_down_and_shows_hours(self):
        self.assertEqual([ch.clock(0), ch.clock(59999), ch.clock(754000), ch.clock(3723000)],
                         ["0:00", "0:59", "12:34", "1:02:03"])


class ModelTitleTests(unittest.TestCase):
    def test_a_model_names_topic_chapters_but_never_a_recitation(self):
        rows = sentences(3)
        found = ch.chapters(rows, 180000, recitations=[ch.Recitation(90000, 105000, 67, 1, 5)])
        recitation = next(index for index, item in enumerate(found) if item.kind == "recitation")
        answer = {"titles": [{"id": index, "title": f"Model title {index}"} for index in range(len(found))]}
        model = Model(answer)
        named, note = ch.name_with_model(found, rows, model, 180000)
        self.assertEqual(named[recitation].title, "Surah Al-Mulk 67:1-5")
        self.assertEqual(named[0].title, "Model title 0")
        self.assertIn("fake-model named", note)
        self.assertNotIn(f"[{recitation}]", model.prompts[0][1], "the recitation's words are not sent")
        self.assertEqual(found[0].title, ch.chapters(rows, 180000, recitations=[
            ch.Recitation(90000, 105000, 67, 1, 5)])[0].title, "the input list is not changed")

    def test_a_failing_model_keeps_the_model_free_titles(self):
        rows = sentences(3)
        found = ch.chapters(rows, 180000)
        for answer in (RuntimeError("busy"), {"titles": [{"id": 99, "title": "x"}]}, {"titles": "nonsense"}):
            named, note = ch.name_with_model(found, rows, Model(answer), 180000)
            self.assertEqual([item.title for item in named], [item.title for item in found])
            self.assertIn("named from the topic words", note)
        named, note = ch.name_with_model(found, rows, None, 180000)
        self.assertIn("no model was asked", note)

    def test_titles_in_the_videos_title_language(self):
        """The owner's answer R14: the first title language chosen at the video's start; none: the talk's own."""
        rows = sentences(3)
        found = ch.chapters(rows, 180000)
        answer = {"titles": [{"id": index, "title": f"Title {index}"} for index in range(len(found))]}
        model = Model(dict(answer), dict(answer), dict(answer))
        ch.name_with_model(found, rows, model, 180000, language="ur")
        ch.name_with_model(found, rows, model, 180000)
        ch.name_with_model(found, rows, model, 180000, language="xx")
        asked = [system for system, _prompt in model.prompts]
        self.assertIn("in Urdu (the language chosen for this\nvideo's titles)", asked[0])
        self.assertNotIn("in the language of the\ntalk", asked[0])
        self.assertEqual(asked[1], ch.TITLE_SYSTEM, "no language stored: as before")
        self.assertEqual(asked[2], ch.TITLE_SYSTEM, "an unknown code: the talk's language")


class MarkerAndCommandTests(unittest.TestCase):
    def test_make_chapters_writes_blue_markers_in_one_undo_and_replaces_only_its_own(self):
        editor, _talk = talk_editor(3)
        own = editor.add_marker(30000, "My note", "red")
        editor = Editor(editor.project)
        count = command_layer.run(editor, "chapters.make", {})
        self.assertEqual(count, 3)
        made = ch.chapter_markers(editor.project)
        self.assertEqual([marker.position_ms for marker in made], [0, 60000, 120000])
        self.assertTrue(all(marker.color == ch.MARKER_COLOR for marker in made))
        self.assertIn(own, [marker.id for marker in editor.project.markers])
        command_layer.run(editor, "chapters.make", {})  # Again: replaced, not doubled.
        self.assertEqual(len(ch.chapter_markers(editor.project)), 3)
        self.assertEqual(len(editor.project.markers), 4)
        editor.undo()
        editor.undo()
        self.assertEqual([marker.id for marker in editor.project.markers], [own])

    def test_a_sequence_without_chapters_is_refused_in_plain_words(self):
        editor, _talk = talk_editor(3)
        editor.project.sources[0].transcript = [[k * 5000, k * 5000 + 4500, "Prayer teaches salah through mosque."]
                                                for k in range(36)]
        with self.assertRaisesRegex(ValueError, "at least three"):
            editor.make_chapters()
        self.assertEqual(editor.chapters_text()["chapters"], [])
        self.assertIn("at least three", editor.chapters_text()["note"])

    def test_chapters_text_changes_nothing_and_matches_the_markers(self):
        editor, _talk = talk_editor(3)
        revision = editor.revision
        result = command_layer.run(editor, "chapters.text", {})
        self.assertEqual(editor.revision, revision)
        self.assertEqual(result["text"].splitlines()[0].split(" ")[0], "0:00")
        self.assertEqual(len(result["chapters"]), 3)
        editor.make_chapters()
        lines = [f"{ch.clock(m.position_ms)} {m.name}" for m in ch.chapter_markers(editor.project)]
        self.assertEqual("\n".join(lines), result["text"])

    def test_chapters_never_start_inside_a_protected_recitation_on_the_timeline(self):
        editor, _talk = talk_editor(3, protected=[[55000, 70000]])
        self.assertEqual(editor.make_chapters(), 3)
        self.assertFalse(any(55000 < marker.position_ms < 70000 for marker in ch.chapter_markers(editor.project)))


class CompleteEditChaptersTests(unittest.TestCase):
    """The owner's decision 47 (question 105): Complete Edit makes the chapters by itself, in the same undo step as
    the rest of the edit (auto_edit_window.chapters_step, added by the check stage)."""

    def plan(self, goal="clean_talk", steps=None):
        from auto_plan import Plan, Step
        return Plan(goal, "One cut", steps if steps is not None else [
            Step("timeline.extract", {"start_ms": 1000, "end_ms": 1500}, "a pause", 0.9)])

    def test_the_chapters_step_goes_in_with_the_edit_as_one_undo(self):
        import auto_edit_window
        import auto_plan
        editor, _talk = talk_editor(3)
        plan = self.plan()
        step = auto_edit_window.chapters_step(editor.project, plan)
        self.assertIsNotNone(step)
        self.assertEqual((step.cmd, step.args, step.own_fix), ("chapters.make", {}, True))
        self.assertIn("chapters", step.reason)
        plan.steps.append(step)
        before = editor.project
        auto_plan.apply_plan(editor, plan, auto_edit_window.default_ticks(plan))
        self.assertEqual(editor.project.duration_ms, 180000 - 500, "the cut")
        self.assertEqual(len(ch.chapter_markers(editor.project)), 3, "and the chapters, editable markers")
        editor.undo()
        self.assertEqual(editor.project.markers, before.markers)
        self.assertEqual(editor.project.duration_ms, 180000, "one undo takes back the cut and the chapters")

    def test_cutroom_s_own_chapters_refused_at_the_apply_never_throw_the_edit_away(self):
        # Proof run 4 (2 Dec 2026): chapters.make, added by Cutroom itself, was refused when the plan was applied
        # ("YouTube needs at least three...") and the WHOLE edit of IMG_7230 - captions, the verse, animations - was
        # thrown away; the raw video was exported as "edited". Now that own step is left out with a note.
        import agent_runtime
        import auto_edit_window
        import auto_plan
        editor, _talk = talk_editor(3)
        editor.project.sources[0].transcript = [[k * 5000, k * 5000 + 4500, "Prayer teaches salah through mosque."]
                                                for k in range(36)]   # No chapters in this talk.
        plan = self.plan()
        plan.steps.append(agent_runtime.own_fix({"cmd": "chapters.make", "args": {},
                                                 "reason": auto_edit_window.CHAPTERS_REASON}))
        auto_plan.apply_plan(editor, plan, auto_edit_window.default_ticks(plan))
        self.assertEqual(editor.project.duration_ms, 180000 - 500, "the plan's own cut is applied")
        self.assertEqual(ch.chapter_markers(editor.project), [])
        self.assertTrue(any(note.startswith("Left out: chapters.make") for note in plan.notes), plan.notes)
        # A step of the plan itself still stops everything (one undo, nothing half done).
        failing = self.plan(steps=[auto_plan.Step("timeline.extract", {"start_ms": 1000, "end_ms": 1500}, "x", 0.9),
                                   auto_plan.Step("chapters.make", {}, "the model's own", 0.9)])
        before = editor.project
        with self.assertRaisesRegex(ValueError, "nothing was changed"):
            auto_plan.apply_plan(editor, failing, auto_edit_window.default_ticks(failing))
        self.assertEqual(editor.project.duration_ms, before.duration_ms)

    def test_no_chapters_step_when_it_does_not_belong(self):
        import auto_edit_window
        from auto_plan import Step
        editor, _talk = talk_editor(3)
        self.assertIsNone(auto_edit_window.chapters_step(editor.project, self.plan("daily_short")), "a Short")
        made = Step("chapters.make", {}, "chapters", 0.9)
        self.assertIsNone(auto_edit_window.chapters_step(editor.project, self.plan(steps=[made])), "already there")
        self.assertIsNone(auto_edit_window.chapters_step(editor.project, self.plan(steps=[])), "nothing to apply")
        failed = Step("timeline.extract", {"start_ms": 1000, "end_ms": 1500}, "a pause", 0.9, error="bad")
        self.assertIsNone(auto_edit_window.chapters_step(editor.project, self.plan(steps=[failed])))
        short, _talk = talk_editor(1)  # One minute, one topic: YouTube's three chapters are not there.
        self.assertIsNone(auto_edit_window.chapters_step(short.project, self.plan()))

    def test_no_chapters_step_when_the_owners_markers_make_the_chapters(self):
        """Question 110: the owner's own section markers are the chapters; chapters.make would write nothing."""
        import auto_edit_window
        editor, _talk = talk_editor(3)
        for at, name in ((0, "Welcome"), (50000, "Giving to the poor"), (125000, "Patience in hardship")):
            editor.add_marker(at, name)
        self.assertTrue(ch.markers_decide(editor.project))
        self.assertIsNone(auto_edit_window.chapters_step(editor.project, self.plan()))
        editor.add_marker(30000, "fix audio")   # A note among them changes nothing.
        self.assertIsNone(auto_edit_window.chapters_step(editor.project, self.plan()))

    def test_the_check_stage_adds_the_chapters_step(self):
        from types import SimpleNamespace
        from unittest import mock
        import auto_edit_window
        editor, _talk = talk_editor(3)
        plan = self.plan()
        journal = mock.Mock()
        journal.can_skip.return_value = False
        controller = SimpleNamespace(window=SimpleNamespace(editor=editor, statusBar=mock.Mock()), journal=journal,
                                     _complete_apply=mock.Mock())
        job = SimpleNamespace(id="job-1")
        auto_edit_window.AutoEditController._complete_check(controller, job, plan, None, None, {}, [])
        applied = controller._complete_apply.call_args.args[1]
        self.assertEqual([step.cmd for step in applied.steps], ["timeline.extract", "chapters.make"])
        saved = journal.finish_stage.call_args.args[2]["plan"]
        self.assertEqual(saved["steps"][-1]["cmd"], "chapters.make", "kept in the journal for a resume")


class QuoteTests(unittest.TestCase):
    def quote_rows(self):
        cues = []
        lines = [
            "Patience is the light that carries a believer through every hard night.",
            "And that is why the believer never loses hope in the mercy of his Lord.",
            "Charity never decreases wealth, it only purifies the heart of the one who gives.",
            "Ok.",
            "بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ قُلْ هُوَ اللَّهُ أَحَدٌ",
            "Prayer is the meeting of the servant with his Lord five times every single day.",
            "Kindness to parents opens the doors of paradise for the children who serve them.",
        ]
        at = 0
        for text in lines:
            cues.append((at, at + 6000, text))
            at += 70000
        return sf.sentences_from_cues(cues)[0]

    def test_quotes_are_whole_standalone_sentences_away_from_verses(self):
        rows = self.quote_rows()
        picked = ch.quotes(rows, protected=[(350000, 357000, "a protected part")])
        texts = [quote.text for quote in picked]
        self.assertTrue(texts)
        self.assertTrue(all(text in [row.text for row in rows] for text in texts), "whole sentences only")
        self.assertFalse(any(text.startswith("And that is why") for text in texts))
        self.assertFalse(any(sf.ARABIC.search(text) for text in texts), "never a verse")
        self.assertFalse(any(text.startswith("Prayer") for text in texts), "never inside a protected part")
        self.assertNotIn("Ok.", texts)
        for before, after in zip(sorted(q.start_ms for q in picked), sorted(q.start_ms for q in picked)[1:]):
            self.assertGreaterEqual(after - before, ch.QUOTE_GAP_MS)
        self.assertLessEqual(len(ch.quotes(rows, limit=2)), 2)

    def test_a_quote_never_starts_after_a_cut_sentence(self):
        rows = self.quote_rows()
        rows[1].complete = False
        texts = [quote.text for quote in ch.quotes(rows)]
        self.assertFalse(any(text.startswith("Charity") for text in texts))


if __name__ == "__main__":
    unittest.main()
