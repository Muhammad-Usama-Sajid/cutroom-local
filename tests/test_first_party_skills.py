"""The first-party skills and the A/B harness (docs/PHASE_C_SKILLS.md sections 2 and 4; order of work step 15; the
sixth, shorts-rubric, from plan v2 B5).

Every skill in skills/ validates and installs on (skills.py), its SKILL.md has the four parts, stays small enough
for a local model and names only registered commands that its goals offer; its approved example plan dry-runs on
its fixture, is exactly the plan benchmarks/phase_c_ab.py makes for its golden task, and passes Cutroom's own checks
on that task; progressive loading puts it whole in a local model's budget, and not at all when it is off. The
harness's scripted model answers the skill's plan only when the skill's text is in the request, and the skills' own
checks tell the two plans of every task apart. With FFmpeg and test_media, the harness runs one skill's pairs end to
end (on / off and single / team) and writes the pairs the compare dialog reads."""

import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import phase_c_ab  # noqa: E402

import agent_runtime  # noqa: E402
import auto_plan  # noqa: E402
import command_catalog  # noqa: E402
import command_layer  # noqa: E402
import skills  # noqa: E402
from rules_engine import RuleStore  # noqa: E402

FIRST_PARTY = {"bayan-etiquette": ("clean_talk", "polish", "documentary"),
               "documentary-storytelling": ("documentary", "polish"),
               "podcast-multicam": ("podcast",),
               "urdu-caption-style": ("captions",),
               "viral-shorts-hooks": ("daily_short",),  # The contract's "shorts" is a catalog tag, not a goal.
               "shorts-rubric": ("daily_short",)}  # Plan v2 B5 (decision R17): no golden task, no example plan.
SECTIONS = ("## When to use", "## Instructions", "## Do", "## Don't")


def _media_ready() -> bool:
    """FFmpeg, OpenCV and the test media the golden tasks are made from."""
    try:
        from media_engine import discover_tools
        discover_tools()
        import tracking
    except Exception:  # noqa: BLE001 - no FFmpeg: skipped with the reason below
        return False
    media = phase_c_ab.critic_gate.TEST_MEDIA
    return (tracking.available() and (media / "photos" / "portrait.jpg").is_file()
            and (media / "sample_video.mp4").is_file())


class FirstPartySkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command_catalog.install_commands()
        cls.skills = {folder.name: skills.read_skill(folder) for folder in sorted(phase_c_ab.SKILLS_DIR.iterdir())
                      if (folder / "skill.json").is_file()}

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-first-party-")
        self.store = skills.SkillStore(Path(self.temporary.name) / "data")

    def tearDown(self):
        self.temporary.cleanup()

    def test_the_five_skills_validate_and_install_on_with_the_contracts_goals(self):
        self.assertEqual(set(self.skills), set(FIRST_PARTY))
        for ident, folder in ((ident, phase_c_ab.SKILLS_DIR / ident) for ident in FIRST_PARTY):
            with self.subTest(skill=ident):
                self.assertEqual(skills.problems(folder), [])
                self.assertEqual(self.skills[ident].goals, FIRST_PARTY[ident])
                self.assertTrue(set(self.skills[ident].languages) <= {"ur", "hi", "en", "ar"})
                self.assertTrue(self.skills[ident].prefer, "prefer.json lists the commands it prefers")
        self.assertEqual(sorted(self.store.first_party(phase_c_ab.SKILLS_DIR)), sorted(FIRST_PARTY))
        installed = {skill.id: skill for skill in self.store.list()}
        self.assertTrue(all(skill.enabled and skill.first_party for skill in installed.values()),
                        "First-party skills are on by default (question 35)")

    def test_each_skill_md_has_its_parts_and_two_fit_a_local_models_budget(self):
        lengths = []
        for ident, skill in self.skills.items():
            with self.subTest(skill=ident):
                for heading in SECTIONS:
                    self.assertIn(heading, skill.text)
                self.assertLessEqual(len(skill.text), 5000, "About 5 000 characters at most (two in 8 000)")
                lengths.append(len(skill.text))
        self.assertLess(sum(sorted(lengths)[-2:]), skills.LOCAL_BUDGET)

    def test_the_text_names_only_registered_commands_its_goals_offer(self):
        families = {command.split(".")[0] for command in command_layer.REGISTRY}
        for ident, skill in self.skills.items():
            offered = {spec.id for goal in skill.goals for spec in auto_plan.commands_for(goal)}
            named = {word for word in re.findall(r"\b([a-z]+\.[a-z_]+)\b", skill.text)
                     if word.split(".")[0] in families}
            with self.subTest(skill=ident):
                self.assertTrue(named, "The instructions name the commands to use")
                self.assertEqual(sorted(named - set(command_layer.REGISTRY)), [], "Unknown commands")
                self.assertEqual(sorted(named - offered), [], "Commands the skill's goals do not offer")
                self.assertTrue(set(skill.requires) <= offered)

    def test_every_example_dry_runs_on_its_fixture_and_is_the_harness_plan_of_its_golden_task(self):
        for ident, skill in self.skills.items():
            with self.subTest(skill=ident):
                self.assertEqual(skills.check_examples(skill), [])
                if ident not in phase_c_ab.SKILL_TASKS:  # A rubric (shorts-rubric) has no golden task of its own.
                    self.assertEqual(skill.examples, [])
                    continue
                self.assertEqual([example["file"] for example in skill.examples],
                                 [f"{phase_c_ab.SKILL_TASKS[ident]}.json"])
                path = phase_c_ab.example_path(ident, phase_c_ab.SKILL_TASKS[ident])
                task = phase_c_ab.build_task(phase_c_ab.SKILL_TASKS[ident])
                self.assertEqual(path.read_text(encoding="utf-8"), phase_c_ab.example_json(task),
                                 "Regenerate with: python benchmarks/phase_c_ab.py --write-examples")
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["fixture"], task.fixture)

    def test_the_approved_plans_pass_cutrooms_checks_on_their_golden_tasks(self):
        import motion_templates
        for name in phase_c_ab.TASKS:
            task = phase_c_ab.build_task(name)
            example = next(item for item in self.skills[task.skill].examples if item["file"] == f"{name}.json")
            aspect = "vertical" if task.project.height > task.project.width else "landscape"
            rules = RuleStore(Path(self.temporary.name) / name).effective(goal=task.goal, aspect=aspect)
            ctx = agent_runtime.Context(rules=rules, placeholders={
                "caption_template": motion_templates.default_caption(task.project)})
            steps = [auto_plan.Step(item["cmd"], phase_c_ab._resolved(item["args"], task.refs))
                     for item in example["steps"]]
            agent_runtime.validate_steps(task.project, steps, ctx, agent_runtime._check_context(task.project, ctx))
            with self.subTest(task=name):
                self.assertEqual([(item.cmd, item.error) for item in steps if item.error], [])

    def test_progressive_loading_puts_each_skill_whole_in_a_local_budget_and_never_when_off(self):
        self.store.first_party(phase_c_ab.SKILLS_DIR)
        for name in phase_c_ab.TASKS:
            task = phase_c_ab.build_task(name)
            skill = self.skills[task.skill]
            selection = skills.for_plan(task.goal, self.store, budget_chars=skills.LOCAL_BUDGET, project=task.project)
            with self.subTest(task=name):
                self.assertEqual(selection.loaded[0], task.skill)
                self.assertLessEqual(len(selection.text), skills.LOCAL_BUDGET)
                self.assertIn(phase_c_ab.marker_of(skill), selection.text)
                self.assertIn(skill.text.split("## Don't")[1].strip().splitlines()[-1], selection.text,
                              "The whole text, to its last rule")
                self.assertIn("Approved example plan", selection.text)
        self.store.set_enabled("urdu-caption-style", False)
        task = phase_c_ab.build_task("captions-urdu")
        selection = skills.for_plan("captions", self.store, budget_chars=skills.LOCAL_BUDGET, project=task.project)
        self.assertEqual((selection.listed, selection.text), ([], ""))

    def test_the_skills_own_checks_tell_the_two_plans_of_every_task_apart(self):
        for name in phase_c_ab.TASKS:
            task = phase_c_ab.build_task(name)
            plans = phase_c_ab.plans(task)
            on = phase_c_ab.skill_checks(task, phase_c_ab._applied(task, plans["on"]["steps"]))
            off = phase_c_ab.skill_checks(task, phase_c_ab._applied(task, plans["off"]["steps"]))
            with self.subTest(task=name):
                self.assertEqual([check["name"] for check in on if not check["passed"]], [])
                if name == "captions-urdu":
                    # Since b9cc8cf (the owner's fonts, decision of 14 Nov) the channel's default caption style is
                    # Nastaliq for Urdu, so the plain plan gets the font right too: that check must now pass for
                    # it, and the skill must still show in at least one other check.
                    self.assertTrue(next(check for check in off if check["name"] == "A Nastaliq font")["passed"], off)
                    self.assertGreaterEqual(sum(1 for check in off if not check["passed"]), 1, off)
                    continue
                self.assertGreaterEqual(sum(1 for check in off if not check["passed"]), 2, off)


def _schema(commands):
    return auto_plan.plan_schema(set(commands))


