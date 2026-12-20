"""The template commands (order of work step 11): template.insert, template.values, template.save,
template.delete and template.list as Editor methods on the "templates" fixture (its own temporary library), with
exact undo, the Brand Kit binding through the project's kit, instances that outlive their template, and the
planner's view of them."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import auto_plan
import command_catalog
import command_layer
from command_fixtures import FIXTURES, brand_kit_fixture, prepare
from composition_data import checked_project
from project import Editor, clone_data
from project_validator import check
from template_format import EXAMPLES, TemplateError, example_template

command_catalog.install_commands()


def _instance(editor, clip_id):
    clip = editor.project.clip(clip_id)
    source = editor.project.source(clip.source_id)
    return clip, source, checked_project(source.graphic.composition)


def _layer(project, name):
    return next(source for source in project.sources if source.name == name)


class TemplateCommandTests(unittest.TestCase):
    def test_the_five_commands_are_registered_with_examples_on_the_templates_fixture(self):
        ids = {"template.insert", "template.values", "template.save", "template.delete", "template.list"}
        self.assertTrue(ids <= set(command_layer.REGISTRY))
        for command_id in ids:
            spec = command_layer.get(command_id)
            self.assertEqual(spec.example["fixture"], "templates", command_id)
        self.assertIn("templates", FIXTURES)
        self.assertEqual(command_layer.get("template.save").example["expect"], "same")
        self.assertEqual(command_layer.get("template.insert").example["expect"], "change")

    def test_insert_makes_an_instance_clip_with_its_record_in_one_undo(self):
        editor, refs = FIXTURES["templates"]()
        before = clone_data(editor.project)
        tracks = len(editor.project.tracks)
        clip_id = editor.insert_template(refs["template"], {"name": "Amina Khan", "accent": "#ff0000"}, start_ms=20000)
        clip, source, child = _instance(editor, clip_id)
        self.assertEqual((clip.start_ms, clip.duration_ms), (20000, 5000))
        self.assertEqual(len(editor.project.tracks), tracks + 1, "On a new track")
        self.assertEqual(editor.project.track(clip.track_id).name, "Lower third")
        self.assertTrue(source.is_composition)
        self.assertEqual(source.graphic.template["id"], refs["template"])
        self.assertEqual(source.graphic.template["aspect"], "16:9")
        self.assertEqual(source.graphic.template["values"]["name"], "Amina Khan")
        self.assertEqual(source.graphic.template["values"]["role"], "What they do", "Defaults fill the rest")
        self.assertEqual(_layer(child, "Name").graphic.text, "Amina Khan")
        self.assertEqual(_layer(child, "Accent").graphic.color, "#ff0000")
        self.assertEqual([str(v) for v in check(editor.project)], [])
        self.assertEqual(len(editor._undo), 1)
        editor.undo()
        self.assertEqual(editor.project, before, "One undo restores the project exactly")
        editor.redo()
        self.assertEqual(editor.project.clip(clip_id).duration_ms, 5000)
        with self.assertRaisesRegex(TemplateError, "outside 24..160"):
            editor.insert_template(refs["template"], {"size": 999})
        with self.assertRaisesRegex(TemplateError, "No template"):
            editor.insert_template("tpl-000000000000")
        with self.assertRaisesRegex(ValueError, "video track"):
            editor.insert_template(refs["template"], track_id="a1")
        on_v2 = editor.insert_template(refs["template"], start_ms=30000, track_id="v2")
        self.assertEqual(editor.project.clip(on_v2).track_id, "v2")
        bare = Editor(editor.project)  # No library of its own, and none open on the class.
        with mock.patch.object(Editor, "template_store", None),                 self.assertRaisesRegex(ValueError, "library is not open"):
            bare.insert_template(refs["template"])

    def test_the_instance_follows_the_sequence_shape(self):
        editor, refs = FIXTURES["templates"]()
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        vertical = editor.insert_template(refs["template"])
        _clip, source, child = _instance(editor, vertical)
        self.assertEqual((child.width, child.height), (1080, 1920))
        self.assertEqual(source.graphic.template["aspect"], "9:16")
        steps = editor.insert_template(refs["steps_template"], start_ms=10000)
        _clip, source, child = _instance(editor, steps)
        self.assertEqual((child.width, child.height), (1080, 1920), "A 16:9-only template is fitted")
        editor.set_sequence_settings(width=1280, height=720, fps=30)
        small = editor.insert_template(refs["template"], start_ms=40000, aspect="16:9")
        _clip, _source, child = _instance(editor, small)
        self.assertEqual((child.width, child.height), (1280, 720))

    def test_values_re_instantiate_and_merge_with_the_instance(self):
        editor, refs = FIXTURES["templates"]()
        clip_id = editor.insert_template(refs["template"], {"name": "First", "role": "Editor"}, start_ms=1000)
        after_insert = clone_data(editor.project)
        editor.set_template_values(clip_id, {"name": "Second", "length": 8000})
        clip, source, child = _instance(editor, clip_id)
        self.assertEqual(_layer(child, "Name").graphic.text, "Second")
        self.assertEqual(_layer(child, "Role").graphic.text, "Editor", "Keys left out keep the instance's values")
        self.assertEqual(source.graphic.template["values"]["role"], "Editor")
        self.assertEqual((clip.duration_ms, source.duration_ms, child.duration_ms), (8000, 8000, 8000))
        self.assertEqual(len(editor._undo), 2)
        editor.undo()
        self.assertEqual(editor.project, after_insert, "One undo restores the instance exactly")
        editor.redo()
        # Hand edits inside the instance are replaced by the next value change (the panel says so).
        edited = checked_project(editor.project.source(editor.project.clip(clip_id).source_id).graphic.composition)
        _layer(edited, "Role").graphic.text = "Edited by hand"
        editor.update_composition(editor.project.clip(clip_id).source_id, edited)
        editor.set_template_values(clip_id, {"accent": "#00ff00"})
        _clip, _source, child = _instance(editor, clip_id)
        self.assertEqual(_layer(child, "Role").graphic.text, "Editor")
        self.assertEqual(_layer(child, "Accent").graphic.color, "#00ff00")
        with self.assertRaisesRegex(ValueError, "not a template instance"):
            editor.set_template_values(refs["title"], {"name": "x"})
        with self.assertRaisesRegex(TemplateError, "Unknown value"):
            editor.set_template_values(clip_id, {"nope": 1})
        with self.assertRaisesRegex(ValueError, "object"):
            editor.set_template_values(clip_id, "name=x")

    def test_an_instance_outlives_its_template_but_its_values_are_then_locked(self):
        editor, refs = FIXTURES["templates"]()
        clip_id = editor.insert_template(refs["template"], start_ms=0)
        depth = len(editor._undo)
        self.assertEqual(editor.delete_template(refs["template"]), refs["template"])
        self.assertEqual(len(editor._undo), depth, "The library's own data: no history step")
        self.assertEqual(editor.list_templates(), [refs["steps_template"]])
        self.assertEqual([str(v) for v in check(editor.project)], [], "The instance is still a valid composition")
        with self.assertRaisesRegex(ValueError, "left the library"):
            editor.set_template_values(clip_id, {"name": "x"})
        _clip, source, child = _instance(editor, clip_id)
        self.assertTrue(source.is_composition)
        child.name = "Edited by hand"
        editor.update_composition(source.id, child)  # Still an ordinary editable composition.
        with self.assertRaisesRegex(TemplateError, "No template"):
            editor.delete_template(refs["template"])

    def test_save_validates_assigns_an_id_and_lists_it(self):
        editor, refs = FIXTURES["templates"]()
        before = clone_data(editor.project)
        template = example_template("Lower third")
        template.update(id="", name="Saved copy")
        ident = editor.save_template(template)
        self.assertRegex(ident, r"^tpl-[0-9a-f]{12}$")
        self.assertNotEqual(ident, refs["template"])
        self.assertEqual(editor.project, before)
        self.assertEqual(len(editor._undo), 0)
        self.assertEqual(sorted(editor.list_templates()), sorted([refs["template"], refs["steps_template"], ident]))
        placed = editor.insert_template(ident, {"name": "From the copy"})
        self.assertEqual(editor.project.track(editor.project.clip(placed).track_id).name, "Saved copy")
        bad = example_template("Lower third")
        bad.update(id="", name="", duration_ms=1)
        with self.assertRaises(TemplateError) as caught:
            editor.save_template(bad)
        self.assertGreaterEqual(len(caught.exception.problems), 2, "Every problem at once")
        with self.assertRaisesRegex(ValueError, "object"):
            editor.save_template(template, assets=["x"])
        record = editor.command_history[-1]
        self.assertEqual(record.id, "template.save")

    def test_the_brand_kit_of_the_project_fills_the_roles_and_explicit_values_win(self):
        editor, refs = FIXTURES["templates"]()
        kit = brand_kit_fixture()
        editor.template_store.kit_lookup = lambda kit_id: kit if kit_id == kit["id"] else None
        plain = editor.insert_template(refs["template"], start_ms=0)
        _clip, source, _child = _instance(editor, plain)
        self.assertEqual(source.graphic.template["values"]["primary"], "#2358a8", "No kit applied: the defaults")
        editor.apply_brand_kit(kit)
        bound = editor.insert_template(refs["template"], {"accent": "#123456"}, start_ms=10000)
        _clip, source, child = _instance(editor, bound)
        values = source.graphic.template["values"]
        self.assertEqual((values["primary"], values["text_color"], values["accent"]), ("#1f6feb", "#fafafa", "#123456"))
        self.assertEqual(values["font"], kit["fonts"]["heading"]["family"])
        self.assertEqual(_layer(child, "Card").graphic.color, "#1f6feb")
        self.assertEqual(_layer(child, "Accent").graphic.color, "#123456")
        steps = editor.insert_template(refs["steps_template"], start_ms=20000)
        _clip, source, child = _instance(editor, steps)
        self.assertEqual(source.graphic.template["values"]["logo"], kit["logos"]["primary"]["file"])
        self.assertEqual(_layer(child, "Logo").graphic.text, kit["logos"]["primary"]["file"])
        self.assertTrue(all(c.enabled for c in child.clips if c.source_id == _layer(child, "Logo").id))

    def test_the_catalog_examples_run_through_the_command_layer_with_json_arguments(self):
        for command_id in ("template.insert", "template.values", "template.save", "template.delete", "template.list"):
            with self.subTest(command=command_id):
                spec = command_layer.get(command_id)
                editor, args = prepare(spec)
                before = clone_data(editor.project)
                result = command_layer.run(editor, command_id, args)
                self.assertEqual([str(v) for v in check(editor.project)], [])
                if spec.example["expect"] == "same":
                    self.assertEqual(editor.project, before)
                    self.assertIsNotNone(result)
                else:
                    self.assertNotEqual(editor.project, before)
        editor, args = prepare(command_layer.get("template.insert"))
        previous = Editor.__dict__.get("template_store")
        Editor.template_store = editor.template_store  # As the window sets it: a dry run's scratch editor finds it.
        try:
            preview = command_layer.dry_run(editor, "template.insert", args)
        finally:
            Editor.template_store = previous
        self.assertTrue(preview["ok"], preview)
        self.assertTrue(any("Lower third" in line for line in preview["summary"]), preview["summary"])

    def test_the_planner_offers_insert_and_values_but_never_save_or_delete(self):
        for goal in ("documentary", "polish", "captions", "daily_short"):
            ids = {spec.id for spec in auto_plan.commands_for(goal)}
            self.assertIn("template.insert", ids, goal)
            self.assertIn("template.values", ids, goal)
            self.assertFalse({"template.save", "template.delete", "template.list"} & ids, goal)
        self.assertNotIn("template.insert", {spec.id for spec in auto_plan.commands_for("clean_talk")})
        self.assertTrue({"template.save", "template.delete"} <= auto_plan.NOT_FOR_MODELS)
        text = auto_plan.command_list([command_layer.get("template.insert")])
        self.assertIn("template.insert(template_id: str, values: dict (optional)", text)


if __name__ == "__main__":
    unittest.main()
