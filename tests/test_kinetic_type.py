"""Kinetic type (kinetic_type.py) with Urdu and Arabic text, measured boxes and an Editor without a template library:
right-to-left words run from the right (the first word at the right, coming in first) and are measured with the
font the renderer draws them with (Noto Nastaliq Urdu for Urdu); left-to-right text is laid out as before; a new
size, font or word re-measures the instance's boxes (template_format.instantiate), so a bigger word is not cut
off; kinetic.insert works in a plain Editor(Project.new(...)) with a library kept in memory. Offscreen Qt, no
network, no owner data; Qt's font list is put back after the module (the leak guard counts it)."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont, QFontDatabase, QFontMetricsF
from PySide6.QtWidgets import QApplication

import chart_generator as cg
import command_catalog
import fonts
import kinetic_type as kt
from command_fixtures import fixture_template_store
from composition_data import checked_project
from project import Editor, Project, clone_data
from template_format import TemplateError, instantiate, problems

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()

URDU = "اللہ کی رحمت سب پر ہے"   # "Allah's mercy is on everyone": six words.
_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())
    fonts.register()


def tearDownModule():
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it.


def _words(project) -> list:
    """[(name, graphic, clip)] of the word / line layers, in their order."""
    clips = {clip.source_id: clip for clip in project.clips}
    found = [(source.name, source.graphic, clips[source.id]) for source in project.sources
             if source.name.split(" ")[0] in ("Word", "Line")]
    return sorted(found, key=lambda item: int(item[0].split(" ")[1]))


def _renderer_metrics(family: str, size: float) -> QFontMetricsF:
    """The metrics of the font graphics_renderer draws a bold text layer with."""
    font = QFont(family)
    font.setPixelSize(max(1, round(size)))
    font.setBold(True)
    return QFontMetricsF(font)


def _inner(editor, clip_id):
    return checked_project(editor.project.source(editor.project.clip(clip_id).source_id).graphic.composition)


class RightToLeftTests(unittest.TestCase):
    def test_an_urdu_sentence_runs_from_the_right_and_its_first_word_comes_in_first(self):
        for personality in kt.PERSONALITIES:
            with self.subTest(personality=personality):
                template = kt.kinetic_template(URDU, personality=personality, duration_ms=4000)
                self.assertEqual(problems(template), [])
                words = _words(checked_project(template["composition"]))
                self.assertEqual([graphic.text for _, graphic, _ in words], URDU.split())
                starts = [clip.start_ms for _, _, clip in words]
                self.assertEqual(starts, sorted(starts), "Word 1 comes in first")
                self.assertEqual(len(set(starts)), len(starts))
                first_line = [graphic for _, graphic, _ in words if graphic.y == words[0][1].y]
                self.assertGreater(len(first_line), 1)
                xs = [graphic.x for graphic in first_line]
                self.assertEqual(xs, sorted(xs, reverse=True), "Right to left: each word left of the one before")
                for right, left in zip(first_line, first_line[1:]):
                    self.assertLessEqual(left.x + left.width, right.x + 0.5, "The words do not overlap")
                self.assertTrue(template["generator"]["rtl"])
                if personality == "slide":
                    slide = words[0][2].effects[0].keyframes["x"][0].value
                    self.assertGreater(slide, 0, "A right-to-left slide comes in from the right")
        self.assertTrue(kt.is_rtl(URDU))
        self.assertTrue(kt.is_rtl("اللہ کی رحمت - Allah"), "More Urdu letters than Latin ones")
        self.assertFalse(kt.is_rtl("The word رحمت means mercy"))
        self.assertFalse(kt.is_rtl("Every word comes in"))
        boxes = kt.layout(["one", "two"], 1000, 500, size=50)
        mirrored = kt.layout(["one", "two"], 1000, 500, size=50, rtl=True)
        self.assertAlmostEqual(mirrored[0]["x"] + mirrored[0]["w"], boxes[1]["x"] + boxes[1]["w"], delta=0.11,
                               msg="The same line, mirrored: the first word at the right end")
        self.assertAlmostEqual(mirrored[1]["x"], boxes[0]["x"], delta=0.11)

    def test_urdu_words_are_measured_with_the_nastaliq_font_the_renderer_uses(self):
        template = kt.kinetic_template(URDU, duration_ms=4000)
        words = _words(checked_project(template["composition"]))
        self.assertTrue(all(graphic.font_family == fonts.URDU_FONT for _, graphic, _ in words))
        font = next(p for p in template["parameters"] if p["key"] == "font")
        self.assertEqual(font["default"], fonts.URDU_FONT, "The font value keeps the Nastaliq font")
        if not QFontDatabase.hasFamily(fonts.URDU_FONT):
            self.skipTest("Noto Nastaliq Urdu is not here, so its widths cannot be checked.")
        size = words[0][1].font_size
        metrics = _renderer_metrics(fonts.URDU_FONT, size)
        for _, graphic, _ in words:
            self.assertAlmostEqual(graphic.width, metrics.horizontalAdvance(graphic.text) + 0.3 * size, delta=0.1,
                                   msg=graphic.text)
            self.assertGreaterEqual(graphic.height, metrics.height() - 0.1, "The tall Nastaliq line is not cut off")

    def test_left_to_right_text_is_laid_out_as_before(self):
        template = kt.kinetic_template("Every word comes in", personality="slide", duration_ms=4000)
        words = _words(checked_project(template["composition"]))
        xs = [graphic.x for _, graphic, _ in words]
        self.assertEqual(xs, sorted(xs), "Left to right")
        self.assertTrue(all(graphic.font_family == cg.FONT for _, graphic, _ in words))
        size = words[0][1].font_size
        self.assertTrue(all(graphic.height == round(size * 1.3, 1) for _, graphic, _ in words))
        self.assertNotIn("rtl", template["generator"])
        self.assertLess(words[0][2].effects[0].keyframes["x"][0].value, 0, "A slide still comes from the left")
        self.assertEqual(template["id"], cg.digest_id("kinetic", "Every word comes in".split(), "slide", "word",
                                                      kt.timings(4, 4000), 4000, "16:9"), "The same id as before")
        boxes = kt.layout(["one", "two"], 1000, 500, size=50)
        space = kt.measure(" ", cg.FONT, 50)
        self.assertAlmostEqual(boxes[1]["x"], boxes[0]["x"] + boxes[0]["w"] + space, delta=0.11)


class MeasureAgainTests(unittest.TestCase):
    def test_a_new_size_or_word_is_measured_again_so_nothing_is_cut_off(self):
        editor = Editor(Project.new("Kinetic"))
        editor.template_store = fixture_template_store()
        clip_id = editor.insert_kinetic_type("Together we stand", personality="pop", duration_ms=3000)
        before = _words(_inner(editor, clip_id))
        editor.set_template_values(clip_id, {"size": 200})
        project = _inner(editor, clip_id)
        words = _words(project)
        for (_, old, _), (_, graphic, clip) in zip(before, words):
            self.assertEqual(graphic.font_size, 200)
            needed = kt.measure(graphic.text, graphic.font_family, 200)
            self.assertGreaterEqual(graphic.width, needed, f"'{graphic.text}' fits its box at the new size")
            self.assertGreater(graphic.width, old.width)
            self.assertGreaterEqual(graphic.height, 200 * 1.3 - 0.1)
            transform = clip.effects[0]
            self.assertAlmostEqual(transform.params["anchor_x"], (graphic.x + graphic.width / 2) / project.width,
                                   delta=1e-3, msg="The pop grows about the word's new centre")
        rows = {}
        for _, graphic, _ in words:
            rows.setdefault(graphic.y, []).append(graphic)
        for row in rows.values():
            row.sort(key=lambda graphic: graphic.x)
            for left, right in zip(row, row[1:]):
                self.assertLessEqual(left.x + left.width, right.x + 0.5, "The bigger words do not overlap")
        editor.set_template_values(clip_id, {"word_1": "Togetherness"})
        first = _words(_inner(editor, clip_id))[0][1]
        self.assertEqual(first.text, "Togetherness")
        self.assertGreaterEqual(first.width, kt.measure("Togetherness", first.font_family, first.font_size))

    def test_line_by_line_keeps_each_line_and_the_defaults_keep_the_made_boxes(self):
        text = "The first line of this title is long enough to wrap onto a second line here"
        template = kt.kinetic_template(text, by="line", duration_ms=4000)
        made = _words(checked_project(template["composition"]))
        self.assertGreater(len(made), 1)
        same = _words(checked_project(instantiate(template, {})))
        self.assertEqual([(g.x, g.y, g.width, g.height) for _, g, _ in same],
                         [(g.x, g.y, g.width, g.height) for _, g, _ in made], "Unchanged values: the made boxes")
        bigger = _words(checked_project(instantiate(template, {"size": 120})))
        self.assertEqual(len(bigger), len(made))
        ys = [graphic.y for _, graphic, _ in bigger]
        self.assertEqual(ys, sorted(ys))
        self.assertEqual(len(set(ys)), len(ys), "Each line stays a line of its own")
        for _, graphic, _ in bigger:
            self.assertGreaterEqual(graphic.width, kt.measure(graphic.text, graphic.font_family, 120))


class NoLibraryTests(unittest.TestCase):
    def test_kinetic_insert_works_in_an_editor_without_a_template_library(self):
        editor = Editor(Project.new("Script"))
        self.assertIsNone(editor.template_store)
        before = clone_data(editor.project)
        clip_id = editor.insert_kinetic_type("Every word comes in", personality="drop", duration_ms=3000,
                                             start_ms=500)
        self.assertIsInstance(editor.template_store, kt.MemoryTemplateStore)
        self.assertEqual(editor.project.clip(clip_id).start_ms, 500)
        self.assertEqual(cg.generator_of(editor, clip_id)["kind"], "kinetic")
        editor.set_template_values(clip_id, {"word_1": "All"})
        self.assertEqual(_words(_inner(editor, clip_id))[0][1].text, "All")
        self.assertEqual(len(editor.template_store.list()), 1)
        editor.undo()
        editor.undo()
        self.assertEqual(editor.project, before)
        with self.assertRaisesRegex(TemplateError, "No template"):
            editor.template_store.get("tpl-000000000000")
        template = editor.template_store.get(editor.template_store.list()[0]["id"])
        with self.assertRaisesRegex(TemplateError, "in memory"):
            editor.template_store.save(template, assets={"a.png": "a.png"})


if __name__ == "__main__":
    unittest.main()