class ScriptedPlannerTests(unittest.TestCase):
    def setUp(self):
        command_catalog.install_commands()
        self.on = {"summary": "on", "steps": [
            phase_c_ab.step("timeline.extract_many", {"ranges": [[1000, 1400]]}, "cut"),
            phase_c_ab.step("captions.insert_template", {"payload": "@caption_template", "cues": [[0, 900, "a"]]},
                            "captions")]}
        self.off = {"summary": "off", "steps": [phase_c_ab.step("marker.add", {"position_ms": 0, "name": "x"}, "m")]}
        self.model = phase_c_ab.ScriptedPlanner(self.on, self.off, "MARKER LINE", "some-skill")

    def test_the_skills_plan_only_when_its_text_is_in_the_request(self):
        everything = _schema(["timeline.extract_many", "captions.insert_template", "marker.add"])
        answer = self.model.complete_json("system", "commands... MARKER LINE ... project", everything)
        self.assertEqual([item["cmd"] for item in answer["steps"]], ["timeline.extract_many",
                                                                    "captions.insert_template"])
        self.assertEqual(json.loads(answer["steps"][0]["args_json"]), {"ranges": [[1000, 1400]]})
        answer = self.model.complete_json("system", "commands... project", everything)
        self.assertEqual([item["cmd"] for item in answer["steps"]], ["marker.add"])
        self.assertEqual([request["skill_text"] for request in self.model.requests], [True, False])

    def test_a_member_gets_its_share_and_a_correction_drops_the_failed_steps(self):
        captions_only = _schema(["captions.insert_template"])
        answer = self.model.complete_json("s", "MARKER LINE", captions_only)
        self.assertEqual([item["cmd"] for item in answer["steps"]], ["captions.insert_template"])
        everything = _schema(["timeline.extract_many", "captions.insert_template"])
        fix = ("MARKER LINE\n\nYour previous plan:\n{...}\n\nCutroom checked it on a copy of the project and found:\n"
               "- step 2 (captions.insert_template): breaks the rule 'Caption duration'\n- A finding (rule x)")
        answer = self.model.complete_json("s", fix, everything)
        self.assertEqual([item["cmd"] for item in answer["steps"]], ["timeline.extract_many"])

    def test_the_director_gets_the_members_the_plan_needs_and_the_skill(self):
        schema = agent_runtime.director_schema(["editor", "captions", "graphics", "audio"], ["some-skill"])
        answer = self.model.complete_json("director", "goal...", schema)
        self.assertEqual([item["role"] for item in answer["roles"]], ["editor", "captions"])
        self.assertEqual(answer["skills"], ["some-skill"])


@unittest.skipUnless(_media_ready(), "Needs FFmpeg, OpenCV and test_media/photos/portrait.jpg and sample_video.mp4")
class HarnessTests(unittest.TestCase):
    def test_one_skill_on_and_off_and_single_and_team_end_to_end(self):
        team = phase_c_ab.team_available()
        with tempfile.TemporaryDirectory(prefix="cutroom-phase-c-pairs-") as folder:
            result = phase_c_ab.run_ab(["bayan-etiquette"], team=team, pairs_dir=Path(folder),
                                       progress=lambda _line: None)
            self.assertEqual(result["summary"]["pairs"], 2 if team else 1)
            pair = result["pairs"][0]
            self.assertEqual((pair["id"], pair["kind"], pair["favoured"]),
                             ("bayan-patience-skill", "skill", "skill on"))
            sides = {pair["order"][letter]: pair["sides"][letter] for letter in "AB"}
            on, off = sides["skill on"], sides["skill off"]
            self.assertTrue(on["scores"]["skill_loaded"])
            self.assertFalse(off["scores"]["skill_loaded"])
            self.assertGreater(on["scores"]["prompt_characters"], off["scores"]["prompt_characters"],
                               "The skill's text is in the skill-on request")
            self.assertEqual(on["scores"]["checks_passed"], on["scores"]["checks_total"])
            missed = {check["name"] for check in off["checks"] if not check["passed"]}
            self.assertIn("The pause after each verse kept (0.8 s or more)", missed)
            self.assertIn("No music under a verse", missed)
            self.assertEqual(pair["proxy"], pair["favoured_side"])
            for side in (on, off):
                self.assertEqual(side["scores"]["outcome"], "ready")
                self.assertEqual(side["scores"]["failed_steps"], 0)
                self.assertEqual(side["scores"]["findings_left"], 0, side["findings"])
            target = Path(folder) / pair["id"]
            for name in ("A.txt", "B.txt", "pair.json"):
                self.assertTrue((target / name).is_file(), name)
            self.assertTrue(any((target / name).is_file() for name in ("A.jpg", "A.png")), "A still of A's result")
            import ab_compare
            loaded = ab_compare.load_pairs(folder)
            self.assertEqual([item["id"] for item in loaded], [item["id"] for item in result["pairs"]])
            if team:
                team_pair = result["pairs"][1]
                sides = {team_pair["order"][letter]: team_pair["sides"][letter] for letter in "AB"}
                self.assertGreaterEqual(sides["team"]["scores"]["requests"], 2, "The Director and a member")
                self.assertEqual(sides["single planner"]["scores"]["requests"], 1)
                self.assertTrue(sides["team"]["scores"]["skill_loaded"])


if __name__ == "__main__":
    unittest.main()
