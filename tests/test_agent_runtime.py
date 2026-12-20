"""The agent runtime (order of work step 10, Phase A; owner's Build Addendum r3 section 2.1): plan -> act (every step
on a copy through the validator and the rules) -> observe (the critic) -> fix (back to the model, Cutroom's own fixes
for procedures) -> stop (ready, or at a limit of fix rounds, time or tokens, never looping forever); traces of every
step stored with the project; protected ranges enforced whatever the rules say; a preference lowers a proposal's
confidence; remembered spellings correct the plan's text; the rules-based plan through the same checks."""

from dataclasses import asdict
import itertools
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
import auto_plan
from agent_runtime import Context, Limits, Trace, TraceStore
from auto_plan import Step
from command_fixtures import basic
from rules_engine import Rule, RuleStore
from vidu_memory import MemoryStore


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers, usage=None):
        self.answers, self.prompts, self.last_usage = list(answers), [], usage

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append(prompt)
        return self.answers.pop(0)


def step(cmd, args, reason="because", confidence=0.7):
    return {"cmd": cmd, "args_json": json.dumps(args), "reason": reason, "confidence": confidence}


def answer(*steps, summary="plan"):
    return {"summary": summary, "steps": list(steps)}


class LongTalkTests(unittest.TestCase):
    """Architecture audit (17 Nov 2026): a talk longer than the model reads at once was planned only at its start;
    now it is planned in parts (auto_plan.transcript_windows), the last part asked first."""

    def test_a_long_talk_is_planned_in_parts_and_every_line_is_planned_once(self):
        import uuid
        from project import Editor, Project, Source
        editor = Editor(Project.new("Long talk"))
        cues = [[at, at + 2500, f"line {index} about patience and prayer"]
                for index, at in enumerate(range(0, 600000, 3000))]
        source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 600000, True, True, 1920, 1080, 30.0,
                        transcript=cues)
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=600000)
        windows = auto_plan.transcript_windows(editor.project, max_chars=2000, maps=False)
        self.assertGreater(len(windows), 3)
        model = ScriptedModel(*[answer(summary=f"part {n}") for n in range(len(windows))])
        ctx = Context(rules=[], memories=[], placeholders={}, known=None, max_transcript=2000)
        plan, _trace = agent_runtime.run(model, editor.project, "clean_talk", ctx)
        self.assertEqual(len(model.prompts), len(windows), "one request per part")
        self.assertIn("line 199 ", model.prompts[0], "the last part is asked first")
        for index in range(len(cues)):
            asked = [prompt for prompt in model.prompts if f"line {index} " in prompt]
            self.assertEqual(len(asked), 1, f"line {index} is planned exactly once")
        self.assertTrue(any(f"{len(windows)} parts" in note for note in plan.notes))
        self.assertFalse(any("covers its beginning" in note for note in plan.notes))
        short = ScriptedModel(answer())
        agent_runtime.run(short, editor.project, "clean_talk", Context(rules=[], memories=[], placeholders={},
                                                                         known=None))
        self.assertEqual(len(short.prompts), 1, "a talk that fits is asked once")


