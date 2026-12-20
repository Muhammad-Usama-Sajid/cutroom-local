"""Recipe parameters and learning from corrections (order of work step 9): a recipe saved from the latest changes
names its clips as parameters, runs as recorded in its own project and on another clip elsewhere; Auto Edit
records what the owner kept, unticked and added by hand, suggests preferences only after repetition, and an accepted
preference reaches later plans (switchable, deletable)."""

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
from command_fixtures import basic
from recipe_params import ParameterError, bind, defaults, parameterize, placeholders_in
from recipes import apply_steps, steps_from_history

command_catalog.install_commands()


class RecipeParameterTests(unittest.TestCase):
    def test_clip_ids_become_parameters_with_defaults(self):
        editor, refs = basic()
        editor.rename_clip(refs["v1a"], "Opening")
        editor.add_marker(4000, "Here")
        steps = steps_from_history(editor.command_history, 2)
        recipe_steps, params = parameterize(steps, editor.project)
        self.assertEqual(recipe_steps[0]["args"]["clip_id"], "{{clip}}")
        self.assertEqual(recipe_steps[1]["args"], {"position_ms": 4000, "name": "Here"})
        self.assertEqual([(p["name"], p["kind"], p["default"]) for p in params], [("clip", "clip", refs["v1a"])])
        self.assertEqual(placeholders_in(recipe_steps), {"clip"})
        values, missing = defaults(params, editor.project)
        self.assertEqual((values, missing), ({"clip": refs["v1a"]}, []), "Its own project: runs as recorded")
        other, other_refs = basic()  # Another project: other ids, so the clip must be chosen.
        values, missing = defaults(params, other.project)
        self.assertEqual(missing[0]["name"], "clip")
        with self.assertRaises(ParameterError):
            bind(recipe_steps, values)
        apply_steps(other, bind(recipe_steps, {"clip": other_refs["v1b"]}))
        self.assertEqual(other.project.clip(other_refs["v1b"]).label, "Opening")


class LearningTests(unittest.TestCase):
    def test_patterns_become_suggestions_then_preferences(self):
        from ai_learning import Learning
        from auto_plan import Plan, Step
        with tempfile.TemporaryDirectory() as folder:
            learning = Learning(folder)
            plan = Plan("polish", "s", [Step("audio.normalize_loudness", {}, "r", 0.6),
                                        Step("transition.add", {}, "r", 0.8)])
            for _ in range(2):
                run = learning.record_plan(plan, [1])
                learning.record_followup("polish", "effect.add", run=run)
            self.assertEqual(learning.suggestions(), [], "Not before the pattern repeats")
            run = learning.record_plan(plan, [1])
            learning.record_followup("polish", "effect.add", run=run)
            suggestions = {s["kind"]: s for s in learning.suggestions()}
            self.assertEqual(suggestions["avoid"]["cmd"], "audio.normalize_loudness")
            self.assertEqual(suggestions["avoid"]["count"], 3)
            self.assertEqual(suggestions["add"]["cmd"], "effect.add")
            preference = learning.accept(suggestions["avoid"])
            learning.dismiss(suggestions["add"]["id"])
            self.assertEqual(learning.suggestions(), [], "Decided suggestions are not offered again")
            self.assertIn(preference["text"], learning.prompt_lines("polish"))
            self.assertEqual(learning.prompt_lines("captions"), "", "Only the goal it was learned for")
            learning.set_enabled(preference["id"], False)
            self.assertEqual(learning.prompt_lines("polish"), "")
            learning.delete(preference["id"])
            self.assertEqual(learning.preferences(), [])
            self.assertEqual(len(learning.suggestions()), 1, "A deleted preference may be suggested again")

    def test_one_plan_is_one_correction_however_many_changes_it_had(self):
        """Reviewer's finding 2: three unticked splits in ONE plan, or three hand edits after ONE plan, are one
        correction each; three plans are still a pattern. Followups carry the run id of the plan they follow."""
        from ai_learning import Learning
        from auto_plan import Plan, Step
        with tempfile.TemporaryDirectory() as folder:
            learning = Learning(folder)
            plan = Plan("clean_talk", "s", [Step("clip.split", {"clip_id": "c", "position_ms": ms}, "r", 0.3)
                                            for ms in (1000, 2000, 3000)])
            run = learning.record_plan(plan, [])
            self.assertTrue(run.startswith("plan-"), "A plan without a trace gets its own id")
            self.assertEqual(learning.entries()[-1]["run"], run)
            for _ in range(3):
                learning.record_followup("clean_talk", "marker.add", run=run)
            self.assertEqual(learning.entries()[-1]["run"], run, "A followup carries the plan it follows")
            self.assertEqual(learning.suggestions(), [], "One plan: no pattern, whatever it had unticked or added")
            self.assertEqual(learning.record_plan(plan, [], run="run-trace-2"), "run-trace-2", "The trace's id")
            self.assertEqual(learning.suggestions(), [], "Two plans: six unticked splits are two corrections")
            learning.record_plan(plan, [])
            suggestions = learning.suggestions()
            self.assertEqual([(s["kind"], s["cmd"], s["count"]) for s in suggestions], [("avoid", "clip.split", 3)])
            self.assertTrue(suggestions[0]["why"].endswith("in 3 plans"), suggestions[0]["why"])
            for _ in range(3):  # Records from before the run id was kept: each counts on its own, as before.
                learning.record_followup("clean_talk", "effect.add")
            self.assertEqual([(s["kind"], s["count"]) for s in learning.suggestions() if s["kind"] == "add"],
                             [("add", 3)])


if __name__ == "__main__":
    unittest.main()
