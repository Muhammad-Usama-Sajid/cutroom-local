"""The Auto Edit team on the agent runtime (order of work step 15, Phase C; docs/PHASE_C_SKILLS.md section 3): the
roles and their commands, the Director's schema-held choice of members and skills, the Editor's cut first and the
other members on it, the merge in the fixed order with the fixed priorities for conflicts, the Critic's checks with
what a member can fix sent back to that member only, members on different providers in parallel and on one
provider one at a time, the run's limits shared by the whole team, the skills' text in the requests, the role
choices of AISettings, the Team switch's default and the panel's switch."""

import itertools
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
import auto_plan
from agent_runtime import ROLES, Context, Limits
from auto_plan import Step
from command_fixtures import basic
from rules_engine import RuleStore
from vidu_memory import MemoryStore

EMPTY = {"summary": "", "steps": []}
# The commands that move timeline time (cuts, trims, moves, speed, inserts): only the Editor's.
MOVES_TIME = re.compile(r"timeline\..*|clip\.(split|trim|ripple_trim|remove|remove_many|move|move_many|slip|roll|"
                        r"slide|add|add_many|insert|overwrite|reorder|nudge|nudge_many|speed|speed_ramp|retime_media|"
                        r"freeze_frame)|multicam\..*")


class TeamModel:
    """A scripted model that answers by who asks (the system text names the member) and records every request:
    (member, system, prompt, schema). A member whose answers are used up proposes nothing."""
    id, model = "scripted", "test"

    def __init__(self, answers=None, *, usage=None, before=None):
        self.answers = {name: list(items) for name, items in (answers or {}).items()}
        self.requests, self.last_usage, self.before = [], usage, before
        self.lock = threading.Lock()

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        member = next(role.name for role in ROLES.values() if role.instructions and role.instructions in system)
        with self.lock:
            self.requests.append((member, system, prompt, schema))
        if self.before is not None:
            self.before(member)
        with self.lock:
            items = self.answers.get(member) or []
            return items.pop(0) if items else dict(EMPTY)

    def asked(self) -> list:
        return [request[0] for request in self.requests]

    def prompt(self, member: str, number: int = 0) -> str:
        return [request[2] for request in self.requests if request[0] == member][number]


def step(cmd, args, reason="because", confidence=0.7):
    return {"cmd": cmd, "args_json": json.dumps(args), "reason": reason, "confidence": confidence}


def plan(*steps, summary="plan"):
    return {"summary": summary, "steps": list(steps)}