GOOD = step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "a pause", 0.9)
BAD = step("timeline.extract", {"start_ms": 2000, "end_ms": 1000}, "backwards", 0.8)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-runtime-")
        self.data = Path(self.temporary.name)
        self.rules = RuleStore(self.data / "vidu")
        self.memory = MemoryStore(self.data / "vidu")
        self.editor, self.refs = basic()
        self.project = self.editor.project

    def tearDown(self):
        self.temporary.cleanup()

    def context(self, **extra) -> Context:
        rules = self.rules.effective(goal="clean_talk", aspect="landscape")
        return Context(rules=rules, memories=[], memory_store=self.memory, placeholders={}, known=None, **extra)

    def test_a_good_plan_is_checked_and_gets_cutrooms_own_fixes(self):
        model = ScriptedModel(answer(GOOD))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context(), sequence="Sequence 1")
        self.assertEqual([item.kind for item in trace.steps], ["plan", "act", "observe", "fix", "stop"])
        self.assertEqual(trace.outcome, "ready")
        self.assertEqual([item.cmd for item in plan.steps], ["timeline.extract", "audio.cut_fades"],
                         "The cut left an audio cut without fades: the fade rule's own step follows")
        own = plan.steps[1]
        self.assertEqual((own.args, own.confidence, own.error), ({"fade_ms": 10}, 0.9, ""))
        self.assertIn("Fades at audio cuts", own.reason)
        self.assertIn("starter.audio.fades_ducking", trace.rules_used)
        self.assertEqual(trace.steps[3].rules, ["starter.audio.fades_ducking"])
        self.assertEqual(trace.findings, {"starter.audio.fades_ducking": 3},
                         "A procedure counts wherever it is not done: the new cut, the old cut between the two talk "
                         "clips, and the music's cut (one fade step fixes them all)")
        self.assertEqual(trace.steps[1].commands, [{"step": 1, "cmd": "timeline.extract", "ok": True, "error": ""}])
        self.assertTrue(trace.steps[0].commands[0]["args"] == {"start_ms": 1000, "end_ms": 2000})
        self.assertEqual(plan.notes, [], "Nothing to tell: no rounds, nothing left, nothing failed")
        self.assertEqual((trace.goal, trace.provider, trace.sequence, trace.rounds), ("clean_talk", "scripted", "Sequence 1", 0))
        self.assertTrue(trace.started and trace.ended)
        self.assertIn("Rules (", model.prompts[0])
        self.assertIn("[starter.cutting.words]", model.prompts[0], "The model is told the rules")
        uses = agent_runtime.rule_uses(trace)
        self.assertEqual(uses["starter.audio.fades_ducking"], {"used": 1, "blocked": 0, "found": 1})
        self.assertEqual(uses["starter.cutting.words"], {"used": 1, "blocked": 0, "found": 0})
        self.assertEqual(self.editor.project, self.project, "The runtime never touches the real project")

    def test_a_failing_step_goes_back_to_the_model_once_fixed_it_is_ready(self):
        model = ScriptedModel(answer(BAD), answer(GOOD))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context())
        self.assertEqual([item.kind for item in trace.steps], ["plan", "act", "observe", "fix", "act", "observe", "fix", "stop"])
        self.assertEqual((trace.outcome, trace.rounds, plan.rounds), ("ready", 1, 1))
        self.assertEqual(len(model.prompts), 2)
        self.assertIn("step 1 (timeline.extract)", model.prompts[1])
        self.assertIn("Return the whole corrected plan.", model.prompts[1])
        self.assertIn("Your previous plan:", model.prompts[1])
        self.assertEqual(plan.notes, ["Vidu checked its plan and fixed it in 1 round(s)."])
        self.assertEqual(trace.steps[1].commands[0]["ok"], False)
        self.assertTrue(trace.steps[1].commands[0]["error"])

    def test_limits_stop_the_loop_with_a_note(self):
        model = ScriptedModel(answer(BAD))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=0))
        self.assertEqual(trace.outcome, "limit:fix rounds")
        self.assertEqual([item.kind for item in trace.steps], ["plan", "act", "observe", "fix", "stop"],
                         "Cutroom's own fade step still comes (the fixture's old cut has no fade)")
        self.assertTrue(plan.steps[0].error)
        self.assertIn("1 step(s) did not pass the checks and will not be applied.", plan.notes)
        self.assertIn("Vidu stopped at its fix rounds limit and handed over the current draft for your review.", plan.notes)
        self.assertEqual(trace.steps[-1].title, "Stopped at the fix rounds limit")
        tokens = ScriptedModel(answer(BAD), answer(BAD), usage={"input": 900, "output": 200})
        _plan, trace = agent_runtime.run(tokens, self.project, "clean_talk", self.context(), limits=Limits(tokens=1000))
        self.assertEqual((trace.outcome, trace.tokens, len(tokens.prompts)), ("limit:tokens", 1100, 1))
        slow = ScriptedModel(answer(BAD), answer(BAD))
        ticking = itertools.count(0, 100)
        _plan, trace = agent_runtime.run(slow, self.project, "clean_talk", self.context(),
                                         limits=Limits(time_s=150.0), clock=lambda: float(next(ticking)))
        self.assertEqual((trace.outcome, len(slow.prompts)), ("limit:time", 1))
        self.assertEqual(agent_runtime.limits_for("local").tokens, 2_000_000, "Local models cost nothing")
        self.assertEqual(agent_runtime.limits_for("claude").time_s, 420.0)

    def test_protected_ranges_are_enforced_whatever_the_rules_say(self):
        self.project.source(self.refs["talk"]).protected_ranges = [[2000, 4000]]
        self.rules.set_status("starter.religious.verses", "disabled")  # Even with the rule off.
        model = ScriptedModel(answer(step("timeline.extract", {"start_ms": 2500, "end_ms": 3000}, "mid-verse", 0.9),
                                     GOOD))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=0))
        self.assertTrue(plan.steps[0].error.startswith("Cuts a protected range"), plan.steps[0].error)
        self.assertEqual(plan.steps[1].error, "", "The step after it still runs on the copy; the music that was "
                         "already under the recitation is not its fault (the cut moved it, it did not add it)")
        ctx = self.context()
        unchanged = agent_runtime.critic(self.project, self.project, ctx, agent_runtime._check_context(self.project, ctx))
        self.assertNotIn("starter.religious.no_music", {finding.rule_id for finding in unchanged},
                         "A problem the owner's own timeline had is not the plan's: the critic leaves it out")
        self.assertEqual([item.cmd for item in plan.steps][:2], ["timeline.extract", "timeline.extract"])

    def test_a_step_that_changes_nothing_is_an_error_for_the_model(self):
        """Reviewer's finding 5: a key misspelled inside a dict argument passes validation and is dropped by the
        command; the step then changed nothing and must not be shown as a confident proposal. Cutroom's own fade
        step is not judged this way (auto_plan.dry_run checks it, after the plan's steps)."""
        typo = step("audio.processing", {"clip_id": self.refs["v1a"], "values": {"denoise_bd": 20}}, "noisy", 0.9)
        model = ScriptedModel(answer(typo, GOOD))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=0))
        self.assertEqual(plan.steps[0].error, "changed nothing: check the argument names and values")
        self.assertEqual(trace.steps[1].commands[0], {"step": 1, "cmd": "audio.processing", "ok": False,
                                                      "error": "changed nothing: check the argument names and values"})
        self.assertEqual([(item.cmd, item.error) for item in plan.steps[1:]],
                         [("timeline.extract", ""), ("audio.cut_fades", "")], "The rest of the plan and the fade step")
        right = ScriptedModel(answer(step("audio.processing", {"clip_id": self.refs["v1a"],
                                                               "values": {"denoise_db": 20}}, "noisy", 0.9)))
        plan, _trace = agent_runtime.run(right, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=0))
        self.assertEqual(plan.steps[0].error, "", "The right key changes the clip: no error")
        # Cutroom's own fix steps are never called "changed nothing": with every cut faded already, its fade step
        # is a quiet no-op even when the whole plan is checked again (3 Check runs validate_steps over all steps).
        self.editor.fade_audio_cuts(10)
        ctx = self.context()
        own = agent_runtime.own_fix({"cmd": "audio.cut_fades", "args": {"fade_ms": 10}, "reason": "Fades"})
        theirs = Step("audio.cut_fades", {"fade_ms": 10}, "a fade", 0.9)
        agent_runtime.validate_steps(self.editor.project, [own, theirs], ctx,
                                     agent_runtime._check_context(self.editor.project, ctx))
        # The model's own fade step with nothing to fade says so plainly (proof run 7, 4 Dec 2026: on a video with
        # no cut it was told "check the argument names" and the review asked for it again).
        self.assertEqual(own.error, "")
        self.assertIn("there is no audio cut without a fade here", theirs.error)
        self.assertIn("do not ask for it again", theirs.error)

    def test_a_preference_lowers_a_proposals_confidence_and_a_limit_blocks_a_step(self):
        avoid = self.rules.create({"id": "", "name": "No splits", "description": "d", "kind": "preference",
                                   "action": {"avoid_command": "clip.split"}})
        model = ScriptedModel(answer(step("clip.split", {"clip_id": self.refs["v1a"], "position_ms": 600}, "guess", 0.9)))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context())
        self.assertEqual(plan.steps[0].confidence, 0.3, "Proposed unticked, not refused")
        self.assertEqual(plan.steps[0].error, "")
        self.assertIn(f"Step 1: proposed unticked (rule {avoid.id})", trace.steps[1].decisions)
        self.assertIn(avoid.id, trace.rules_used)
        # A threshold newly broken by a step is an error for that step (the validator), checked on the copy.
        self.project.source(self.refs["talk"]).transcript_words = [[800, 1300, "salam"], [1400, 1900, "alaikum"]]
        inside = ScriptedModel(answer(step("timeline.extract", {"start_ms": 1000, "end_ms": 1100}, "inside", 0.9)))
        plan, trace = agent_runtime.run(inside, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=0))
        self.assertIn("breaks the rule 'Never cut inside a word'", plan.steps[0].error)
        self.assertIn("starter.cutting.words", trace.steps[1].rules)
        uses = agent_runtime.rule_uses(trace)
        self.assertEqual(uses["starter.cutting.words"]["blocked"], 1)

    def test_remembered_spellings_correct_the_plans_text(self):
        memory = self.memory.remember_spelling("Jinah", "Jinnah")
        ctx = self.context()
        steps = [Step("graphic.add", {"graphic": {"kind": "text", "text": "Jinah speaks"}, "name": "Jinah"}),
                 Step("marker.add", {"position_ms": 10, "name": "@placeholder"}), Step("clip.split", {"clip_id": "Jinah"})]
        changed = agent_runtime.spell_steps(steps, ctx)
        self.assertEqual(changed, [(0, "graphic.add", [memory.id]), (2, "clip.split", [memory.id])])
        self.assertEqual(steps[0].args, {"graphic": {"kind": "text", "text": "Jinnah speaks"}, "name": "Jinnah"})
        self.assertEqual(steps[1].args["name"], "@placeholder", "Placeholders are never touched")
        model = ScriptedModel(answer(step("graphic.add", {"graphic": {"kind": "text", "text": "Jinah speaks"},
                                                          "track_id": "v2", "start_ms": 6000, "duration_ms": 2000,
                                                          "name": "Jinah"}, "a name card", 0.8)))
        plan, trace = agent_runtime.run(model, self.project, "polish", Context(
            rules=self.rules.effective(goal="polish", aspect="landscape"), memories=self.memory.items(),
            memory_store=self.memory, placeholders={}, known=None), limits=Limits(fix_rounds=0))
        self.assertIn("[" + memory.id + "] Always write 'Jinnah'", model.prompts[0])
        self.assertEqual(memory.id, trace.memories_used[0])
        self.assertEqual(plan.steps[0].error, "")
        self.assertEqual((plan.steps[0].args["graphic"]["text"], plan.steps[0].args["name"]), ("Jinnah speaks", "Jinnah"))
        self.assertIn("Step 1 (graphic.add): remembered spelling applied", trace.steps[1].decisions)

    def polish(self, *steps, **limits):
        model = ScriptedModel(answer(*steps))
        plan, trace = agent_runtime.run(model, self.project, "polish", Context(
            rules=self.rules.effective(goal="polish", aspect="landscape"), memories=[], memory_store=self.memory,
            placeholders={}, known=None), limits=Limits(**limits))
        return model, plan, trace

    def test_a_readability_problem_with_a_safe_fix_is_cutrooms_to_fix_never_a_fix_round(self):
        """Plan v2 B6: a title the model adds too short or at the frame's edge gets Cutroom's safe fix in its own
        step (a longer duration into the free gap, the box inside the 5 % margin), so the model is not asked again."""
        card = step("graphic.add", {"graphic": {"kind": "text", "text": "Jinnah speaks", "x": 10, "y": 900},
                                    "track_id": "v2", "start_ms": 6000, "duration_ms": 2000, "name": "Name"}, "a card")
        model, plan, trace = self.polish(card)
        self.assertEqual((len(model.prompts), trace.rounds, plan.steps[0].error), (1, 0, ""), "No fix round")
        args = plan.steps[0].args
        self.assertEqual(args["duration_ms"], 2265, "1.5 s plus 13 characters at 17 a second")
        self.assertEqual((args["graphic"]["x"], args["graphic"]["y"], args["graphic"]["text"]),
                         (96.0, 900, "Jinnah speaks"))
        self.assertTrue(plan.steps[0].reason.startswith("a card Cutroom: Rule '"), plan.steps[0].reason)
        self.assertIn("Rule 'Titles hold long enough to read': lengthened", plan.steps[0].reason)
        self.assertIn("moved inside the safe margin", plan.steps[0].reason)
        self.assertNotIn("starter.readability.hold", trace.findings)

    def test_captions_from_a_template_at_the_edge_get_the_fix_in_their_payload(self):
        payload = {"graphic": {"kind": "text", "text": "Caption", "x": 96, "y": 900, "width": 1728, "height": 200,
                               "font_size": 56, "alignment": "center", "stroke_width": 3, "stroke_color": "#000000"},
                   "effects": []}
        captions = step("captions.insert_template", {"payload": payload, "cues": [[500, 2500, "First words"],
                                                                                   [3000, 5000, "Second words"]]})
        model = ScriptedModel(answer(captions))
        plan, trace = agent_runtime.run(model, self.project, "captions", self.context(), limits=Limits(fix_rounds=0))
        self.assertEqual((len(model.prompts), plan.steps[0].error), (1, ""))
        graphic = plan.steps[0].args["payload"]["graphic"]
        self.assertEqual((graphic["x"], graphic["y"], graphic["text"]), (96, 826.0, "Caption"),
                         "Both captions needed the same move: 1080 - 54 - 200")
        self.assertIn("moved inside the safe margin", plan.steps[0].reason)
        self.assertEqual(payload["graphic"]["y"], 900, "The model's answer itself is not changed in place")

    def test_a_plan_step_that_pushes_the_owners_title_to_the_edge_gets_cutrooms_fix_after_the_plan(self):
        title = self.project.source(self.project.clip(self.refs["title"]).source_id).graphic
        moved = {**asdict(title), "x": 1500.0}   # 1500 + 600 reaches past 1920 - 96.
        model, plan, trace = self.polish(step("graphic.update", {"clip_id": self.refs["title"], "graphic": moved},
                                              "to the right"))
        self.assertEqual((len(model.prompts), plan.steps[0].error), (1, ""))
        own = next(item for item in plan.steps if getattr(item, "own_fix", False) and item.cmd == "graphic.update")
        self.assertEqual((own.args["clip_id"], own.args["graphic"]["x"], own.error), (self.refs["title"], 1224.0, ""))
        self.assertIn("moved inside the safe margin", own.reason)

    def test_a_readability_problem_without_a_safe_fix_still_goes_back_to_the_model(self):
        later = step("graphic.add", {"graphic": {"kind": "text", "text": "Later"}, "track_id": "v2",
                                     "start_ms": 8000, "duration_ms": 5000}, "later")
        squeezed = step("graphic.add", {"graphic": {"kind": "text", "text": "Squeezed in"}, "track_id": "v2",
                                        "start_ms": 7000, "duration_ms": 1000}, "no room after it")
        _model, plan, _trace = self.polish(later, squeezed, fix_rounds=0)
        self.assertEqual(plan.steps[0].error, "")
        self.assertIn("breaks the rule 'Titles hold long enough to read'", plan.steps[1].error,
                      "The next title starts where it ends: nothing to lengthen into")

    def test_the_rules_plan_goes_through_the_same_checks(self):
        plan = auto_plan.rules_plan(self.project, self.refs["v1a"], [(1000, 2000)])
        plan, trace = agent_runtime.rules_run(self.project, plan, self.context(), sequence="Sequence 1")
        self.assertEqual([item.kind for item in trace.steps], ["plan", "act", "observe", "fix", "stop"])
        self.assertEqual((trace.provider, trace.outcome, trace.sequence), ("rules", "ready", "Sequence 1"))
        self.assertEqual([item.cmd for item in plan.steps], ["timeline.extract_many", "audio.cut_fades"])
        self.assertEqual([item.error for item in plan.steps], ["", ""])

    def test_cancel_and_pause(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(agent_runtime.Stopped):
            agent_runtime.run(ScriptedModel(answer(GOOD)), self.project, "clean_talk", self.context(), cancel_event=cancel)
        resume = threading.Event()  # Cleared: the timeline plays; set again by a timer: the run goes on.
        threading.Timer(0.4, resume.set).start()
        plan, trace = agent_runtime.run(ScriptedModel(answer(GOOD)), self.project, "clean_talk", self.context(),
                                        resume_event=resume)
        self.assertEqual(trace.outcome, "ready")
        self.assertTrue(resume.is_set())
        with self.assertRaises(auto_plan.ProviderError):
            agent_runtime.run(ScriptedModel(answer(GOOD)), self.project, "no-such-goal", self.context())

    def test_traces_are_stored_with_the_project(self):
        store = TraceStore(self.data)
        self.assertEqual(store.path, self.data / "vidu" / "traces" / "unsaved.jsonl")
        first = Trace("run-1", "clean_talk", "scripted", started="2026-11-06 12:00:00")
        first.add("plan", "The model's plan", 0.0, lambda: 1.5, commands=[{"cmd": "clip.split", "args": {}}],
                  rules=["starter.cutting.words"], memories=["mem-1"])
        store.append(first)
        store.append(Trace("run-2", "polish", "rules"))
        self.assertEqual([trace.id for trace in store.traces()], ["run-1", "run-2"])
        project_path = self.data / "Talk.cutroom.json"
        store.attach(project_path)
        self.assertEqual(store.path, self.data / "Talk.cutroom.json.vidu-traces.jsonl")
        self.assertTrue(store.path.exists() and not (self.data / "vidu" / "traces" / "unsaved.jsonl").exists())
        again = TraceStore(self.data, project_path)
        loaded = again.traces()
        self.assertEqual([trace.id for trace in loaded], ["run-1", "run-2"])
        self.assertEqual((loaded[0].steps[0].kind, loaded[0].steps[0].seconds, loaded[0].rules_used, loaded[0].memories_used),
                         ("plan", 1.5, ["starter.cutting.words"], ["mem-1"]))
        loaded[1].applied = [0, 2]
        again.update(loaded[1])
        self.assertEqual(TraceStore(self.data, project_path).traces()[1].applied, [0, 2])
        original = TraceStore.KEEP
        TraceStore.KEEP = 2
        try:
            again.append(Trace("run-3", "captions", "rules"))
            self.assertEqual([trace.id for trace in again.traces()], ["run-2", "run-3"], "The newest are kept")
        finally:
            TraceStore.KEEP = original
        self.assertEqual(TraceStore(self.data / "nowhere").traces(), [])


class Seen:
    """A small stand-in for vision.Observations (what the critic reads): faces and graphic boxes per sampled time."""

    def __init__(self, faces=None, graphics=None):
        self.faces, self.graphics, self.black_under, self.notes = dict(faces or {}), dict(graphics or {}), {}, []
        self.faces_available, self.frames = True, {}

    def times(self):
        return sorted(set(self.faces) | set(self.graphics))

    def summary(self):
        return {"times": len(self.times()), "faces": sum(len(value) for value in self.faces.values())}


class CriticWithVisionTests(unittest.TestCase):
    """Phase B (docs/PHASE_B_VISION.md sections 3 and 5): the observe step looks at the draft through vision on the
    ranges the plan changed (the whole draft when it changed nothing), Cutroom's own fixes for what it sees are
    checked again where they changed the draft, a check that cannot look says so once, and the owner's own problems
    that Cutroom fixes itself never go back to the model."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-runtime-vision-")
        self.data = Path(self.temporary.name)
        self.rules = RuleStore(self.data / "vidu")
        self.editor, self.refs = basic()
        self.project = self.editor.project

    def tearDown(self):
        self.temporary.cleanup()

    def context(self, **extra) -> Context:
        return Context(rules=self.rules.effective(goal="clean_talk", aspect="landscape"), memories=[],
                       memory_store=MemoryStore(self.data / "vidu"), placeholders={}, known=None, **extra)

    def test_the_critic_looks_and_cutroom_moves_a_title_off_a_face(self):
        import vision
        from unittest import mock
        face = (60, 40, 400, 300)  # Under the fixture's title (80, 80, 600 x 120).
        looks = []

        def observe(project, store, changed=None, cancel=None):
            looks.append(changed)
            return Seen(faces={500: [face]}, graphics={500: vision.graphic_boxes(project, 500)})
        with mock.patch.object(vision, "observe", observe):
            plan, trace = agent_runtime.run(ScriptedModel(answer(GOOD)), self.project, "clean_talk",
                                            self.context(vision_store=object()))
        self.assertEqual([item.kind for item in trace.steps], ["plan", "act", "observe", "fix", "stop"])
        self.assertEqual([item.cmd for item in plan.steps], ["timeline.extract", "graphic.update", "audio.cut_fades"])
        moved = plan.steps[1]
        self.assertTrue(moved.own_fix and not moved.error)
        self.assertIn("Never cover a face", moved.reason)
        self.assertEqual(moved.args["clip_id"], self.refs["title"])
        self.assertIn(f"face:{self.refs['title']}", [key for _rule, key, _at in trace.steps[2].inputs["findings"]])
        self.assertEqual((trace.steps[2].inputs["times"], trace.steps[2].inputs["faces"]), (1, 1))
        self.assertEqual(len(looks), 2, "The observe step, then one look again after the own fixes")
        self.assertIsNotNone(looks[0], "Only where the plan changed the draft")
        self.assertEqual(trace.own_rounds, 1)
        self.assertIn("Looked again after 1 round(s) of Cutroom's own fixes: nothing left to fix.",
                      trace.steps[3].observations)
        self.assertEqual(plan.notes, [], "The face is clear after the move")
        store = TraceStore(self.data)
        store.append(trace)
        self.assertEqual(store.traces()[0].own_rounds, 1, "Stored with the trace")

    def test_without_vision_each_visual_rule_says_once_that_it_could_not_look(self):
        plan, trace = agent_runtime.run(ScriptedModel(answer(GOOD)), self.project, "clean_talk", self.context())
        lines = trace.steps[2].observations
        self.assertIn("The picture was not looked at: this run has no picture analysis (vision).", lines)
        for name in ("Never cover a face", "Titles do not sit on black", "Graphics do not cover each other"):
            self.assertEqual(sum(1 for line in lines if line.startswith(f"'{name}' was not checked")), 1, name)
        self.assertEqual(trace.findings, {"starter.audio.fades_ducking": 3}, "Nothing is claimed without looking")
        self.assertEqual([item.cmd for item in plan.steps], ["timeline.extract", "audio.cut_fades"])

    def test_changed_ranges_are_where_the_draft_differs(self):
        from effects import Graphic
        from project import Editor, clone_data
        self.assertIsNone(agent_runtime.changed_ranges(self.project, self.project), "Nothing changed: all of it")
        moved = Editor(clone_data(self.project))
        moved.update_graphic(self.refs["title"], Graphic(kind="text", text="Title", x=500))
        self.assertEqual(agent_runtime.changed_ranges(self.project, moved.project), [(0, 5000)])
        cut = Editor(clone_data(self.project))
        cut.extract_range(12000, 13000)
        self.assertEqual(agent_runtime.changed_ranges(self.project, cut.project), [(12000, 20000)],
                         "From the cut on: the clips it shortened (talk and music) and what moved after it")

    def test_the_owners_own_cut_inside_a_word_is_cutroms_to_fix_never_the_models(self):
        self.project.source(self.refs["talk"]).transcript_words = [[9700, 10300, "word"]]  # v1a ends inside it.
        ctx = self.context()
        unchanged = agent_runtime.critic(self.project, self.project, ctx, agent_runtime._check_context(self.project,
                                                                                                      ctx))
        self.assertNotIn("starter.cutting.words", {finding.rule_id for finding in unchanged},
                         "Checking a plan (3 Check) still leaves the owner's own problems out")
        model = ScriptedModel(answer())  # Proposes nothing: the draft is the project, looked at as a whole.
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", ctx)
        self.assertIn("starter.cutting.words", trace.findings)
        self.assertEqual((len(model.prompts), trace.rounds), (1, 0), "Never sent back to the model")
        trim = next(step for step in plan.steps if step.cmd == "clip.ripple_trim")
        self.assertEqual((trim.args["clip_id"], trim.error), (self.refs["v1a"], ""))
        self.assertIn("nearest gap between words", trim.reason)
        self.assertNotIn(10000, (trim.args["new_in"], trim.args["new_out"]))
        self.assertEqual(plan.notes, [], "Checked again after the trim: nothing left")

    def test_what_an_own_fix_causes_is_fixed_in_the_next_round(self):
        """A title moved off black (clip.move) lands on another title at its new time: the critic looks again and
        the second round moves the later one."""
        import vision
        from unittest import mock
        from effects import Graphic
        from project import Editor, Project, Source
        editor = Editor(Project.new("Rounds"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        talk = editor.add_source(Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True,
                                        True, 1920, 1080, 30.0))
        editor.add_clip(talk, "v1", start_ms=3000, in_ms=0, duration_ms=10000)
        opening = editor.add_graphic(Graphic(kind="text", text="Opening", x=100, y=100, width=600, height=120), "v2",
                                     0, 2000)
        other = editor.add_graphic(Graphic(kind="text", text="Other", x=150, y=130, width=600, height=120),
                                   editor.add_track("Video"), 3000, 3000)

        def observe(project, store, changed=None, cancel=None):
            seen = Seen(faces={1000: [], 4000: []}, graphics={at: vision.graphic_boxes(project, at)
                                                              for at in (1000, 4000)})
            if project.clip(opening).start_ms < 3000:
                seen.black_under = {opening: {"role": "title", "start_ms": 0, "end_ms": 2000, "samples": [],
                                              "black_fraction": 1.0, "first_bright_ms": 3000}}
            return seen
        with mock.patch.object(vision, "observe", observe):
            plan, trace = agent_runtime.run(ScriptedModel(answer()), editor.project, "polish",
                                            Context(rules=self.rules.effective(goal="polish", aspect="landscape"),
                                                    vision_store=object()))
        self.assertEqual([(step.cmd, step.args["clip_id"]) for step in plan.steps],
                         [("clip.move", opening), ("graphic.update", other)])
        self.assertEqual((trace.own_rounds, plan.notes), (2, []))
        self.assertIn("Looked again after 2 round(s) of Cutroom's own fixes: nothing left to fix.",
                      trace.steps[-2].observations)


if __name__ == "__main__":
    unittest.main()
