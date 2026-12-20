"""Named markers become chapters when there are no chapter markers (question 110, QUESTIONS/ANSWERED.md section 12;
14 November 2026): chapters.decide is the one place that decides - chapter markers always win, else the named
markers that look like sections (a title, not a note like "fix audio" / "todo" / "?"; YouTube's spacing), else the
transcript - and says which markers were used or skipped and why. chapters.make (Complete Edit), chapters.text and
the Publishing description all follow it. No network."""

import importlib.util
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import chapters as ch
import command_catalog
import command_layer
from project import Editor
from tests.test_chapters import talk_editor

command_catalog.install_commands()


def load_publishing():
    """The Publishing extension's module, loaded as its own tests load it (one module object for both)."""
    full = "cutroom_extension_publishing.publishing"
    if full in sys.modules:
        return sys.modules[full]
    path = Path(__file__).resolve().parents[1] / "extensions" / "publishing" / "publishing.py"
    spec = importlib.util.spec_from_file_location(full, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def marker(at, name, color="purple", comment="", duration=0):
    return {"position_ms": at, "name": name, "color": color, "comment": comment, "duration_ms": duration}


class SectionNameTests(unittest.TestCase):
    def test_titles_look_like_sections(self):
        for name in ("Patience in hardship", "What is taqwa?", "Part two", "Chapter 3", "A", "صبر اور شکر",
                     "Surah Al-Mulk 67:1-5", "The story of Musa (AS)", "Introduction", "Kya hai sabr?"):
            with self.subTest(name=name):
                self.assertEqual(ch.section_problem(name), "")

    def test_notes_and_default_names_do_not(self):
        cases = {"": "no name", "   ": "no name", "?": "only marks", "!!": "only marks",
                 "fix audio": "note to the editor", "Fix the sound here": "note to the editor",
                 "todo": "note to the editor", "TODO: trim the start": "note to the editor",
                 "check this part": "note to the editor", "cut": "note to the editor",
                 "audio too low": "note to the editor", "echo here": "note to the editor",
                 "audio ok?": "note to the editor", "keep this?": "asks something", "Is this ok?": "asks something",
                 "Why??": "asks something", "Marker 3": "default name", "marker": "default name",
                 "Untitled": "default name", "M2": "default name", "12": "default name", "12:30": "default name",
                 "1:02:03": "default name",
                 "Here he says that the prayer is the first thing we will be asked about.": "a sentence",
                 "x" * 101: "a sentence"}
        for name, words in cases.items():
            with self.subTest(name=name):
                self.assertIn(words, ch.section_problem(name))


class FromMarkersTests(unittest.TestCase):
    def test_named_markers_that_look_like_sections_become_the_chapters(self):
        markers = [marker(0, "Welcome"), marker(20000, "fix audio"), marker(30000, "The story of Musa"),
                   marker(40000, "Marker 4"), marker(35000, "Too close"), marker(60000, "Dua"),
                   marker(70000, "Possible: Al-Fatiha 1:2-4 - check", "orange", "", 4000),
                   marker(80000, "Slides", comment="add the slides here"), marker(90000, "Story part", duration=5000),
                   marker(115000, "Near the end")]
        decision = ch.from_markers(markers, 120000)
        self.assertEqual(decision.source, "named markers")
        self.assertEqual([(item.start_ms, item.title) for item in decision.chapters],
                         [(0, "Welcome"), (30000, "The story of Musa"), (60000, "Dua")])
        self.assertTrue(all(item.kind == "marker" for item in decision.chapters))
        why = {note.name: note.why for note in decision.markers}
        self.assertEqual(why["Welcome"], "used as a chapter")
        self.assertIn("note to the editor", why["fix audio"])
        self.assertIn("default name", why["Marker 4"])
        self.assertIn('less than 10 seconds after 0:30 "The story of Musa"', why["Too close"])
        self.assertIn("unsure Quran verse match", why["Possible: Al-Fatiha 1:2-4 - check"])
        self.assertIn("note in its comment", why["Slides"])
        self.assertIn("range marker", why["Story part"])
        self.assertIn("before the end", why["Near the end"])
        self.assertEqual([note.used for note in decision.markers].count(True), 3)
        summary = decision.summary()
        self.assertIn("no chapter markers", summary)
        self.assertIn('Used: "Welcome", "The story of Musa", "Dua".', summary)
        self.assertIn('0:20 "fix audio" - its name is a note to the editor, not a title', summary)

    def test_without_a_marker_at_the_start_the_first_chapter_is_intro(self):
        decision = ch.from_markers([marker(15000, "Sabr"), marker(40000, "Shukr")], 60000)
        self.assertEqual([(item.start_ms, item.title) for item in decision.chapters],
                         [(0, "Intro"), (15000, "Sabr"), (40000, "Shukr")])

    def test_chapter_markers_always_win(self):
        sections = [marker(0, "Welcome"), marker(20000, "Patience"), marker(40000, "Gratitude")]
        blue = [marker(0, "Opening", "blue"), marker(25000, "Sabr", "blue"), marker(50000, "Shukr", "green",
                                                                                     "Chapter")]
        decision = ch.from_markers(sections + blue, 70000)
        self.assertEqual(decision.source, "chapter markers")
        self.assertEqual([item.title for item in decision.chapters], ["Opening", "Sabr", "Shukr"])
        why = {note.name: note.why for note in decision.markers}
        self.assertEqual(why["Patience"], "chapter markers are used instead")
        self.assertIn("3 chapter markers", decision.note)

    def test_too_few_chapter_markers_are_joined_by_the_named_ones(self):
        decision = ch.from_markers([marker(30000, "Sabr", "blue"), marker(0, "Welcome"), marker(50000, "Dua")],
                                   70000)
        self.assertEqual(decision.source, "named markers")
        self.assertEqual([item.title for item in decision.chapters], ["Welcome", "Sabr", "Dua"])

    def test_markers_that_do_not_make_three_chapters_make_none(self):
        decision = ch.from_markers([marker(0, "Welcome"), marker(5000, "Patience"), marker(30000, "todo")], 60000)
        self.assertEqual((decision.source, decision.chapters), ("none", []))
        why = {note.name: note.why for note in decision.markers}
        self.assertIn("less than 10 seconds after", why["Patience"])
        self.assertIn("note to the editor", why["todo"])

    def test_the_published_part_shifts_the_markers(self):
        markers = [marker(5000, "Before"), marker(22000, "A"), marker(34000, "B")]
        decision = ch.from_markers(markers, 60000, start_ms=10000)
        self.assertEqual([(item.start_ms, item.title) for item in decision.chapters],
                         [(0, "Intro"), (12000, "A"), (24000, "B")])
        self.assertIn("before the part that is published", decision.markers[0].why)

    def test_project_markers_are_read_as_well_as_dicts(self):
        editor, _talk = talk_editor(3)
        for at, name in ((0, "Welcome"), (60000, "Charity"), (120000, "Patience")):
            editor.add_marker(at, name)
        decision = ch.from_markers(editor.project.markers, editor.project.duration_ms)
        self.assertEqual([item.title for item in decision.chapters], ["Welcome", "Charity", "Patience"])


class DecideTests(unittest.TestCase):
    def test_markers_that_look_like_notes_leave_the_transcript_to_decide(self):
        editor, _talk = talk_editor(3)
        for at, name in ((10000, "fix audio"), (70000, "Marker 2"), (130000, "?")):
            editor.add_marker(at, name)
        decision = ch.decide(editor.project)
        self.assertEqual(decision.source, "transcript")
        self.assertEqual([item.start_ms for item in decision.chapters], [0, 60000, 120000])
        self.assertIn("No markers look like chapters", decision.note)
        self.assertEqual(len([note for note in decision.markers if not note.used]), 3)

    def test_named_sections_win_over_the_transcript_and_reach_chapters_text(self):
        editor, _talk = talk_editor(3)
        for at, name in ((0, "Welcome"), (50000, "Giving to the poor"), (125000, "Patience in hardship")):
            editor.add_marker(at, name)
        editor = Editor(editor.project)
        revision = editor.revision
        result = command_layer.run(editor, "chapters.text", {})
        self.assertEqual(editor.revision, revision)
        self.assertEqual(result["source"], "named markers")
        self.assertEqual(result["text"], "0:00 Welcome\n0:50 Giving to the poor\n2:05 Patience in hardship")
        self.assertEqual([row["used"] for row in result["markers"]], [True, True, True])
        self.assertIn("named markers", result["note"])

    def test_no_markers_and_no_topics_say_why_in_plain_words(self):
        editor, _talk = talk_editor(1)
        decision = ch.decide(editor.project)
        self.assertEqual((decision.source, decision.chapters), ("none", []))
        self.assertIn("at least three", decision.note)
        editor.add_marker(5000, "todo")
        self.assertIn("No markers look like chapters, so the transcript was read", ch.decide(editor.project).note)
        self.assertEqual(ch.decide(editor.project, transcript=False).note, "Your markers do not make chapters.")


class MakeChaptersTests(unittest.TestCase):
    def sections(self):
        editor, _talk = talk_editor(3)
        for at, name in ((0, "Welcome"), (50000, "Giving to the poor"), (125000, "Patience in hardship")):
            editor.add_marker(at, name)
        return Editor(editor.project)

    def test_the_owners_sections_are_kept_and_nothing_is_written(self):
        editor = self.sections()
        self.assertTrue(ch.markers_decide(editor.project))
        revision, markers = editor.revision, list(editor.project.markers)
        self.assertEqual(command_layer.run(editor, "chapters.make", {}), 0)
        self.assertEqual((editor.revision, editor.project.markers), (revision, markers))
        self.assertEqual(ch.chapter_markers(editor.project), [])

    def test_from_transcript_still_makes_them_and_then_they_are_used(self):
        editor = self.sections()
        self.assertEqual(command_layer.run(editor, "chapters.make", {"from_transcript": True}), 3)
        self.assertEqual(len(ch.chapter_markers(editor.project)), 3)
        self.assertFalse(ch.markers_decide(editor.project), "Make Chapters' markers are re-made each time")
        self.assertEqual(ch.decide(editor.project).source, "chapter markers")
        self.assertEqual(editor.make_chapters(), 3, "made again, replaced")
        self.assertEqual(len(ch.chapter_markers(editor.project)), 3)

    def test_the_owners_blue_chapter_markers_are_kept(self):
        editor, _talk = talk_editor(3)
        for at, name in ((0, "Opening"), (70000, "Zakat"), (130000, "Sabr")):
            editor.add_marker(at, name, "blue")
        editor = Editor(editor.project)
        self.assertEqual(editor.make_chapters(), 0)
        self.assertEqual(len(editor.project.markers), 3)

    def test_complete_edits_chapters_step_does_not_overwrite_the_sections(self):
        import auto_edit_window
        import auto_plan
        from auto_plan import Plan, Step
        editor = self.sections()
        plan = Plan("clean_talk", "One cut", [Step("timeline.extract", {"start_ms": 1000, "end_ms": 1500},
                                                   "a pause", 0.9)])
        step = auto_edit_window.chapters_step(editor.project, plan)
        if step is not None:
            plan.steps.append(step)
        auto_plan.apply_plan(editor, plan, auto_edit_window.default_ticks(plan))
        self.assertEqual(ch.chapter_markers(editor.project), [], "no transcript chapters over the owner's sections")
        self.assertEqual(ch.decide(editor.project).source, "named markers")


class PublishingTests(unittest.TestCase):
    def test_the_description_follows_the_same_decision(self):
        publishing = load_publishing()
        markers = [marker(0, "Welcome"), marker(20000, "fix audio"), marker(30000, "Sabr"), marker(60000, "Dua")]
        self.assertEqual(publishing.chapters_from_markers(markers, 120000),
                         ch.from_markers(markers, 120000).points())
        self.assertEqual([item["title"] for item in publishing.chapters_from_markers(markers, 120000)],
                         ["Welcome", "Sabr", "Dua"])
        self.assertEqual([item["name"] for item in publishing.chapter_markers(markers)], ["Welcome", "Sabr", "Dua"])

    def test_the_note_says_which_markers_were_used_and_skipped(self):
        publishing = load_publishing()
        pub = publishing.Publisher(None)
        editor, _refs = pub.fixture_editor()
        editor.add_marker(17000, "fix audio")
        note = pub.chapters_note(editor)
        self.assertIn("named markers", note)
        self.assertIn('Used: "Part two", "Part three".', note)
        self.assertIn('"fix audio" - its name is a note to the editor, not a title', note)
        self.assertEqual(pub.chapters_text(editor), "0:00 Intro\n0:12 Part two\n0:22 Part three")

    def test_insert_chapters_shows_the_note_in_the_panel(self):
        import tempfile
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        path = Path(__file__).resolve().parents[1] / "extensions" / "publishing" / "tests" / "test_panel.py"
        spec = importlib.util.spec_from_file_location("cutroom_chapters_test_panel_helpers", path)
        helpers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helpers)
        note = ('There are no chapter markers, so your named markers that look like sections became the chapters.\n'
                'Skipped:\n  0:20 "fix audio" - its name is a note to the editor, not a title')
        with tempfile.TemporaryDirectory(prefix="chapters-panel-") as folder:
            pub = helpers.FakePub()
            pub.chapters_note = lambda: note
            panel = helpers.panel_module.PublishPanel(helpers.FakeAPI(Path(folder) / "data"), pub)
            try:
                panel.insert_chapters()
                self.assertEqual(panel.status.text(), f"Inserted 3 chapter lines into the description.\n{note}")
                pub.chapters = ""
                pub.chapters_note = lambda: "Your markers do not make chapters."
                before = panel.description_edit.toPlainText()
                panel.insert_chapters()
                self.assertEqual(panel.status.text(), "Your markers do not make chapters.", "said instead of 'no "
                                 "markers' when there are markers")
                self.assertEqual(panel.description_edit.toPlainText(), before)
            finally:
                panel.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
