"""AI edits applied directly (the owner's decisions of 12 November 2026: P18, Q5, X1, X2, X3, R07, R17): a plan goes
into the open sequence as one undo step; a recovery checkpoint of the project survives a restart and restores as one
undoable step (only the newest 20 are kept); protected recitation is never cut in place, whichever command does the
cutting; a Daily Short is a new vertical sequence in which a protected range is whole or absent, never in part; the
editor's own refusal stays for every other caller; Review First is gone from the preferences."""

import gzip
import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
from ai_checkpoints import CheckpointStore
import auto_plan
from auto_plan import Plan, Step, apply_plan
import command_catalog
from command_fixtures import basic
from project import Editor, clone_data
import tracking

command_catalog.install_commands()

PROTECTED_REFUSAL = "Protected parts are never cut, so nothing was changed"


def protected_talk(ranges):
    """The basic fixture (V1: the talk's 0-10 s at 0 s, its 20-30 s at 10 s) with protected ranges on the talk."""
    editor, refs = basic()
    editor.set_source_protected_ranges(refs["talk"], ranges)
    return Editor(editor.project), refs  # A clean history: the protection is the starting point.


class InPlaceApplyTests(unittest.TestCase):
    def test_an_in_place_apply_changes_the_open_sequence_adds_none_and_is_one_undo_step(self):
        editor, _refs = basic()
        original = clone_data(editor.project)
        plan = Plan("clean_talk", "s", [Step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "r", 0.9),
                                         Step("marker.add", {"position_ms": 500, "name": "Hook"}, "r", 0.6)])
        depth = len(editor._undo)
        name = apply_plan(editor, plan, [0, 1])
        self.assertEqual(name, original.sequence_name, "Applied in the open sequence")
        self.assertEqual(editor.project.sequence_names, original.sequence_names, "No sequence was added")
        self.assertEqual(editor.project.duration_ms, original.duration_ms - 1000)
        self.assertIn("Hook", [marker.name for marker in editor.project.markers])
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        self.assertEqual(editor.history()[0][-1], "Auto Edit: Clean a talk")
        editor.undo()
        self.assertEqual(editor.project, original)


class ProtectedInPlaceTests(unittest.TestCase):
    """The automated half of sign-off item 6: a direct AI edit never cuts a protected recitation."""

    def refused(self, editor, plan, words=PROTECTED_REFUSAL):
        original = clone_data(editor.project)
        with self.assertRaisesRegex(ValueError, words):
            apply_plan(editor, plan, list(range(len(plan.steps))))
        self.assertEqual(editor.project, original, "Nothing was changed")
        self.assertFalse(editor.can_redo, "Nothing of the refused plan is left on Redo")
        self.assertFalse(editor.derived_build)

    def test_extract_remove_trim_and_split_into_a_protected_range_are_refused(self):
        editor, refs = protected_talk([[2000, 4000]])  # On the timeline at 2-4 s (clip v1a).
        cases = {
            "timeline.extract": [Step("timeline.extract", {"start_ms": 2500, "end_ms": 3000})],
            "clip.remove": [Step("clip.remove", {"clip_id": refs["v1a"]})],
            "clip.remove ripple": [Step("clip.remove", {"clip_id": refs["v1a"], "ripple": True})],
            "clip.trim": [Step("clip.trim", {"clip_id": refs["v1a"], "in_ms": 3000, "out_ms": 10000})],
            "timeline.lift": [Step("timeline.lift", {"start_ms": 3500, "end_ms": 5000})],
            # The cut and the removal in two harmless-looking steps: the plan is judged as a whole.
            "clip.split + clip.remove": [Step("marker.add", {"position_ms": 100, "name": "Fine"}),
                                         Step("clip.split", {"clip_id": refs["v1a"], "position_ms": 3000}),
                                         Step("clip.remove", {"clip_id": refs["v1a"]})],
        }
        for name, steps in cases.items():
            with self.subTest(name):
                self.refused(editor, Plan("clean_talk", "s", steps))
        with self.assertRaisesRegex(ValueError, r"Proposal 3 \(clip.remove\) would cut a protected part of talk.mp4 "
                                                r"\(2 to 4 s in the media\)"):
            apply_plan(editor, Plan("clean_talk", "s", cases["clip.split + clip.remove"]), [0, 1, 2])

    def test_a_cut_beside_the_protected_range_applies(self):
        editor, _refs = protected_talk([[2000, 4000]])
        apply_plan(editor, Plan("clean_talk", "s", [Step("timeline.extract", {"start_ms": 5000, "end_ms": 6000}),
                                                    Step("clip.split", {"clip_id": editor.project.clips[0].id,
                                                                        "position_ms": 1000})]), [0, 1])
        self.assertEqual(editor.project.duration_ms, 19000)

    def test_a_range_that_was_only_partly_on_the_timeline_does_not_block(self):
        """The rule protects what was fully there (project_validator): v1a ends at the talk's 10 s."""
        editor, refs = protected_talk([[9000, 12000]])
        apply_plan(editor, Plan("clean_talk", "s", [Step("clip.trim", {"clip_id": refs["v1a"], "in_ms": 0,
                                                                        "out_ms": 9500})]), [0])
        self.assertEqual(editor.project.clip(refs["v1a"]).duration_ms, 9500)


