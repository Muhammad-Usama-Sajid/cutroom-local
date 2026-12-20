"""Undo and redo rebuilt on the command history (owner's Continue Build Instructions, section 1 item 3).

Each history step keeps only the inverse of what its command changed (history_patch.py), a group of commands is one
step, and every step lists the commands it holds. Checked here: exact restoration, list and dictionary order
included, for single commands, groups and random command sequences walked back to the start and forward again; the
memory a long history holds on a large project; and that a project changed behind the editor's back is refused
instead of being rebuilt wrong.
"""

import json
import os
from pathlib import Path
import pickle
import random
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import command_layer
from command_fixtures import basic, resolve
from history_patch import HistoryMismatch, apply_patch, make_patch, patch_size
from project import BUS_DEFAULTS, Clip, Editor, Marker, Project, Source, clone_data, plain_data

command_catalog.install_commands()


def exact(project) -> str:
    """The project as saved: field, list and key order all count."""
    return json.dumps(plain_data(project), default=repr, ensure_ascii=False)


def large_project(clips: int = 1000) -> Project:
    project = Project.new("Large")
    project.sources.append(Source("src-long", "C:/fixtures/long.mp4", "long.mp4", "Video", 3_600_000, True, True,
                                  1920, 1080, 30.0))
    project.clips.extend(Clip(f"c{index:04d}", "src-long", "v1", index * 1000, index * 1000, 1000)
                         for index in range(clips))
    project.markers.extend(Marker(f"m{index:03d}", index * 4000, f"Marker {index}") for index in range(300))
    return project


def command_id(method: str) -> str:
    return next(spec.id for spec in command_layer.REGISTRY.values() if spec.method == method)


class PatchTests(unittest.TestCase):
    def test_a_patch_rebuilds_the_earlier_project_exactly_and_back(self):
        editor, refs = basic()
        changes = [lambda: editor.split_clip(refs["v1a"], 4000),
                   lambda: editor.move_clip(refs["v1b"], 25000),
                   lambda: editor.add_marker(1234, "Here"),
                   lambda: editor.rename_clip(refs["a1clip"], "Music bed"),
                   lambda: editor.add_track("Video"),
                   lambda: editor.add_audio_bus("Dialogue")]
        for number, change in enumerate(changes):
            with self.subTest(change=number):
                before = clone_data(editor.project)
                change()
                after = editor.project
                patch = make_patch(before, after)
                self.assertTrue(patch)
                rebuilt, back = apply_patch(after, patch)
                self.assertEqual(exact(rebuilt), exact(before))
                again, _ = apply_patch(rebuilt, back)
                self.assertEqual(exact(again), exact(after))
        self.assertEqual(make_patch(editor.project, clone_data(editor.project)), {}, "No change, empty patch")

    def test_list_and_dictionary_order_is_restored(self):
        before = Project.new("Order")
        before.audio_buses = {"a": dict(BUS_DEFAULTS), "b": {**BUS_DEFAULTS, "gain_db": -3.0}}
        before.markers = [Marker("m1", 0, "One"), Marker("m2", 1000, "Two"), Marker("m3", 2000, "Three")]
        after = clone_data(before)
        after.audio_buses = {"c": dict(BUS_DEFAULTS), "b": {**BUS_DEFAULTS, "pan": 0.5}}  # a gone, b changed, c new
        after.markers = [after.markers[2], after.markers[0]]  # Reordered, m2 removed ...
        after.markers[0].name = "Third"                        # ... and one renamed.
        patch = make_patch(before, after)
        self.assertEqual(patch["markers"][2]["m3"], ("fields", {"name": "Three"}), "Only the changed field is kept")
        rebuilt, back = apply_patch(after, patch)
        self.assertEqual(exact(rebuilt), exact(before))
        self.assertEqual(list(rebuilt.audio_buses), ["a", "b"])
        again, _ = apply_patch(rebuilt, back)
        self.assertEqual(exact(again), exact(after))
        self.assertEqual(list(again.audio_buses), ["c", "b"])

    def test_lists_without_unique_ids_are_kept_whole(self):
        before = Project.new("Plain lists")
        before.sequence_order = ["Sequence 1", "Sequence 2"]
        before.markers = [Marker("m1", 0, "A"), Marker("m1", 5, "B")]  # Repeated ids: not a keyed list.
        after = clone_data(before)
        after.sequence_order.reverse()
        after.markers[1].name = "C"
        patch = make_patch(before, after)
        self.assertEqual((patch["sequence_order"][0], patch["markers"][0]), ("value", "value"))
        rebuilt, _ = apply_patch(after, patch)
        self.assertEqual(exact(rebuilt), exact(before))

    def test_moving_every_clip_keeps_only_their_positions(self):
        editor = Editor(large_project(400))
        editor.check_history = False
        before = exact(editor.project)
        editor.nudge_clips([clip.id for clip in editor.project.clips], 3)
        _kind, order, changes = editor._undo[-1].patch["clips"]
        self.assertIsNone(order, "Same clips in the same order")
        self.assertEqual(len(changes), 400)
        self.assertTrue(all(kind == "fields" and set(values) == {"start_ms"} for kind, values in changes.values()))
        self.assertEqual(patch_size(editor._undo[-1].patch), 400)
        editor.undo()
        self.assertEqual(exact(editor.project), before)


