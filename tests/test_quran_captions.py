"""The quran.captions command (quran_captions.py; decisions X3, X4): captions with the verified text, markers for
uncertain matches, protected recitation, one undo. No network, no media files (the command fixtures' records)."""

import os
import unittest

os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")

import command_catalog
import command_layer
from command_fixtures import basic
from project import clone_data
from project_validator import check
import quran_captions
from quran_captions import TRANSLATION_TRACK, VERSE_TRACK, captions_of, split_text, verse_excerpt
import quran_text
from quran_match import fold_word

command_catalog.install_commands()
QURAN = quran_text.load()


class FakeKanzulIman:
    """Stands in for the owner's checked Kanzul Iman file (quran_text.KanzulIman.line)."""

    def line(self, sura, verse):
        if verse == 0:  # The Basmala before a sura has the Basmala's line, 1:1 (as KanzulIman.line).
            sura, verse = 1, 1
        return f"ترجمہ {sura}:{verse} کا آزمائشی متن" + (" لمبا" * 40 if (sura, verse) == (2, 282) else "")


def fatiha(**extra):
    return {"sura": 1, "first": 1, "last": 7, "start_ms": 1000, "end_ms": 9000, "certain": True, **extra}


class QuranCaptionsTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()
        self.clip = self.refs["v1a"]  # talk.mp4 at 0-10 s, In 0

    def verse_texts(self):
        return [text for _start, _end, track, text in captions_of(self.editor.project) if track == VERSE_TRACK]

    def test_certain_verses_show_the_verified_text_byte_for_byte_with_their_reference(self):
        before = clone_data(self.editor.project)
        added = self.editor.add_quran_captions(self.clip, [fatiha()])
        project = self.editor.project
        self.assertEqual(self.verse_texts(), [QURAN.verse(1, verse) for verse in range(1, 8)])
        self.assertEqual([text.encode("utf-8") for text in self.verse_texts()],
                         [QURAN.verse(1, verse).encode("utf-8") for verse in range(1, 8)])
        references = [text for _s, _e, track, text in captions_of(project) if track == TRANSLATION_TRACK]
        self.assertEqual(references, [f"Al-Fatiha 1:{verse}" for verse in range(1, 8)])
        self.assertEqual(added, 14)
        captions = captions_of(project)
        self.assertEqual(min(start for start, *_ in captions), 1000)
        self.assertEqual(max(end for _s, end, *_ in captions), 9000)
        self.assertEqual(project.source("src-talk").protected_ranges, [[1000, 9000]])
        self.assertEqual([str(problem) for problem in check(project)], [])
        self.assertNotIn(VERSE_TRACK, [track.name for track in self.editor._caption_tracks(project)],
                         "Not a caption track: Find and Replace and the Captions panel never change a verse")
        labels, index = self.editor.history()
        self.assertEqual(index, 1, "One undo step")
        self.editor.undo()
        self.assertEqual(self.editor.project, before)
        self.editor.redo()
        self.assertEqual(self.verse_texts(), [QURAN.verse(1, verse) for verse in range(1, 8)])

    def test_the_kanzul_iman_line_is_shown_exactly_with_the_reference(self):
        self.editor.quran_translation = FakeKanzulIman()
        self.editor.add_quran_captions(self.clip, [{"sura": 112, "first": 0, "last": 0, "start_ms": 500,
                                                    "end_ms": 2000, "certain": True},
                                                   {"sura": 112, "first": 1, "last": 4, "start_ms": 2000,
                                                    "end_ms": 9000, "certain": True}])
        lines = [text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK]
        self.assertEqual(lines[0], "ترجمہ 1:1 کا آزمائشی متن\nBismillah (Al-Ikhlas)")
        self.assertEqual(lines[1], "ترجمہ 112:1 کا آزمائشی متن\nAl-Ikhlas 112:1")
        self.assertEqual(self.verse_texts(), [QURAN.bismillah(112)] + [QURAN.verse(112, v) for v in range(1, 5)])
        self.editor.add_quran_captions(self.clip, [fatiha(start_ms=1000, end_ms=9000)], translation=False)
        lines = [text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK]
        self.assertIn("Al-Fatiha 1:1", lines, "Without the translation: the reference alone")
        self.assertFalse(any("112" in line for line in lines), "The earlier captions in that time were replaced")

    def test_a_long_verse_is_shown_in_pieces_that_join_back_into_the_verse(self):
        self.editor.quran_translation = FakeKanzulIman()
        self.editor.add_quran_captions(self.clip, [{"sura": 2, "first": 282, "last": 282, "start_ms": 0,
                                                    "end_ms": 10000, "certain": True}])
        pieces = self.verse_texts()
        self.assertGreater(len(pieces), 3)
        self.assertEqual(" ".join(pieces), QURAN.verse(2, 282))
        self.assertTrue(all(len(piece) <= quran_captions.MAX_ARABIC_CHARS or " " not in piece for piece in pieces))
        self.assertTrue(all(fold_word(piece.split(" ")[0]) for piece in pieces), "A pause sign stays with its word")
        urdu = [text.split("\n")[0] for _s, _e, track, text in captions_of(self.editor.project)
                if track == TRANSLATION_TRACK]
        self.assertEqual(" ".join(urdu), FakeKanzulIman().line(2, 282))
        captions = [item for item in captions_of(self.editor.project) if item[2] == VERSE_TRACK]
        self.assertTrue(all(captions[i][1] <= captions[i + 1][0] for i in range(len(captions) - 1)))

    def test_a_long_translation_line_in_a_tall_video_fits_its_box_whole(self):
        # Surah Al-Kawthar on 28 Nov 2026: in a 1080x1920 Short the Kanzul Iman line of 108:1 and its reference were
        # cut after two lines (the box 384 px, Nastaliq at 84 px) - the last word and the reference never showed.
        from PySide6.QtWidgets import QApplication
        from graphics_renderer import text_document
        QApplication.instance() or QApplication([])

        class LongLine:
            def line(self, sura, verse):
                return "ترجمہ کی یہ آزمائشی سطر اتنی لمبی ہے کہ دو سطروں میں پوری نہیں آتی اور آخری لفظ بھی دکھنا ہے"

        self.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        self.editor.quran_translation = LongLine()
        self.editor.add_quran_captions(self.clip, [{"sura": 108, "first": 1, "last": 3, "start_ms": 500,
                                                    "end_ms": 9000, "certain": True}])
        project = self.editor.project
        tracks = {track.id: track.name for track in project.tracks}
        shown = [(tracks[clip.track_id], project.source(clip.source_id).graphic) for clip in project.clips
                 if tracks.get(clip.track_id) in (VERSE_TRACK, TRANSLATION_TRACK)]
        self.assertEqual(len(shown), 6)
        for name, graphic in shown:
            document, _top = text_document(graphic)
            self.assertLessEqual(document.size().height(), graphic.height + 0.5,
                                 f"{name}: the whole text fits its box, nothing is cut ({graphic.text!r})")
            self.assertLessEqual(graphic.y + graphic.height, project.height * 0.8 + 0.5, "Above the Shorts buttons")
        urdu = [graphic for name, graphic in shown if name == TRANSLATION_TRACK]
        self.assertTrue(all(graphic.text.startswith(LongLine().line(0, 0)) for graphic in urdu), "Text unchanged")

    def test_verse_captions_in_a_tall_video_keep_out_of_the_platform_buttons(self):
        # Proof run 3 (2 Dec 2026, IMG_7230): the verse 94:5 was matched with certainty, but its captions reached
        # 93.6 % of the width; the rule 'Keep out of the platform buttons' (88 %) refused the whole verse step.
        from types import SimpleNamespace
        import rules_engine
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])

        class Line:
            def line(self, sura, verse):
                return "تو بیشک دشواری کے ساتھ آسانی ہے"
        self.editor.set_sequence_settings(width=1080, height=1920, fps=30)
        self.editor.quran_translation = Line()
        self.editor.add_quran_captions(self.clip, [{"sura": 94, "first": 5, "last": 5, "start_ms": 500,
                                                    "end_ms": 4000, "certain": True}])
        spec = next(rule for rule in rules_engine.STARTER if rule["id"] == "starter.shorts.safe_zones")
        rule = SimpleNamespace(id=spec["id"], action=spec["action"], kind=spec["kind"])
        project = self.editor.project
        tracks = {track.id: track.name for track in project.tracks}
        shown = [clip for clip in project.clips if tracks.get(clip.track_id) in (VERSE_TRACK, TRANSLATION_TRACK)]
        self.assertGreaterEqual(len(shown), 2)
        self.assertEqual([finding.text for finding in rules_engine._check_safe_zones(project, rule, {})], [])

    def test_split_and_excerpt_keep_the_text(self):
        text = QURAN.verse(2, 255)
        for limit in (10, 40, 90, 1000):
            self.assertEqual(" ".join(split_text(text, limit)), text)
        tokens = text.split(" ")
        excerpt = verse_excerpt(text, 9, 20)
        self.assertIn(excerpt, text)
        self.assertTrue(excerpt.startswith(tokens[9]))
        self.assertEqual(verse_excerpt(text), text)

    def test_a_verse_recited_in_part_shows_only_that_part(self):
        self.editor.add_quran_captions(self.clip, [{"sura": 2, "first": 255, "last": 255, "start_ms": 1000,
                                                    "end_ms": 8000, "certain": True, "first_word": 9,
                                                    "last_word": 20}])
        shown = " ".join(self.verse_texts())
        self.assertEqual(shown, verse_excerpt(QURAN.verse(2, 255), 9, 20))
        self.assertIn(shown, QURAN.verse(2, 255))
        names = {text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK}
        self.assertEqual(names, {"Al-Baqarah 2:255 (part)"})

    def test_an_uncertain_match_is_a_marker_to_check_and_the_recitation_is_protected(self):
        self.editor.set_source_protected_ranges("src-talk", [[8500, 9500]])
        self.editor.add_quran_captions(self.clip, [{"sura": 1, "first": 2, "last": 4, "start_ms": 2000,
                                                    "end_ms": 9000, "certain": False, "confidence": 0.55}])
        project = self.editor.project
        self.assertEqual(captions_of(project), [], "Nothing shown")
        marker = project.markers[-1]
        self.assertEqual((marker.name, marker.color, marker.position_ms, marker.duration_ms),
                         ("Possible: Al-Fatiha 1:2-4 - check", "orange", 2000, 7000))
        self.assertIn("55 %", marker.comment)
        self.assertEqual(project.source("src-talk").protected_ranges, [[2000, 9500]], "Merged with the old range")

    def test_from_a_plan_or_an_agent_a_certain_match_is_only_marked(self):
        command_layer.run(self.editor, "quran.captions", {"clip_id": self.clip, "matches": [fatiha()]},
                          source_name="plan")
        project = self.editor.project
        self.assertEqual(captions_of(project), [])
        self.assertEqual(project.markers[-1].name, "Possible: Al-Fatiha 1:1-7 - check")
        self.assertIn("only the owner", project.markers[-1].comment)
        with command_layer.source(self.editor, "ui"):
            self.editor.add_quran_captions(self.clip, [fatiha()])
        self.assertEqual(len(self.verse_texts()), 7)

    def test_text_and_wrong_numbers_are_refused_and_nothing_changes(self):
        before = clone_data(self.editor.project)
        cases = [
            [fatiha(text="بسم الله")],                                  # text is never taken
            [fatiha(last=8)],                                           # no verse 1:8
            [fatiha(sura=115)],
            [{"sura": 9, "first": 0, "last": 0, "start_ms": 0, "end_ms": 1000, "certain": True}],  # no Basmala in 9
            [fatiha(start_ms=12000, end_ms=15000)],                     # outside the clip (0-10 s of the media)
            [fatiha(times=[[0, 1]])],                                   # one time per verse
            [fatiha(certain="yes")],
            [],
        ]
        for matches in cases:
            with self.subTest(matches=matches):
                with self.assertRaises(ValueError):
                    self.editor.add_quran_captions(self.clip, matches)
                self.assertEqual(self.editor.project, before)
        with self.assertRaises(ValueError):
            self.editor.add_quran_captions(self.refs["title"], [fatiha()])

    def test_transcript_captions_inside_the_verses_make_room_and_others_stay(self):
        inside = self.editor.add_caption(3000, "a transcription of the verse", 1000)
        outside = self.editor.add_caption(9500, "the speaker's own words", 400)
        self.editor.add_quran_captions(self.clip, [fatiha()])
        ids = {clip.id for clip in self.editor.project.clips}
        self.assertNotIn(inside, ids)
        self.assertIn(outside, ids)

    def test_verse_times_place_each_verse_and_follow_the_clip_on_the_timeline(self):
        editor = self.editor
        talk = editor.project.source("src-talk")
        clip_id = editor.add_clip(talk.id, "v1", start_ms=30000, in_ms=40000, duration_ms=5000)
        times = [[40000 + 500 * index, 40000 + 500 * (index + 1)] for index in range(7)]
        editor.add_quran_captions(clip_id, [fatiha(start_ms=40000, end_ms=43500, times=times)])
        captions = [item for item in captions_of(editor.project) if item[2] == VERSE_TRACK]
        self.assertEqual([(start, end) for start, end, *_ in captions],
                         [(30000 + 500 * index, 30000 + 500 * (index + 1)) for index in range(7)])
        self.assertIn([40000, 43500], editor.project.source("src-talk").protected_ranges)

    # ----- "Only the recited part" (the owner's decision R22 of 14 November)
    def part_verse(self):
        self.editor.quran_translation = FakeKanzulIman()
        self.editor.add_quran_captions(self.clip, [{"sura": 2, "first": 255, "last": 255, "start_ms": 1000,
                                                    "end_ms": 8000, "certain": True, "first_word": 9,
                                                    "last_word": 20}])
        return next(clip for clip in self.editor.project.clips if clip.quran_line)

    def translation_texts(self):
        return [text for _s, _e, track, text in captions_of(self.editor.project) if track == TRANSLATION_TRACK]

    def test_a_verse_recited_in_part_shows_the_whole_kanzul_iman_line_by_default(self):
        caption = self.part_verse()
        line = FakeKanzulIman().line(2, 255)
        self.assertEqual(self.translation_texts(), [f"{line}\nAl-Baqarah 2:255 (part)"])
        self.assertEqual(caption.quran_line, {"sura": 2, "verse": 255, "first": 0, "last": len(line.split()) - 1,
                                              "line": line, "kept": []})
        saved = next(clip for clip in self.editor.project.to_dict()["clips"] if clip["id"] == caption.id)
        self.assertEqual(saved["quran_line"], caption.quran_line, "Saved")

    def test_only_the_recited_part_keeps_some_words_and_never_types_or_reorders(self):
        caption = self.part_verse()
        words = FakeKanzulIman().line(2, 255).split()  # ترجمہ 2:255 کا آزمائشی متن
        before = clone_data(self.editor.project)
        shown = self.editor.keep_quran_words(caption.id, [3, 0, 4])  # Any order: the verified order is kept.
        self.assertEqual(shown, " ".join([words[0], words[3], words[4]]))
        self.assertEqual(self.translation_texts(), [f"{shown}\nAl-Baqarah 2:255 (part)"])
        self.assertEqual(self.editor.project.clip(caption.id).quran_line["kept"], [0, 3, 4])
        self.assertEqual([str(problem) for problem in check(self.editor.project)], [])
        self.assertEqual(self.editor.history()[1], 2, "One undo step")
        self.editor.undo()
        self.assertEqual(self.editor.project, before)
        self.editor.redo()
        self.assertEqual(self.editor.keep_quran_words(caption.id, []), " ".join(words), "[] = the whole line")
        self.assertEqual(self.editor.project.clip(caption.id).quran_line["kept"], [])
        current = clone_data(self.editor.project)
        for bad in ([9], [-1], ["متن"], [1.0], "0,1"):
            with self.subTest(words=bad), self.assertRaises(ValueError):
                self.editor.keep_quran_words(caption.id, bad)
            self.assertEqual(self.editor.project, current)
        with self.assertRaisesRegex(ValueError, "Kanzul Iman caption"):
            self.editor.keep_quran_words(self.refs["title"], [0])
        with self.assertRaisesRegex(ValueError, "Only the owner"):
            command_layer.run(self.editor, "quran.keep_words", {"clip_id": caption.id, "words": [0]},
                              source_name="plan")

    def test_typed_reordered_or_damaged_words_are_refused_on_load(self):
        from project import Project
        caption = self.part_verse()
        self.editor.keep_quran_words(caption.id, [0, 3])
        data = self.editor.project.to_dict()
        record = next(clip for clip in data["clips"] if clip["quran_line"])
        source = next(item for item in data["sources"] if item["id"] == record["source_id"])
        self.assertEqual(Project.from_dict(clone_data(data)).clip(caption.id).quran_line["kept"], [0, 3])
        words = record["quran_line"]["line"].split()
        typed = clone_data(data)
        next(item for item in typed["sources"] if item["id"] == source["id"])["graphic"]["text"] = \
            f"{words[0]} نیا {words[3]}\nAl-Baqarah 2:255 (part)"
        reordered = clone_data(data)
        next(item for item in reordered["sources"] if item["id"] == source["id"])["graphic"]["text"] = \
            f"{words[3]} {words[0]}\nAl-Baqarah 2:255 (part)"
        backwards = clone_data(data)
        next(clip for clip in backwards["clips"] if clip["quran_line"])["quran_line"]["kept"] = [3, 0]
        outside = clone_data(data)
        next(clip for clip in outside["clips"] if clip["quran_line"])["quran_line"]["kept"] = [0, 99]
        changed = clone_data(data)
        next(clip for clip in changed["clips"] if clip["quran_line"])["quran_line"]["line"] = "a b c d e"
        for name, broken in (("typed", typed), ("reordered", reordered), ("backwards", backwards),
                             ("outside", outside), ("changed", changed)):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "Kanzul Iman caption"):
                Project.from_dict(broken)
        older = clone_data(data)
        for clip in older["clips"]:
            clip.pop("quran_line")
        self.assertEqual(Project.from_dict(older).clip(caption.id).quran_line, {}, "Older files load with {}")

    def test_the_captions_are_compared_with_the_kanzul_iman_file(self):
        self.part_verse()
        self.assertEqual(quran_captions.check_lines(self.editor.project, FakeKanzulIman()), [])

        class Other:
            def line(self, sura, verse):
                return "دوسری سطر بالکل مختلف ہے یہاں"
        problems = quran_captions.check_lines(self.editor.project, Other())
        self.assertEqual(len(problems), 1)
        self.assertIn("does not match your Kanzul Iman file", problems[0])

    def test_keep_words_is_registered_for_the_owner_only(self):
        spec = command_layer.get("quran.keep_words")
        self.assertEqual(spec.goals, ())
        self.assertEqual({param.name: param.kind for param in spec.params}, {"clip_id": "str", "words": "list"})

    def test_the_command_is_registered_without_goal_tags(self):
        spec = command_layer.get("quran.captions")
        self.assertEqual(spec.goals, ())
        self.assertEqual({param.name: param.kind for param in spec.params},
                         {"clip_id": "str", "matches": "list", "translation": "bool"})
        self.assertNotIn("text", str(spec.example["args"]["matches"]))



class Schema21Tests(unittest.TestCase):
    def test_schema_21_saves_quran_line_and_a_schema_20_project_loads_without_it(self):
        from project import SCHEMA_VERSION, Project
        self.assertEqual(SCHEMA_VERSION, 21)
        data = Project.new().to_dict()
        self.assertEqual(data["schema_version"], 21)
        old = dict(data, schema_version=20)
        loaded = Project.from_dict(old)
        self.assertTrue(all(clip.quran_line == {} for clip in loaded.clips))
        self.assertEqual(loaded.to_dict()["schema_version"], 21)


if __name__ == "__main__":
    unittest.main()