class DailyShortTests(unittest.TestCase):
    """X2 and R17: a Daily Short is a new vertical sequence; a protected range is whole in it or left out."""

    def test_a_new_vertical_sequence_the_original_unchanged_the_clips_filling_the_frame(self):
        editor, refs = protected_talk([[21000, 23000]])  # On the timeline at 11-13 s (clip v1b), outside 0-10 s.
        original = clone_data(editor.project)
        plan = Plan("daily_short", "s", [Step("timeline.extract_many", {"ranges": [[10000, 20000]]}, "the hook", 0.9),
                                         Step("marker.add", {"position_ms": 0, "name": "Hook"}, "r", 0.8)])
        auto_plan.dry_run(auto_plan.plan_base(editor.project, "daily_short"), plan.steps, derived=True)
        self.assertEqual([step.error for step in plan.steps], ["", ""], "Leaving the recitation out passes the check")
        name = apply_plan(editor, plan, [0, 1])
        project = editor.project
        self.assertEqual(name, "Sequence 1 - Daily Short")
        self.assertEqual((project.sequence_name, project.sequence_names), (name, ["Sequence 1", name]))
        self.assertEqual((project.width, project.height), (1080, 1920))
        self.assertEqual(project.other_sequences["Sequence 1"], original.sequence_record(),
                         "The original sequence is exactly as it was")
        self.assertEqual(project.duration_ms, 10000, "The passage only: the recitation outside it is left out")
        talk = project.source(refs["talk"])
        scale = tracking.fill_scale(project, talk)
        self.assertGreater(scale, 3.0)
        picture = project.clip(refs["v1a"])
        transform = next(effect for effect in picture.effects if effect.kind == "transform")
        self.assertAlmostEqual(transform.params["scale"], scale, places=3, msg="The picture fills the frame")
        self.assertEqual((transform.params["x"], transform.params["y"], transform.params["anchor_x"]), (0.0, 0.0, 0.5))
        self.assertIn("color", [effect.kind for effect in picture.effects], "Its other effects stay")
        self.assertEqual(editor.history()[0][-1], "Auto Edit: Daily Short")
        editor.undo()
        self.assertEqual(editor.project, original, "One undo")
        with self.assertRaisesRegex(ValueError, "Protected parts are never cut"):
            editor.extract_ranges([(10000, 20000)])  # Outside the Short's build: the editor refuses as before.

    def test_half_a_recitation_in_the_short_is_refused(self):
        editor, refs = protected_talk([[21000, 23000]])
        original = clone_data(editor.project)
        for steps in ([Step("timeline.extract_many", {"ranges": [[10000, 12000]]})],
                      [Step("clip.trim", {"clip_id": refs["v1b"], "in_ms": 22000, "out_ms": 30000})]):
            with self.subTest(steps[0].cmd):
                with self.assertRaisesRegex(ValueError, "would leave only a piece of a protected part of talk.mp4 "
                                                        r"\(21 to 23 s in the media\) in the new sequence"):
                    apply_plan(editor, Plan("daily_short", "s", steps), [0])
                self.assertEqual(editor.project, original)
                self.assertEqual(editor.project.sequence_names, ["Sequence 1"])
                self.assertFalse(editor.can_redo)
                self.assertFalse(editor.derived_build, "The Short's permission ends with its group")

    def test_a_short_plan_may_not_touch_the_original_sequence(self):
        editor, _refs = basic()
        original = clone_data(editor.project)
        plan = Plan("daily_short", "s", [Step("sequence.switch", {"name": "Sequence 1"}),
                                          Step("marker.add", {"position_ms": 0, "name": "In the long video"})])
        with self.assertRaisesRegex(ValueError, "leaves the original as it is, so nothing was changed"):
            apply_plan(editor, plan, [0, 1])
        self.assertEqual(editor.project, original)

    def test_the_runtime_checks_a_short_by_the_whole_or_absent_rule(self):
        """agent_runtime.validate_steps for a derived goal: leaving a recitation out is fine, half of one is not;
        the plan is made on the Short's vertical frame (auto_plan.plan_base)."""
        editor, _refs = protected_talk([[21000, 23000]])

        class Model:
            id, model, last_usage = "scripted", "test", None

            def __init__(self, ranges):
                self.ranges, self.prompts = ranges, []

            def complete_json(self, system, prompt, schema, **_options):
                self.prompts.append(prompt)
                return {"summary": "s", "steps": [{"cmd": "timeline.extract_many", "reason": "r", "confidence": 0.9,
                                                   "args_json": json.dumps({"ranges": self.ranges})}]}
        ctx = agent_runtime.Context(rules=[])
        whole = Model([[10000, 20000]])
        plan, _trace = agent_runtime.run(whole, editor.project, "daily_short", ctx,
                                         limits=agent_runtime.Limits(fix_rounds=0))
        self.assertEqual(plan.steps[0].error, "")
        self.assertIn("1080x1920", whole.prompts[0], "Planned on the Short's vertical frame")
        plan, _trace = agent_runtime.run(Model([[10000, 12000]]), editor.project, "daily_short", ctx,
                                         limits=agent_runtime.Limits(fix_rounds=0))
        self.assertTrue(plan.steps[0].error.startswith("Cuts a protected range"), plan.steps[0].error)
        plan, _trace = agent_runtime.run(Model([[10000, 20000]]), editor.project, "clean_talk", ctx,
                                         limits=agent_runtime.Limits(fix_rounds=0))
        self.assertTrue(plan.steps[0].error, "On the open timeline the same cut is refused")


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-checkpoints-")
        self.data = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_a_checkpoint_survives_a_restart_and_restores_as_one_undoable_step(self):
        editor, _refs = basic()
        before = clone_data(editor.project)
        saved = CheckpointStore(self.data).save(editor.project, "Before Auto Edit: Clean a talk (10:00)")
        self.assertEqual(saved.path.parent, self.data.resolve() / "checkpoints" / before.id)
        apply_plan(editor, Plan("clean_talk", "s", [Step("timeline.extract", {"start_ms": 1000, "end_ms": 2000})]),
                   [0])
        editor.add_marker(3000, "The owner's own edit afterwards")
        after = clone_data(editor.project)
        again = CheckpointStore(self.data)  # A restart: a new store on the same folder.
        listed = again.list(before.id)
        self.assertEqual([(item.label, item.sequence) for item in listed],
                         [("Before Auto Edit: Clean a talk (10:00)", "Sequence 1")])
        restored = again.load(listed[0])
        self.assertEqual(restored.to_dict(), before.to_dict(), "The exact project")
        depth = len(editor._undo)
        editor.restore_checkpoint(restored)
        self.assertEqual(editor.project.to_dict(), before.to_dict())
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        editor.undo()
        self.assertEqual(editor.project, after, "The restore is undone")
        editor.redo()
        self.assertEqual(editor.project.to_dict(), before.to_dict())
        other, _refs = basic()
        with self.assertRaisesRegex(ValueError, "another project"):
            other.restore_checkpoint(restored)

    def test_only_the_newest_twenty_are_kept_newest_first(self):
        editor, _refs = basic()
        store = CheckpointStore(self.data)
        for number in range(23):
            editor.add_marker(100 + number, f"m{number}")
            store.save(editor.project, f"checkpoint {number}")
        listed = store.list(editor.project.id)
        self.assertEqual([item.label for item in listed], [f"checkpoint {number}" for number in range(22, 2, -1)])
        self.assertEqual(len(list((self.data / "checkpoints" / editor.project.id).iterdir())), 20)
        self.assertEqual([marker.name for marker in store.load(listed[-1]).markers],
                         ["Chapter 1", "m0", "m1", "m2", "m3"], "The oldest kept holds the project of its moment")
        self.assertEqual([marker.name for marker in store.load(listed[0]).markers][-1], "m22")

    def test_project_data_only_and_a_damaged_file_is_left_out(self):
        editor, _refs = basic()
        store = CheckpointStore(self.data)
        good = store.save(editor.project, "good")
        lines = gzip.decompress(good.path.read_bytes()).decode("utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1]), json.loads(json.dumps(editor.project.to_dict())), "The project's data")
        damaged = store.save(editor.project, "damaged")
        damaged.path.write_bytes(b"not a checkpoint")
        self.assertEqual([item.label for item in store.list(editor.project.id)], ["good"])
        with self.assertRaisesRegex(ValueError, "cannot be read"):
            store.load(damaged)
        self.assertEqual(store.list("no-such-project"), [])


class PreferencesTests(unittest.TestCase):
    def test_review_first_is_gone_and_an_old_file_still_opens(self):
        from preferences import Preferences, load_preferences
        self.assertNotIn("vidu_review_first", Preferences.__dataclass_fields__)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "preferences.json"
            path.write_text(json.dumps({"format": "cutroom-local-preferences", "version": 1, "values": {
                "vidu_review_first": True, "gpu_mode": "off"}}), encoding="utf-8")
            self.assertEqual(load_preferences(path).gpu_mode, "off", "The rest of an old file is read")


if __name__ == "__main__":
    unittest.main()
