"""Shorter planning prompts and no wasted model rounds (the slow-path audit of 14 November 2026, items 3, 4 and 8:
the owner's Complete Edit on a 21 s clip without words sent a 7 263-token Editor prompt to a 4B model on the
processor and read it for 15 minutes): commands filtered by what the video has (no words, no word commands; no
sound, no sound commands; one camera, no multicam; never a command that only reads), compact command lines and
rules without names for a model on this PC, each member only the rules its commands can break, each memory text
once, no talk skill on a video without words, a plain refusal of a word goal without a transcript, no fix round
when every failure needs what the video lacks, and one planner instead of the team on Cutroom's own model on the
processor."""

import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
import auto_plan
import skills
import vidu_memory
from agent_runtime import ROLES, Context, Limits
from auto_plan import Step
from command_fixtures import basic, podcast
from rules_engine import Rule, RuleStore
from vidu_memory import MemoryStore

EMPTY = {"summary": "", "steps": []}
ENGLISH = "Today we talk about patience and how the Prophet taught his companions to keep their promises."


class Recorder:
    """A scripted model that records (role, system, prompt) and answers by who asks: the Director chooses every
    member offered, a member's or a single planner's answers come from ``answers`` (then nothing)."""
    model = "test"

    def __init__(self, ident="scripted", *answers, on_cpu=None):
        self.id, self.answers, self.requests = ident, list(answers), []
        if on_cpu is not None:
            self.on_cpu = on_cpu

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        role = next((role.name for role in ROLES.values() if role.instructions and role.instructions in system),
                    "planner")
        self.requests.append((role, system, prompt))
        if role == "director":
            offered = schema["properties"]["roles"]["items"]["properties"]["role"]["enum"]
            return {"summary": "All.", "roles": [{"role": name, "brief": ""} for name in offered],
                    **({"skills": []} if "skills" in schema["properties"] else {})}
        return self.answers.pop(0) if self.answers else dict(EMPTY)

    def asked(self) -> list:
        return [request[0] for request in self.requests]

    def prompt(self, role: str) -> str:
        return next(request[2] for request in self.requests if request[0] == role)


def step(cmd, args, reason="because", confidence=0.7):
    return {"cmd": cmd, "args_json": json.dumps(args), "reason": reason, "confidence": confidence}


def answer(*steps):
    return {"summary": "plan", "steps": list(steps)}


def silent(project):
    """A copy whose media have no sound at all (read only: never given to an Editor, which would refuse it)."""
    copied = copy.deepcopy(project)
    for source in copied.sources:
        source.has_audio = False
    return copied


class PromptSizeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-prompt-size-")
        self.data = Path(self.temporary.name)
        self.rules = RuleStore(self.data / "vidu")
        self.memory = MemoryStore(self.data / "vidu")
        self.editor, self.refs = basic()
        self.project = self.editor.project

    def tearDown(self):
        self.temporary.cleanup()

    def with_words(self):
        source = self.project.clip(self.refs["v1a"]).source_id
        self.editor.set_source_transcript(source, [[0, 4000, ENGLISH], [4500, 9000, ENGLISH]])
        return self.editor.project

    def context(self, goal="clean_talk", **extra) -> Context:
        return Context(rules=self.rules.effective(goal=goal, aspect="landscape"), memory_store=self.memory,
                       placeholders={}, known=None, **{"memories": [], **extra})

    # ----- item 3: the commands a video can use
    def test_the_commands_follow_what_the_video_has(self):
        ids = {spec.id for spec in auto_plan.commands_for("clean_talk", self.project)}
        for needs_words in ("chapters.make", "media.attach_transcript", "speakers.rename", "speakers.label_captions"):
            self.assertNotIn(needs_words, ids, "No words on the timeline: no word commands")
        for reads_only in ("broll.propose", "chapters.text", "speakers.select"):
            self.assertNotIn(reads_only, ids, "A command that changes nothing always fails the dry run")
        self.assertTrue({"timeline.extract_many", "audio.clip", "transition.add"} <= ids)
        self.assertIn("chapters.make", {spec.id for spec in auto_plan.commands_for("clean_talk", self.with_words())})
        self.assertIn("chapters.make", {spec.id for spec in auto_plan.commands_for("clean_talk")},
                      "Without a project: every command of the goal, as before (skills are checked against these)")
        quiet = {spec.id for spec in auto_plan.commands_for("polish", silent(self.project))}
        self.assertFalse({cid for cid in quiet if cid.startswith("audio.")}, "No sound: no sound commands")
        self.assertIn("graphic.add", quiet)
        self.assertNotIn("multicam.cut_to_angle", {spec.id for spec in auto_plan.commands_for("podcast", self.project)},
                         "One camera: no multicam")
        self.assertIn("multicam.cut_to_angle", {spec.id for spec in auto_plan.commands_for("podcast",
                                                                                            podcast()[0].project)})

    def test_a_model_on_this_pc_reads_compact_command_lines(self):
        specs = auto_plan.commands_for("polish", self.project)
        full, short = auto_plan.command_list(specs), auto_plan.command_list(specs, compact=True)
        self.assertIn("Use when:", full)
        self.assertNotIn("Use when:", short)
        self.assertLess(len(short), 0.6 * len(full))
        line = next(item for item in short.split("\n") if item.startswith("- transition.add("))
        kinds = line.split("kind: any ", 1)[1].split(",", 1)[0]
        self.assertEqual(kinds.split("/"), [str(kind) for kind in next(
            param for param in next(spec for spec in specs if spec.id == "transition.add").params
            if param.name == "kind").choices[:auto_plan.COMPACT_CHOICES]], "The first transition kinds only")
        self.assertIn("track_id?: str", short, "An optional argument is marked with ?")
        self.assertTrue(all(len(auto_plan.compact_description(spec)) <= auto_plan.COMPACT_CHARS for spec in specs))
        self.assertTrue(auto_plan.compact_for(Recorder("ollama")))
        self.assertTrue(auto_plan.compact_for(Recorder("local")))
        self.assertFalse(auto_plan.compact_for(Recorder("claude")), "A paid model keeps the full text")
        self.assertFalse(auto_plan.compact_for(Recorder("scripted")))
        local, paid = Recorder("ollama"), Recorder("claude")
        for model in (local, paid):
            agent_runtime.run(model, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=0))
        self.assertIn(auto_plan.COMPACT_HEADING, local.prompt("planner"))
        self.assertNotIn("Use when:", local.prompt("planner"))
        self.assertIn("Use when:", paid.prompt("planner"))
        self.assertIn("[starter.cutting.words] Never cut inside a word;", local.prompt("planner"),
                      "The rules without their names")
        self.assertIn("[starter.cutting.words] Never cut inside a word: Never cut", paid.prompt("planner"))

    def test_the_owners_case_reads_less_than_half(self):
        """The audit's case: clean_talk on a clip with sound and no words, the starter rules, eight copies of one
        memory and the first-party skills, on a model on this PC. Before: 27 639 characters for one planner and
        24 327 for the Editor member (measured on this fixture, 14 November)."""
        for _copy in range(8):
            self.memory.add({"id": "", "kind": "dislike", "text": "Never zoom on Arabic quotations.",
                             "tags": ["graphics"]})
        store = skills.SkillStore(self.data / "skills")
        store.first_party()
        selection = skills.for_plan("clean_talk", store, budget_chars=skills.LOCAL_BUDGET, project=self.project)
        memories = self.memory.relevant("clean_talk", tags=("clean_talk",))
        single, team = Recorder("ollama"), Recorder("ollama")
        for model, runner in ((single, agent_runtime.run), (team, agent_runtime.run_team)):
            runner(model, self.project, "clean_talk", self.context(memories=memories, skills_text=selection.text),
                   limits=Limits(fix_rounds=0))
        planner, editor = single.requests[0], next(item for item in team.requests if item[0] == "editor")
        self.assertLess(len(planner[1]) + len(planner[2]), 13_000)
        self.assertLess(len(editor[1]) + len(editor[2]), 11_000)
        self.assertEqual(planner[2].count("Never zoom on Arabic quotations."), 1)
        self.assertNotIn("[starter.captions.line_length]", planner[2], "No caption command: no caption rules")
        self.assertNotIn("Bayan etiquette\" (bayan-etiquette):", planner[2], "No words: the talk skill is not loaded")

    def test_each_member_reads_only_the_rules_its_commands_can_break(self):
        owner = Rule("owner.logo", "Small logo", "Keep the logo small in a corner.", "preference", source="owner")
        ctx = self.context("polish")
        ctx.rules = [owner, *ctx.rules]
        model = Recorder()
        agent_runtime.run_team(model, self.project, "polish", ctx, limits=Limits(fix_rounds=0))
        editor, audio, graphics = model.prompt("editor"), model.prompt("audio"), model.prompt("graphics")
        self.assertIn("[starter.cutting.words]", editor)
        self.assertNotIn("[starter.audio.loudness]", editor)
        self.assertNotIn("[starter.readability.text_size]", editor)
        self.assertIn("[starter.audio.loudness]", audio)
        self.assertNotIn("[starter.cutting.words]", audio)
        self.assertIn("[starter.readability.text_size]", graphics)
        self.assertNotIn("[starter.audio.loudness]", graphics)
        for prompt in (editor, audio, graphics):
            self.assertIn("[owner.logo]", prompt, "The owner's own rules go to every member")
        self.assertEqual(agent_runtime.rule_roles(next(rule for rule in ctx.rules if rule.id == "starter.religious."
                                                       "no_zoom")), ["graphics"], "By its check before its area")
        self.assertEqual(agent_runtime.rule_roles(owner), [])

    def test_a_memory_text_is_given_once(self):
        for _copy in range(8):
            self.memory.add({"id": "", "kind": "dislike", "text": "Never zoom on Arabic quotations.", "tags": []})
        self.memory.add({"id": "", "kind": "dislike", "text": "never  zoom on arabic quotations.", "tags": []})
        self.memory.add({"id": "", "kind": "preference", "text": "Calm titles.", "tags": []})
        found = self.memory.relevant("Never zoom on Arabic quotations. Calm titles.")
        self.assertEqual(sorted(memory.text for memory in found), ["Calm titles.", "Never zoom on Arabic quotations."])
        text = vidu_memory.prompt_text(self.memory.items())
        self.assertEqual(text.casefold().count("never zoom on arabic quotations."), 1)
        self.assertIn("Calm titles.", text)

    def test_a_skill_for_talks_waits_for_words(self):
        store = skills.SkillStore(self.data / "skills")
        store.first_party()
        selection = skills.for_plan("clean_talk", store, budget_chars=skills.LOCAL_BUDGET, project=self.project)
        self.assertIn("bayan-etiquette", selection.listed, "Still listed by name")
        self.assertEqual(selection.loaded, [])
        self.assertTrue(any("bayan-etiquette: not loaded" in note and "no words" in note for note in selection.notes))
        talk = skills.for_plan("clean_talk", store, budget_chars=skills.LOCAL_BUDGET, project=self.with_words())
        self.assertIn("bayan-etiquette", talk.loaded, "An English talk loads it as before")

    # ----- item 4: a word goal without words
    def test_a_word_goal_without_a_transcript_says_so_up_front(self):
        reason = auto_plan.no_words_reason("clean_talk", self.project)
        self.assertIn("no transcript", reason)
        self.assertIn("Polish", reason)
        self.assertIn("Transcribe Media Offline", reason)
        self.assertIn("Clean a Talk with Rules", reason, "Cleaning a talk works by its sound too")
        self.assertNotIn("with Rules", auto_plan.no_words_reason("captions", self.project))
        self.assertIn("no sound", auto_plan.no_words_reason("captions", silent(self.project)))
        self.assertEqual(auto_plan.no_words_reason("polish", self.project), "", "Polish works from the pictures")
        self.assertEqual(auto_plan.no_words_reason("documentary", self.project), "")
        self.assertEqual(auto_plan.no_words_reason("clean_talk", self.with_words()), "")

    def test_no_fix_round_when_every_failure_needs_what_the_video_lacks(self):
        model = Recorder("scripted", answer(step("chapters.make", {})))
        plan, trace = agent_runtime.run(model, self.project, "clean_talk", self.context())
        self.assertEqual(model.asked(), ["planner"], "One request: no round can give the video words")
        self.assertEqual(trace.rounds, 0)
        note = next(note for note in plan.notes if note.startswith("No fix round"))
        self.assertIn("a transcript", note)
        self.assertIn("Transcribe Media Offline", note)
        self.assertIn(note, trace.note)
        team = Recorder("scripted", answer(step("chapters.make", {})))
        result, _trace = agent_runtime.run_team(team, self.project, "clean_talk", self.context(),
                                                roles=["editor"])
        self.assertEqual(team.asked(), ["director", "editor"])
        self.assertTrue(any(note.startswith("No fix round") for note in result.notes))
        fixable = Recorder("scripted", answer(step("timeline.extract", {"start_ms": 2000, "end_ms": 1000})))
        agent_runtime.run(fixable, self.project, "clean_talk", self.context(), limits=Limits(fix_rounds=1))
        self.assertEqual(fixable.asked(), ["planner", "planner"], "A mistake a model can fix still gets its round")
        made = auto_plan.make_plan(Recorder("scripted", answer(step("chapters.make", {}))), self.project,
                                   "clean_talk")
        self.assertTrue(any(note.startswith("No fix round") for note in made.notes))

    def test_what_a_failure_lacks(self):
        facts = auto_plan.project_facts(self.project)
        self.assertEqual(facts, {"sound"})
        self.assertEqual(auto_plan.lacking(Step("chapters.make", {}, error="x"), facts), "words")
        self.assertEqual(auto_plan.lacking(Step("audio.clip", {}, error="This clip has no sound to adjust."), set()),
                         "sound")
        self.assertEqual(auto_plan.lacking(Step("audio.clip", {}, error="This clip has no sound to adjust."), facts),
                         "", "Another clip has sound: the model can choose it")
        self.assertEqual(auto_plan.lacking(Step("timeline.extract", {}, error="Ranges must be positive"), facts), "")
        self.assertEqual(auto_plan.lacking(Step("chapters.make", {}), facts), "", "No error, nothing lacks")

    # ----- item 8: the team on Cutroom's own model on the processor
    def test_on_the_processor_one_planner_plans_instead_of_the_team(self):
        cpu = Recorder("local", on_cpu=True)
        plan, trace = agent_runtime.run_team(cpu, self.project, "polish", self.context("polish"),
                                             limits=Limits(fix_rounds=0))
        self.assertEqual(cpu.asked(), ["planner"], "No Director round and no member requests")
        self.assertEqual(cpu.requests[0][1], auto_plan.SYSTEM)
        self.assertEqual(plan.notes[0], agent_runtime.ONE_PLANNER_NOTE)
        self.assertEqual(trace.team, [])
        card = Recorder("local", on_cpu=False)
        agent_runtime.run_team(card, self.project, "polish", self.context("polish"), limits=Limits(fix_rounds=0))
        self.assertEqual(card.asked()[0], "director", "On the graphics card the team stays")
        paid = Recorder("claude")
        agent_runtime.run_team(paid, self.project, "polish", self.context("polish"), limits=Limits(fix_rounds=0))
        self.assertEqual(paid.asked()[0], "director")

    def test_a_director_on_the_processor_is_replaced_by_rules(self):
        cpu, other = Recorder("local", on_cpu=True), Recorder("claude")
        _plan, trace = agent_runtime.run_team(cpu, self.project, "polish", self.context("polish"),
                                              providers={"graphics": other}, limits=Limits(fix_rounds=0))
        self.assertNotIn("director", cpu.asked() + other.asked())
        self.assertEqual(other.asked(), ["graphics"])
        self.assertEqual([entry["role"] for entry in trace.team], ["editor", "captions", "graphics", "audio"])
        self.assertTrue(any(item.title.startswith("The members chosen by Cutroom's rules") for item in trace.steps))

    def test_which_model_reads_on_the_processor(self):
        import ai_local
        self.assertFalse(agent_runtime.cpu_model(Recorder("ollama")))
        self.assertFalse(agent_runtime.cpu_model(Recorder("claude")))
        with mock.patch.object(ai_local, "installed", return_value={"build": "cpu"}):
            self.assertTrue(agent_runtime.cpu_model(Recorder("local")))
        with mock.patch.object(ai_local, "installed", return_value={"build": "vulkan"}):
            self.assertFalse(agent_runtime.cpu_model(Recorder("local")))
        with mock.patch.object(ai_local, "installed", return_value=None):
            self.assertTrue(agent_runtime.cpu_model(Recorder("local")), "Not installed: the processor's build")


if __name__ == "__main__":
    unittest.main()