def director(*members, summary="The team for this goal.", skills=None):
    answer = {"summary": summary, "roles": [{"role": name, "brief": brief} for name, brief in members]}
    if skills is not None:
        answer["skills"] = skills
    return answer


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-team-")
        self.data = Path(self.temporary.name)
        self.rules = RuleStore(self.data / "vidu")
        self.memory = MemoryStore(self.data / "vidu")
        self.editor, self.refs = basic()
        self.project = self.editor.project

    def tearDown(self):
        self.temporary.cleanup()

    def context(self, goal="polish", **extra) -> Context:
        return Context(rules=self.rules.effective(goal=goal, aspect="landscape"), memories=[],
                       memory_store=self.memory, placeholders={}, known=None, **extra)

    def louder(self):
        return step("audio.clip", {"clip_id": self.refs["v1a"], "gain_db": 2.0}, "the talk is quiet", 0.8)

    def retitled(self, clip=None, text="Hello"):
        return step("graphic.update", {"clip_id": clip or self.refs["title"],
                                       "graphic": {"kind": "text", "text": text, "x": 100}}, "a clearer title", 0.8)

    # ------------------------------------------------------------------ roles
    def test_the_roles_divide_each_goals_commands(self):
        self.assertEqual(set(ROLES), {"director", "editor", "captions", "graphics", "audio", "critic"})
        for goal in auto_plan.GOALS:
            offered = {spec.id for spec in auto_plan.commands_for(goal)}
            parts = {name: {spec.id for spec in agent_runtime.role_commands(name, goal)} for name in ROLES}
            self.assertEqual(set().union(*parts.values()), offered, f"{goal}: every command of the goal is a member's")
            self.assertEqual(sum(len(ids) for ids in parts.values()), len(offered), f"{goal}: and only one member's")
            self.assertEqual(parts["director"] | parts["critic"], set(), "The Director and Critic plan no commands")
            for name in ("captions", "graphics", "audio"):
                moving = {cid for cid in parts[name] if MOVES_TIME.fullmatch(cid)}
                self.assertEqual(moving, set(), f"{goal}: only the Editor moves timeline time ({name})")
        self.assertIn("captions.insert_template", {spec.id for spec in agent_runtime.role_commands("captions",
                                                                                                    "captions")})
        self.assertIn("audio.normalize_loudness", {spec.id for spec in agent_runtime.role_commands("audio", "polish")})
        self.assertIn("keyframe.set", {spec.id for spec in agent_runtime.role_commands("graphics", "daily_short")})
        self.assertIn("timeline.extract_many", {spec.id for spec in agent_runtime.role_commands("editor",
                                                                                                 "clean_talk")})
        self.assertEqual(agent_runtime.role_of("audio.cut_fades", ("audio", "cutting")), "audio")
        self.assertEqual(agent_runtime.role_of("clip.remove_subject_isolation"), "graphics", "The longest prefix")
        self.assertEqual(agent_runtime.role_of("something.new", ("captions",)), "captions", "By its catalog tags")
        self.assertEqual(agent_runtime.role_of("something.else"), "editor")
        self.assertEqual(ROLES["editor"].reads, ("transcript",))
        self.assertEqual((ROLES["graphics"].reads, ROLES["audio"].reads), (("graphics",), ("levels",)))

    # ------------------------------------------------------------------ a whole run
    def test_the_director_chooses_the_members_plan_merge_and_the_critic_checks(self):
        model = TeamModel({"director": [director(("audio", "Even out the talk."), ("graphics", "A clear title."))],
                           "audio": [plan(self.louder(), summary="louder")],
                           "graphics": [plan(self.retitled(), summary="a title")]})
        result, trace = agent_runtime.run_team(model, self.project, "polish", self.context(), sequence="Sequence 1")
        self.assertEqual(model.asked(), ["director", "audio", "graphics"])
        self.assertEqual([(item.cmd, item.error) for item in result.steps],
                         [("audio.clip", ""), ("graphic.update", ""), ("audio.cut_fades", "")],
                         "The members' steps in the fixed order, then the Critic's own fix (a fade at the old cut)")
        self.assertEqual([item.role for item in result.steps[:2]], ["audio", "graphics"])
        self.assertEqual([(item.kind, item.role) for item in trace.steps],
                         [("plan", "director"), ("plan", "audio"), ("plan", "graphics"), ("merge", ""), ("act", ""),
                          ("observe", "critic"), ("fix", "critic"), ("stop", "")])
        self.assertEqual(trace.team, [{"role": "audio", "brief": "Even out the talk.", "provider": "scripted"},
                                      {"role": "graphics", "brief": "A clear title.", "provider": "scripted"}])
        self.assertEqual((trace.outcome, trace.rounds, trace.sequence), ("ready", 0, "Sequence 1"))
        self.assertEqual(result.summary, "The team for this goal. Audio: louder Graphics: a title")
        # The Director's request: a schema-held choice among the members with commands for the goal.
        _member, system, prompt, schema = model.requests[0]
        self.assertEqual(system, ROLES["director"].instructions)
        self.assertEqual(schema["properties"]["roles"]["items"]["properties"]["role"]["enum"],
                         ["editor", "captions", "graphics", "audio"])
        self.assertNotIn("skills", schema["properties"], "No skills offered: none to choose")
        self.assertIn("Goal: Polish.", prompt)
        self.assertIn("- audio: sound: levels, fades, music and ducking under speech, clean-up", prompt)
        self.assertIn(prompt, trace.steps[0].inputs["request"], "The Director's request is in the trace")
        self.assertIn("Audio: Even out the talk.", trace.steps[0].decisions)
        # Each member: its own instructions, commands, context and brief.
        audio = model.prompt("audio")
        self.assertIn(ROLES["audio"].instructions, model.requests[1][1])
        self.assertTrue(model.requests[1][1].startswith(auto_plan.SYSTEM))
        self.assertIn("- audio.clip(", audio)
        self.assertNotIn("- graphic.update(", audio)
        self.assertIn("Sound levels (dB; fades in ms):", audio)
        self.assertIn("The mix's loudness was not measured for this plan.", audio)
        self.assertIn("The Director's brief for you: Even out the talk.", audio)
        self.assertTrue(audio.endswith("The transcript is for the Editor and the Captions member; your part does "
                                       "not need it.\n"), audio[-200:])
        graphics = model.prompt("graphics")
        self.assertIn("- graphic.update(", graphics)
        self.assertNotIn("- audio.clip(", graphics)
        self.assertIn("Graphics on screen (canvas 1920 x 1080; clip, role, time, box at its middle):", graphics)
        self.assertIn("(title), 0.00-5.00 s: x 96, y 80, 600 x 120", graphics,
                      "The fixture's title was added with no position: it starts inside the 5 % safe margin")
        self.assertIn("Faces: not looked at (this run has no picture analysis).", graphics)
        self.assertIn("Rules (", graphics, "Every member is told the rules")
        member_step = trace.steps[1]
        self.assertEqual(member_step.title, "Audio: the plan")
        self.assertEqual(member_step.commands[0]["cmd"], "audio.clip")
        self.assertIn("audio.clip", member_step.inputs["commands_offered"])
        self.assertIn("Sound levels", member_step.inputs["context"])
        self.assertEqual(member_step.inputs["instructions"], ROLES["audio"].instructions)
        self.assertEqual(trace.steps[3].commands[1]["role"], "graphics", "The merge is in the trace")
        self.assertEqual(self.editor.project, self.project, "The team never touches the real project")

    def test_the_editor_cuts_first_and_the_others_plan_on_its_cut(self):
        model = TeamModel({"director": [director(("captions", "Captions for the talk."), ("editor", "Cut it."))],
                           "editor": [plan(step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause",
                                                0.9))]})
        result, trace = agent_runtime.run_team(model, self.project, "daily_short", self.context("daily_short"),
                                               limits=Limits(fix_rounds=0))
        self.assertEqual(model.asked()[:3], ["director", "editor", "captions"], "The Editor plans first")
        self.assertIn("20.00 s long", model.prompt("editor"))
        self.assertIn("19.00 s long", model.prompt("captions"), "Captions plan on the Editor's cut")
        self.assertEqual(result.steps[0].cmd, "timeline.extract")
        self.assertEqual(trace.team[0]["role"], "captions", "The Director's order is kept for the priorities")

    def test_a_failing_step_goes_back_to_its_member_only(self):
        model = TeamModel({"director": [director(("audio", "Level it."), ("graphics", "Retitle."))],
                           "audio": [plan(self.louder())],
                           "graphics": [plan(self.retitled(clip="no-such-clip")), plan(self.retitled())]})
        result, trace = agent_runtime.run_team(model, self.project, "polish", self.context())
        self.assertEqual(model.asked(), ["director", "audio", "graphics", "graphics"], "Audio is not asked again")
        fix = model.prompt("graphics", 1)
        self.assertIn("Your previous plan:", fix)
        self.assertIn("- step 1 (graphic.update):", fix, "Numbered as in the member's own plan")
        self.assertIn("Return your whole corrected plan.", fix)
        self.assertEqual((trace.rounds, result.rounds, trace.outcome), (1, 1, "ready"))
        corrected = next(item for item in trace.steps if item.kind == "fix" and item.role == "graphics")
        self.assertEqual(corrected.title, "Graphics: the corrected plan, round 1")
        self.assertIn("graphic.update", corrected.inputs["problems"])
        self.assertEqual([(item.cmd, item.error) for item in result.steps[:2]],
                         [("audio.clip", ""), ("graphic.update", "")])
        self.assertIn("Vidu checked its plan and fixed it in 1 round(s).", result.notes)

    def test_a_corrected_cut_has_the_members_after_the_editor_plan_again(self):
        backwards = step("timeline.extract", {"start_ms": 2000, "end_ms": 1000}, "backwards", 0.8)
        good = step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause", 0.9)
        model = TeamModel({"director": [director(("editor", "Cut."), ("captions", "Caption."))],
                           "editor": [plan(backwards), plan(good)]})
        result, trace = agent_runtime.run_team(model, self.project, "daily_short", self.context("daily_short"),
                                               limits=Limits(fix_rounds=1))
        self.assertEqual(model.asked()[:5], ["director", "editor", "captions", "editor", "captions"])
        self.assertIn("20.00 s long", model.prompt("captions", 0), "First on the project: the cut failed")
        self.assertIn("19.00 s long", model.prompt("captions", 1), "Then on the corrected cut")
        self.assertNotIn("Your previous plan:", model.prompt("captions", 1), "A fresh plan: the times moved")
        titles = [item.title for item in trace.steps if item.role == "captions"]
        self.assertEqual(titles[:2], ["Captions: the plan", "Captions: the plan on the Editor's new cut, round 1"])
        self.assertEqual((result.steps[0].cmd, result.steps[0].error), ("timeline.extract", ""))

    def test_the_director_choosing_no_member_plans_nothing(self):
        model = TeamModel({"director": [{"summary": "Nothing to do here.", "steps": []}]})
        result, trace = agent_runtime.run_team(model, self.project, "captions", self.context("captions"))
        self.assertEqual(model.asked(), ["director"])
        self.assertEqual((result.summary, trace.team), ("Nothing to do here.", []))
        self.assertIn("No member chosen: there is nothing to plan.", trace.steps[0].decisions)
        self.assertEqual([item.kind for item in trace.steps][:4], ["plan", "merge", "act", "observe"])
        with self.assertRaises(auto_plan.ProviderError):
            agent_runtime.run_team(TeamModel({"director": [["not", "a", "choice"]]}), self.project, "captions",
                                   self.context("captions"))
        with self.assertRaises(auto_plan.ProviderError):
            agent_runtime.run_team(TeamModel(), self.project, "no-such-goal", self.context())
        with self.assertRaises(auto_plan.ProviderError):
            agent_runtime.run_team(TeamModel(), self.project, "polish", self.context(), roles=["director"])

    def test_the_directors_answer_is_held_to_its_offer(self):
        offered = {"editor": 3, "audio": 2}
        summary, chosen, skills = agent_runtime.director_choice(
            {"summary": "s", "skills": ["bayan-etiquette", "made-up", "bayan-etiquette"],
             "roles": [{"role": "Audio", "brief": "b"}, {"role": "graphics", "brief": "not offered"}, "editor",
                       {"role": "audio", "brief": "twice"}]}, offered, ["bayan-etiquette"])
        self.assertEqual((summary, chosen, skills), ("s", [("audio", "b"), ("editor", "")], ["bayan-etiquette"]))
        schema = agent_runtime.director_schema(["editor", "audio"], ["bayan-etiquette"], short_text=True)
        self.assertEqual(schema["required"], ["summary", "roles", "skills"])
        self.assertEqual(schema["properties"]["skills"]["items"]["enum"], ["bayan-etiquette"])
        self.assertEqual(schema["properties"]["summary"]["maxLength"], 300)
        self.assertFalse(schema["additionalProperties"])

    # ------------------------------------------------------------------ the merge
    def test_conflicts_are_resolved_by_the_fixed_priorities(self):
        ctx = self.context()
        bases = {name: self.project for name in ROLES}
        title = self.refs["title"]

        def update(text):
            return Step("graphic.update", {"clip_id": title, "graphic": {"kind": "text", "text": text}}, text, 0.8)
        theirs, ours, sound = update("Captions' text"), update("Graphics' text"), Step(
            "audio.clip", {"clip_id": self.refs["v1a"], "gain_db": 1.0}, "level", 0.8)
        zoom = Step("clip.transform", {"clip_id": self.refs["v1a"], "values": {"scale": 1.2}}, "a zoom", 0.8)
        merged, lines = agent_runtime.merge({"captions": [theirs], "graphics": [ours, zoom], "audio": [sound]},
                                            ["graphics", "captions", "audio"], ctx, bases=bases)
        self.assertEqual(merged, [sound, theirs, ours, zoom], "Editor, Audio, Captions, Graphics")
        self.assertEqual(theirs.error, "Left out: step 3 (Graphics) changes the same clip at the same time; the "
                                       "Director put Graphics first.")
        self.assertTrue(theirs.conflict)
        self.assertEqual((ours.error, sound.error, zoom.error), ("", "", ""),
                         "Other kinds of change on the same clip are no conflict")
        self.assertEqual(lines, ["Step 2 (Captions, graphic.update) left out for step 3 (Graphics, graphic.update): "
                                 "the Director put Graphics first."])
        # The owner's memories come before the Director's order.
        self.memory.remember_spelling("Jinah", "Jinnah")
        named, other = update("Jinnah speaks"), update("A speaker")
        merged, lines = agent_runtime.merge({"captions": [named], "graphics": [other]}, ["graphics", "captions"], ctx,
                                            bases=bases)
        self.assertEqual(named.error, "")
        self.assertIn("the owner's memories shaped the other step", other.error)
        # Protected ranges come before both.
        self.project.source(self.refs["talk"]).protected_ranges = [[2000, 4000]]
        into = Step("timeline.extract", {"start_ms": 1500, "end_ms": 2500}, "into the verse", 0.9)
        beside = Step("timeline.extract", {"start_ms": 1000, "end_ms": 1900}, "before it", 0.9)
        merged, lines = agent_runtime.merge({"editor": [into], "audio": [beside]}, ["editor", "audio"], ctx,
                                            bases=bases)
        self.assertIn("it cuts a protected range, and protected ranges come first", into.error)
        self.assertEqual(beside.error, "")
        # Steps far apart in time do not conflict, and a failed step conflicts with nothing.
        early, late = (Step("timeline.extract", {"start_ms": 500, "end_ms": 900}, "a", 0.9),
                       Step("timeline.extract", {"start_ms": 15000, "end_ms": 16000}, "b", 0.9))
        failed = Step("timeline.extract", {"start_ms": 500, "end_ms": 900}, "c", 0.9, error="its own problem")
        agent_runtime.merge({"editor": [early], "audio": [late, failed]}, ["editor", "audio"], ctx, bases=bases)
        self.assertEqual((early.error, late.error, failed.error), ("", "", "its own problem"))
        # Two additions to one track at the same time conflict whatever they add; on two tracks they do not.
        caption = Step("graphic.add", {"graphic": {"kind": "text", "text": "a"}, "track_id": "v2", "start_ms": 6000,
                                       "duration_ms": 2000}, "a", 0.8)
        picture = Step("clip.add", {"source_id": "src-photo", "track_id": "v2", "start_ms": 7000,
                                    "duration_ms": 2000}, "b", 0.8)
        elsewhere = Step("clip.add", {"source_id": "src-photo", "track_id": "v1", "start_ms": 7000,
                                      "duration_ms": 2000}, "c", 0.8)
        agent_runtime.merge({"editor": [picture, elsewhere], "graphics": [caption]}, ["editor", "graphics"], ctx,
                            bases=bases)
        self.assertEqual((picture.error, elsewhere.error), ("", ""))
        self.assertIn("changes the same track at the same time; the Director put Editor first", caption.error)

    def test_a_conflict_in_a_run_is_shown_not_sent_back(self):
        """The Editor puts a picture (B-roll) on V2 where Graphics puts a lower third: two additions to one track at
        the same time. The Director put Graphics first, so the Editor's step is left out - and not sent back."""
        broll = step("clip.add", {"source_id": self.refs["photo"], "track_id": "v2", "start_ms": 6000,
                                  "duration_ms": 3000}, "B-roll on the narration")
        lower = step("graphic.add", {"graphic": {"kind": "text", "text": "A speaker"}, "track_id": "v2",
                                     "start_ms": 7000, "duration_ms": 3000}, "a lower third")
        model = TeamModel({"director": [director(("graphics", "A lower third."), ("editor", "B-roll."))],
                           "editor": [plan(broll)], "graphics": [plan(lower)]})
        result, trace = agent_runtime.run_team(model, self.project, "documentary", self.context("documentary"))
        self.assertEqual(model.asked(), ["director", "editor", "graphics"], "No fix round for a conflict")
        self.assertEqual([(item.cmd, item.role) for item in result.steps[:2]],
                         [("clip.add", "editor"), ("graphic.add", "graphics")])
        self.assertTrue(result.steps[0].error.startswith("Left out: step 2 (Graphics) changes the same track at the "
                                                         "same time; the Director put Graphics first."),
                        result.steps[0].error)
        self.assertEqual(result.steps[1].error, "")
        merge = next(item for item in trace.steps if item.kind == "merge")
        self.assertEqual(merge.decisions, ["Step 1 (Editor, clip.add) left out for step 2 (Graphics, graphic.add): "
                                           "the Director put Graphics first."])
        self.assertIn("1 step(s) did not pass the checks and will not be applied.", result.notes)
        self.assertEqual(trace.rounds, 0)

    # ------------------------------------------------------------------ providers and limits
    def test_members_on_different_providers_plan_in_parallel_and_on_one_provider_one_at_a_time(self):
        barrier = threading.Barrier(2, timeout=20)

        def together(_member):
            barrier.wait()  # Both requests must be open at once, or this breaks.
        first = TeamModel({"audio": [plan(self.louder())]}, before=together)
        second = TeamModel({"graphics": [plan(self.retitled())]}, before=together)
        lead = TeamModel({"director": [director(("audio", "a"), ("graphics", "g"))]})
        result, trace = agent_runtime.run_team(lead, self.project, "polish", self.context(),
                                               providers={"audio": first, "graphics": second})
        self.assertEqual((lead.asked(), first.asked(), second.asked()), (["director"], ["audio"], ["graphics"]))
        self.assertEqual([item.cmd for item in result.steps][:2], ["audio.clip", "graphic.update"])
        self.assertEqual([item["provider"] for item in trace.team], ["scripted", "scripted"])
        open_now, most = [0], [0]
        lock = threading.Lock()

        def one_at_a_time(member):
            if member == "director":
                return
            with lock:
                open_now[0] += 1
                most[0] = max(most[0], open_now[0])
            time.sleep(0.05)
            with lock:
                open_now[0] -= 1
        shared = TeamModel({"audio": [plan(self.louder())], "graphics": [plan(self.retitled())]},
                           before=one_at_a_time)
        lead = TeamModel({"director": [director(("audio", "a"), ("graphics", "g"))]})
        agent_runtime.run_team(lead, self.project, "polish", self.context(),
                               providers={"audio": shared, "graphics": shared})
        self.assertEqual((shared.asked(), most[0]), (["audio", "graphics"], 1), "One model: one request at a time")

    def test_the_team_shares_the_runs_limits(self):
        failing = plan(self.retitled(clip="no-such-clip"))
        answers = {"director": [director(("audio", "a"), ("graphics", "g"))], "audio": [plan(self.louder())],
                   "graphics": [failing, failing, failing]}
        tokens = TeamModel(answers, usage={"input": 600, "output": 100})
        result, trace = agent_runtime.run_team(tokens, self.project, "polish", self.context(),
                                               limits=Limits(tokens=2000))
        self.assertEqual((trace.outcome, trace.tokens, len(tokens.requests)), ("limit:tokens", 2100, 3),
                         "The Director's and both members' tokens count against the one budget")
        self.assertIn("Vidu stopped at its tokens limit and handed over the current draft for your review.",
                      result.notes)
        rounds = TeamModel({**answers, "graphics": [failing]})
        _result, trace = agent_runtime.run_team(rounds, self.project, "polish", self.context(),
                                                limits=Limits(fix_rounds=0))
        self.assertEqual((trace.outcome, len(rounds.requests)), ("limit:fix rounds", 3))
        ticking = itertools.count(0, 100)
        slow = TeamModel({**answers, "graphics": [failing, failing]})
        _result, trace = agent_runtime.run_team(slow, self.project, "polish", self.context(),
                                                limits=Limits(time_s=150.0), clock=lambda: float(next(ticking)))
        self.assertEqual((trace.outcome, len(slow.requests)), ("limit:time", 3))
        self.assertEqual(trace.limits["time_s"], 150.0)

    def test_a_member_that_cannot_plan_is_noted_and_the_others_go_on(self):
        class Broken:
            id, model = "broken", "x"

            def complete_json(self, *args, **kwargs):
                raise auto_plan.ProviderError("the server did not answer")
        lead = TeamModel({"director": [director(("audio", "a"), ("graphics", "g"))],
                          "graphics": [plan(self.retitled())]})
        result, trace = agent_runtime.run_team(lead, self.project, "polish", self.context(),
                                               providers={"audio": Broken()})
        self.assertIn("Audio could not plan: the server did not answer", result.notes)
        self.assertEqual(result.steps[0].cmd, "graphic.update")
        self.assertIn("Audio could not plan: the server did not answer",
                      next(item for item in trace.steps if item.role == "audio").decisions)
        with self.assertRaises(auto_plan.ProviderError):
            agent_runtime.run_team(TeamModel({"director": [director(("audio", "a"))]}), self.project, "polish",
                                   self.context(), providers={"audio": Broken()})

    def test_cancel_stops_the_team(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(agent_runtime.Stopped):
            agent_runtime.run_team(TeamModel(), self.project, "polish", self.context(), cancel_event=cancel)

    # ------------------------------------------------------------------ skills
    def test_the_skills_text_reaches_the_planner_and_the_directors_choice_the_members(self):
        section = "Skills for this goal (expert guidance):\n- Bayan etiquette (bayan-etiquette): respect"
        model = TeamModel({"director": [{"summary": "s", "steps": []}]})
        ctx = self.context("clean_talk", skills_text=section,
                           skills=[{"id": "bayan-etiquette", "name": "Bayan etiquette", "description": "respect",
                                    "loaded": True}])
        single = TeamModel()
        single.complete_json = lambda system, prompt, schema, **_: (single.requests.append(prompt), EMPTY)[1]
        _plan, trace = agent_runtime.run(single, self.project, "clean_talk", ctx)
        prompt = single.requests[0]
        self.assertIn(section, prompt)
        self.assertLess(prompt.index(section), prompt.index("Goal: Clean a talk."), "In the part that stays the same")
        self.assertEqual(trace.skills, ["bayan-etiquette"])
        self.assertEqual(trace.steps[0].inputs["skills_characters"], len(section))
        loads = []

        def skills_for(chosen):
            loads.append(list(chosen))
            return f"LOADED {', '.join(chosen)}", ["timeline.lift"]
        ctx.skills_for = skills_for
        lift = step("timeline.lift", {"start_ms": 12000, "end_ms": 13000}, "a gap", 0.9)
        model = TeamModel({"director": [director(("editor", "Cut gently."), skills=["bayan-etiquette"])],
                           "editor": [plan(lift)]})
        result, trace = agent_runtime.run_team(model, self.project, "clean_talk", ctx, limits=Limits(fix_rounds=0))
        schema = model.requests[0][3]
        self.assertEqual(schema["properties"]["skills"]["items"]["enum"], ["bayan-etiquette"])
        self.assertIn("- bayan-etiquette: Bayan etiquette - respect", model.prompt("director"))
        self.assertEqual((loads, trace.skills), ([["bayan-etiquette"]], ["bayan-etiquette"]))
        self.assertIn("LOADED bayan-etiquette", model.prompt("editor"))
        self.assertNotIn(section, model.prompt("editor"), "The Director's choice, not the default one")
        self.assertEqual(next(item for item in trace.steps if item.role == "editor").inputs["skills"],
                         ["bayan-etiquette"])
        self.assertEqual((result.steps[0].cmd, result.steps[0].confidence), ("timeline.lift", 0.3),
                         "A command the chosen skill avoids is proposed unticked, not refused")
        act = next(item for item in trace.steps if item.kind == "act")
        self.assertIn("Step 1: proposed unticked (a skill avoids timeline.lift)", act.decisions)

    def test_a_command_a_loaded_skill_avoids_is_proposed_unticked(self):
        lift = step("timeline.lift", {"start_ms": 12000, "end_ms": 13000}, "a gap", 0.9)
        cut = step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause", 0.9)
        model = TeamModel()
        model.complete_json = lambda system, prompt, schema, **_: plan(lift, cut)
        result, trace = agent_runtime.run(model, self.project, "clean_talk",
                                          self.context("clean_talk", skills_avoid=["timeline.lift"]),
                                          limits=Limits(fix_rounds=0))
        self.assertEqual([(item.cmd, item.confidence, item.error) for item in result.steps[:2]],
                         [("timeline.lift", 0.3, ""), ("timeline.extract", 0.9, "")])
        self.assertIn("Step 1: proposed unticked (a skill avoids timeline.lift)", trace.steps[1].decisions)

    def test_the_window_context_reads_the_skill_library(self):
        import skills
        from vidu_window import ViduController
        store = skills.SkillStore(self.data)
        folder = skills.write_skill(self.data / "source" / "gentle-cuts", {
            "id": "gentle-cuts", "name": "Gentle cuts", "description": "Cut a talk gently.", "goals": ["clean_talk"],
            "languages": [], "version": "1.0", "cutroom_versions": ">=0.1", "requires": ["timeline.extract_many"],
            "use_when": "A talk.", "author": "Tests"}, "## When to use\nA talk.\n\n## Instructions\nCut gently.",
            prefer={"prefer": ["timeline.extract_many"], "avoid": ["timeline.lift"]})
        store.install(folder)
        window = SimpleNamespace(skill_store=lambda: store)
        text, listed, load, avoid = ViduController._skills(SimpleNamespace(window=window), "clean_talk", self.project,
                                                           None)
        self.assertIn("Gentle cuts (gentle-cuts)", text)
        self.assertIn("Cut gently.", text, "Its full text is loaded")
        self.assertEqual(listed, [{"id": "gentle-cuts", "name": "Gentle cuts", "description": "Cut a talk gently.",
                                   "loaded": True}])
        self.assertEqual(avoid, ["timeline.lift"])
        self.assertNotIn("Cut gently.", load([])[0], "Chosen none: only the list")
        self.assertEqual(load([])[1], [])
        self.assertEqual((("Cut gently." in load(["gentle-cuts"])[0]), load(["gentle-cuts"])[1]),
                         (True, ["timeline.lift"]))
        self.assertEqual(ViduController._skills(SimpleNamespace(window=SimpleNamespace()), "clean_talk",
                                                self.project, None), ("", [], None, []), "No library: no skills")


class TeamSettingsTests(unittest.TestCase):
    def test_role_choices_follow_the_plan_unless_chosen(self):
        from ai_providers import AISettings
        with tempfile.TemporaryDirectory(prefix="cutroom-team-settings-") as folder:
            settings = AISettings(folder)
            settings.choose("plan", "ollama", "qwen3:4b")
            self.assertEqual(settings.choice("role:graphics"), settings.choice("plan"))
            self.assertFalse(settings.chosen("role:graphics"))
            settings.choose("role:graphics", "claude", "claude-opus-5-5")
            self.assertEqual(settings.choice("role:graphics")["provider"], "claude")
            self.assertEqual(settings.choice("role:audio")["provider"], "ollama", "Other roles keep the plan's")
            settings.choose("plan", "lmstudio")
            self.assertEqual(settings.choice("role:audio")["provider"], "lmstudio")
            settings.reset("role:graphics")
            self.assertEqual(settings.choice("role:graphics")["provider"], "lmstudio")

    def test_the_team_switch_default(self):
        from ai_providers import PROVIDERS
        from auto_edit_window import TEAM_MIN_GB, team_default
        self.assertTrue(team_default(PROVIDERS["claude"], 4.0), "A paid provider: team")
        self.assertFalse(team_default(PROVIDERS["local"], 7.8), "The owner's laptop: one planner")
        self.assertTrue(team_default(PROVIDERS["local"], float(TEAM_MIN_GB)))
        self.assertFalse(team_default(PROVIDERS["ollama"], 64.0), "Another server: its speed is not known")
        self.assertFalse(team_default(None, 64.0))

    def test_the_panels_switch_reports_only_the_owners_changes(self):
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from auto_edit_panel import AutoEditPanel
        app = QApplication.instance() or QApplication([])
        attached = []

        class Controller:
            def attach_team_switch(self, panel):
                attached.append(panel)
                panel.set_team(True, "Because.")
        host = QWidget()
        host.auto_edit = Controller()
        panel = AutoEditPanel()
        QVBoxLayout(host).addWidget(panel)
        changes = []
        panel.teamChanged.connect(changes.append)
        host.show()
        app.processEvents()
        try:
            self.assertEqual(attached, [panel], "The first show asks the window's controller")
            self.assertTrue(panel.team.isChecked())
            self.assertIn("Because.", panel.team.toolTip())
            self.assertEqual(changes, [], "Showing the state is not the owner's change")
            panel.team.click()
            self.assertEqual(changes, [False])
            host.hide()
            host.show()
            app.processEvents()
            self.assertEqual(len(attached), 1, "Once")
        finally:
            host.close()
            host.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
