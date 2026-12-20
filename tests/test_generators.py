"""The generators (plan v2 Phase C "Chart, counter, callout and kinetic-type generators"): chart_generator,
counter_generator and kinetic_type make valid template format v2 templates from data; their values round-trip
through the format's check; the four commands (chart.insert, counter.insert, callout.insert, kinetic.insert) place
an instance as one undo and a rendered frame of each at a small size is not blank (media_engine.render_frame on a
tiny sequence); a replaced instance is one undo too; the catalog entries exist. No network, no owner data."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import chart_generator as cg
import command_catalog
import command_layer
import counter_generator as cn
import kinetic_type as kt
from command_fixtures import FIXTURES, fixture_template_store
from composition_data import checked_project
from media_engine import render_frame
from project import Editor, Project, clone_data
from project_validator import check
from template_format import TemplateError, check_values, defaults, instantiate, problems
from ui_command_catalog import UI_COMMANDS

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()


def _layers(template: dict) -> dict:
    project = checked_project(template["composition"])
    return {source.name: source for source in project.sources}


def _lit(png) -> int:
    image = QImage(str(png))
    return sum(1 for x in range(0, image.width(), 4) for y in range(0, image.height(), 4)
               if QColor(image.pixel(x, y)).lightness() > 40)


class DataTests(unittest.TestCase):
    def test_pasted_lines_and_csv_become_labels_and_values(self):
        labels, values = cg.parse_data("Month, Views\nJan, 1,200\nFeb;1800\nMar\t900\nApr 2400\n\"Cairo, Egypt\", 12")
        self.assertEqual(labels, ["Jan", "Feb", "Mar", "Apr", "Cairo, Egypt"])
        self.assertEqual(values, [1200.0, 1800.0, 900.0, 2400.0, 12.0])
        self.assertEqual(cg.parse_data("ایک, ۱۲۵"), (["ایک"], [125.0]))
        with self.assertRaisesRegex(ValueError, "has no number"):
            cg.parse_data("Jan, 12\nFeb, many")
        with self.assertRaisesRegex(ValueError, "at most 12"):
            cg.parse_data("\n".join(f"L{i}, {i}" for i in range(13)))
        with self.assertRaisesRegex(ValueError, "No data yet"):
            cg.parse_data("  \n")

    def test_numbers_are_written_with_separators_prefix_suffix_and_digits(self):
        self.assertEqual(cg.format_number(1200), "1,200")
        self.assertEqual(cg.format_number(1200.5), "1,200.5")
        self.assertEqual(cg.format_number(35, unit="%"), "35%")
        self.assertEqual(cg.format_number(1200, unit="km"), "1,200 km")
        self.assertEqual(cg.format_number(1234.5, decimals=2, prefix="$"), "$1,234.50")
        self.assertEqual(cg.format_number(1234, digits="urdu"), "۱,۲۳۴")
        self.assertEqual(cg.format_number(7, digits="eastern"), "٧")
        self.assertEqual(cg.parse_number("۱,۲۳۴ km"), 1234.0)
        self.assertIsNone(cg.parse_number("many"))


class ChartTemplateTests(unittest.TestCase):
    def test_each_kind_is_a_valid_template_whose_words_are_its_values(self):
        for kind in cg.KINDS:
            template = cg.chart_template(kind, ["Jan", "Feb", "Mar"], [12, 18, 9], title="Views", unit="k")
            self.assertEqual(problems(template), [], kind)
            self.assertEqual(template["generator"]["chart"], kind)
            self.assertEqual(template["generator"]["values"], [12.0, 18.0, 9.0])
            values = defaults(template)
            self.assertEqual(values["title"], "Views")
            self.assertEqual((values["label_1"], values["value_2"]), ("Jan", "18 k"))
            keys = {p["key"] for p in template["parameters"]}
            self.assertTrue({"title", "label_3", "value_3", "text_color", "font", "length"} <= keys, keys)
            if kind == "pie":
                self.assertIn("color_1", keys)
                self.assertNotIn("unit", keys)
                roles = {p["key"]: p.get("brand_role") for p in template["parameters"]}
                self.assertEqual((roles["color_1"], roles["color_2"], roles.get("color_3")),
                                 ("primary", "accent", None))
            else:
                self.assertTrue({"unit", "accent"} <= keys)
            # The values round-trip through the format's check and reach their layers.
            checked = check_values(template, {"label_2": "February", "value_2": "18,000 k", "title": "New"})
            self.assertEqual(checked["label_2"], "February")
            instance = checked_project(instantiate(template, checked, size=(320, 180)))
            names = {source.name: source for source in instance.sources}
            text_layer = "Legend 2" if kind == "pie" else "Label 2"
            self.assertEqual(names[text_layer].graphic.text, "February")
            self.assertEqual(names["Value 2"].graphic.text, "18,000 k")
            self.assertEqual(names["Title"].graphic.text, "New")
            self.assertEqual([str(v) for v in check(instance)], [])

    def test_bars_grow_the_line_draws_on_and_slices_sweep_through_path_keyframes(self):
        bar = _layers(cg.chart_template("bar", ["a", "b"], [10, 5]))
        grow, still = bar["Bar 1 grow"].graphic, bar["Bar 1"].graphic
        self.assertEqual(grow.kind, "path")
        self.assertEqual([k[0] for k in grow.path_keyframes], [0, cg.GROW_MS])
        self.assertTrue(all(node[1] == 1 for node in grow.path_keyframes[0][1]), "Flat at the baseline first")
        self.assertEqual((still.kind, still.height), ("rectangle", grow.height))
        self.assertGreater(bar["Bar 1"].graphic.height, bar["Bar 2"].graphic.height, "10 is taller than 5")
        line = _layers(cg.chart_template("line", ["a", "b", "c"], [1, 3, 2]))
        draw = line["Line draw"].graphic
        self.assertFalse(draw.path_closed)
        self.assertFalse(draw.fill_enabled)
        self.assertEqual(len(draw.path_keyframes), 3)
        self.assertEqual(draw.path_keyframes[0][1][2], draw.path_keyframes[0][1][0],
                         "Every node starts at the first point")
        self.assertEqual(draw.path_keyframes[-1][1], draw.path_points, "Fully drawn at the end")
        pie = _layers(cg.chart_template("pie", ["a", "b"], [75, 25]))
        sweep = pie["Slice 1 sweep"].graphic
        self.assertEqual(len(sweep.path_keyframes), cg.SWEEP_STEPS + 1)
        self.assertTrue(all(len(k[1]) == len(sweep.path_points) for k in sweep.path_keyframes))
        self.assertEqual(sweep.path_keyframes[-1][1], sweep.path_points)
        self.assertIn("Swatch 2", pie)

    def test_twelve_items_fit_the_format_and_the_same_data_gives_the_same_id(self):
        labels, values = [f"L{i}" for i in range(12)], [i + 1 for i in range(12)]
        for kind in cg.KINDS:
            template = cg.chart_template(kind, labels, values, aspect="9:16")
            self.assertEqual(problems(template), [], kind)
            self.assertLessEqual(len(template["parameters"]), 40)
            same = cg.chart_template(kind, labels, values, aspect="9:16", title="Other")
            self.assertEqual(template["id"], same["id"], "The title is a value, not part of the template")
            self.assertNotEqual(template["id"], cg.chart_template(kind, labels, values)["id"],
                                "Another aspect, another template")
        with self.assertRaisesRegex(ValueError, "at least one value above zero"):
            cg.chart_template("pie", ["a"], [0])
        with self.assertRaisesRegex(ValueError, "1 to 12"):
            cg.chart_template("bar", labels + ["more"], values + [1])
        with self.assertRaisesRegex(ValueError, "not a number"):
            cg.chart_template("bar", ["a"], ["x"])


class CounterAndCalloutTests(unittest.TestCase):
    def test_the_count_has_at_most_one_step_per_frame_and_eases_its_values(self):
        plan = cn.steps(0, 100, 2250)
        self.assertEqual((plan[0], plan[-1]), ((0, 0.0), (2250, 100.0)))
        self.assertLessEqual(len(plan), cn.MAX_STEPS)
        self.assertGreater(plan[1][1] - plan[0][1], plan[-1][1] - plan[-2][1], "Ease out: fast first, then settling")
        self.assertEqual(len(cn.steps(1, 4, 3000)), 4, "Never more steps than distinct whole values")
        self.assertEqual(cn.steps(5, 5, 1000), [(0, 5.0)])
        self.assertEqual(len(cn.steps(0, 1, 3000, decimals=1)), 11)
        linear = cn.steps(0, 100, 1000, easing="linear")
        self.assertAlmostEqual(linear[len(linear) // 2][1], 50.0, delta=4)

    def test_the_counter_template_is_valid_and_shows_the_numbers_in_the_chosen_digits(self):
        template = cn.counter_template(0, 1234567, prefix="$", digits="urdu", duration_ms=3000)
        self.assertEqual(problems(template), [])
        layers = _layers(template)
        counts = sorted((name for name in layers if name.startswith("Count ")), key=lambda n: int(n.split()[1]))
        self.assertEqual(layers[counts[0]].graphic.text, "$۰")
        self.assertEqual(layers[counts[-1]].graphic.text, "$۱,۲۳۴,۵۶۷")
        project = checked_project(template["composition"])
        tracks = {clip.track_id for clip in project.clips}
        self.assertEqual(len(tracks), 1, "All steps follow one another on one track")
        last = max(project.clips, key=lambda c: c.start_ms)
        self.assertEqual(last.end_ms, 3000)
        self.assertEqual({p["key"] for p in template["parameters"]}, {"text_color", "font", "size", "length"})
        self.assertEqual(template["generator"]["end"], 1234567.0)
        with self.assertRaisesRegex(ValueError, "Decimals"):
            cn.counter_template(0, 1, decimals=9)

    def test_callouts_point_at_the_place_with_a_label_for_each_shape(self):
        for shape in cn.CALLOUT_SHAPES:
            template = cn.callout_template("Look here", 1400, 300, 200, shape=shape)
            self.assertEqual(problems(template), [], shape)
            layers = _layers(template)
            self.assertEqual(layers["Label"].graphic.text, "Look here")
            if shape == "arrow":
                self.assertEqual(layers["Arrow head"].graphic.kind, "path")
                self.assertFalse(layers["Arrow line"].graphic.fill_enabled)
            else:
                ring = layers["Ring"].graphic
                self.assertEqual(ring.kind, "ellipse" if shape == "circle" else "rectangle")
                self.assertFalse(ring.fill_enabled)
                self.assertEqual((ring.x + ring.width / 2, ring.y + ring.height / 2), (1400, 300))
                self.assertLess(layers["Label"].graphic.x, ring.x, "The label sits on the side with room (left)")
            self.assertEqual(check_values(template, {"label": "Here"})["label"], "Here")
        left = _layers(cn.callout_template("x", 200, 300, 100, shape="circle"))
        self.assertGreater(left["Label"].graphic.x, 250, "A place on the left gets its label on the right")


class KineticTypeTests(unittest.TestCase):
    def test_words_are_timed_to_the_transcript_or_evenly(self):
        self.assertEqual(kt.timings(4, 4000), [(0, 800), (800, 1600), (1600, 2400), (2400, 3200)])
        times = [[100, 400], [500, 900], [1000, 1500]]
        self.assertEqual(kt.timings(3, 2000, times), [(100, 400), (500, 900), (1000, 1500)])
        self.assertEqual(kt.timings(2, 2000, times)[0], (0, 600), "Times that do not match the words: even")
        with self.assertRaisesRegex(ValueError, "at most 36"):
            kt.words_of(" ".join(["w"] * 37))

    def test_each_personality_makes_a_valid_template_with_every_word_as_a_value(self):
        text = "Every word of this title comes in one by one"
        for personality in kt.PERSONALITIES:
            template = kt.kinetic_template(text, personality=personality, duration_ms=4000)
            self.assertEqual(problems(template), [], personality)
            keys = [p["key"] for p in template["parameters"]]
            self.assertEqual(keys[:10], [f"word_{i}" for i in range(1, 11)])
            layers = _layers(template)
            project = checked_project(template["composition"])
            starts = sorted(clip.start_ms for clip in project.clips)
            self.assertEqual(starts[0], 0)
            self.assertEqual(len(set(starts)), 10, "One by one")
            word = layers["Word 3"].graphic
            clip = next(c for c in project.clips if c.source_id == layers["Word 3"].id)
            if personality == "typewriter":
                self.assertGreater(word.reveal_cps, 0)
                self.assertEqual(clip.effects, [])
            else:
                kinds = [effect.kind for effect in clip.effects]
                self.assertEqual(kinds, ["transform", "fade"])
                animated = {"pop": "scale", "slide": "x", "drop": "y"}[personality]
                self.assertIn(animated, clip.effects[0].keyframes)
            self.assertEqual(template["generator"]["timed"], False)
        timed = kt.kinetic_template("one two three", word_times=[[100, 400], [500, 900], [3800, 4100]],
                                    duration_ms=4000)
        self.assertEqual(problems(timed), [])
        self.assertEqual(timed["duration_ms"], 3800 + kt.TAIL_MS, "The last word stays at least the tail")
        self.assertTrue(timed["generator"]["timed"])
        lines = kt.kinetic_template(text, by="line", duration_ms=4000)
        self.assertEqual(problems(lines), [])
        self.assertTrue(all(p["key"].startswith("line_") or p["key"] in ("text_color", "font", "size", "length")
                            for p in lines["parameters"]))
        self.assertLessEqual(len([p for p in lines["parameters"] if p["key"].startswith("line_")]), 4)
        self.assertEqual(check_values(timed, {"word_2": "deux"})["word_2"], "deux")


class CommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-generators-"))

    def _editor(self) -> Editor:
        editor = Editor(Project.new("Tiny"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        fresh = Editor(editor.project)
        fresh.template_store = fixture_template_store()
        return fresh

    def test_the_four_commands_are_registered_with_examples_on_the_templates_fixture(self):
        for command_id in ("chart.insert", "counter.insert", "callout.insert", "kinetic.insert"):
            spec = command_layer.get(command_id)
            self.assertEqual(spec.example["fixture"], "templates", command_id)
            self.assertEqual(spec.example["expect"], "change")
            self.assertTrue(spec.goals, command_id)
        self.assertIn("templates", FIXTURES)
        for ui_id in ("chart", "counter", "callout", "kinetic_type"):
            self.assertIn(ui_id, UI_COMMANDS)

    def test_each_generator_inserts_one_undo_and_renders_a_frame_that_is_not_blank(self):
        editor = self._editor()
        before = clone_data(editor.project)
        cases = (
            ("bar", lambda: editor.insert_chart("bar", ["Jan", "Feb", "Mar"], [12, 18, 9], title="Views", unit="k",
                                                start_ms=1000), 4000),
            ("line", lambda: editor.insert_chart("line", ["Jan", "Feb", "Mar", "Apr"], [12, 18, 9, 20],
                                                 start_ms=1000), 4000),
            ("pie", lambda: editor.insert_chart("pie", ["A", "B", "C"], [50, 30, 20], title="Share",
                                                start_ms=1000), 4000),
            ("counter", lambda: editor.insert_counter(0, 12500, prefix="$", duration_ms=3000, start_ms=1000), 2500),
            ("callout", lambda: editor.insert_callout("Look here", 200, 60, 50, shape="arrow", start_ms=1000), 3000),
            ("kinetic", lambda: editor.insert_kinetic_type("Every word comes in", personality="slide",
                                                           duration_ms=3000, start_ms=1000), 3500),
        )
        for name, call, at in cases:
            with self.subTest(generator=name):
                clip_id = call()
                clip = editor.project.clip(clip_id)
                source = editor.project.source(clip.source_id)
                self.assertTrue(source.is_composition)
                self.assertTrue(source.graphic.template["id"].startswith("tpl-"))
                self.assertEqual(clip.start_ms, 1000)
                self.assertEqual(editor.project.track(clip.track_id).name, source.name, "On its own new track")
                self.assertEqual([str(v) for v in check(editor.project)], [])
                self.assertEqual(len(editor._undo), 1, "One undo")
                record = cg.generator_of(editor, clip_id)
                self.assertEqual(record["kind"], "chart" if name in cg.KINDS else name)
                png = render_frame(editor.project, at, self.root / f"{name}.png", overwrite=True)
                self.assertGreater(_lit(png), 10, f"The {name} frame is not blank")
                editor.undo()
                self.assertEqual(editor.project, before, "Undo restores the project exactly")
                editor._redo.clear()
        self.assertEqual(len(editor.template_store.list()), 2 + 6, "One library template per generated instance")

    def test_every_generator_works_in_an_editor_without_a_template_library(self):
        """A script or headless Editor has no template library: each generator gets one kept in memory (the same
        fallback kinetic.insert had), and the placed instance is still a generated one."""
        from template_format import MemoryTemplateStore
        cases = (
            ("chart", lambda editor: editor.insert_chart("bar", ["Jan", "Feb"], [3, 5], start_ms=0)),
            ("counter", lambda editor: editor.insert_counter(0, 100, duration_ms=2000, start_ms=0)),
            ("callout", lambda editor: editor.insert_callout("Look", 100, 40, 40, shape="arrow", start_ms=0)),
            ("kinetic", lambda editor: editor.insert_kinetic_type("Two words", duration_ms=2000, start_ms=0)),
        )
        for name, call in cases:
            with self.subTest(generator=name):
                editor = Editor(Project.new("Plain"))
                editor.set_sequence_settings(width=320, height=180, fps=30)
                self.assertIsNone(getattr(editor, "template_store", None))
                clip_id = call(editor)
                self.assertIsInstance(editor.template_store, MemoryTemplateStore)
                self.assertEqual(cg.generator_of(editor, clip_id)["kind"], name)
                self.assertEqual([str(v) for v in check(editor.project)], [])

    def test_the_brand_kit_colours_the_chart_and_the_values_stay_editable(self):
        from command_fixtures import brand_kit_fixture
        editor, refs = FIXTURES["templates"]()
        kit = brand_kit_fixture()
        editor.template_store.kit_lookup = lambda kit_id: kit if kit_id == kit["id"] else None
        editor.apply_brand_kit(kit)
        clip_id = editor.insert_chart("bar", ["a", "b"], [1, 2], start_ms=20000)
        source = editor.project.source(editor.project.clip(clip_id).source_id)
        values = source.graphic.template["values"]
        self.assertEqual(values["accent"], kit["colors"]["accent"].lower())
        self.assertEqual(values["text_color"], kit["colors"]["text"].lower())
        editor.set_template_values(clip_id, {"label_1": "Alpha", "value_1": "one"})
        inner = checked_project(editor.project.source(editor.project.clip(clip_id).source_id).graphic.composition)
        names = {s.name: s for s in inner.sources}
        self.assertEqual((names["Label 1"].graphic.text, names["Value 1"].graphic.text), ("Alpha", "one"))
        self.assertEqual(cg.chart_data(cg.generator_of(editor, clip_id))["labels"], ["Alpha", "b"])

    def test_a_replaced_instance_is_one_undo_and_keeps_its_place(self):
        editor = self._editor()
        old = editor.insert_chart("bar", ["a", "b"], [1, 2], start_ms=1500)
        before = clone_data(editor.project)
        new = editor.insert_counter(0, 10, start_ms=0, replace_clip_id=old)
        self.assertEqual(editor.project.clip(new).start_ms, 1500, "The new instance takes the old one's place")
        self.assertEqual(editor.project.clip(new).track_id, before.clip(old).track_id)
        self.assertFalse(any(clip.id == old for clip in editor.project.clips))
        self.assertEqual(len(editor._undo), 2)
        editor.undo()
        self.assertEqual(editor.project, before)
        with self.assertRaisesRegex(ValueError, "at least"):
            editor.insert_chart("bar", [f"L{i}" for i in range(12)], list(range(12)), duration_ms=1000)
        with self.assertRaisesRegex(ValueError, "one of"):
            editor.insert_callout("x", 1, 1, shape="star")
        with self.assertRaisesRegex(TemplateError, "No template"):
            editor.template_store.get("tpl-000000000000")


if __name__ == "__main__":
    unittest.main()
