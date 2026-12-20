"""Generated round-trip tests for every registered command (owner's command-layer safeguards, Continue Build
Instructions section 1): for each command's own test example, run then undo restores an identical project; run,
undo, redo equals a single run; the same example run twice makes the same changes. New commands get these tests
automatically, because the cases come from the registry, and a command without a complete entry fails the
coverage checks below."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import normalized, prepare
from project import Editor, clone_data
from project_diff import describe, diff
from project_validator import check

command_catalog.install_commands()


class CommandRegistryTests(unittest.TestCase):
    def test_every_editing_method_is_a_registered_command(self):
        import inspect
        changing = {name for name, function in inspect.getmembers(Editor, inspect.isfunction)
                    if not name.startswith("_") and "_change(" in inspect.getsource(
                        getattr(function, "__wrapped_command__", function))}
        registered = {spec.method for spec in command_layer.REGISTRY.values()}
        self.assertEqual(changing - registered, set(), "Every Editor method that changes the project is a command")

    def test_every_command_is_documented_and_has_a_test_example(self):
        for spec in command_layer.REGISTRY.values():
            with self.subTest(command=spec.id):
                self.assertRegex(spec.id, r"^[a-z_]+\.[a-z_]+$")
                for field in ("title", "description", "use_when"):
                    self.assertGreater(len(getattr(spec, field).strip()), 3, field)
                self.assertTrue(spec.example and "args" in spec.example, "A test example")
                self.assertIn(spec.example.get("expect"), ("change", "same"))
        ids = [spec.id for spec in command_layer.REGISTRY.values()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_the_catalog_lists_every_command_with_a_version(self):
        data = command_layer.catalog()
        self.assertEqual(len(data["commands"]), len(command_layer.REGISTRY))
        self.assertRegex(data["version"], r"^[0-9a-f]{16}$")
        markdown = command_layer.catalog_markdown(data)
        for spec in command_layer.REGISTRY.values():
            self.assertIn(f"## {spec.id} - ", markdown)

    def test_wrapping_keeps_name_signature_and_result(self):
        self.assertEqual(Editor.split_clip.__name__, "split_clip")
        editor, args = prepare(command_layer.get("clip.split"))
        new_id = editor.split_clip(**args)
        self.assertIsInstance(new_id, str)
        record = editor.command_history[-1]
        self.assertEqual((record.id, record.changed, record.error), ("clip.split", True, ""))
        self.assertLess(record.duration_ms, 1000)


class CommandRoundTripTests(unittest.TestCase):
    def test_run_undo_redo_and_determinism_for_every_command(self):
        for spec in sorted(command_layer.REGISTRY.values(), key=lambda s: s.id):
            with self.subTest(command=spec.id):
                editor, args = prepare(spec)
                before = clone_data(editor.project)
                getattr(editor, spec.method)(**args)
                after = clone_data(editor.project)
                self.assertEqual([str(v) for v in check(after)], [], "The independent validator passes")
                if spec.example.get("expect", "change") == "change":
                    self.assertNotEqual(after, before, "The example changes the project")
                if after == before:
                    continue
                if spec.reversible:
                    editor.undo()
                    self.assertEqual(editor.project, before, "Undo restores the project exactly")
                    editor.redo()
                    self.assertEqual(editor.project, after, "Redo equals a single run")
                first = normalized(describe(diff(before, after)))
                again, args_again = prepare(spec)
                start = clone_data(again.project)
                getattr(again, spec.method)(**args_again)
                self.assertEqual(normalized(describe(diff(start, again.project))), first,
                                 "The same example makes the same changes")

    def test_dry_run_describes_without_changing(self):
        editor, args = prepare(command_layer.get("clip.split"))
        before = clone_data(editor.project)
        preview = command_layer.dry_run(editor, "clip.split", args)
        self.assertTrue(preview["ok"])
        self.assertEqual(editor.project, before, "A dry run changes nothing")
        self.assertTrue(any("Added clip" in line for line in preview["summary"]), preview["summary"])

    def test_json_style_runs_are_validated(self):
        editor, args = prepare(command_layer.get("clip.split"))
        with self.assertRaisesRegex(command_layer.CommandError, "whole number"):
            command_layer.run(editor, "clip.split", {**args, "position_ms": "soon"})
        with self.assertRaisesRegex(command_layer.CommandError, "unknown argument"):
            command_layer.run(editor, "clip.split", {**args, "speed": 2})
        with self.assertRaisesRegex(command_layer.CommandError, "Unknown command"):
            command_layer.run(editor, "clip.explode", {})
        with self.assertRaisesRegex(command_layer.CommandError, "at least 0.25"):
            command_layer.run(editor, "clip.speed", {"clip_id": args["clip_id"], "speed": 0.1})
        command_layer.run(editor, "clip.split", args, source_name="test")
        self.assertEqual(editor.command_history[-1].source, "test")

    def test_a_group_is_one_undo_step(self):
        editor, args = prepare(command_layer.get("clip.split"))
        before = clone_data(editor.project)
        with command_layer.group(editor, "Auto Edit apply"):
            editor.split_clip(**args)
            editor.set_clip_audio(args["clip_id"], gain_db=-6.0)
            editor.add_marker(1234, "Grouped")
        labels, index = editor.history()
        self.assertEqual(labels[index], "Auto Edit apply")
        editor.undo()
        self.assertEqual(editor.project, before, "One undo removes the whole group")
        self.assertFalse(editor._command_group, "The group is closed")


if __name__ == "__main__":
    unittest.main()