class EditorHistoryTests(unittest.TestCase):
    def test_undo_and_redo_restore_exactly_and_steps_list_their_commands(self):
        editor, refs = basic()
        start = exact(editor.project)
        editor.split_clip(refs["v1a"], 4000)
        middle = exact(editor.project)
        editor.add_marker(1234, "Here")
        end = exact(editor.project)
        self.assertEqual(editor.history_commands(), [[], ["clip.split"], ["marker.add"]])
        editor.undo()
        self.assertEqual(exact(editor.project), middle)
        editor.undo()
        self.assertEqual(exact(editor.project), start)
        self.assertEqual(editor.history_commands(), [[], ["clip.split"], ["marker.add"]], "Undone steps keep them")
        editor.redo()
        editor.redo()
        self.assertEqual(exact(editor.project), end)
        recorded = [record.id for record in editor.command_history[-6:]]
        self.assertEqual(recorded, ["clip.split", "marker.add", "history.undo", "history.undo", "history.redo",
                                    "history.redo"], "Undo and redo are recorded (and logged) like commands")
        self.assertNotIn("history.undo", command_layer.REGISTRY, "... but a plan cannot run them")
        self.assertTrue(all(step.snapshot is None for step in editor._undo) or editor.check_history,
                        "Normal use keeps patches only")

    def test_a_group_is_one_step_holding_its_commands(self):
        editor, refs = basic()
        start = exact(editor.project)
        with command_layer.group(editor, "Auto Edit apply"):
            editor.split_clip(refs["v1a"], 4000)
            editor.set_clip_audio(refs["v1a"], gain_db=-6.0)
            editor.add_marker(1234, "Grouped")
        end = exact(editor.project)
        self.assertEqual(len(editor._undo), 1)
        step = editor._undo[-1]
        self.assertEqual((step.label, step.commands),
                         ("Auto Edit apply", ["clip.split", command_id("set_clip_audio"), "marker.add"]))
        self.assertIsNotNone(step.patch, "The group's patch is worked out when it closes")
        if not editor.check_history:
            self.assertIsNone(step.snapshot, "The group's starting copy is released")
        editor.undo()
        self.assertEqual(exact(editor.project), start)
        editor.redo()
        self.assertEqual(exact(editor.project), end)

    def test_undo_inside_an_open_group(self):
        editor, _refs = basic()
        start = exact(editor.project)
        editor.begin_group("Recipe")
        editor.add_marker(1000, "One")
        one = exact(editor.project)
        editor.undo()  # The open group's step: rebuilt from where the group started.
        self.assertEqual(exact(editor.project), start)
        editor.redo()
        self.assertEqual(exact(editor.project), one)
        editor.add_marker(2000, "Two")  # The group goes on in a new step.
        two = exact(editor.project)
        editor.end_group()
        self.assertEqual([step.label for step in editor._undo], ["Recipe", "Recipe"])
        editor.undo()
        self.assertEqual(exact(editor.project), one)
        editor.undo()
        self.assertEqual(exact(editor.project), start)
        editor.redo()
        editor.redo()
        self.assertEqual(exact(editor.project), two)

    def test_a_new_group_closes_the_open_one_first(self):
        """begin_group() while a group was open left the open step with no patch and its whole starting project
        alive; now the open group closes whole first."""
        editor, _refs = basic()
        start = exact(editor.project)
        editor.begin_group("First")
        editor.add_marker(1000, "One")
        one = exact(editor.project)
        editor.begin_group("Second")
        editor.add_marker(2000, "Two")
        two = exact(editor.project)
        editor.end_group()
        self.assertEqual([step.label for step in editor._undo], ["First", "Second"])
        self.assertTrue(all(step.patch is not None for step in editor._undo), "Both groups closed whole")
        if not editor.check_history:
            self.assertTrue(all(step.snapshot is None for step in editor._undo), "No starting copy stays alive")
        editor.undo()
        self.assertEqual(exact(editor.project), one)
        editor.undo()
        self.assertEqual(exact(editor.project), start)
        editor.redo()
        editor.redo()
        self.assertEqual(exact(editor.project), two)

    def test_an_editor_copies_the_project_it_is_given(self):
        """Editor(project) keeps its own copy (clone_data, not deepcopy: a quarter of the cost on a large project):
        the project given stays as it was and the copy is independent of it."""
        project = large_project(50)
        editor = Editor(project)
        self.assertEqual(exact(editor.project), exact(project))
        self.assertIsNot(editor.project, project)
        editor.add_marker(5, "Only in the editor")
        self.assertNotIn("Only in the editor", [marker.name for marker in project.markers])
        project.markers[0].name = "Changed outside"
        self.assertNotEqual(editor.project.markers[0].name, "Changed outside")

    def test_random_command_sequences_walk_back_to_the_start_and_forward_exactly(self):
        rng = random.Random(20261107)
        specs = sorted(command_layer.REGISTRY.values(), key=lambda s: s.id)
        applied = 0
        for round_number in range(4):
            editor, refs = basic()
            editor.check_history = True  # Every undo and redo is also compared with its whole-project copy.
            editor.HISTORY_LIMIT = 10_000
            states, known, done = [exact(editor.project)], [0], []

            def call(method, arguments):
                try:
                    return getattr(editor, method)(**arguments)
                finally:
                    added = len(editor._undo) - known[0]
                    if added > 0:  # A command may make several steps; only the last state is known exactly.
                        states.extend([None] * (added - 1) + [exact(editor.project)])
                    known[0] = len(editor._undo)

            for _ in range(40):
                spec = rng.choice(specs)
                try:
                    results = []
                    for setup_id, arguments in spec.example.get("setup", []):
                        setup = command_layer.get(setup_id)
                        results.append(call(setup.method, resolve(arguments, editor, refs, results)))
                    call(spec.method, resolve(spec.example.get("args", {}), editor, refs, results))
                    done.append(spec.id)
                    applied += 1
                except (ValueError, KeyError, IndexError):  # A refusal, or ids that no longer fit this project.
                    done.append(f"{spec.id} (refused)")
            depth = len(editor._undo)
            self.assertEqual(len(states), depth + 1)
            for index in range(depth - 1, -1, -1):
                editor.undo()
                if states[index] is not None:
                    self.assertEqual(exact(editor.project), states[index],
                                     f"Round {round_number}, undo to step {index}; commands: {done}")
            for index in range(1, depth + 1):
                editor.redo()
                if states[index] is not None:
                    self.assertEqual(exact(editor.project), states[index],
                                     f"Round {round_number}, redo to step {index}; commands: {done}")
        self.assertGreater(applied, 60, "Enough commands really ran")

    def test_a_long_history_on_a_large_project_holds_only_the_changes(self):
        editor = Editor(large_project())
        editor.check_history = False
        for index in range(50):
            editor.rename_clip(f"c{index * 7:04d}", f"Renamed {index}")
        self.assertEqual(len(editor._undo), 50)
        self.assertTrue(all(step.snapshot is None for step in editor._undo))
        held = len(pickle.dumps([step.patch for step in editor._undo], protocol=pickle.HIGHEST_PROTOCOL))
        one_copy = len(pickle.dumps(editor.project, protocol=pickle.HIGHEST_PROTOCOL))
        self.assertLess(held, one_copy / 20, f"50 steps hold {held} bytes; one project copy is {one_copy} bytes "
                                             "(the old history kept 50 copies)")
        editor.go_to_history(0)
        self.assertTrue(all(not clip.label for clip in editor.project.clips))
        editor.go_to_history(50)
        self.assertEqual(editor.project.clip("c0343").label, "Renamed 49")

    def test_a_project_changed_behind_the_editors_back_is_refused(self):
        editor, refs = basic()
        editor.check_history = False
        editor.split_clip(refs["v1a"], 4000)
        editor.project.clips = [clip for clip in editor.project.clips if clip.id != refs["v1a"]]
        current, depth = editor.project, len(editor._undo)
        with self.assertRaises(HistoryMismatch):
            editor.undo()
        self.assertIs(editor.project, current, "Nothing changed")
        self.assertEqual((len(editor._undo), len(editor._redo)), (depth, 0), "The history is kept")

    def test_check_mode_catches_a_step_that_does_not_restore(self):
        editor, refs = basic()
        editor.check_history = True
        editor.rename_clip(refs["v1a"], "First name")
        _kind, _order, changes = editor._undo[-1].patch["clips"]
        changes[refs["v1a"]] = ("fields", {"label": "Wrong"})
        with self.assertRaisesRegex(HistoryMismatch, "did not restore the project exactly"):
            editor.undo()

    def test_the_history_stays_bounded(self):
        editor, _refs = basic()
        for index in range(Editor.HISTORY_LIMIT + 5):
            editor.add_marker(index * 10, f"m{index}")
        self.assertEqual(len(editor._undo), Editor.HISTORY_LIMIT)
        editor.undo()
        self.assertEqual(len(editor._redo), 1)
        editor.add_marker(99_999, "New branch")
        self.assertEqual(len(editor._redo), 0, "A new change drops the undone future")


class HistoryPanelTests(unittest.TestCase):
    def test_history_entries_name_their_commands(self):
        from PySide6.QtWidgets import QApplication
        from main_window import MainWindow
        app = QApplication.instance() or QApplication([])
        editor, refs = basic()
        editor.split_clip(refs["v1a"], 4000)
        editor.add_marker(1234, "Here")
        editor.undo()
        with tempfile.TemporaryDirectory(prefix="cutroom-history-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                window.editor = editor
                window._refresh()
                self.assertEqual(window.history_list.count(), 3)
                self.assertIn("Commands: clip.split", window.history_list.item(1).toolTip())
                self.assertIn("Undone step", window.history_list.item(2).toolTip())
                self.assertIn("Commands: marker.add", window.history_list.item(2).toolTip())
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
