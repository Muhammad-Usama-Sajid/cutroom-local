"""One small agent runtime (owner's Build Addendum r3 section 2.1; order of work step 10, Phase A), used by Auto
Edit now and by Template Studio and voice control later, so every AI feature works the same way and checks its own
work.

    plan     the model gets the goal, the project, the commands for the goal, the active rules (plain words and
             exact values) and the relevant memories; its answer is held to the plan schema
    act      every step's cut times first move to the measured sound and the frame grid (cut_edges.py), then
             every step runs on a copy of the project (a dry run) through the validator: names, types and ranges,
             the content policy, protected ranges (always whole), and the rules' limits and thresholds - a step
             that newly breaks one gets an error, is taken back on the copy, and is never applied
    observe  the critic checks the finished copy against every active rule (procedures included), looking at the
             picture where the plan changed it (vision: faces, graphics' boxes, black under titles; Phase B);
             remembered spellings correct the plan's text; steps Cutroom can do by itself for a rule are added (one
             fade command for every audio cut, music ducked under speech, graphics moved off faces...), checked
             again where they changed the draft, at most OWN_ROUNDS times
    fix      what the checks found goes back to the model, at most Limits.fix_rounds times (default 3)
    stop     when nothing is left to fix, or at a limit: fix rounds, the time budget of the goal, or the token
             budget of the provider - then the current draft goes to review with a note; it never loops forever

The owner sees the result only after the loop ends. It pauses while the timeline plays (resume_event) and stops at
once when cancelled. Every step - inputs, commands, observations, decisions, reasons, and the rules and memories
that shaped them - goes into a Trace, stored with the project (TraceStore) and shown in the Why tab; a failure also
writes an issue report (category "model", agent role "planner").

A team (run_team; Phase C, docs/PHASE_C_SKILLS.md section 3) works on the same runtime: the Director chooses the
skills and the roles for the goal, each role (Editor, Captions, Graphics, Audio: ROLES) plans its own part with its
own instructions, commands and context, their steps merge in a fixed order with fixed priorities for conflicts, and
the Critic - the observe and fix steps above - checks the merged draft; the roles share the run's limits.
"""

from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
import json
from pathlib import Path
import re
import threading
import time
import uuid

import auto_plan
import rules_engine
from ai_providers import ProviderError
from auto_plan import Plan, Step

ROLE = "planner"  # The single planner's role; a team's roles are ROLES (Phase C).
OWN_ROUNDS = 3    # Rounds of Cutroom's own fixes (no model, no tokens): fix, look again where they changed the draft.


@dataclass
class Limits:
    fix_rounds: int = 3          # Correction rounds after the first answer.
    time_s: float = 600.0        # Per goal, playback pauses not counted.
    tokens: int = 400_000        # Per provider run (prompt and answer together).


def limits_for(provider_id: str) -> Limits:
    """Local models are slow on a laptop but cost nothing; paid services get a token budget."""
    from ai_providers import PROVIDERS
    info = PROVIDERS.get(provider_id)
    if provider_id == "local":
        # Cutroom's own model on the processor: measured on a 4-core laptop (2026-11-07), a correction round took
        # 4-16 minutes; one round, then steps that still fail stay unticked in the review.
        return Limits(fix_rounds=1, time_s=1800.0, tokens=2_000_000)
    if info is None or not info.leaves_pc:
        return Limits(time_s=1800.0, tokens=2_000_000)
    return Limits(time_s=420.0, tokens=400_000)


class Stopped(Exception):
    """The owner cancelled the run."""


# ----------------------------------------------------------------------------- traces
@dataclass
class TraceStep:
    kind: str                       # plan / act / observe / fix / stop
    title: str
    at_s: float = 0.0
    seconds: float = 0.0
    inputs: dict = field(default_factory=dict)
    commands: list = field(default_factory=list)
    observations: list = field(default_factory=list)
    decisions: list = field(default_factory=list)
    rules: list = field(default_factory=list)
    memories: list = field(default_factory=list)
    tokens: int = 0
    role: str = ""                  # The team member that made the step (ROLES); "" for a single planner.


@dataclass
class Trace:
    id: str
    goal: str
    provider: str = ""
    model: str = ""
    project: str = ""
    sequence: str = ""
    started: str = ""
    ended: str = ""
    limits: dict = field(default_factory=dict)
    outcome: str = ""               # ready / limit:<which> / failed / cancelled
    note: str = ""
    rounds: int = 0
    tokens: int = 0
    own_rounds: int = 0             # Rounds of Cutroom's own fixes (OWN_ROUNDS at most).
    rules_used: list = field(default_factory=list)
    memories_used: list = field(default_factory=list)
    steps: list = field(default_factory=list)
    applied: list = field(default_factory=list)   # Filled in when the owner applies the plan (step indexes).
    findings: dict = field(default_factory=dict)  # {rule id: problems the last check found} (recurring problems)
    examples: dict = field(default_factory=dict)  # {rule id: [a few of their texts]}
    team: list = field(default_factory=list)      # A team run: [{"role", "brief", "provider"}] in the Director's order
    skills: list = field(default_factory=list)    # The skills the run's plans were given (ids)
    # Decision 83 (20 Nov 2026): every model request of the edit (ai_providers.UsageMeter records: purpose, model,
    # tokens, cached tokens, seconds), what the edit used (models, pieces, styles, stock and their credits: the
    # "What Vidu used" lines; review_loop.used_lines) and the review rounds after the edit was applied.
    usage: list = field(default_factory=list)
    used: dict = field(default_factory=dict)
    review: list = field(default_factory=list)

    def found(self, problems: list) -> None:
        self.findings, self.examples = {}, {}
        for finding in problems:
            self.findings[finding.rule_id] = self.findings.get(finding.rule_id, 0) + 1
            examples = self.examples.setdefault(finding.rule_id, [])
            if len(examples) < 3:
                examples.append(finding.text)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Trace":
        values = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
        values["steps"] = [TraceStep(**{k: v for k, v in step.items() if k in TraceStep.__dataclass_fields__})
                           for step in data.get("steps", [])]
        return cls(**values)

    def add(self, kind: str, title: str, started: float, clock, **details) -> TraceStep:
        now = clock()
        step = TraceStep(kind, title, round(started - self._t0, 2), round(now - started, 2), **details)
        self.steps.append(step)
        for rule_id in step.rules:
            if rule_id not in self.rules_used:
                self.rules_used.append(rule_id)
        for memory_id in step.memories:
            if memory_id not in self.memories_used:
                self.memories_used.append(memory_id)
        return step

    _t0 = 0.0  # The clock when the run started (an instance value, not saved).


class TraceStore:
    """Traces stored with the project: <project file>.vidu-traces.jsonl beside it (one run per line, the newest
    KEEP). A project not saved yet keeps them in <data>/vidu/traces/unsaved.jsonl until it is saved (attach)."""

    KEEP = 40

    def __init__(self, data_dir: Path | str, project_path: Path | str | None = None):
        self.data_dir = Path(data_dir)
        self.project_path = Path(project_path) if project_path else None

    @property
    def path(self) -> Path:
        if self.project_path is not None:
            return self.project_path.with_name(self.project_path.name + ".vidu-traces.jsonl")
        return self.data_dir / "vidu" / "traces" / "unsaved.jsonl"

    def traces(self) -> list[Trace]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        result = []
        for line in lines:
            try:
                result.append(Trace.from_dict(json.loads(line)))
            except (ValueError, TypeError):
                continue
        return result

    def _write(self, traces: list[Trace]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(trace.to_dict(), ensure_ascii=False) + "\n" for trace in traces[-self.KEEP:])
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(self.path)

    def append(self, trace: Trace) -> None:
        self._write(self.traces() + [trace])

    def update(self, trace: Trace) -> None:
        traces = self.traces()
        self._write([trace if item.id == trace.id else item for item in traces])

    def attach(self, project_path: Path | str) -> None:
        """The project was saved: its unsaved traces move beside the project file."""
        unsaved = TraceStore(self.data_dir)
        moving = unsaved.traces() if self.project_path is None else []
        self.project_path = Path(project_path)
        if moving:
            self._write(self.traces() + moving)
            try:
                unsaved.path.unlink()
            except OSError:
                pass


class FeedbackHistory:
    """The owner's timestamped revision notes (plan v2 B5, section 6.4 row 4): <data>/ai/feedback.jsonl, one line
    per revision round - {"project_id", "goal", "sequence", "revision", "words", "notes": [{"at_ms", "text"}],
    "time"}. The next round's prompt reads them (prompt_text), so a correction is not lost between rounds; a
    project's entries are kept apart from another's."""

    KEEP = 400

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "ai" / "feedback.jsonl"

    def add(self, project_id: str, goal: str, notes, *, words: str = "", sequence: str = "",
            revision: int = 0) -> dict:
        """Record a round's notes ([(ms, text)] or [{"at_ms", "text"}]) and words; returns the entry."""
        cleaned = []
        for note in notes or ():
            if isinstance(note, dict):
                at_ms, text = note.get("at_ms", 0), note.get("text", "")
            else:
                at_ms, text = note
            text = " ".join(str(text).split())
            if text:
                cleaned.append({"at_ms": max(0, int(at_ms)), "text": text[:400]})
        entry = {"project_id": str(project_id), "goal": str(goal), "sequence": str(sequence), "revision": int(revision),
                 "words": " ".join(str(words).split())[:1000], "notes": cleaned,
                 "time": time.strftime("%Y-%m-%d %H:%M:%S")}
        if not cleaned and not entry["words"]:
            return entry
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = [json.dumps(item, ensure_ascii=False) for item in self.entries()[-(self.KEEP - 1):]]
        lines.append(json.dumps(entry, ensure_ascii=False))
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temporary.replace(self.path)
        return entry

    def entries(self, project_id: str | None = None, goal: str | None = None) -> list[dict]:
        """The recorded rounds, oldest first; those of one project (and goal) when asked."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        result = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            if project_id is not None and entry.get("project_id") != project_id:
                continue
            if goal is not None and entry.get("goal") != goal:
                continue
            result.append(entry)
        return result

    def prompt_text(self, project_id: str, goal: str | None = None, *, limit: int = 12) -> str:
        """The prompt's section of the owner's earlier notes on this project ("" when none): the newest ``limit``
        notes, each with its time, so the model keeps the corrections of earlier rounds."""
        notes = []
        for entry in self.entries(project_id, goal):
            for note in entry.get("notes", []):
                at_ms = int(note.get("at_ms", 0))
                notes.append(f"- At {at_ms // 60000}:{at_ms % 60000 / 1000:04.1f}: {note.get('text', '')}")
            if entry.get("words") and not entry.get("notes"):
                notes.append(f"- {entry['words']}")
        if not notes:
            return ""
        return ("The editor's notes from earlier rounds on this video, tied to times of the sequence (follow them; "
                "they still hold):\n" + "\n".join(notes[-limit:]))


# ----------------------------------------------------------------------------- what the runtime works with
@dataclass
class Context:
    rules: list = field(default_factory=list)          # rules_engine.effective(...) for this run
    memories: list = field(default_factory=list)       # vidu_memory.MemoryStore.relevant(...)
    memory_store: object = None                        # for spellings
    placeholders: dict = field(default_factory=dict)
    known: set | None = None
    extra: str = ""                                    # Learn profile and other context
    max_transcript: int = 24000
    brand_kit: dict | None = None
    measure_loudness: object = None                    # project -> (LUFS, dBTP), when the plan changes sound
    project_id: str = ""
    channel: str = ""
    vision_store: object = None                        # vision.VisionStore (the window's data folder): what the
                                                       # critic sees; None: the visual checks say they cannot run
    skills_text: str = ""                              # skills.for_plan(...).text: the prompt's Skills section (the
                                                       # enabled skills for the goal, then the one or two loaded)
    skills: list = field(default_factory=list)         # Those skills, best first, for a team's Director to choose
                                                       # from: [{"id", "name", "description", "loaded": bool}]
    skills_avoid: list = field(default_factory=list)   # Commands the loaded skills avoid (SkillSelection.avoid):
                                                       # proposed unticked, like a rule's avoided command
    skills_for: object = None                          # chosen skill ids -> (the Skills section with only those
                                                       # loaded, the commands they avoid): for_plan(chosen=...);
                                                       # None: skills_text and skills_avoid as they are
    learning: object = None                            # ai_learning.Learning: the owner's past choices (examples in
                                                       # the prompt, calibrated confidence); None: the one beside
                                                       # the memory store's folder (<data>/vidu -> <data>)
    speech_maps: object = None                         # source -> speech map (delivery tags, cut edges); None: the
                                                       # cached maps (cut_edges.map_lookup)
    recipe: bool = False                               # Polish with the motion-graphics recipe (polish_recipe; the
                                                       # window: a video with little or no talk, polish_recipe.applies)
    frames_allowed: bool = False                       # Frames of the video may go to the planning model (the
                                                       # window's decision by the video's mode and the frames notice)
    languages: list = field(default_factory=list)      # The video's title languages (R14), the main one first
    playbook: str = ""                                 # Complete Edit plans through the edit brief and this
                                                       # playbook (edit_compile; playbook_run); "" for the goal's own
                                                       # planner
    instruction: object = None                         # The owner's words (edit_brief.Instruction) for playbook_run
    style_dna: dict | None = None                      # The Style DNA Auto Edit follows, for the craft checks' pace
    brain_planner: str = "outline"                     # playbook_run's planner (edit_compile.PLANNERS): "outline"
                                                       # (a free story outline first; VALIDATE-M's best) or "choose"
    styles_dir: str = ""                               # The owner's taught styles (style_teacher.TaughtStyles)
    fetch_assets: bool = False                         # playbook_run may fetch the few motion assets a plan uses
                                                       # into the asset cache first (only when one is configured).
                                                       # Off unless a caller turns it on: planning is offline (the
                                                       # owner's rule; architecture audit, 17 Nov 2026) - the asset
                                                       # library's own download gets assets, else Cutroom draws them


def _prompt(project, goal: str, specs, *, extra: str, max_transcript: int, skills_text: str = "",
            speech_maps=None, compact: bool = False, window=None) -> tuple[str, list]:
    """auto_plan.build_prompt with the skills' text in the prompt's own Skills section and the packed transcript
    measured on ``speech_maps``; ``compact``: the short command lines of a model on this PC; ``window``: one part of
    a long talk (auto_plan.transcript_windows)."""
    return auto_plan.build_prompt(project, goal, specs, extra=extra, max_transcript=max_transcript,
                                  skills_text=skills_text, speech_maps=speech_maps, compact=compact, window=window)


def cpu_model(provider) -> bool:
    """Whether ``provider`` is Cutroom's own model reading on the processor (its install is not the graphics card's
    "vulkan" build; a provider may say so itself with ``on_cpu``). There a request reads at 4-30 pieces a second: the
    owner's Director round alone took 77 s and each member read its prompt from the start (audit item 8), so a team
    plans with one planner there (run_team)."""
    if getattr(provider, "id", "") != "local":
        return False
    flag = getattr(provider, "on_cpu", None)
    if flag is not None:
        return bool(flag)
    try:
        import ai_local
        record = ai_local.installed()
    except (ImportError, OSError, ValueError):
        return True
    return not record or record.get("build") != "vulkan"


def rule_roles(rule) -> list[str]:
    """The team members whose commands can break ``rule``: those whose checks hold its check, else those whose
    areas hold its area (ROLES); [] for a rule no member owns."""
    check = str((rule.action or {}).get("check", ""))
    owners = [name for name in PLANNERS if check and check in ROLES[name].checks]
    return owners or [name for name in PLANNERS if rule.area in ROLES[name].areas]


def rules_for(rules: list, specs) -> list:
    """The rules a plan made of ``specs`` can break, for its prompt (audit item 3: all 31 starter rules went to every
    member): the owner's own rules always; a starter rule when a member it belongs to (rule_roles) has one of the
    commands, or when no member owns it. Every rule is still checked on the plan - this is only what is read."""
    roles = {role_of(spec.id, spec.goals) for spec in specs}
    return [rule for rule in rules
            if getattr(rule, "source", "") != "starter" or not rule_roles(rule) or set(rule_roles(rule)) & roles]


def _learning(ctx: Context):
    """The owner's record of past choices for this run: ctx.learning, else the one in the data folder of the run's
    memory store (Vidu keeps its memories in <data>/vidu and the record in <data>/ai); None without either."""
    if ctx.learning is not None:
        return ctx.learning
    folder = getattr(ctx.memory_store, "folder", None)
    if folder is None or Path(folder).name != "vidu":
        return None
    from ai_learning import Learning
    return Learning(Path(folder).parent)


def _examples(ctx: Context, goal: str, commands) -> str:
    """The prompt's section of the owner's past choices for ``goal`` ("" when none or unreadable)."""
    learning = _learning(ctx)
    if learning is None:
        return ""
    try:
        return learning.examples_text(goal, commands)
    except (OSError, ValueError):
        return ""


def _maps(ctx: Context, cancel_event=None):
    import cut_edges
    return ctx.speech_maps if ctx.speech_maps is not None else cut_edges.map_lookup(cancel_event)


def _handle(ctx: Context) -> int:
    """The handle kept beside speech at a cut (the rule "Never cut inside a word", cutting.handle_ms)."""
    import cut_edges
    value, _rule = rules_engine.setting(ctx.rules, "cutting.handle_ms", cut_edges.HANDLE_MS)
    try:
        return int(value)
    except (TypeError, ValueError):
        return cut_edges.HANDLE_MS


def _snap(project, steps: list, ctx: Context, maps, *, derived: bool) -> list[str]:
    """The cut times of a model's steps moved to the measured sound and the frame grid (cut_edges.snap_steps), as
    lines for the trace."""
    import cut_edges
    moves = cut_edges.snap_steps(project, steps, maps=maps, handle_ms=_handle(ctx), placeholders=ctx.placeholders,
                                 derived=derived)
    return cut_edges.summary(moves)


def _commands(steps: list) -> list[dict]:
    """A plan's steps for the trace: command, arguments (a copy: the cut edges move them afterwards), reason,
    confidence and, when set, the beat."""
    import copy
    return [{"cmd": step.cmd, "args": copy.deepcopy(step.args), "reason": step.reason, "confidence": step.confidence,
             **({"beat": step.beat} if getattr(step, "beat", "") else {})} for step in steps]


def _usage(provider, system: str, request: str, answer) -> int:
    usage = getattr(provider, "last_usage", None)
    if isinstance(usage, dict) and (usage.get("input") or usage.get("output")):
        return int(usage.get("input", 0)) + int(usage.get("output", 0))
    # Estimated (about four characters a token) when the provider does not say.
    return (len(system) + len(request) + len(json.dumps(answer, ensure_ascii=False))) // 4


def _check_context(project, ctx: Context, goal: str = "") -> dict:
    """What the checks of a run are given. "derived": the goal makes a new sequence (auto_plan.DERIVED_GOALS: a
    Short), where a protected range may be left out completely but never shown in part."""
    names = ctx.memory_store.names(ctx.project_id, ctx.channel) if ctx.memory_store is not None else []
    found = {"names": names, "brand_kit": ctx.brand_kit, "before": project,
             "derived": goal in auto_plan.DERIVED_GOALS, "goal": goal, "style_dna": ctx.style_dna}
    craft = _craft()
    if craft is not None and ctx.vision_store is not None:
        found["frame_measures"] = craft.cached_measures(ctx.vision_store)  # The craft checks: cached frames only.
    if ctx.vision_store is not None:  # A card may sit on his hands only while he holds them still (his basics).
        found["still_hands"] = _still_hands(ctx.vision_store)
    return found


def _still_hands(store):
    """ctx["still_hands"] for the face check: (project, time, face boxes) -> True while the speaker holds his hands
    still at that time (edit_compile.hands_moving on the Video Map's samples)."""
    import edit_compile

    def still(project, at_ms: int, faces) -> bool:
        return edit_compile.hands_moving(project, store, at_ms, faces) is False
    return still


def _craft():
    """craft_checks (helper CRAFT's craft rules), or None where it is not installed."""
    try:
        import craft_checks
    except ImportError:
        return None
    return craft_checks


def new_findings(before: list, after: list) -> list:
    """The findings a change made: for each rule, as many as its count grew, the unseen keys first. Counts, not
    keys, decide: a finding's key carries a clip id and a timeline position, and every ripple edit moves those, so
    a cut before an old problem would otherwise make it look new (found by tests/test_agent_runtime)."""
    from collections import Counter
    seen = {finding.key for finding in before}
    before_counts, after_counts = Counter(f.rule_id for f in before), Counter(f.rule_id for f in after)
    result = []
    for rule_id, count in after_counts.items():
        grown = count - before_counts.get(rule_id, 0)
        if grown <= 0:
            continue
        of_rule = [finding for finding in after if finding.rule_id == rule_id]
        fresh = [finding for finding in of_rule if finding.key not in seen]
        result.extend((fresh or of_rule)[:grown])
    return result


def _readable(found: list, rules: list) -> list:
    """The readability findings (rules_engine.READABILITY_KEYS) among ``found``."""
    checks = {rule.id: rule.action.get("check") for rule in rules}
    return [finding for finding in found if checks.get(finding.rule_id) in rules_engine.READABILITY_KEYS]


def cutroom_fixes(project, found: list, rules: list, check_ctx: dict | None = None) -> list:
    """The findings among ``found`` that Cutroom fixes by itself after the plan with a safe step: a readability
    problem (a title too short or too near the edge, small text, low contrast) of a clip the project had before
    the plan (check_ctx["before"]: a step after the plan can name it) for which rules_engine.fixes has a step -
    lengthen into a free gap, move inside the safe area, enlarge, add an outline. The validator keeps the step
    that made it, and the critic's own fixes add the fix after the plan (like the Brand Kit's steps or the fades);
    a finding without a safe fix (no room to lengthen, a box too wide) still goes to the model."""
    readable = _readable(found, rules) if found else []
    if not readable:
        return []
    before = (check_ctx or {}).get("before")
    known = None if before is None else {clip.id for clip in before.clips}
    result = []
    for finding in readable:
        items = rules_engine.fixes(project, [finding], rules, check_ctx)
        if items and (known is None or all(item["args"].get("clip_id") in known for item in items)):
            result.append(finding)
    return result


def _into_step(step: Step, before, after, new: list, rules: list, check_ctx: dict, placeholders=None):
    """(args, reasons): the step's own arguments with Cutroom's safe readability fixes for the text it adds, so it
    stays the model's one step and needs no fix round: a graphic.add gets a longer duration into the free gap
    after it and its box inside the safe area (or a larger font, an outline); a captions.insert_template gets the
    change every caption it made needs alike in its payload's graphic. None when there is nothing to fold."""
    if step.cmd not in ("graphic.add", "captions.insert_template"):
        return None
    made = {clip.id for clip in after.clips} - {clip.id for clip in before.clips}
    mine = [finding for finding in _readable(new, rules) if finding.key.split(":", 1)[-1] in made]
    if not mine:
        return None
    clips, sources = {clip.id: clip for clip in after.clips}, {source.id: source for source in after.sources}
    args, reasons, alike = deepcopy(step.args), [], {}
    placed = _own_places(step, args, after, made)
    for item in rules_engine.fixes(after, mine, rules, {**check_ctx, "before": None}):
        clip_id = item["args"].get("clip_id")
        if clip_id not in made:
            continue
        if item["cmd"] == "clip.trim" and step.cmd == "graphic.add":
            args["duration_ms"] = int(item["args"]["out_ms"]) - int(item["args"]["in_ms"])
        elif item["cmd"] == "graphic.update" and step.cmd == "graphic.add":
            args["graphic"] = deepcopy(item["args"]["graphic"])
        elif item["cmd"] == "graphic.update":
            current = asdict(sources[clips[clip_id].source_id].graphic)
            changed = {key: value for key, value in item["args"]["graphic"].items() if current.get(key) != value}
            if clip_id in placed and "y" in changed:  # A line with its own place: the new place is its own too.
                placed[clip_id][4] = {"y": changed.pop("y")}
            if any(key in alike and alike[key] != value for key, value in changed.items()):
                return None  # The captions need different changes: they go back to the model.
            alike.update(changed)
        else:
            continue
        if item["reason"] not in reasons:
            reasons.append(item["reason"])
    if alike:
        payload = auto_plan._resolve(args.get("payload"), placeholders or {})
        if not isinstance(payload, dict) or not isinstance(payload.get("graphic"), dict):
            return None
        args["payload"] = {**payload, "graphic": {**payload["graphic"], **alike}}
    return (args, reasons) if reasons else None


def _own_places(step: Step, args: dict, after, made: set) -> dict:
    """{clip id: its cue in ``args``} for the caption lines of a captions.insert_template that have their own place
    (the cue's fifth item {"y": pixels}: a line moved off a face). The payload's place does not reach these lines,
    so a fix for one goes into its cue. 1 Dec 2026: four lines moved off a face stood in the frame's safe margin;
    the fix went into the payload, changed nothing, and the step was refused - the video had no captions at all."""
    cues = args.get("cues") if step.cmd == "captions.insert_template" else None
    if not isinstance(cues, list):
        return {}
    lines = [clip.id for clip in after.clips if clip.id in made]  # Made in the cues' order (insert_captions).
    if len(lines) != len(cues):
        return {}
    return {clip_id: cue for clip_id, cue in zip(lines, cues)
            if isinstance(cue, list) and len(cue) > 4 and isinstance(cue[4], dict)}


LOST_NAMES = {"captions.insert_template": "the captions", "captions.emphasise": "the key words in the captions",
              "timeline.extract_many": "a cut", "effect.apply_preset": "a zoom / punch-in",
              "engine.render_layer": "an animation", "audio.processing": "a voice clean-up step",
              "graphic.add": "a title", "graphic.insert_motion_overlay": "a motion graphic",
              "mask.object": "the background blur", "clip.isolate_subject": "the background blur",
              "broll.propose": "the B-roll", "audio.background_music": "the music bed",
              "audio.background_nasheed": "the nasheed bed", "title.behind_speaker": "the words behind the speaker"}
SELF_CHECK_MARK = "Left out by Vidu's self-check"


def lost_notes(steps: list) -> list[str]:
    """One plain line for each step that will not be applied and why - so the notes never say "40 captions made"
    when no caption reached the video (18 Nov 2026), and say each kept caption line that reads too fast. The
    self-check's own removals are noted where it made them."""
    out = []
    for step in steps:
        if step.error and not step.error.startswith(SELF_CHECK_MARK):
            out.append(f"Not done: {LOST_NAMES.get(step.cmd, step.cmd)} - {step.error[:180]}")
        elif not step.error and KEPT_MARK in (step.reason or ""):
            out.append(step.reason.rsplit(KEPT_MARK, 1)[1].strip())  # The last check's note (a plan saved before
            # 20 Nov 2026 may hold it several times).
    return out


def _with_kept(reason: str, note: str) -> str:
    """``reason`` with ``note`` as its one "Kept: ..." part: the validator runs several times on a plan (a fix round,
    the self-check, the review), and each run used to add the note again (20 Nov 2026: three times in one report)."""
    reason = (reason or "").split(KEPT_MARK, 1)[0].rstrip()
    return " ".join(part for part in (reason, KEPT_MARK + note) if part)


GRAPHIC_COMMANDS = ("engine.render_layer", "graphic.add", "graphic.insert_motion_overlay", "title.behind_speaker",
                    "title.behind_subject", "template.insert")
VERSE_WORDS = re.compile(r"آیت|آيت|آیات|قرآن|قران|سورہ|سورة|سورت|\bqur'?an\b|\bkoran\b|\bayah?\b|\bayat\b|\bverse\b"
                         r"|\bsurah?\b", re.IGNORECASE)


def verse_claim(step) -> str:
    """The words with which a graphic step calls its text a Quran verse ("" for none). The owner's rule: a verse
    and its translation only from the verified text (Uthmani, Kanzul Iman), never a model's own words - 18 Nov 2026,
    IMG_7230: an animation titled "قرآن پاک کی آیت" showed the model's own Urdu line. Only graphics are read: the
    captions of what the speaker says may name the Quran."""
    if step.cmd not in GRAPHIC_COMMANDS:
        return ""

    def texts(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from texts(item)
        elif isinstance(value, list):
            for item in value:
                yield from texts(item)
    for text in texts({key: value for key, value in (step.args or {}).items() if key != "record"}):
        found = VERSE_WORDS.search(text)
        if found:
            return found.group(0)
    return ""


CAPTION_TIMING_CHECKS = ("caption_reading_speed", "caption_duration")
KEPT_MARK = "Kept: "


def _caption_timing(step: Step, new: list, rules: list) -> str:
    """For a captions.insert_template (or the captions.apply_style that cards them) whose only new findings are
    caption timing (reading speed, duration) - lines
    the speech itself makes that fast after the compiler gave each the time it could - or captions ending a frame
    or two from a cut, the plain note that keeps the step; "" otherwise. Refusing the step would take every
    caption, every spoken word, off the video (18 Nov 2026: all captions of three edits lost for 1-7 lines of 16-17
    characters a second; proof run 8, 4 Dec 2026: all 58 lost for 5 fast lines and 2 ending a frame from a cut -
    each kind alone was kept, the two together were refused)."""
    if step.cmd not in ("captions.insert_template", "captions.apply_style") or not new:
        return ""
    checks = {rule.id: (rule.action or {}).get("check") for rule in rules}
    kinds = [checks.get(finding.rule_id) for finding in new]
    if any(kind not in CAPTION_TIMING_CHECKS + (CUT_GAP_CHECK,) for kind in kinds):
        return ""
    timing = [finding for finding, kind in zip(new, kinds) if kind != CUT_GAP_CHECK]
    gaps = [finding for finding, kind in zip(new, kinds) if kind == CUT_GAP_CHECK]
    parts = []
    if timing:
        at = ", ".join(_clock_s(finding.at_ms) for finding in timing[:6]) + (" ..." if len(timing) > 6 else "")
        parts.append(f"{len(timing)} caption line(s) stay faster or shorter than the caption rules allow ({at}): the "
                     "speech is that fast there, and leaving them out would lose spoken words.")
    if gaps:
        at = ", ".join(_clock_s(finding.at_ms) for finding in gaps[:6]) + (" ..." if len(gaps) > 6 else "")
        parts.append(f"{len(gaps)} caption(s) end a frame or two from a cut ({at}); they stay, as in any Short.")
    return " ".join(parts)


def _clock_s(at_ms) -> str:
    seconds = max(0, int(at_ms or 0)) / 1000
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


# The steps that change the picture under captions Cutroom made before them: Cutroom's own B-roll and the mixes at
# the edit's cuts. The rule "Captions and shot changes" (Netflix: a caption ending at a shot change ends 2 frames
# before it) is there so a caption never changes a frame or two away from a hard cut - two changes the eye sees as
# a flicker. 20 Nov 2026: IMG_7232's B-roll and mixes were refused whole for a caption ending 2 frames INTO the new
# picture. Cutroom now moves the B-roll's edge so the caption ends 2 frames before it (_broll_clear_of_captions);
# what is still left is kept with a note (a Short's captions run on across a B-roll), never refused for it.
PICTURE_CHANGE_STEPS = ("broll.apply", "transition.at_cuts")
CUT_GAP_CHECK = "caption_cut_gap"


def _only_cut_gaps(new: list, rules: list) -> bool:
    checks = {rule.id: (rule.action or {}).get("check") for rule in rules}
    return bool(new) and all(checks.get(finding.rule_id) == CUT_GAP_CHECK for finding in new)


def _broll_clear_of_captions(step: Step, after, new: list, rules: list) -> dict | None:
    """broll.apply's arguments with each insert edge a caption ends too near (the findings ``new`` of the rule
    'Captions and shot changes' on ``after``) moved so the caption ends exactly the rule's frames before it: a
    start later (the insert keeps its end while it stays at least broll.MIN_MS long), an end later (at most
    broll.MAX_MS long). None when no edge could move. The times are the plan's own, so the fix reaches the real
    timeline with the step (a caption made by the same plan has another id there)."""
    import broll
    proposals = (step.args or {}).get("proposals")
    if step.cmd != "broll.apply" or not isinstance(proposals, list):
        return None
    frames = {rule.id: float((rule.action or {}).get("frames", 2)) for rule in rules}
    frame = rules_engine._frame_ms(after)
    clips = {clip.id: clip for clip in after.clips}
    args = deepcopy(step.args)
    items = [item for item in args["proposals"] if isinstance(item, dict)]
    changed = False
    for finding in new:
        parts = finding.key.split(":")
        clip = clips.get(parts[1]) if len(parts) == 3 and parts[0] == "gap" else None
        if clip is None:
            continue
        try:
            cut = int(float(parts[2]))
        except ValueError:
            continue
        target = int(-(-(clip.end_ms + frames.get(finding.rule_id, 2.0) * frame) // 1))  # The new picture change
        for item in items:
            at, length = int(item.get("at_ms") or 0), int(item.get("duration_ms") or 0)
            if abs(at - cut) <= 1 and target > at:
                keep_end = at + length - target
                item["at_ms"] = target
                if keep_end >= broll.MIN_MS:
                    item["duration_ms"] = keep_end
                changed = True
                break
            if abs(at + length - cut) <= 1 and broll.MIN_MS <= target - at <= broll.MAX_MS:
                item["duration_ms"] = target - at
                changed = True
                break
    return args if changed else None


def _cut_gap_note(step: Step, new: list) -> str:
    """The plain note that keeps a picture-change step whose only new findings are captions ending a frame or two
    from its new picture change; "" for any other step."""
    if step.cmd not in PICTURE_CHANGE_STEPS or not new:
        return ""
    at = ", ".join(_clock_s(finding.at_ms) for finding in new[:6]) + (" ..." if len(new) > 6 else "")
    what = "B-roll" if step.cmd == "broll.apply" else "mixes at the cuts"
    return (f"{len(new)} caption(s) change a frame or two from a new picture change ({at}); the {what} stay, and "
            "the captions run on across them as in any Short.")


STORY_HIDES = ("its picture is under the story page for its whole time, and the page draws the footage itself: a "
               "change to how this clip looks is not seen (leave it as it is)")


def hidden_by_story(project, step) -> bool:
    """Whether ``step`` changes the look (effect.*) of a clip that opaque story clips cover for its whole time - a
    story page is rendered from the footage before the review, so the change is never seen (proof run 7, 4 Dec
    2026, IMG_0012: the review changed the classroom's colour 3 times under the Warm Canvas page). A transparent
    story clip (.mov, ProRes 4444) lies over the picture and hides nothing."""
    import story_maker
    if not str(step.cmd).startswith("effect."):
        return False
    clip = next((item for item in project.clips if item.id == (step.args or {}).get("clip_id")), None)
    if clip is None or clip.is_group:
        return False
    tracks = {track.id: track for track in project.tracks}
    sources = {source.id: source for source in project.sources}
    covers = sorted((item.start_ms, item.end_ms) for item in project.clips
                    if item.enabled and getattr(tracks.get(item.track_id), "kind", "") == "Video"
                    and not getattr(tracks.get(item.track_id), "hidden", False)
                    and str(getattr(tracks.get(item.track_id), "name", "")).startswith(story_maker.TRACK_NAME)
                    and item.id != clip.id and item.source_id in sources
                    and Path(str(sources[item.source_id].path)).suffix.lower() != ".mov")
    reached = clip.start_ms
    for start, end in covers:
        if start > reached:
            break
        reached = max(reached, end)
    return bool(covers) and reached >= clip.end_ms


def validate_steps(project, steps: list[Step], ctx: Context, check_ctx: dict) -> tuple[object, dict]:
    """The validator: each step runs on a copy after the steps before it; a step that fails, cuts a protected
    range or newly breaks a limit or threshold of the active rules (more findings of a rule than before it) gets
    an error and is taken back on the copy - unless Cutroom has a safe fix for the new finding: a title the step
    adds gets it in the step's own arguments (_into_step: a longer duration, a box inside the safe area), a title
    the project had gets it after the plan (cutroom_fixes); only findings without one go back to the model. For a
    goal that makes a new sequence (check_ctx["derived"]) a step may take a protected range out completely, never
    leave it in part. Returns (the copy after the kept steps, {step index: [rule ids that judged it]})."""
    from command_args import coerce
    import command_catalog
    import command_layer
    from project import Editor, clone_data
    command_catalog.install_commands()
    derived = bool(check_ctx.get("derived"))
    editor = Editor(clone_data(project))
    editor._command_depth = 1  # A scratch copy: nothing is recorded or logged.
    editor.derived_build = derived  # The steps run here as apply_plan will run them in the new sequence.
    step_rules = [rule for rule in ctx.rules if rule.kind in rules_engine.STEP_KINDS]
    names = {rule.id: rule.name for rule in ctx.rules}
    previous = rules_engine.findings(editor.project, step_rules, check_ctx, cheap_only=True)
    judged: dict[int, list] = {}
    for index, step in enumerate(steps):
        if step.error:
            continue
        claim = verse_claim(step)
        if claim:
            step.error = (f"It calls its words a Quran verse ('{claim}'), but its text is not the verified verse "
                          "(only Cutroom's Quran captions show a verse and its Kanzul Iman line).")
            continue
        if hidden_by_story(editor.project, step):
            step.error = STORY_HIDES
            continue
        before = editor.project  # Every change works on a copy, so this object is the state before the step.
        try:
            spec = command_layer.get(step.cmd)
            args = coerce(spec, command_layer.validate(spec, auto_plan._resolve(step.args, ctx.placeholders)))
            getattr(editor, spec.method)(**args)
        except Exception as error:  # noqa: BLE001 - reported per step
            step.error = f"{type(error).__name__}: {error}" if not isinstance(error, ValueError) else str(error)
            continue
        if editor.project is before:
            if getattr(step, "own_fix", False):
                continue  # Cutroom's own fix found nothing left to do (every cut faded already): a quiet no-op.
            # The step passed validation but left the project as it was: it did not do what the model meant (a key
            # misspelled inside a dict argument, such as audio.processing's values, is dropped by the command). An
            # error for the model to fix, not a confident proposal.
            step.error = auto_plan.unchanged(step.cmd)
            continue
        protected = rules_engine.protected_problems(before, editor.project, derived=derived)
        if protected:
            step.error = "Cuts a protected range (protected ranges come before every rule): " + protected[0]
            editor.project = before
            continue
        found = rules_engine.findings(editor.project, step_rules, check_ctx, cheap_only=True)
        new = new_findings(previous, found)
        folded = (_into_step(step, before, editor.project, new, ctx.rules, check_ctx, ctx.placeholders)
                  if new else None)
        if folded is not None:
            first = editor.project
            editor.project = before
            try:
                spec = command_layer.get(step.cmd)
                getattr(editor, spec.method)(**coerce(spec, command_layer.validate(
                    spec, auto_plan._resolve(folded[0], ctx.placeholders))))
                refound = rules_engine.findings(editor.project, step_rules, check_ctx, cheap_only=True)
                renewed = new_findings(previous, refound)
            except Exception:  # noqa: BLE001 - the fold is a help; without it the step is judged as it was
                renewed = None
            if renewed is not None and len(renewed) < len(new):
                step.args = folded[0]
                step.reason = " ".join(part for part in (step.reason, "Cutroom: " + " ".join(folded[1])) if part)
                found, new = refound, renewed
            else:
                editor.project = first
        shifted = _broll_clear_of_captions(step, editor.project, new, ctx.rules) \
            if _only_cut_gaps(new, ctx.rules) else None
        if shifted is not None:  # The B-roll's edge moves 2 frames past the caption's end (the plan's own times).
            first = editor.project
            editor.project = before
            try:
                spec = command_layer.get(step.cmd)
                getattr(editor, spec.method)(**coerce(spec, command_layer.validate(
                    spec, auto_plan._resolve(shifted, ctx.placeholders))))
                refound = rules_engine.findings(editor.project, step_rules, check_ctx, cheap_only=True)
                renewed = new_findings(previous, refound)
            except Exception:  # noqa: BLE001 - the move is a help; without it the step is judged as it was
                renewed = None
            if renewed is not None and len(renewed) < len(new):
                moved = len(new) - len(renewed)
                step.args = shifted
                step.reason = " ".join(part for part in (step.reason, f"Cutroom: {moved} B-roll edge(s) moved a "
                                                         "few frames, so the caption before ends 2 frames before "
                                                         "the new picture.") if part)
                found, new = refound, renewed
            else:
                editor.project = first
        own = cutroom_fixes(editor.project, new, ctx.rules, check_ctx)
        new = [finding for finding in new if finding not in own]  # Cutroom's own fixes come after the plan.
        timing = _caption_timing(step, new, ctx.rules) or (_cut_gap_note(step, new)
                                                            if _only_cut_gaps(new, ctx.rules) else "")
        if timing:  # Never drop spoken words for a few fast lines (the owner, 18 Nov 2026): kept and reported.
            step.reason = _with_kept(step.reason, timing)
            new = []
        if new:
            judged[index] = sorted({finding.rule_id for finding in new})
            step.error = "; ".join(f"breaks the rule '{names.get(finding.rule_id, finding.rule_id)}': {finding.text}"
                                   for finding in new[:2]) + (f" (and {len(new) - 2} more)" if len(new) > 2 else "")
            editor.project = before
            continue
        previous = found
    return editor.project, judged


def critic(original, result, ctx: Context, check_ctx: dict) -> list:
    """The finished copy against every active rule. Limits and thresholds count only where the plan made a new
    problem (the owner's own content is not the plan's fault); procedures - things always to do, such as the Brand
    Kit's intro or a fade at every audio cut - count whenever they are not done. When the critic looked at the
    draft (check_ctx["changed"]: the ranges it observed, None for all of it), the findings of the checks Cutroom
    fixes by itself (rules_engine.SELF_CHECKS: a face covered, a title on black, a cut inside a word...) count
    wherever it looked, the owner's own content included: they are proposed as Cutroom's fixes, never the model's."""
    quiet = {**check_ctx, "before": None, "vision": None, "notes": None, "changed": None}
    before = [finding for finding in rules_engine.findings(original, ctx.rules, quiet, cheap_only=True)
              if finding.kind != "procedure"]
    measured = {**check_ctx, "measure_loudness": ctx.measure_loudness}
    found = rules_engine.findings(result, ctx.rules, measured)
    procedures = [finding for finding in found if finding.kind == "procedure"]
    others = [finding for finding in found if finding.kind != "procedure"]
    new = new_findings(before, others)
    if "changed" in check_ctx:
        keys, own = {finding.key for finding in new}, _self_checked(ctx.rules)
        new += [finding for finding in others if finding.key not in keys and finding.rule_id in own
                and _looked_at(finding.at_ms, check_ctx["changed"])]
    return new + procedures


def _self_checked(rules: list) -> set:
    """The ids of the rules whose checks Cutroom fixes by itself (rules_engine.SELF_CHECKS)."""
    return {rule.id for rule in rules if rule.action.get("check") in rules_engine.SELF_CHECKS}


def _looked_at(at_ms: int, ranges) -> bool:
    return ranges is None or any(start - 100 <= at_ms <= end + 100 for start, end in ranges)


def for_model(problems: list, own: list[dict], rules: list | None = None) -> list:
    """What goes back to the model: problems it can fix with its commands. Procedures are Cutroom's own fixes (or
    notes for the review when Cutroom cannot do them), and so are the findings of the self-checks (``rules``: a
    face covered, a cut inside a word... - Cutroom fixes them, the model cannot see them); the model is never
    offered Brand Kit or rule commands."""
    fixed = {item["rule_id"] for item in own} | (_self_checked(rules) if rules else set())
    return [finding for finding in problems if finding.kind != "procedure" and finding.rule_id not in fixed]


def changed_ranges(before, after) -> list[tuple[int, int]] | None:
    """The timeline ranges of ``after`` where it differs from ``before`` - clips added, removed, moved or changed
    (both places), clips whose media record (a title's text or place) or track changed, and the tail of a clip only
    shortened or lengthened at its end; a ripple changes everything after it - merged and sorted. None (the whole
    sequence) when no clip changed or the sequence's size did: a draft that is the project itself is looked at as a
    whole."""
    old_clips, old_sources = {clip.id: clip for clip in before.clips}, {s.id: s for s in before.sources}
    old_tracks = {track.id: track for track in before.tracks}
    sources, tracks = {s.id: s for s in after.sources}, {track.id: track for track in after.tracks}
    new_ids = {clip.id for clip in after.clips}
    spans = []
    for clip in after.clips:
        previous = old_clips.get(clip.id)
        same_media = (old_sources.get(clip.source_id) == sources.get(clip.source_id)
                      and old_tracks.get(clip.track_id) == tracks.get(clip.track_id))
        if (previous is not None and same_media and previous != clip
                and replace(previous, duration_ms=clip.duration_ms) == clip):
            spans.append((min(previous.end_ms, clip.end_ms), max(previous.end_ms, clip.end_ms)))  # Only its end.
        elif previous is None or previous != clip or not same_media:
            spans.append((clip.start_ms, clip.end_ms))
            if previous is not None and (previous.start_ms, previous.end_ms) != (clip.start_ms, clip.end_ms):
                spans.append((previous.start_ms, previous.end_ms))
    spans += [(clip.start_ms, clip.end_ms) for clip_id, clip in old_clips.items() if clip_id not in new_ids]
    if not spans or (before.width, before.height) != (after.width, after.height):
        return None
    return _union([], spans)


def _union(first, second):
    """Two sets of observed ranges together, merged and sorted (None, the whole sequence, wins)."""
    if first is None or second is None:
        return None
    merged: list[list[int]] = []
    for start, end in sorted(list(first) + list(second)):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _vision(result, ctx: Context, changed, cancel_event=None):
    """(vision.observe of the draft on ``changed``, a frame-luma function, "") or (None, None, why it could not)."""
    if ctx.vision_store is None:
        return None, None, "The picture was not looked at: this run has no picture analysis (vision)."
    try:
        import inspect
        import vision
        options = {"changed": changed}
        if cancel_event is not None and "cancel" in inspect.signature(vision.observe).parameters:
            options["cancel"] = cancel_event
        seen = vision.observe(result, ctx.vision_store, **options)
    except Stopped:
        raise
    except Exception as error:  # noqa: BLE001 - vision improves results but never blocks a run
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        return None, None, f"The picture could not be looked at ({type(error).__name__}: {error})."
    store = ctx.vision_store

    def luma(project, at_ms):
        try:
            return vision.frame_luma(project, int(at_ms), store)
        except Exception:  # noqa: BLE001 - an unknown frame is not a finding
            return None
    return seen, luma, ""


def look(original, result, ctx: Context, check_ctx: dict, changed, *, cancel_event=None) -> tuple[list, dict]:
    """observe: what vision sees on the ``changed`` ranges of the draft (None: all of it), then the critic.
    Returns (the problems, the critic's context: check_ctx with "vision", "frame_luma", "changed" and "notes" -
    the sentences of the checks that could not run)."""
    seen, luma, why = _vision(result, ctx, changed, cancel_event)
    notes = ([why] if why else []) + list(getattr(seen, "notes", None) or [])
    seen_ctx = {**check_ctx, "vision": seen, "frame_luma": luma, "changed": changed, "notes": notes}
    if seen is not None and "burned_text" not in seen_ctx:
        # Plan v2 B6 row 8: text burned into the footage (burned_text.py, no model) - only when vision could look,
        # so a run without pictures never renders frames for it.
        import burned_text
        seen_ctx["burned_text"] = burned_text.finder()
    if getattr(seen, "faces_available", False) and "face_poses" not in seen_ctx:  # Plan v2 B5: look-away cuts.
        import vision
        seen_ctx["face_poses"] = vision.pose_finder(ctx.vision_store)
    if cancel_event is not None and cancel_event.is_set():
        raise Stopped()
    return critic(original, result, ctx, seen_ctx), seen_ctx


def _seen_summary(seen_ctx: dict, problems: list) -> dict:
    """What the critic looked at, for the trace (the Why tab): the ranges, the sampled frames, the faces, and each
    finding's [rule id, key, time] (which clip it is about)."""
    seen, changed = seen_ctx.get("vision"), seen_ctx.get("changed")
    summary = {"ranges": "the whole sequence" if changed is None else [list(item) for item in changed[:20]],
               "findings": [[finding.rule_id, finding.key, finding.at_ms] for finding in problems[:100]]}
    if seen is not None:
        counts = seen.summary() if callable(getattr(seen, "summary", None)) else {}
        summary.update({key: value for key, value in counts.items() if isinstance(value, (int, float, bool, str))})
        frames = getattr(seen, "frames", None) or {}
        pictures = [str(path) for at in sorted(frames) for path in frames[at]][:12]
        if pictures:
            summary["pictures"] = pictures
    return summary


def _apply(project, steps: list[Step], placeholders: dict, *, derived: bool = False):
    """The project after ``steps`` on a copy (auto_plan.dry_run's way): a failing step keeps its error."""
    from command_args import coerce
    import command_catalog
    import command_layer
    from project import Editor
    command_catalog.install_commands()
    editor = Editor(project)  # The constructor makes the private copy.
    editor._command_depth = 1
    editor.derived_build = derived
    for step in steps:
        if step.error:
            continue
        try:
            spec = command_layer.get(step.cmd)
            args = coerce(spec, command_layer.validate(spec, auto_plan._resolve(step.args, placeholders or {})))
            getattr(editor, spec.method)(**args)
        except Exception as error:  # noqa: BLE001 - reported per step
            step.error = f"{type(error).__name__}: {error}" if not isinstance(error, ValueError) else str(error)
    return editor.project


def _step_key(item: dict) -> str:
    return json.dumps([item["cmd"], item["args"]], sort_keys=True, default=str)


def self_fix(original, result, problems: list, seen_ctx: dict, ctx: Context, *, rounds: int = OWN_ROUNDS,
             in_time=lambda: True, wait=lambda: None, cancel_event=None) -> tuple[list, list, list, int, dict]:
    """Cutroom's own fixes, round by round: the fix steps for what the critic found run on the draft; then the
    critic looks again - where it looked before and where the fixes changed the draft - and what it still finds
    gets its fixes, at most ``rounds`` times (the first round always, later ones while ``in_time()``); the same step
    is never proposed twice (a Brand Kit intro whose finding stayed would otherwise come again). Returns (the own
    steps, their items, the problems left, the rounds used, the last critic's context)."""
    steps, items, done, used = [], [], set(), 0
    current, looked = result, seen_ctx.get("changed")
    plain = {key: value for key, value in seen_ctx.items() if key not in ("vision", "frame_luma", "changed", "notes")}
    while used < rounds and (used == 0 or in_time()):
        wait()
        fresh = [item for item in rules_engine.fixes(current, problems, ctx.rules, seen_ctx)
                 if _step_key(item) not in done]
        if not fresh:
            break
        used += 1
        made = [own_fix(item) for item in fresh]
        after = _apply(current, made, ctx.placeholders)
        craft = _craft()
        if craft is not None and after != current:  # A fix that makes a hard check or the craft score worse: undone.
            ok, why = craft.no_regression(current, after, ctx.rules, plain)
            if not ok:
                seen_ctx.setdefault("notes", []).append(f"Cutroom's own fixes were left out: {why}")
                break
        steps += made
        items += fresh
        done |= {_step_key(item) for item in fresh}
        if after == current:
            break
        looked = _union(looked, changed_ranges(current, after))
        current = after
        problems, seen_ctx = look(original, current, ctx, plain, looked, cancel_event=cancel_event)
    return steps, items, problems, used, seen_ctx


def spell_steps(steps: list[Step], ctx: Context) -> list[tuple[int, str, list]]:
    """Remembered spellings applied to the text a plan writes (captions, titles, lower thirds, markers)."""
    store = ctx.memory_store
    if store is None:
        return []
    memories = store.spellings(ctx.project_id, ctx.channel)
    if not memories:
        return []
    changed = []

    def fix(value):
        if isinstance(value, str) and not value.startswith("@"):
            new, ids = store.spell(value, memories=memories)
            return new, ids
        if isinstance(value, list):
            items, ids = [], []
            for item in value:
                new, used = fix(item)
                items.append(new)
                ids += used
            return items, ids
        if isinstance(value, dict):
            items, ids = {}, []
            for key, item in value.items():
                new, used = fix(item)
                items[key] = new
                ids += used
            return items, ids
        return value, []
    for index, step in enumerate(steps):
        new_args, ids = fix(step.args)
        if ids:
            step.args = new_args
            changed.append((index, step.cmd, sorted(set(ids))))
    return changed


def _lower_avoided(steps: list[Step], rules: list, skills_avoid=()) -> tuple[list, list]:
    """A preference, never a refusal: a step whose command an active rule avoids (rules_engine.avoided_commands)
    or a loaded skill avoids (its prefer.json) is proposed unticked (confidence at most 0.3). Returns ([(step index,
    rule id)], [indexes of the steps a skill lowered])."""
    avoided = rules_engine.avoided_commands(rules)
    by_rules, by_skills = [], []
    for index, step in enumerate(steps):
        if step.error:
            continue
        if step.cmd in avoided:
            step.confidence = min(step.confidence, 0.3)
            by_rules.append((index, avoided[step.cmd].id))
        elif step.cmd in skills_avoid:
            step.confidence = min(step.confidence, 0.3)
            by_skills.append(index)
    return by_rules, by_skills


def _wait(resume_event, cancel_event, paused: list) -> None:
    """Hold while the timeline plays (resume_event cleared); counts the paused time."""
    if cancel_event is not None and cancel_event.is_set():
        raise Stopped()
    if resume_event is None or resume_event.is_set():
        return
    started = time.monotonic()
    while not resume_event.wait(0.2):
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped()
    paused[0] += time.monotonic() - started


def run(provider, project, goal: str, ctx: Context, *, limits: Limits | None = None, progress=None,
        cancel_event=None, resume_event=None, sequence: str = "", clock=time.monotonic) -> tuple[Plan, Trace]:
    """plan -> act -> observe -> fix -> stop for one Auto Edit goal; returns the plan and its trace. A goal that makes
    a new sequence (a Daily Short) is planned and checked on that sequence as apply_plan starts it
    (auto_plan.plan_base: vertical, the pictures filling the frame)."""
    if goal not in auto_plan.GOALS:
        raise ProviderError(f"Unknown Auto Edit goal '{goal}'.")
    if ctx.playbook:
        return playbook_run(provider, project, goal, ctx, limits=limits, progress=progress,
                            cancel_event=cancel_event, resume_event=resume_event, sequence=sequence, clock=clock)
    if ctx.recipe and goal == "polish":
        return recipe_run(provider, project, ctx, limits=limits, progress=progress, cancel_event=cancel_event,
                          resume_event=resume_event, sequence=sequence, clock=clock)
    project = auto_plan.plan_base(project, goal)
    limits = limits or limits_for(getattr(provider, "id", ""))
    trace = Trace(f"run-{uuid.uuid4().hex[:10]}", goal, getattr(provider, "id", ""), getattr(provider, "model", ""),
                  getattr(project, "name", ""), sequence or getattr(project, "sequence_name", ""),
                  time.strftime("%Y-%m-%d %H:%M:%S"), limits=asdict(limits),
                  skills=[entry["id"] for entry in ctx.skills if entry.get("loaded")] if ctx.skills_text else [])
    trace._t0 = clock()
    paused = [0.0]
    specs = auto_plan.commands_for(goal, project)  # Only those this video can use (no words, no word commands...).
    allowed = {spec.id for spec in specs}
    facts = auto_plan.project_facts(project)
    compact = auto_plan.compact_for(provider)
    schema = auto_plan.plan_schema(allowed, short_text=auto_plan.short_answers(provider),
                                   beats=goal in auto_plan.BEAT_GOALS)
    rule_ids = [rule.id for rule in ctx.rules if rule.active]
    memory_ids = [memory.id for memory in ctx.memories]
    from vidu_memory import prompt_text as memory_text
    extra = "\n\n".join(part for part in (rules_engine.prompt_text(rules_for(ctx.rules, specs), compact=compact),
                                          memory_text(ctx.memories), ctx.extra, _examples(ctx, goal, allowed))
                        if part)
    maps = _maps(ctx, cancel_event)  # One lookup of the cached speech maps: the delivery tags and the cut edges.
    prompt, notes = _prompt(project, goal, specs, extra=extra, max_transcript=ctx.max_transcript,
                            skills_text=ctx.skills_text, speech_maps=maps, compact=compact)
    aliases = auto_plan.Aliases(project)  # c1, m1... for the 32-character ids: fewer pieces to read and write.
    prompt = aliases.text(prompt)
    # A talk longer than the model reads at once is planned in parts, so all of it is planned (architecture audit,
    # 17 Nov 2026: the plan covered only its start). The parts are asked last first: a cut late in the talk does
    # not move the times of an earlier part, so each part's times stay right when the steps run in that order.
    windows = auto_plan.transcript_windows(project, max_chars=ctx.max_transcript, maps=maps)
    parts = []
    if len(windows) > 1:
        parts = [aliases.text(_prompt(project, goal, specs, extra=extra, max_transcript=ctx.max_transcript,
                                      skills_text=ctx.skills_text, speech_maps=maps, compact=compact,
                                      window=window)[0]) for window in windows]
        notes = [note for note in notes if "covers its beginning" not in note] + [
            f"A long talk: planned in {len(parts)} parts, so all of it is covered."]
    check_ctx = _check_context(project, ctx, goal)
    rounds, request, tokens = 0, prompt, 0
    summary, steps, problems, outcome, unfixable = "", [], [], "ready", ""
    while True:
        _wait(resume_event, cancel_event, paused)
        started = clock()
        if progress:
            progress("Asking the model for a plan..." if rounds == 0 else f"Fixing the plan (round {rounds})...")
        if parts:
            used, summaries, steps = 0, [], []
            for number in range(len(parts), 0, -1):  # The last part first (see above).
                part = parts[number - 1]
                answer = auto_plan.ask(provider, auto_plan.SYSTEM, part, schema, progress=progress,
                                       cancel_event=cancel_event, what=f"the plan, part {number} of {len(parts)}")
                used += _usage(provider, auto_plan.SYSTEM, part, answer)
                part_summary, part_steps = auto_plan.steps_from_answer(answer, allowed, ctx.known)
                aliases.restore_steps(part_steps)
                steps += part_steps
                summaries.insert(0, part_summary)
            summary = " ".join(text for text in summaries if text)
        else:
            answer = auto_plan.ask(provider, auto_plan.SYSTEM, request, schema, progress=progress,
                                   cancel_event=cancel_event,
                                   what="the plan" if rounds == 0 else f"the corrected plan (round {rounds})")
            used = _usage(provider, auto_plan.SYSTEM, request, answer)
            summary, steps = auto_plan.steps_from_answer(answer, allowed, ctx.known)
            aliases.restore_steps(steps)
        tokens += used
        trace.add("plan" if rounds == 0 else "fix", "The model's plan" if rounds == 0 else f"Corrected plan, round "
                  f"{rounds}", started, clock, inputs={"goal": goal, "prompt_characters": len(request),
                                                       "commands_offered": len(allowed), "round": rounds,
                                                       "skills_characters": len(ctx.skills_text)},
                  commands=_commands(steps), decisions=[summary] if summary else [],
                  rules=rule_ids if rounds == 0 else [], memories=memory_ids if rounds == 0 else [], tokens=used)
        _wait(resume_event, cancel_event, paused)
        started = clock()
        spelled = spell_steps(steps, ctx)
        moved = _snap(project, steps, ctx, maps, derived=check_ctx["derived"])
        lowered, by_skills = _lower_avoided(steps, ctx.rules, ctx.skills_avoid)
        result, judged = validate_steps(project, steps, ctx, check_ctx)
        failed = [(index, step) for index, step in enumerate(steps) if step.error]
        trace.add("act", "Checked every step on a copy of the project", started, clock,
                  commands=[{"step": index + 1, "cmd": step.cmd, "ok": not step.error, "error": step.error}
                            for index, step in enumerate(steps)],
                  decisions=[f"Step {index + 1} ({cmd}): remembered spelling applied" for index, cmd, _ids in spelled]
                  + moved
                  + [f"Step {index + 1}: proposed unticked (rule {rule_id})" for index, rule_id in lowered]
                  + [f"Step {index + 1}: proposed unticked (a skill avoids {steps[index].cmd})"
                     for index in by_skills],
                  rules=sorted({rule_id for ids in judged.values() for rule_id in ids} | {r for _i, r in lowered}),
                  memories=sorted({ident for _i, _c, ids in spelled for ident in ids}))
        _wait(resume_event, cancel_event, paused)
        started = clock()
        problems, seen_ctx = look(project, result, ctx, check_ctx, changed_ranges(project, result),
                                  cancel_event=cancel_event)
        trace.add("observe", "Checked the finished draft against every rule", started, clock,
                  inputs=_seen_summary(seen_ctx, problems),
                  observations=[f"{finding.text}" for finding in problems[:30]] + seen_ctx["notes"],
                  rules=sorted({finding.rule_id for finding in problems}))
        own_rules = _self_checked(ctx.rules)
        to_fix = for_model(problems, rules_engine.fixes(result, [finding for finding in problems
                                                                 if finding.rule_id not in own_rules], ctx.rules),
                           ctx.rules)
        if not failed and not to_fix:
            break  # Nothing left for the model (Cutroom's own fixes are added below).
        if parts:
            break  # A long talk's parts are not asked again: a correction could not hold the whole talk.
        unfixable = "" if to_fix else auto_plan.unfixable_note(steps, facts)
        if unfixable:
            break  # Every failure needs what the video lacks (no words, no sound): no round can fix it (item 4).
        elapsed = clock() - trace._t0 - paused[0]
        if rounds >= limits.fix_rounds:
            outcome = "limit:fix rounds"
        elif elapsed >= limits.time_s:
            outcome = "limit:time"
        elif tokens >= limits.tokens:
            outcome = "limit:tokens"
        if outcome != "ready":
            break
        rounds += 1
        report = "\n".join([f"- step {index + 1} ({step.cmd}): {step.error}" for index, step in failed]
                           + [f"- {finding.text} (rule {finding.rule_id})" for finding in to_fix[:20]])
        previous = auto_plan.answer_json(summary, steps)
        request = (f"{prompt}\n\nYour previous plan:\n{aliases.text(previous)}\n\nCutroom checked it on a copy of "
                   f"the project and found:\n{aliases.text(report)}\nReturn the whole corrected plan.")
    plan = _hand_over(project, provider, goal, summary, steps, notes, result=result, problems=problems,
                      seen_ctx=seen_ctx, ctx=ctx, limits=limits, trace=trace, rounds=rounds, tokens=tokens,
                      outcome=outcome, paused=paused, clock=clock, resume_event=resume_event,
                      cancel_event=cancel_event, unfixable=unfixable)
    return plan, trace


RECIPE_ROUNDS = 1  # The recipe's words are asked again at most once when Cutroom could not use some of them.


# The families whose graphics say something about the video (titles, words, cards, icons, B-roll): left out when the
# plan knows neither what is said nor what is shown (the owner's IMG_7188 edit, 17 Nov 2026: with no transcript and
# a text-only model, 16 invented titles - "Time together at home is a blessing" - matched nothing in the video).
BLIND_FAMILIES = ("overlays", "cards", "icons", "broll")


SELF_CHECK_FILE = "self_check.json"  # Beside the edit's plan in its journal folder: the self-check's answers.
DESIGN_FILE = "design.json"  # And the edit design as read (its story style and beats, decision 84).


def _journal_answer(provider, name: str, record) -> None:
    """``record`` as JSON in the edit's Complete Edit journal folder, when ``provider`` writes the job's prompts
    there (edit_journal.RecordingProvider); quiet otherwise - the trace keeps it too."""
    try:
        from edit_journal import RecordingProvider
    except ImportError:
        return
    if not isinstance(provider, RecordingProvider):
        return
    try:
        provider._journal.save_text(provider._job_id, name, json.dumps(record, ensure_ascii=False, indent=1,
                                                                       default=str))
    except (OSError, ValueError, AttributeError):
        pass


def _self_check(provider, base, steps, result, judged, light, check_ctx, compiled, cancel_event, progress,
                trace=None):
    """self_check.review of the draft (its frames, seen by the planning model), its fixes made and the plan checked
    again on a copy; a step it leaves out keeps its place with the reason as its error (never applied). Its whole
    answer and its problems go to the edit's journal (SELF_CHECK_FILE) and the trace (trace.used["self_check"]:
    "What Vidu used" lists each removal with its reason)."""
    import self_check
    said = auto_plan.timeline_transcript(base, max_chars=3000)[0] if hasattr(auto_plan, "timeline_transcript") else ""
    words = str(getattr(getattr(light, "instruction", None), "text", "") or "")
    answers: list = []
    problems = self_check.review(provider, result, steps, said=said, words=words, cancel_event=cancel_event,
                                 progress=progress, answers=answers)
    if answers or problems:
        found = self_check.record(problems, steps)
        if trace is not None:
            trace.used = {**(getattr(trace, "used", None) or {}), "self_check": found}
        _journal_answer(provider, SELF_CHECK_FILE, {"answers": answers, "problems": found})
    if not problems:
        return steps, result, judged
    steps, removed, notes = self_check.apply(steps, problems)
    result, judged = validate_steps(base, steps, light, check_ctx)
    for index in removed:
        steps[index].error = "Left out by Vidu's self-check (it looked at the frames)."
    if removed:
        result, judged = validate_steps(base, [step for step in steps if not step.error], light, check_ctx)
    compiled.notes.extend(notes)
    return steps, result, judged


def _stock_broll(project, design, *, cancel_event=None, progress=None,
                 islamic: bool = False) -> tuple[list, list[str]]:
    """The free stock B-roll for the design's moments (stock_broll.fetch: Pexels / Pixabay video with the owner's
    keys, else Openverse / Wikimedia photos), downloaded into the data folder's stock cache; ([], notes) without a
    design, a moment or a data folder. Never stops the edit (decision 82, 20 Nov 2026)."""
    moments = list(getattr(design, "broll", None) or ())
    if not moments:
        return [], []
    import engines
    data_dir = engines.WINDOW.get("data_dir")
    if data_dir is None:
        return [], ["No B-roll: this run has no data folder for the stock cache."]
    try:
        import stock_broll
        return stock_broll.fetch(moments, data_dir, vertical=project.height > project.width,
                                 cancel_event=cancel_event, progress=progress, islamic=islamic)
    except Exception as error:  # noqa: BLE001 - no B-roll, the edit goes on
        if cancel_event is not None and cancel_event.is_set():
            raise
        return [], [f"No B-roll: the stock search failed ({error})."]


def _engine_title(item: dict) -> str:
    """The engine a made animation used, by its title (Remotion / HyperFrames), for "What Vidu used"."""
    import engines
    return engines.TITLES.get(item.get("engine") or "remotion", "Remotion")


VERSE_KINDS = ("verse", "quran", "ayah", "ayat")
VERSE_MARGIN_MS = 1500   # The verse's line is heard again with this much around it.


def found_verses(project, design, *, cancel_event=None, progress=None) -> tuple[list[dict], list[str]]:
    """(quran.captions tool entries, notes) for the verses the design HEARD (design.sacred) when it gave no
    quran.captions step itself: each verse's line is heard again in Arabic (whisper, the edit's own model) and
    matched to the verified text (quran_asr.match_recitation, with the recitation model when installed); a CERTAIN
    match becomes a quran.captions step - the verified Uthmani words with Kanzul Iman, the range protected, so the
    ordinary captions keep off it. Proof run 2 (2 Dec 2026, IMG_7230): "fa inna ma'al usri yusra" was shown as
    transcript fragments, its last word in one line with his Urdu. Nothing certain: nothing is added (the verse
    stays protected by its line)."""
    verses = [item for item in (getattr(design, "sacred", None) or ())
              if isinstance(item, dict) and str(item.get("kind", "")).casefold() in VERSE_KINDS]
    if not verses or any(step.cmd == "quran.captions" for step in _design_tools(design)):
        return [], []
    import engines
    import transcription
    data_dir = engines.WINDOW.get("data_dir")
    models = (transcription.available_models(data_dir) if data_dir is not None and transcription.has_whisper_filter()
              else [])
    if not models:
        return [], ["No verse captions from the verified text: no Whisper model to hear the verse again."]
    import edit_compile
    import quran_asr
    import quran_captions
    import shorts_finder
    cues = shorts_finder.timeline_cues(project)
    tools, notes = [], []
    for item in verses:
        at = edit_compile.design_time(item, cues)
        line = next(((low, high) for low, high, _text in cues if at is not None and low <= at < high), None)
        clip = next((clip for clip in project.clips if line is not None and not clip.is_group
                     and clip.start_ms <= line[0] < clip.end_ms
                     and getattr(project.source(clip.source_id), "has_audio", False)
                     and project.source(clip.source_id).media_type in ("Video", "Audio")), None)
        if clip is None:
            notes.append(f"The verse at {item.get('at', '?')} was not found on the timeline; its line stays protected.")
            continue
        source = project.source(clip.source_id)
        speed = abs(float(clip.speed or 1.0))
        low = max(clip.in_ms, int(clip.in_ms + (line[0] - clip.start_ms) * speed) - VERSE_MARGIN_MS)
        high = min(int(source.duration_ms or 0) or 10 ** 9,
                   int(clip.in_ms + (line[1] - clip.start_ms) * speed) + VERSE_MARGIN_MS)
        if progress:
            progress(f"Hearing the verse at {item.get('at', '?')} again, to show it from the verified text...")
        try:
            words = transcription.transcribe(source.path, models[0], language="ar", cancel_event=cancel_event,
                                             max_len=1, in_ms=low, duration_ms=high - low)
            heard = [[start + low, end + low, text] for start, end, text in words]
            matches = quran_asr.match_recitation(source.path, heard, data_dir, start_ms=low, end_ms=high,
                                                 cancel_event=cancel_event)
        except Exception as error:  # noqa: BLE001 - the verse stays protected; the edit goes on
            if cancel_event is not None and cancel_event.is_set():
                raise
            notes.append(f"The verse at {item.get('at', '?')} could not be heard again ({str(error)[:120]}).")
            continue
        certain = [match for match in matches if match.certain]
        if not certain:
            notes.append(f"The verse at {item.get('at', '?')} matched no verse with certainty: it is shown as he "
                         "said it, never as a guessed verse.")
            continue
        tools.append({"cmd": "quran.captions",
                      "args": {"clip_id": clip.id, "matches": [quran_captions.match_arguments(m) for m in certain]},
                      "why": "the verse he recites, from the verified text with Kanzul Iman"})
        names = ", ".join(f"{m.sura}:{m.first_verse}" + (f"-{m.last_verse}" if m.last_verse != m.first_verse
                                                          else "") for m in certain)
        # The truth about what the step does: from a plan a verse is protected and marked, never shown by itself
        # (quran_captions: only the owner shows a verse; question 69). Proof run 7 (4 Dec 2026): this note said
        # "is shown" and nothing was on screen while he recited.
        notes.append(f"The verse at {item.get('at', '?')} ({names}) was found in the verified text: it is protected "
                     "and an orange marker \"Possible: ... - check\" is on it. Confirm it in Editing Tools > Quran Verse "
                     "Captions to show it with Kanzul Iman (a plan never shows a verse by itself, question 69).")
    return tools, notes


def _with_design_verses(project, brief, design):
    """``brief`` with the verses the design's own quran.captions steps protect added to its protected ranges (on the
    timeline), so the compiled cuts, zooms and captions keep off them from the start (18 Nov 2026, IMG_7230: two
    punch-in steps were refused whole for a key on the verse the design found)."""
    extra = []
    clips = {clip.id: clip for clip in project.clips}
    for step in _design_tools(design):
        clip = clips.get(step.args.get("clip_id")) if step.cmd == "quran.captions" else None
        if clip is None:
            continue
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        for match in step.args.get("matches") or ():
            try:
                low, high = int(match["start_ms"]), int(match["end_ms"])
            except (KeyError, TypeError, ValueError):
                continue
            start = int(clip.start_ms + (max(low, clip.in_ms) - clip.in_ms) / speed)
            end = int(clip.start_ms + (min(high, clip.in_ms + clip.duration_ms * speed) - clip.in_ms) / speed)
            if end > start:
                extra.append((start, end, "a Quran verse (the design found it)"))
    if getattr(design, "sacred", None):  # Every verse, hadith or dua Claude heard: its line is protected too.
        import shorts_finder
        import stock_broll
        cues = shorts_finder.timeline_cues(project)
        for item in design.sacred:
            at = stock_broll.clock_ms(item.get("at"))
            line = next(((low, high) for low, high, _text in cues if at is not None and low <= at < high), None)
            if line is not None:
                extra.append((int(line[0]), int(line[1]), f"a {item.get('kind', 'verse')} (the design heard it)"))
    if not extra:
        return brief
    return replace(brief, protected=sorted(set(brief.protected) | set(extra)))


SAMPLE_CLIP_IDS = ("@v1a", "@v1", "@clip", "@talk")  # The catalog's example ids a model may copy.


def _real_clip_ids(steps: list, project) -> list:
    """The design's tool steps with the catalog's example clip ids (``@v1a``...) as the talk's own clip - the first
    clip of the first video track (18 Nov 2026, IMG_7233: broll.propose with "@v1a" failed, no B-roll)."""
    tracks = [track.id for track in project.tracks if getattr(track, "kind", "") == "Video"]
    main = sorted((clip for clip in project.clips if tracks and clip.track_id == tracks[0]
                   and not getattr(clip, "is_group", False)), key=lambda clip: clip.start_ms)
    if not main:
        return steps
    for step in steps:
        step.args = auto_plan._resolve(step.args, {name[1:]: main[0].id for name in SAMPLE_CLIP_IDS})
    return steps


def _blurs_background(design) -> bool:
    """Whether the design's tool steps change the background around a subject (mask.object with "subject")."""
    import edit_design
    return any(step.cmd == "mask.object" and step.args.get("effect") == "subject"
               for step in edit_design.tool_steps(design))


def _person_masks(steps: list, record) -> list:
    """The background blur, dim or removal around the speaker on the person mask (clip.isolate_subject with the
    speaker's mask record), never on a clicked object mask (mask.object "subject": GrabCut from one point). 18 Nov
    2026: that mask lost the speaker at 20 s of IMG_7232 - his face blurred to the end - and covered only his face
    in IMG_7230; the person mask of the same edits held him in every frame. Without a record it stays as it is."""
    if not (isinstance(record, dict) and record.get("key")):
        return steps
    for step in steps:
        if step.cmd == "mask.object" and step.args.get("effect") == "subject" and step.args.get("clip_id"):
            step.cmd = "clip.isolate_subject"
            step.args = {"clip_id": step.args["clip_id"], "record": dict(record)}
            step.reason = " ".join(part for part in (step.reason, "Cutroom: on the speaker's person mask.") if part)
    return steps


def _islamic_switch(project, brief, goal: str) -> tuple[list[str], Step | None]:
    """(notes, the project.islamic_video "on" step or None): when the owner left "Islamic video" automatic and a
    Quran verse, hadith or dua was found (the brief's protected ranges: the Video Map's recitation and quotations,
    the design's verses and what Claude heard), the switch goes on BEFORE the plan is made - so music, sound effects
    and transitions follow the Islamic rules - and the notes say so (the owner, 20 Nov 2026: "switch it on by
    itself ... and tell me"). His own "off" stays."""
    mode = str(getattr(project, "islamic_video", "") or "")
    found = sorted((int(low), str(what)) for low, _high, what, *_rest in brief.protected)
    if not found or mode == "on":
        return [], None
    at, what = found[0]
    when = _clock_s(at)
    if mode == "off":
        return [f"You set \"Islamic video\" off, so it stays off, although {what} was found at {when}."], None
    note = (f"\"Islamic video\" switched on: {what} at {when}"
            + (f" and {len(found) - 1} more" if len(found) > 1 else "")
            + ". No music (nasheeds only), no sound effects, nothing over those words. If this is not an Islamic "
            "video, switch it off (Project > Islamic Video) and edit again.")
    return [note], Step("project.islamic_video", {"mode": "on"}, "The video holds a Quran verse, hadith or dua.", 0.9)


def _design_tools(design) -> list:
    """The design's tool steps, fresh (no error from an earlier check); a background change around the speaker on
    his person mask (_person_masks)."""
    if design is None:
        return []
    import edit_design
    return _person_masks(edit_design.tool_steps(design), getattr(design, "behind", None))


FRAME_FIRST = ("sequence.settings",)  # Compiled steps that go before the design's tools (the frame they are placed in).


def _with_tools(compiled, designed) -> list:
    """The design's tool steps first (they work on the clips as they are: colour, framing, sound, B-roll), then the
    compiled steps - except the compiler's new frame (a smaller vertical video made 1080x1920), which comes before
    them, so the tools place their things on the frame the video will have. The compiled groups (indexes) are moved
    past the tools."""
    for step in designed:
        step.error = ""
    own = list(compiled.steps)
    lead = 0
    while lead < len(own) and own[lead].cmd in FRAME_FIRST:
        lead += 1
    if not hasattr(compiled, "_groups"):
        compiled._groups = [list(group) for group in compiled.groups]
    compiled.groups = [[index + len(designed) if index >= lead else index for index in group]
                       for group in compiled._groups]
    return own[:lead] + list(designed) + own[lead:]


def _memory_text(memories) -> str:
    """The owner's memories and guidelines in plain words for a prompt ("" without any)."""
    from vidu_memory import prompt_text
    return prompt_text(list(memories or []))


def designs(provider) -> bool:
    """Whether the planning model designs the whole edit first (edit_design): every AI Vidu plans with - Qwen too
    (the owner, 17 Nov 2026: "Vidu always takes help from the AI to do accurate things"; the style's fixed rhythm of
    generic word pops and icons made his edit "garbage")."""
    from ai_providers import PROVIDERS
    return provider is not None and getattr(provider, "id", "") in PROVIDERS


def makes_animations(provider, project, goal: str = "") -> bool:
    """Whether the design may ask for NEW animations (animation_maker): Claude (CLI) plans (the owner's
    subscription, decision 79), the video is not an Islamic one, and Remotion's vidu-made project or HyperFrames is installed."""
    if getattr(provider, "id", "") != "claude_cli":
        return False
    import nasheeds
    if nasheeds.is_islamic(project, goal):
        return False
    import animation_maker
    import engines
    import hyperframes_maker
    for maker in (animation_maker, hyperframes_maker):  # Remotion's vidu-made or HyperFrames (decision 83).
        try:
            maker.default_folder(engines.WINDOW["data_dir"])
            return True
        except animation_maker.MakerError:
            continue
    return False


def _make_animations(design, provider, project, *, cancel_event=None, progress=None) -> None:
    """Build the design's new animations (at most edit_design.MAX_MADE), one at a time, each with the engine the
    design chose (its "engine"): "hyperframes" = an HTML page (hyperframes_maker; decision 83: "Connect HyperFrames
    now"), "remotion" = a Remotion component (animation_maker); none, or one that is not installed: Remotion, else
    HyperFrames. A HyperFrames page made before for the same moment is used again without asking Claude
    (hyperframes_maker.reuse). Each that is made gets "made" (its engine.render_layer composition; a HyperFrames one
    names its engine first, engines.split_engine), "engine" and "props"; one that fails is left out with a note (the
    edit goes on)."""
    import animation_maker
    import edit_design
    import engines
    import hyperframes_maker
    from preset_registry import sacred
    wanted = [item for item in design.animations if item.get("make") and not item.get("piece")
              and not sacred(item.get("words", ""))][:edit_design.MAX_MADE]
    makers = {"remotion": animation_maker, "hyperframes": hyperframes_maker}
    folders = {}
    for engine, maker in makers.items():
        try:
            folders[engine] = maker.default_folder(engines.WINDOW["data_dir"])
        except animation_maker.MakerError:
            continue
    if not folders:
        return
    accent = animation_maker.ACCENT
    if getattr(design, "motion_look", ""):  # In the colours of the edit's motion look, like the ready pieces.
        import remotion_pieces
        accent = remotion_pieces.look_colours("", design.motion_look).get("accent", accent)
    for number, item in enumerate(wanted, 1):
        engine = item.get("engine") or "remotion"
        if engine not in folders:
            engine = next(name for name in makers if name in folders)
        if engine == "hyperframes":
            again = hyperframes_maker.reuse(item["make"], item.get("words", ""), folders[engine])
            if again is not None:
                item["made"], item["engine"], item["props"] = again["engine_name"], engine, dict(again["props"])
                if progress:
                    progress(f"New animation {number} of {len(wanted)}: the HyperFrames page {again['composition']} "
                             "made before fits, so it is used again.")
                continue
        if progress:
            progress(f"Claude is making new animation {number} of {len(wanted)} ({engines.TITLES[engine]}): "
                     f"{item['make'][:90]}...")
        try:
            made = makers[engine].make(item["make"], item.get("words", ""), provider=provider, accent=accent,
                                       width=project.width, height=project.height, fps=project.fps or 30,
                                       folder=folders[engine], cancel_event=cancel_event,
                                       progress=(lambda _share, words: progress(words)) if progress else None)
        except Exception as error:  # noqa: BLE001 - one new animation left out, never the whole edit
            if cancel_event is not None and cancel_event.is_set():
                raise
            if progress:
                progress(f"New animation {number} was left out: {error}")
            continue
        item["made"], item["engine"], item["props"] = made["engine_name"], engine, dict(made.get("props") or {})


def speaker_mask(project, *, cancel_event=None, progress=None) -> dict | None:
    """The person mask record of the speaker's clip (the longest video clip with a transcript, its whole source),
    made once and kept in the masks folder; None without the person model or the OpenCV add-on, or when it fails.
    The project is not changed: the pieces' steps carry the record (engine.render_layer behind_speaker)."""
    import engines
    import subject_isolation
    data_dir = engines.WINDOW["data_dir"]
    if data_dir is None or not subject_isolation.available():
        return None
    talking = [clip for clip in project.clips if not clip.is_group and project.source(clip.source_id).transcript
               and project.source(clip.source_id).media_type == "Video"]
    if not talking:
        return None
    source = project.source(max(talking, key=lambda clip: clip.duration_ms).source_id)
    model = subject_isolation.model_for(data_dir, source.width, source.height)
    if model is None:
        return None
    if progress:
        progress("Finding the speaker in every frame, so the pieces can sit behind his head...")
    try:
        rate = subject_isolation.analysis_rate(project.fps, 1.0)
        record = subject_isolation.mask_record(source.path, in_ms=0, duration_ms=int(source.duration_ms), rate=rate,
                                               model=model, stride=2)
        subject_isolation.segment_clip(source.path, record, model=model, stride=2, cancel_event=cancel_event)
    except Exception:  # noqa: BLE001 - the pieces then stay in front
        if cancel_event is not None and cancel_event.is_set():
            raise
        import logging
        logging.getLogger(__name__).warning("The speaker's person mask could not be made.", exc_info=True)
        return None
    return record


def strong(provider) -> bool:
    """A model that also reads every tool and names tool steps (Claude (CLI), or any model off this PC); the small
    model on this PC gets the short design request (its context holds about 32 000 tokens)."""
    from ai_providers import PROVIDERS
    provider_id = getattr(provider, "id", "")
    return provider_id in PROVIDERS and PROVIDERS[provider_id].leaves_pc


def _blind_note(brief, pictures) -> str:
    """The note when the plan is blind (no moment has spoken words and no picture was looked at), else ""."""
    if pictures or any(getattr(moment, "text", "") for moment in getattr(brief, "moments", ())):
        return ""
    return ("No words were heard and no picture was looked at, so no titles, words, cards or icons were added (they "
            "would be guesses). Transcribe the video, or choose an AI that sees pictures, for graphics.")


def _recipe_pictures(project, provider, ctx: Context, cancel_event=None, progress=None,
                     **frame_options) -> tuple[list, str]:
    """([(timeline ms, frame path)], why there are none) for the recipe's request: frames only when the window
    allowed them (ctx.frames_allowed: the video's mode and the frames notice), the model can see and this run has a
    vision store."""
    import polish_recipe
    if not ctx.frames_allowed:
        return [], "pictures do not go to this model for this video"
    if not polish_recipe.can_see(provider):
        return [], "this model reads text only"
    if ctx.vision_store is None:
        return [], "this run has no picture analysis"
    if progress:
        progress("Looking at frames of the video...")
    try:
        return polish_recipe.sample_frames(project, ctx.vision_store, cancel_event, **frame_options), ""
    except Exception as error:  # noqa: BLE001 - the words are asked without pictures
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        return [], f"its frames could not be read: {error}"


def recipe_run(provider, project, ctx: Context, *, limits: Limits | None = None, progress=None, cancel_event=None,
               resume_event=None, sequence: str = "", clock=time.monotonic) -> tuple[Plan, Trace]:
    """Polish on a video with little or no talk (ctx.recipe; polish_recipe): the model sees a few frames (when it can
    and may: _recipe_pictures) and answers only the words, in the video's title languages, and the layouts; Cutroom
    builds the motion graphics itself (polish_recipe.build_steps: placed off the faces vision finds, timed to fill the
    video), then checks them as run() does (validate_steps, look, Cutroom's own fixes). Words Cutroom cannot use (Quran
    text, a religious claim, the wrong script) are asked again once (RECIPE_ROUNDS); the rest is left out."""
    import polish_recipe
    from vidu_memory import prompt_text as memory_text
    goal = polish_recipe.GOAL
    limits = limits or limits_for(getattr(provider, "id", ""))
    trace = Trace(f"run-{uuid.uuid4().hex[:10]}", goal, getattr(provider, "id", ""), getattr(provider, "model", ""),
                  getattr(project, "name", ""), sequence or getattr(project, "sequence_name", ""),
                  time.strftime("%Y-%m-%d %H:%M:%S"), limits=asdict(limits))
    trace._t0 = clock()
    paused = [0.0]
    _wait(resume_event, cancel_event, paused)
    started = clock()
    pictures, why_not = _recipe_pictures(project, provider, ctx, cancel_event, progress)
    try:
        faces = polish_recipe.face_map(project, ctx.vision_store, cancel_event)
    except Exception as error:  # noqa: BLE001 - without faces the layouts keep their usual places
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        faces = {}
    seen_words = (f"The model saw {len(pictures)} frames of the video." if pictures
                  else f"The model did not see the pictures: {why_not}.")
    trace.add("observe", "Looked at the video before the plan", started, clock,
              inputs={"pictures": [str(path) for _at, path in pictures], "frames_allowed": ctx.frames_allowed,
                      "face_times": len(faces)},
              observations=[seen_words, f"Faces found at {sum(1 for boxes in faces.values() if boxes)} of "
                                        f"{len(faces)} times looked at."])
    languages = polish_recipe.languages_of(ctx.languages)
    count = polish_recipe.item_count(project.duration_ms)
    extra = "\n\n".join(part for part in (memory_text(ctx.memories), ctx.extra) if part)
    base = polish_recipe.request_text(project, languages, count, pictures=pictures, why_not=why_not, extra=extra)
    schema = polish_recipe.answer_schema(languages, short_text=auto_plan.short_answers(provider))
    images = [path for _at, path in pictures]
    request, rounds, tokens = base, 0, 0
    while True:
        _wait(resume_event, cancel_event, paused)
        started = clock()
        if progress:
            progress("Asking the model for the words..." if rounds == 0
                     else "Asking again for words Cutroom can use...")
        answer = auto_plan.ask(provider, polish_recipe.SYSTEM, request, schema, progress=progress,
                               cancel_event=cancel_event, what="the words", images=images)
        used = _usage(provider, polish_recipe.SYSTEM, request, answer)
        tokens += used
        recipe, refused = polish_recipe.read_answer(answer, languages, count)
        trace.add("plan" if rounds == 0 else "fix", "The model's words and layouts" if rounds == 0 else
                  f"The words asked again, round {rounds}", started, clock,
                  inputs={"goal": goal, "prompt_characters": len(request), "pictures": len(images),
                          "languages": languages, "round": rounds},
                  decisions=[part for part in (recipe.summary, f"Seen: {recipe.seen}" if recipe.seen else "") if part]
                  + [f"{item.layout}: {' / '.join(item.texts.values())}" for item in recipe.items]
                  + [f"Sparkles: {'yes' if recipe.particles else 'no'}; slow zoom: {'yes' if recipe.zoom else 'no'}"],
                  observations=[f"Not used: {problem}" for problem in refused], tokens=used)
        if not refused or rounds >= min(RECIPE_ROUNDS, limits.fix_rounds):
            break
        rounds += 1
        request = polish_recipe.retry_text(base, answer, refused)
    _wait(resume_event, cancel_event, paused)
    started = clock()
    steps = polish_recipe.build_steps(project, recipe, faces=faces)
    check_ctx = _check_context(project, ctx, goal)
    result, judged = validate_steps(project, steps, ctx, check_ctx)
    trace.add("act", "Cutroom built the motion graphics and checked every step on a copy of the project", started,
              clock, commands=[{"step": index + 1, "cmd": step.cmd, "ok": not step.error, "error": step.error,
                                "reason": step.reason} for index, step in enumerate(steps)],
              rules=sorted({rule_id for ids in judged.values() for rule_id in ids}))
    _wait(resume_event, cancel_event, paused)
    started = clock()
    problems, seen_ctx = look(project, result, ctx, check_ctx, changed_ranges(project, result),
                              cancel_event=cancel_event)
    trace.add("observe", "Checked the finished draft against every rule", started, clock,
              inputs=_seen_summary(seen_ctx, problems),
              observations=[f"{finding.text}" for finding in problems[:30]] + seen_ctx["notes"],
              rules=sorted({finding.rule_id for finding in problems}))
    notes = [seen_words]
    if refused:
        notes.append("Words Cutroom could not use were left out: " + "; ".join(refused[:3])
                     + (f" (and {len(refused) - 3} more)." if len(refused) > 3 else "."))
    plan = _hand_over(project, provider, goal, recipe.summary, steps, notes, result=result, problems=problems,
                      seen_ctx=seen_ctx, ctx=ctx, limits=limits, trace=trace, rounds=rounds, tokens=tokens,
                      outcome="ready", paused=paused, clock=clock, resume_event=resume_event,
                      cancel_event=cancel_event)
    return plan, trace


def _cut_handle(rules) -> int:
    """The cut rule's handle beside a word (rules_engine "cut_inside_word", 150 ms unless the owner changed it)."""
    for rule in rules or ():
        action = getattr(rule, "action", {}) or {}
        if getattr(rule, "active", True) and action.get("check") == "cut_inside_word":
            try:
                return int(action.get("handle_ms", 150))
            except (TypeError, ValueError):
                break
    return 150


def _caption_cps(rules) -> float:
    """The characters a second the compiled captions aim at: a little under the owner's own reading-speed limit
    (rules_engine.reading_limit, e.g. his 15), else 0 (the compiler's MAX_CAPTION_CPS, under every script's
    built-in limit). 18 Nov 2026: captions made at 16-17 against his 15 lost every caption of three edits."""
    import edit_compile
    for rule in rules or ():
        action = getattr(rule, "action", {}) or {}
        if getattr(rule, "active", True) and action.get("check") == "caption_reading_speed":
            limit = rules_engine.reading_limit(rule)
            if limit:
                return max(1.0, min(edit_compile.MAX_CAPTION_CPS, limit - 0.3))
    return 0.0


def _refused_ranges(base, steps: list, ctx: Context, check_ctx: dict) -> list[tuple[int, int]]:
    """The ranges (original timeline ms) of the first refused timeline.extract_many among ``steps`` that the rules
    refuse each on its own - tried alone on a copy after the cut steps before it that passed (only the cuts: a cut's
    rules look at the timeline and the words, not at the graphics). When every range passes alone (they fail only
    together), all of them. The other ranges of the step were fine."""
    import edit_compile
    passed, removed = [], []
    for step in steps:
        if step.cmd != "timeline.extract_many":
            continue
        ranges = [(int(item[0]), int(item[1])) for item in step.args.get("ranges") or ()]
        originals = [(edit_compile.unmap(start, removed), edit_compile.unmap(end, removed)) for start, end in ranges]
        if not step.error:
            passed.append(step)
            removed = edit_compile._merge(list(removed) + originals)
            continue
        bad = []
        for original, item in zip(originals, ranges):
            trial = [replace(earlier, error="") for earlier in passed]
            trial.append(Step("timeline.extract_many", {"ranges": [list(item)]}, "One range of a refused cut.", 0.7))
            validate_steps(base, trial, ctx, check_ctx)
            if trial[-1].error:
                bad.append(original)
        return bad or originals
    return []


def _video_map(project, ctx: Context, instruction, cancel_event=None):
    """Helper EYES's Video Map of the main picture clip's media (video_map.build, cached by the media's key), or None
    without a vision store, with no picture, or when the map cannot be made (the brief then measures by itself)."""
    if ctx.vision_store is None:
        return None
    import polish_recipe
    clips = polish_recipe.picture_clips(project)
    if not clips:
        return None
    main = max(clips, key=lambda clip: clip.duration_ms)
    try:
        import video_map
        source = project.source(main.source_id)
        return video_map.build(source.path, store=ctx.vision_store, instruction=getattr(instruction, "text", ""),
                               cues=list(source.transcript or ()), words=list(source.transcript_words or ()),
                               protected=list(source.protected_ranges or ()), cancel=cancel_event)
    except Exception as error:  # noqa: BLE001 - the brief measures by itself
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        return None


def prefetch_assets(asset_ids, *, cancel_event=None, progress=None) -> list[str]:
    """Fetch the motion assets a plan may use into this PC's asset cache (motion_assets.data_dir(): the window's or
    a run's data folder; nothing without one), so compiling, checking and applying read them from disk. Returns
    the ids now installed; a fetch that fails leaves that asset out (Cutroom's own icon is drawn instead)."""
    try:
        import motion_assets
        folder = motion_assets.data_dir()
        if folder is None or not asset_ids:
            return []
        library = motion_assets.MotionAssets(folder)
        missing = [asset for asset in asset_ids if asset not in library.installed()]
        if missing:
            if progress:
                progress(f"Getting {len(missing)} ready-made motion asset(s) (once)...")
            library.fetch_many(missing, cancel=cancel_event)
        return [asset for asset in asset_ids if asset in library.installed()]
    except Exception as error:  # noqa: BLE001 - no assets: Cutroom's own graphics are used
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        return []


def _sample_grid() -> int:
    """The Video Map's sample step (video_map.SAMPLE_MS), 0 without that module."""
    try:
        import video_map
        return int(video_map.SAMPLE_MS)
    except (ImportError, AttributeError):
        return 0


def _sample_height() -> int:
    """The height of the cached samples (vision.FRAME_HEIGHT, 360 px)."""
    import vision
    return int(vision.FRAME_HEIGHT)


def _knowledge_text(instruction, brief) -> str:
    """Helper KNOW's cards and meanings for the words' intents (brain_knowledge.cards_prompt / concepts_prompt)."""
    intents = list(getattr(instruction, "intents", None) or [])
    if not intents:
        return ""
    try:
        import brain_knowledge
        cards = brain_knowledge.cards_prompt(intents, brief.kind, budget_chars=1800, platform=brief.platform,
                                             avoid=list(getattr(instruction, "avoid", None) or []))
        concepts = brain_knowledge.concepts_prompt(intents, budget_chars=600)
    except Exception as quiet_error:  # noqa: BLE001 - the questions stand without the cards
        logging.getLogger("cutroom").info('The knowledge cards were left out of the questions: %s', quiet_error)
        return ""
    return "\n\n".join(part for part in (concepts, cards) if part)


def _playbook_for(style: str, instruction, ctx: Context):
    """The playbook: the owner's taught style when the words name one (style_teacher.TaughtStyles in
    ctx.styles_dir), else the shipped one for ``style``."""
    import edit_compile
    taught = str(getattr(instruction, "taught", "") or "")
    if taught and ctx.styles_dir:
        try:
            import style_teacher
            return style_teacher.TaughtStyles(ctx.styles_dir).playbook(taught)
        except Exception as quiet_error:  # noqa: BLE001 - the shipped style instead
            logging.getLogger("cutroom").warning(
                'Your taught style %r could not be loaded; the shipped style is used: %s', taught, quiet_error)
            pass
    return edit_compile.load_playbook(style)


def playbook_run(provider, project, goal: str, ctx: Context, *, limits: Limits | None = None, progress=None,
                 cancel_event=None, resume_event=None, sequence: str = "", clock=time.monotonic) -> tuple[Plan, Trace]:
    """Complete Edit through the edit brain (_playbook_body). Every model request of the edit is measured (the
    owner's decision 83: purpose, model, tokens, cached tokens, time - trace.usage; the trace's tokens are their
    sum), and the contact sheets of the whole video live in a folder of the run, removed at its end."""
    import shutil
    import tempfile
    from ai_providers import UsageMeter, metering
    meter = UsageMeter()
    folder = tempfile.mkdtemp(prefix="cutroom-sheets-")
    try:
        with metering(meter):
            plan, trace = _playbook_body(provider, project, goal, ctx, limits=limits, progress=progress,
                                         cancel_event=cancel_event, resume_event=resume_event, sequence=sequence,
                                         clock=clock, sheets_dir=folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    trace.usage = list(meter.records)
    totals = meter.totals()
    if totals["requests"]:
        trace.tokens = max(int(trace.tokens or 0), totals["input"] + totals["output"])
    return plan, trace


SHEETS_NOTE = ("(The pictures are contact sheets of the whole video: small frames in time order, each labelled with "
               "its number and time m:ss.s.)")


def _whole_video(project, ctx: Context, vmap, folder, cancel_event=None, progress=None) -> list[str]:
    """Contact sheets of the WHOLE video for the design (the owner, 20 Nov 2026, decision 83: Claude designed from 4
    frames): a frame every 2.5 s and one in every shot (polish_recipe.whole_video_frames, read from the Video Map's
    samples), each tile labelled with its time, on one or two pictures in ``folder``. [] when they cannot be made
    (the single frames are sent then)."""
    import polish_recipe
    if ctx.vision_store is None or not folder:
        return []
    if progress:
        progress("Making contact sheets of the whole video, so the AI sees all of it before it designs...")
    try:
        frames = polish_recipe.whole_video_frames(project, ctx.vision_store, cancel_event,
                                                  shots=_timeline_shots(project, vmap), height=_sample_height(),
                                                  snap_ms=_sample_grid())
        if not frames:
            return []
        return [str(path) for path in polish_recipe.contact_sheets(frames, folder,
                                                                   upright=project.height > project.width)]
    except Exception as error:  # noqa: BLE001 - the single frames are sent instead
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        logging.getLogger("cutroom").info("The contact sheets of the video could not be made: %s", error)
        return []


def _timeline_shots(project, vmap) -> list[tuple[int, int]]:
    """The Video Map's shots (source ms of the main picture clip) as timeline (start, end) ms; [] without them."""
    shots = vmap.get("shots") if isinstance(vmap, dict) else None
    if not shots:
        return []
    import polish_recipe
    clips = polish_recipe.picture_clips(project)
    if not clips:
        return []
    main = max(clips, key=lambda clip: clip.duration_ms)
    speed = abs(float(getattr(main, "speed", 1.0) or 1.0))
    found = []
    for shot in shots:
        try:
            low, high = int(shot["start_ms"]), int(shot["end_ms"])
        except (KeyError, TypeError, ValueError):
            continue
        low, high = max(low, int(main.in_ms)), min(high, int(main.in_ms + main.duration_ms * speed))
        if high > low:
            found.append((int(main.start_ms + (low - main.in_ms) / speed),
                          int(main.start_ms + (high - main.in_ms) / speed)))
    return found


def _used_record(provider, design, stock, pictures, images, sheets: bool, instruction) -> dict:
    """What the edit used before its steps (for "What Vidu used", review_loop.used_lines): the model that designed,
    what it saw, the caption style, the animation look and pieces, the new animations, the stock B-roll with its
    credits, the speaker's person mask."""
    used = {"model": f"{getattr(provider, 'id', '') or 'no AI'} {getattr(provider, 'model', '') or ''}".strip(),
            "saw": (f"{len(images)} contact sheet(s) of the whole video" if sheets and images
                    else f"{len(images)} frame(s)" if images else "no pictures"),
            "style": str(getattr(instruction, "style", "") or "")}
    if design is not None:
        used.update(caption_style=design.caption_style, motion_look=design.motion_look,
                    pieces=[item["piece"] for item in design.animations if item.get("piece")],
                    made=[f"{_engine_title(item)}: {item.get('make', '')[:80]}"
                                    for item in design.animations if item.get("made")],
                    person_mask=bool(design.behind), voice_clean=bool(design.voice_clean),
                    sacred=len(design.sacred or ()))
    used["broll"] = [{"query": str(item.get("query", "")), "credit": str(item.get("credit", "")),
                      "licence": str(item.get("licence", ""))} for item in stock or () if isinstance(item, dict)]
    used["pictures"] = len(pictures or ())
    return used


STORY_DROPPED = "left out: the story animation covers this moment"
BEAT_MATCH = 0.6  # A story beat goes where a run of words shares at least this much of its words (story_beats).
STORY_CAPTIONS = "left out: the story's style shows the words itself"
STORY_COVERS = ("title.behind_speaker", "title.behind_subject")  # Under the story's track they would not show.


def story_menu(provider, project=None, *, talk: bool = True) -> tuple[str, list]:
    """The Style Library's menu for the design (edit_design.story_menu), when Claude (CLI) plans and the story
    renderer is here (decision 84); ("", []) otherwise. With ``project``: only the styles of its shape (tall or
    wide), so a Short never gets a wide page. ``talk`` False (a video with no talk): no menu - the pictures are the
    content and the design's own title, labels and B-roll tell the viewer what is seen (proof run 7, 4 Dec 2026,
    IMG_0012: a story drawn over the whole classroom pan shrank the footage to a small card for half the video,
    named it "A Family Moment" and left out the design's title "Reading Time" and its labels)."""
    if getattr(provider, "id", "") != "claude_cli" or not talk:
        return "", []
    try:
        import story_render  # noqa: F401 - the renderer must be here to make a story
    except ImportError:
        return "", []
    import edit_design
    tall = None if project is None else int(project.height) > int(project.width)
    return edit_design.story_menu(tall=tall)


def _story_card(style_id: str):
    import style_library
    return style_library.find_style(style_id)  # By its folder name ("48-punch-captions"), id or name


def story_beats(beats, words, removed=(), cold_ms: int = 0) -> list:
    """The design's beats (seconds on the video before the cut) on the EDITED timeline: where their words are said
    there (story_maker words: the run of as many words that shares the most of them, at least BEAT_MATCH - the
    design may spell a word another way than the transcript, IMG_7232: "روبوٹس" / "بورٹس"), else their times
    moved through the cut (edit_compile.remap)."""
    from collections import Counter
    import edit_compile
    import story_maker
    from motion_templates import _spoken
    heard = [(start, end, _spoken(text)) for start, end, text in words]
    found = []
    for beat in beats or ():
        wanted = [_spoken(part) for part in str(beat.get("words") or "").split() if _spoken(part)]
        start = end = None
        best = (0.0, 0.0)
        for index in range(max(0, len(heard) - len(wanted) + 1)) if wanted else ():
            window = [item[2] for item in heard[index:index + len(wanted)]]
            shared = sum((Counter(window) & Counter(wanted)).values()) / len(wanted)
            in_place = sum(1 for one, other in zip(window, wanted) if one == other) / len(wanted)
            if (shared, in_place) > best and shared >= BEAT_MATCH:  # The same words, then the same order
                best, start, end = (shared, in_place), heard[index][0], heard[index + len(wanted) - 1][1] + 0.3
        if start is None:
            start = edit_compile.remap(int(beat["start"] * 1000), removed, cold_ms) / 1000
            end = edit_compile.remap(int(beat["end"] * 1000), removed, cold_ms) / 1000
        if end - start >= story_maker.MIN_SPAN_S:
            found.append(story_maker.Beat(round(start, 2), round(end, 2), str(beat.get("words") or ""),
                                          str(beat.get("what") or "")))
    return found


def frames_a_second(project) -> float:
    """The sequence's rate as a number for the story and animation makers. A phone's rate is an exact ratio
    ("60000/1001", "30000/1001"): float() of that text failed, so on 1 Dec 2026 his 59.94 fps video got no story
    and no new animation ("could not convert string to float"). 30 only when the project has no valid rate."""
    try:
        return float(project.frame_rate)
    except (AttributeError, TypeError, ValueError):
        return 30.0


class _stopped_after:
    """``with _stopped_after(footage):`` - a background footage render (story_maker.LaterFootage) is ended when the
    story stops early (Claude failed, Cancel); after a finished story it has ended already."""

    def __init__(self, footage):
        self.footage = footage

    def __enter__(self):
        return self.footage

    def __exit__(self, *_exc) -> bool:
        self.footage.stop()
        return False


def _story_folder() -> Path:
    """Where the story's page and renders are kept (they stay on the timeline): the window's render folder, else
    Cutroom's data folder, else a temporary folder."""
    import tempfile
    import engines
    base = engines.WINDOW.get("folder") or engines.WINDOW.get("data_dir")
    root = Path(base) / "stories" if base else Path(tempfile.gettempdir()) / "cutroom-stories"
    folder = root / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def make_story(provider, result, design, compiled, brief, instruction, faces, *, islamic: bool, cancel_event=None,
               progress=None, **options):
    """story_maker.make_story for the edit's draft ``result`` (the cut and the captions done): its words with their
    new times, its length and size, the face map and the protected parts on its timeline, the design's beats.
    ``options``: "card" (the style, else the design's) and story_maker.make_story's storyboard / images /
    on_storyboard (the Style Library panel; the design's "storyboard" is the owner's choice there)."""
    import edit_compile
    import polish_recipe
    import story_maker
    from broll import protected_spans
    import story_render
    card = options.pop("card", None) or _story_card(design.story["style"])
    options.setdefault("storyboard", bool(design.story.get("storyboard")))
    if card is None:
        raise story_maker.StoryError(f"The style {design.story['style']} is not in the Style Library folder.")
    cannot = story_render.missing()  # Before any Claude request: a page nobody can draw is 15 minutes lost.
    if cannot:
        raise story_maker.StoryError(cannot)
    words = story_maker.timeline_words(result)
    cold = compiled.cold_open
    cold_ms = (cold[2] - cold[1]) if cold else 0
    beats = story_beats(design.story.get("beats"), words, compiled.removed, cold_ms)
    protected = [(low / 1000, high / 1000) for low, high in protected_spans(result)]
    protected += [(edit_compile.remap(int(low), compiled.removed, cold_ms) / 1000,
                   edit_compile.remap(int(high), compiled.removed, cold_ms) / 1000)
                  for low, high, *_rest in getattr(brief, "protected", None) or ()]
    removed = list(compiled.removed)
    shown_faces = [(edit_compile.remap(int(at), removed, cold_ms) / 1000, boxes[0])
                   for at, boxes in sorted((faces or {}).items()) if boxes
                   and not any(low <= at < high for low, high in removed)]
    urdu = any(polish_recipe._ARABIC_SCRIPT.search(str(text)) for _start, _end, text in words)
    folder = _story_folder()
    if progress:
        progress("Making the edited video ready for the animation (while Claude writes it)...")
    # In the background while Claude writes the page: the page needs the file only once it is written.
    footage = story_maker.LaterFootage(result, folder / "footage.mp4", cancel=cancel_event)
    from ai_providers import purpose
    with purpose("the story animation"), _stopped_after(footage):  # The chosen model (Opus) writes the page.
        return story_maker.make_story(card, words, duration=int(result.duration_ms) / 1000, provider=provider,
                                      out_dir=folder, width=int(result.width), height=int(result.height),
                                      fps=frames_a_second(result), language="ur" if urdu else "en",
                                      faces=shown_faces, protected=protected, islamic=islamic,
                                      brief=str(getattr(instruction, "text", "") or ""), beats=beats,
                                      footage=footage, kind=str(getattr(brief, "kind", "") or ""),
                                      idea=story_idea(design), progress=progress, cancel_event=cancel_event,
                                      **options)


IDEA_CHARS = 900  # The design's plan given to the story page (its first part: what is seen and the plan's look).


def story_idea(design) -> str:
    """The design's title and plan for the story request (story_maker.content_text ``idea``): the story is built
    around what the editor saw and planned, never a guess from the video's kind."""
    title = " ".join(str(getattr(design, "title", "") or "").split())
    plan = " ".join(str(getattr(design, "explain", "") or "").split())[:IDEA_CHARS]
    return " ".join(([f'Its title: "{title}".'] if title else []) + ([plan] if plan else []))


def story_steps(steps: list, story, *, islamic: bool) -> list:
    """The plan with the story: the ready pieces under its clips left out (their place kept, with the reason as
    their error), Cutroom's captions left out when the style is a caption style, story.apply last."""
    import edit_compile
    import self_check
    covered = [(item["start_ms"], item["end_ms"]) for item in story.clips]
    for step in steps:
        if step.error:
            continue
        if step.cmd in STORY_COVERS or (step.cmd in self_check.GRAPHIC_COMMANDS
                                        and step.cmd != "captions.insert_template"):
            span = edit_compile._span(step)
            if span is not None and any(low < span[1] and span[0] < high for low, high in covered):
                step.error = STORY_DROPPED
        elif story.captions_off and step.cmd.startswith("captions."):
            step.error = STORY_CAPTIONS
    return steps + [Step("story.apply", story.args(islamic=islamic),
                         f"The story animation in the style {story.style_name}.", 0.85)]


def _with_story(provider, base, steps, result, judged, light, check_ctx, design, compiled, brief, instruction,
                faces, *, islamic: bool, cancel_event=None, progress=None):
    """(steps, result, judged, the story's record for "What Vidu used"): the story made and placed, or - when it
    fails - the plan as it was with a plain note (the ready pieces stay; never a silent skip)."""
    try:
        story = make_story(provider, result, design, compiled, brief, instruction, faces, islamic=islamic,
                           cancel_event=cancel_event, progress=progress)
    except Exception as error:  # noqa: BLE001 - the ready pieces stay; the owner is told why
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        if isinstance(error, InterruptedError):
            raise Stopped() from error
        why = str(error)[:240] or type(error).__name__
        note = (f"The story animation in the style {design.story.get('style')} could not be made ({why}); the "
                "ready pieces were used.")
        compiled.notes.append(note)
        if progress:
            progress(note)
        return steps, result, judged, {"failed": why, "style": design.story.get("style", "")}
    steps = story_steps(steps, story, islamic=islamic)
    result, judged = validate_steps(base, steps, light, check_ctx)
    if steps[-1].error:  # Refused on the copy: the ready pieces it took out come back.
        for step in steps[:-1]:
            if step.error in (STORY_DROPPED, STORY_CAPTIONS):
                step.error = ""
        compiled.notes.append(f"The story animation could not be placed ({steps[-1].error[:200]}); the ready pieces "
                              "were used.")
        result, judged = validate_steps(base, steps, light, check_ctx)
    elif progress:
        progress(f"The story animation in {story.style_name} is on the timeline ({len(story.clips)} part(s)).")
    record = story.used()
    record["placed"] = not steps[-1].error
    if story.captions_off and not steps[-1].error:
        compiled.notes.append("The story's style shows the words itself, so Cutroom's own captions were not made.")
    return steps, result, judged, record


def _playbook_body(provider, project, goal: str, ctx: Context, *, limits: Limits | None = None, progress=None,
                   cancel_event=None, resume_event=None, sequence: str = "", clock=time.monotonic,
                   sheets_dir: str = "") -> tuple[Plan, Trace]:
    """Complete Edit through the edit brain (the owner's request 103; research r6): the owner's words read
    (edit_brief: rules and helper KNOW's glossary first, the model only for words no rule reads), the Video Map
    (helper EYES) and the brief (moments with IDs, protected ranges, the style), the model's closed choices
    (edit_compile.ask_choices; ctx.brain_planner "outline" - a free story outline first - or "choose"; the
    playbook's own choices when the model fails), then Cutroom compiles the moves into commands and checks them.

    Speed (VALIDATE-M: the critic's picture look took most of 2-17 minutes): Cutroom placed every graphic itself
    off the faces and in the safe area, so the critic runs its rule checks without rendering frames (one look, no
    picture look again in the own-fix rounds); the steps of a cold open are applied all together or not at all."""
    import dataclasses
    import edit_brief
    import edit_compile
    import nasheeds
    import polish_recipe
    project = auto_plan.plan_base(project, goal)  # A Short is planned on its new vertical sequence.
    # A landscape shot in a vertical frame fills it and follows the face (16 Nov): framed first, on a private copy,
    # so the faces, the Video Map and every place below are measured on the frame the viewer will see.
    fill = edit_compile.fill_frame(project, ctx.vision_store, cancel_event)
    base = project  # The steps (the fill first) are checked and applied on the project as it is.
    if fill:
        from project import Editor
        scratch = Editor(project)  # The constructor makes the private copy.
        scratch._command_depth = 1  # Nothing is recorded.
        for step in fill:
            scratch.reframe_clip(step.args["clip_id"], step.args["values"])
        project = scratch.project
    limits = limits or limits_for(getattr(provider, "id", ""))
    trace = Trace(f"run-{uuid.uuid4().hex[:10]}", goal, getattr(provider, "id", ""), getattr(provider, "model", ""),
                  getattr(project, "name", ""), sequence or getattr(project, "sequence_name", ""),
                  time.strftime("%Y-%m-%d %H:%M:%S"), limits=asdict(limits))
    trace._t0 = clock()
    paused, tokens = [0.0], 0
    _wait(resume_event, cancel_event, paused)
    started = clock()
    instruction = ctx.instruction if isinstance(ctx.instruction, edit_brief.Instruction) else \
        edit_brief.Instruction.from_dict(ctx.instruction)
    if edit_brief.needs_model(instruction):
        if progress:
            progress("Reading your words...")
        from ai_providers import purpose
        with purpose("reading your words", light=True):  # A small question: the lighter model (decision 83).
            instruction = edit_brief.ask_instruction(provider, instruction, cancel_event=cancel_event,
                                                     progress=progress)
    # Speed (task BRAIN, 15 Nov: 378 s cold for a 21 s 4K clip, 335 s of it seeking single frames): the Video Map's
    # ONE decode comes first and files a 360 px sample every SAMPLE_MS; the faces, the frames the model sees and the
    # brief's frame measures then read those samples (times on the same grid) instead of seeking the file again.
    if progress:
        progress("Looking through the video once (shots, faces, samples)...")
    vmap = _video_map(project, ctx, instruction, cancel_event)
    grid = _sample_grid()
    pictures, why_not = _recipe_pictures(project, provider, ctx, cancel_event, progress, height=_sample_height(),
                                         snap_ms=grid)
    try:
        faces = polish_recipe.face_map(project, ctx.vision_store, cancel_event)
    except Exception as error:  # noqa: BLE001 - without faces the graphics keep their usual places
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        faces = {}
    if progress:
        progress("Writing the edit brief (what the video is and what matters in it)...")
    brief = edit_brief.build_brief(project, instruction, video_map=vmap, store=ctx.vision_store, faces=faces,
                                   speech_maps=ctx.speech_maps if isinstance(ctx.speech_maps, dict) else None,
                                   cancel=cancel_event)
    # The owner's idea (17 Nov 2026): a strong planning model first designs the whole edit in words - the look, the
    # crafts, which animations where - and Cutroom follows that design (edit_design.py).
    design = None
    stock, stock_notes = [], []  # The free stock B-roll for the design's moments (_stock_broll).
    # The pictures the AI is sent: a strong model sees the whole video as one or two contact sheets (decision 83);
    # the small model on this PC keeps the few single frames (its pictures are read one by one).
    images, sheets = [path for _at, path in pictures], False
    if pictures and strong(provider):
        whole = _whole_video(project, ctx, vmap, sheets_dir, cancel_event, progress)
        if whole:
            images, sheets = whole, True
    if designs(provider):
        import edit_design
        if progress:
            progress("The AI is designing the whole edit (look, captions, colour, voice, animations, tools)...")
        # A strong model reads every tool card and the timeline's ids, so its design may name tool steps too.
        heavy = strong(provider)
        makes = makes_animations(provider, project, goal)
        rulebook = ""
        if heavy:  # The rule book from his 55 professional Shorts (18 Nov 2026); a small model's context is short.
            import style_rulebook
            rulebook = style_rulebook.design_text(int(brief.duration_ms), islamic=nasheeds.is_islamic(project, goal))
        design = edit_design.ask(provider, instruction, brief,
                                 tools=edit_design.tools_text(brief.kind) if heavy else "",
                                 timeline=auto_plan.project_brief(project) if heavy else "",
                                 guidelines=_memory_text(ctx.memories), makes=makes, rules=rulebook,
                                 images=images, sheets=sheets,
                                 stories=story_menu(provider, project,
                                                    talk=float(brief.talk_share) >= edit_design.TALK_SHARE),
                                 cancel_event=cancel_event, progress=progress)
        if design is not None:  # The design as read, in the edit's journal (the story chosen or not, decision 84).
            _journal_answer(provider, DESIGN_FILE, design.to_dict())
        # A story (decision 84) is the main animation: no new small pieces are made beside it.
        if design is not None and makes and not design.story:
            from ai_providers import purpose
            with purpose("making a new animation"):
                _make_animations(design, provider, project, cancel_event=cancel_event, progress=progress)
        import remotion_pieces
        if design is not None and ((design.animations and (makes or remotion_pieces.ready()))
                                   or _blurs_background(design)):
            design.behind = speaker_mask(project, cancel_event=cancel_event, progress=progress) or {}
        # An Islamic video (the switch, or a verse / hadith / dua the design heard) never gets another faith's
        # symbols, alcohol or gambling as B-roll (stock_broll.not_islamic; proof run 7: a candle in cupped hands).
        stock, stock_notes = _stock_broll(project, design, cancel_event=cancel_event, progress=progress,
                                          islamic=nasheeds.is_islamic(project, goal)
                                          or bool(getattr(design, "sacred", None)))
        if design is not None:
            instruction = edit_design.apply(instruction, design)
            brief.instruction = instruction
            if instruction.style in edit_brief.STYLE_IDS:
                brief.style = instruction.style
            if progress and design.explain:
                progress(f"The plan: {design.explain}")
    style = ctx.playbook if ctx.playbook in edit_brief.STYLE_IDS and not instruction.style and \
        ctx.playbook != "auto" else brief.style
    brief.style = style
    # The playbook steers; the moves come from everything Cutroom can do (the catalog by family), narrowed by the
    # owner's words (edit_compile.families_for), and the model picks per key moment from that moment's options.
    chosen_playbook = _playbook_for(style, instruction, ctx)
    families = edit_compile.families_for(chosen_playbook, instruction)
    blind = _blind_note(brief, pictures)
    if blind:  # No words heard and no picture seen: any text or picture graphic would be a guess.
        families = [family for family in families if family not in BLIND_FAMILIES]
    playbook = edit_compile.steer(chosen_playbook, families)
    options = edit_compile.moment_options(project, brief, playbook, families, faces=faces)
    assets = edit_compile.moment_assets(brief, families)  # Ready-made icons by the moments' tags (motion_assets).
    if ctx.fetch_assets:
        prefetch_assets(edit_compile.wanted_assets(brief, families), cancel_event=cancel_event, progress=progress)
    trace.add("observe", "The edit brief", started, clock,
              inputs={"instruction": instruction.to_dict(), "pictures": len(pictures), "faces": len(faces),
                      "video_map": bool(vmap)},
              observations=brief.text().split("\n"),
              decisions=[f"Style: {playbook['title']}", edit_brief.describe(instruction, style) or "No instruction.",
                         "Move families: " + ", ".join(families)]
              + ([f"Edit design: {design.explain}"] + [f"Design: {item['at']} {item['kind']} \"{item['words']}\""
                                                        for item in design.animations] if design is not None else [])
              + [f"{moment_id} may get: {', '.join(moves)}" for moment_id, moves in options.items()])
    languages = polish_recipe.languages_of(instruction.languages or ctx.languages)
    _wait(resume_event, cancel_event, paused)
    started = clock()
    if progress:
        progress(f"Asking the model a few short questions ({playbook['title']})...")
    from vidu_memory import prompt_text as memory_text
    plan_words = ""
    if design is not None:
        import edit_design
        plan_words = edit_design.plan_text(design)
    extra = "\n\n".join(part for part in (memory_text(ctx.memories), ctx.extra, _knowledge_text(instruction, brief),
                                          plan_words, SHEETS_NOTE if sheets else "") if part)
    from ai_providers import purpose
    with purpose("the story outline and the closed choices", light=True):  # Small questions: the lighter model.
        choices, problems_seen, request = edit_compile.ask_choices(
            provider, brief, playbook, languages, images=images, extra=extra,
            progress=progress, cancel_event=cancel_event, options=options, project=project, assets=assets,
            planner=ctx.brain_planner if ctx.brain_planner in edit_compile.PLANNERS else "outline")
    if design is not None:  # The design's opening title, or none on a talk - never a fragment of a line.
        choices.title = edit_design.opening_title(design, choices.title,
                                                  float(brief.talk_share) >= edit_design.TALK_SHARE)
    used = _usage(provider, edit_compile.SYSTEM, request, choices.to_dict()) if provider is not None else 0
    tokens += used
    trace.add("plan", "The model's choices (only offered IDs)", started, clock,
              inputs={"goal": goal, "style": style, "prompt_characters": len(request), "pictures": len(pictures),
                      "planner": ctx.brain_planner},
              decisions=[part for part in (choices.why, f"Message: {choices.message}",
                                           f"Hook: {choices.hook}", f"Emphasis: {', '.join(choices.emphasis)}",
                                           f"Icons: {choices.icons}", f"Made by the model: "
                                           f"{', '.join(choices.by_model) or 'nothing (the playbook chose)'}") if part],
              observations=[f"Not used: {problem}" for problem in problems_seen], tokens=used)
    _wait(resume_event, cancel_event, paused)
    started = clock()
    verse_tools, verse_notes = found_verses(project, design, cancel_event=cancel_event, progress=progress)
    if verse_tools:  # The verses he recites, from the verified text: protected and captioned by quran.captions.
        design = dataclasses.replace(design, tools=list(design.tools) + verse_tools)
    brief = _with_design_verses(project, brief, design)
    sacred_notes, switch = _islamic_switch(project, brief, goal)
    islamic = nasheeds.is_islamic(project, goal) or switch is not None
    compiled = edit_compile.compile_plan(project, brief, playbook, choices, faces=faces, languages=languages,
                                         store=ctx.vision_store, cancel=cancel_event,
                                         islamic=islamic, families=families,
                                         handle_ms=_cut_handle(ctx.rules), goal=goal, instruction=instruction,
                                         caption_cps=_caption_cps(ctx.rules), stock=stock,
                                         fill=fill, design=design)
    compiled.notes = sacred_notes + verse_notes + compiled.notes + stock_notes
    designed = ([switch] if switch else []) + _real_clip_ids(_design_tools(design), project)
    steps = _with_tools(compiled, designed)
    check_ctx = _check_context(base, ctx, goal)
    light = dataclasses.replace(ctx, vision_store=None)  # Rule checks without rendering frames (see above).
    result, judged = validate_steps(base, steps, light, check_ctx)
    failed = [(step, step.error) for step in designed if step.error]
    if failed:  # The design's own tool steps that failed on the copy: the model corrects them once.
        import edit_design
        if progress:
            progress(f"Asking the AI to correct {len(failed)} tool step(s) that failed on a copy...")
        fixed = edit_design.repair(provider, failed, cancel_event=cancel_event, progress=progress)
        designed = [step for step in designed if not step.error] + fixed
        steps = _with_tools(compiled, designed)
        result, judged = validate_steps(base, steps, light, check_ctx)
    # A cut the rules refused: plan again on the timing that will really happen (the graphics are never timed for a
    # timeline that did not happen, BAYAN, 15 Nov) - leaving out only the ranges the rules refuse each on its own
    # (18 Nov 2026: one range beside a word took every repeat cut with it); as a last resort without the repeated
    # sentences, then without any cut.
    skip, fallbacks = [], [{"repeats": False}, {"repeats": False, "cuts": False}]
    for _round in range(5):
        refused = next((step for step in steps if step.cmd == "timeline.extract_many" and step.error), None)
        if refused is None:
            break
        bad = [item for item in _refused_ranges(base, steps, light, check_ctx) if item not in skip]
        if bad and _round < 3:
            skip += bad
            options = {"skip": list(skip)}
            note = (f"{len(bad)} cut(s) were refused and left out ({refused.error[:160]}); the other cuts stay: "
                    + ", ".join(f"{low / 1000:.1f}-{high / 1000:.1f} s" for low, high in bad[:6]) + ".")
        elif fallbacks:
            options = {"skip": list(skip), **fallbacks.pop(0)}
            note = (f"A cut was refused ({refused.error[:160]}); the edit was planned again without "
                    + ("the repeated sentences." if options.get("cuts", True) else "cuts."))
        else:
            break
        compiled = edit_compile.compile_plan(project, brief, playbook, choices, faces=faces, languages=languages,
                                             store=ctx.vision_store, cancel=cancel_event,
                                             islamic=islamic, families=families,
                                             handle_ms=_cut_handle(ctx.rules), goal=goal, instruction=instruction,
                                             caption_cps=_caption_cps(ctx.rules), stock=stock,
                                             fill=fill, design=design, **options)
        compiled.notes.append(note)
        steps = _with_tools(compiled, designed)
        result, judged = validate_steps(base, steps, light, check_ctx)
    story_used = None
    if design is not None and design.story:  # After the cut and the captions, before the self-check (decision 84).
        steps, result, judged, story_used = _with_story(provider, base, steps, result, judged, light, check_ctx,
                                                        design, compiled, brief, instruction, faces,
                                                        islamic=islamic, cancel_event=cancel_event,
                                                        progress=progress)
    if strong(provider):  # Vidu looks at its own draft and fixes what a professional would not accept (one round).
        steps, result, judged = _self_check(provider, base, steps, result, judged, light, check_ctx, compiled,
                                            cancel_event, progress, trace)
    broken = _whole_groups(steps, compiled.groups)
    trace.add("act", f"Cutroom compiled the {playbook['title']} moves and checked every step on a copy", started,
              clock, commands=[{"step": index + 1, "cmd": step.cmd, "ok": not step.error, "error": step.error,
                                "reason": step.reason} for index, step in enumerate(steps)],
              decisions=[f"{slot.move} {slot.start_ms / 1000:.1f}-{slot.end_ms / 1000:.1f} s {slot.moment}".strip()
                         for slot in compiled.slots] + compiled.notes,
              rules=sorted({rule_id for ids in judged.values() for rule_id in ids}))
    _wait(resume_event, cancel_event, paused)
    started = clock()
    problems, seen_ctx = look(base, result, light, check_ctx, changed_ranges(base, result),
                              cancel_event=cancel_event)
    trace.add("observe", "Checked the finished draft against every rule", started, clock,
              inputs=_seen_summary(seen_ctx, problems),
              observations=[f"{finding.text}" for finding in problems[:30]] + seen_ctx["notes"],
              rules=sorted({finding.rule_id for finding in problems}))
    said = edit_brief.describe(instruction, style)
    notes = [part for part in (said, f"Style: {playbook['title']}. {choices.message}".strip(),
                               "The model saw the pictures." if pictures else
                               (f"The model did not see the pictures: {why_not}." if why_not else "")) if part]
    notes += ([blind] if blind else []) + compiled.notes + broken + [f"Not used: {problem}"
                                                                     for problem in problems_seen[:3]]
    notes += lost_notes(steps)
    summary = (f"{playbook['title']}: {len(compiled.slots)} graphic(s), "
               f"{sum(1 for step in steps if step.cmd == 'effect.apply_preset')} framing move(s)"
               + (", weak parts out" if compiled.removed else "") + (", the hook first" if compiled.cold_open else "")
               + ".")
    plan = _hand_over(base, provider, goal, summary, steps, notes, result=result, problems=problems,
                      seen_ctx=seen_ctx, ctx=light, limits=limits, trace=trace, rounds=0, tokens=tokens,
                      outcome="ready", paused=paused, clock=clock, resume_event=resume_event,
                      cancel_event=cancel_event, own_rounds=1)
    checked = (getattr(trace, "used", None) or {}).get("self_check")
    trace.used = _used_record(provider, design, stock, pictures, images, sheets, instruction)
    trace.used["kind"] = str(getattr(brief, "kind", "") or "")  # The review's tool manual: the design's own text.
    if checked:
        trace.used["self_check"] = checked  # What the self-check found and did (_self_check).
    if story_used:
        trace.used["story"] = story_used  # The style, its beats, the fix rounds and the tokens (decision 84).
    return plan, trace


def _whole_groups(steps: list, groups) -> list[str]:
    """Steps that only work together (a cold open's In / Out, insert, In / Out back): when one failed its check,
    the others are marked as failed too, so none of them is applied. Returns the notes."""
    notes = []
    for group in groups or ():
        failed = [steps[index] for index in group if 0 <= index < len(steps) and steps[index].error]
        if not failed:
            continue
        for index in group:
            if 0 <= index < len(steps) and not steps[index].error:
                steps[index].error = f"left out with {failed[0].cmd}, which could not be done: {failed[0].error}"
        notes.append(f"The hook was not put first: {failed[0].error}")
    return notes


def _hand_over(project, provider, goal: str, summary: str, steps: list, notes: list, *, result, problems: list,
               seen_ctx: dict, ctx: Context, limits: Limits, trace: Trace, rounds: int, tokens: int, outcome: str,
               paused: list, clock, resume_event=None, cancel_event=None, role: str = "",
               unfixable: str = "", own_rounds: int = OWN_ROUNDS) -> Plan:
    """The end of a run (a single planner's or a team's): Cutroom's own fixes, the plan for review with its notes,
    and the trace's last step. ``role`` names the team's Critic in the trace ("" for a single planner);
    ``unfixable``: why no fix round was asked for (auto_plan.unfixable_note), for the end message."""
    # Steps Cutroom adds itself for the rules (the Brand Kit, a fade at every audio cut, music under speech, graphics
    # off faces...): they run after the plan's own steps, on the copy the plan leaves (failed steps are not part of
    # it), and the critic looks again where they changed it (OWN_ROUNDS rounds at most, within the time budget).
    started = clock()
    own, own_items, left, own_rounds, _last = self_fix(
        project, result, problems, seen_ctx, ctx, rounds=own_rounds,
        in_time=lambda: clock() - trace._t0 - paused[0] < limits.time_s,
        wait=lambda: _wait(resume_event, cancel_event, paused), cancel_event=cancel_event)
    if own:
        auto_plan.dry_run(project, [step for step in steps if not step.error] + own, ctx.placeholders,
                          derived=goal in auto_plan.DERIVED_GOALS)
        # A fix for a clip a step of the plan made names that clip by its id on the critic's copy, which the real
        # apply never has ("The clip is no longer in this project", VALIDATE-M): such a fix is left out.
        stale = [step for step in own if step.error and "no longer in this project" in step.error]
        own = [step for step in own if step not in stale]
        if stale:
            notes = list(notes) + [f"{len(stale)} of Cutroom's own fix(es) named a clip of the draft only; left out."]
        steps = steps + own
        trace.add("fix", "Cutroom's own fixes for the rules", started, clock,
                  commands=[{"cmd": step.cmd, "args": step.args, "reason": step.reason, "error": step.error}
                            for step in own], rules=sorted({item["rule_id"] for item in own_items}),
                  observations=_own_note(own_rounds, left), role=role)
    craft = _craft()
    card = []  # How professional the draft is, rule by rule: in the last trace step's lines (the Why tab).
    if craft is not None and result is not None:
        try:
            rows = craft.scorecard(result, ctx.rules, {key: value for key, value in seen_ctx.items()
                                                       if key not in ("vision", "frame_luma", "changed", "notes")})
        except Exception as error:  # noqa: BLE001 - the scorecard only reports; the plan stands without it
            rows = [{"name": "Craft scorecard", "status": "not measured", "texts": [str(error)]}]
        card = [f"Craft - {row.get('name', row.get('rule_id', ''))}: {row.get('status', '')}"
                + (f" ({'; '.join(row.get('texts') or [])})" if row.get("texts") else "") for row in rows][:30]
    plan = Plan(goal, summary, steps, getattr(provider, "id", ""), getattr(provider, "model", ""), rounds, notes)
    failed_count = sum(1 for step in steps if step.error)
    calibrated = auto_plan.calibrated_note(plan, _learning(ctx))  # After 50 of the owner's decisions only.
    from vidu import text
    if rounds:
        plan.notes.append(text("fixed_rounds", rounds=rounds))
    if left:
        plan.notes.append(text("could_not_fix", problems="; ".join(finding.text for finding in left[:3])
                               + (f" (and {len(left) - 3} more)" if len(left) > 3 else "")))
    if failed_count:
        plan.notes.append(f"{failed_count} step(s) did not pass the checks and will not be applied.")
    if unfixable:
        plan.notes.append(unfixable)
    if outcome.startswith("limit:"):
        plan.notes.append(text("stopped_limit", limit=outcome.split(":", 1)[1]))
    trace.outcome, trace.rounds, trace.tokens, trace.own_rounds = outcome, rounds, tokens, own_rounds
    trace.ended = time.strftime("%Y-%m-%d %H:%M:%S")
    trace.note = " ".join(plan.notes)
    trace.found(problems)
    trace.add("stop", "Handed to review" if outcome == "ready" else f"Stopped at the {outcome.split(':', 1)[1]} limit",
              clock(), clock, decisions=list(plan.notes)
              + [f"Step {index + 1} ({steps[index].cmd}): shown {after:.0%} sure instead of the model's {before:.0%}"
                 for index, before, after in calibrated],
              observations=[f"{len(steps) - failed_count} step(s) ready for review, {failed_count} not",
                            f"{tokens} tokens, {rounds} fix round(s)"] + card)
    return plan


def _own_note(own_rounds: int, left: list) -> list:
    """The fix step's line: how often the critic looked again after Cutroom's own fixes, what is left."""
    if not own_rounds:
        return []
    return [f"Looked again after {own_rounds} round(s) of Cutroom's own fixes: "
            + (f"{len(left)} problem(s) left." if left else "nothing left to fix.")]


def own_fix(item: dict) -> Step:
    """One of Cutroom's own fix steps (a rule's procedure: the Brand Kit, fades, ducking), marked as its own: a
    later check of the whole plan (3 Check) never calls it "changed nothing" when it finds nothing left to do."""
    step = Step(item["cmd"], item["args"], item["reason"], 0.9)
    step.own_fix = True
    return step


def rules_run(project, plan: Plan, ctx: Context, *, sequence: str = "") -> tuple[Plan, Trace]:
    """A plan made without a model (the rules-based planner) through the same checks and trace (no fix rounds:
    there is no model to send problems back to; Cutroom's own fixes still apply)."""
    trace = Trace(f"run-{uuid.uuid4().hex[:10]}", plan.goal, "rules", "", getattr(project, "name", ""),
                  sequence or getattr(project, "sequence_name", ""), time.strftime("%Y-%m-%d %H:%M:%S"))
    clock = time.monotonic
    trace._t0 = clock()
    started = clock()
    check_ctx = _check_context(project, ctx, plan.goal)
    for step in plan.steps:
        step.error = ""
    trace.add("plan", "The rules-based plan (no model)", started, clock,
              commands=[{"cmd": step.cmd, "args": step.args, "reason": step.reason} for step in plan.steps],
              rules=[rule.id for rule in ctx.rules if rule.active and rule.action.get("setting")])
    started = clock()
    result, judged = validate_steps(project, plan.steps, ctx, check_ctx)
    trace.add("act", "Checked every step on a copy of the project", started, clock,
              commands=[{"step": index + 1, "cmd": step.cmd, "ok": not step.error, "error": step.error}
                        for index, step in enumerate(plan.steps)],
              rules=sorted({rule_id for ids in judged.values() for rule_id in ids}))
    started = clock()
    problems, seen_ctx = look(project, result, ctx, check_ctx, changed_ranges(project, result))
    trace.add("observe", "Checked the finished draft against every rule", started, clock,
              inputs=_seen_summary(seen_ctx, problems),
              observations=[finding.text for finding in problems[:30]] + seen_ctx["notes"],
              rules=sorted({finding.rule_id for finding in problems}))
    started = clock()
    own, items, left, own_rounds, _last = self_fix(project, result, problems, seen_ctx, ctx)
    if own:
        auto_plan.dry_run(project, [step for step in plan.steps if not step.error] + own, ctx.placeholders,
                          derived=plan.goal in auto_plan.DERIVED_GOALS)
        plan.steps.extend(own)
        trace.add("fix", "Cutroom's own fixes for the rules", started, clock,
                  commands=[{"cmd": step.cmd, "args": step.args, "reason": step.reason, "error": step.error}
                            for step in own], rules=sorted({item["rule_id"] for item in items}),
                  observations=_own_note(own_rounds, left))
    trace.own_rounds = own_rounds
    if left:
        from vidu import text
        plan.notes.append(text("could_not_fix", problems="; ".join(finding.text for finding in left[:3])
                               + (f" (and {len(left) - 3} more)" if len(left) > 3 else "")))
    trace.outcome = "ready"
    trace.ended = time.strftime("%Y-%m-%d %H:%M:%S")
    trace.note = " ".join(plan.notes)
    trace.found(problems)
    trace.add("stop", "Handed to review", clock(), clock,
              observations=[f"{len(plan.valid_steps())} step(s) ready for review"])
    return plan, trace


# ----------------------------------------------------------------------------- the team (Phase C)
@dataclass(frozen=True)
class Role:
    """A member of the Auto Edit team on this runtime: its job in a few words (what the Director reads), its
    instructions (a short system text after the planner's own), the command families it owns (a command no family
    names goes by its catalog tags), the context it reads ("transcript"; "graphics": the graphics' boxes and the
    faces; "levels": the sound's levels; "vision": the Critic's look at the picture) and the rules whose findings go
    back to it (by the rule's check, then by its area)."""
    name: str
    title: str
    job: str
    instructions: str = ""
    tags: tuple = ()
    families: tuple = ()
    reads: tuple = ()
    checks: tuple = ()
    areas: tuple = ()


_ON_THE_CUT = "The Editor plans the cuts first; you plan on the timeline as the Editor cut it."
ROLES = {role.name: role for role in (
    Role("director", "Director", "chooses the skills and the members for the goal and gives each a brief",
         "You are the Director of Cutroom's Auto Edit team. You plan no commands yourself: you choose the members "
         "this goal needs, the most important first, and give each a one-line brief - what to do in this project. "
         "Choose only members whose work the goal needs. When skills are listed, choose the ones that fit this "
         "project; their guidance goes to the members you choose. Keep the summary to one sentence.\n"
         'Answer with one JSON object: {"summary": "...", "skills": ["skill id"], "roles": [{"role": "...", '
         '"brief": "..."}]}.'),
    Role("editor", "Editor", "cuts and structure: pauses, false starts, the order of the parts, chapters",
         "You are the Editor on Cutroom's Auto Edit team: plan the cuts and the structure only - pauses, false "
         "starts and repeats, the order of the parts, chapters as markers, transitions at cuts. The Captions, "
         "Graphics and Audio members plan after you, on your cut. Never cut inside a quotation.",
         tags=("clean talk", "cutting", "structure", "organize", "multicam"),
         families=("timeline.", "clip.split", "clip.trim", "clip.ripple", "clip.remove", "clip.move", "clip.slip",
                   "clip.roll", "clip.slide", "clip.add", "clip.insert", "clip.overwrite", "clip.speed",
                   "clip.retime_media", "clip.freeze_frame", "clip.reorder", "clip.nudge", "clip.enable",
                   "clip.replace_media", "clip.rename", "marker.", "sequence.", "track.add", "track.move",
                   "track.remove", "track.rename", "transition.", "media.", "multicam.", "layer.nest"),
         reads=("transcript",),
         checks=("cut_inside_word", "linked_in_sync", "protected_cut", "shorts_hook", "quote_cut", "short_ending",
                 "meaning_cut", "citation_whole"),
         areas=("Cutting", "Shorts", "Religious content")),
    Role("captions", "Captions", "captions and on-screen text from the transcript",
         "You are the Captions member of Cutroom's Auto Edit team: plan the captions and their text only - cues "
         "that follow the transcript's timing, short lines broken at phrases, no caption over a cut. " + _ON_THE_CUT,
         tags=("captions",), families=("captions.", "text.", "media.attach_transcript"), reads=("transcript",),
         checks=("caption_lines", "caption_reading_speed", "caption_duration", "caption_cut_gap", "caption_breaks",
                 "honorifics"),
         areas=("Captions",)),
    Role("graphics", "Graphics", "templates, titles, lower thirds, B-roll and zooms",
         "You are the Graphics member of Cutroom's Auto Edit team: plan templates, titles, lower thirds, B-roll and "
         "zooms only. Keep graphics off faces and off each other; no zoom and no pop on a quotation. "
         + _ON_THE_CUT,
         tags=("graphics", "motion", "documentary", "shorts", "color"),
         families=("graphic.", "title.", "template.", "brand.", "layer.", "keyframe.", "effect.", "clip.transform",
                   "clip.framing", "clip.reframe", "clip.blend_mode", "clip.isolate_subject",
                   "clip.remove_subject_isolation", "track.matte", "sequence.motion_blur"),
         reads=("graphics",),
         checks=("faces", "black_under_title", "overlapping_graphics", "safe_zones", "protected_zoom"),
         areas=("Visual", "Brand")),
    Role("audio", "Audio", "sound: levels, fades, music and ducking under speech, clean-up",
         "You are the Audio member of Cutroom's Auto Edit team: plan the sound only - levels, fades, music and "
         "ducking under speech, noise clean-up. " + _ON_THE_CUT,
         tags=("audio",), families=("audio.", "track.bus", "track.state"), reads=("levels",),
         checks=("loudness", "audio_fades", "music_over_speech", "protected_music"), areas=("Audio",)),
    Role("critic", "Critic", "checks the merged draft against every rule and looks at the picture (Cutroom's own "
         "fixes; no model)", reads=("vision",)),
)}
# The recitation line of a member's instructions, added only when the video has recitation (auto_plan.has_recitation;
# the owner's family video of 14 November had none and the model wrote of nothing else). The checks stay on.
ROLE_RECITATION = {
    "editor": "Never cut a recitation either.",
    "graphics": "No zoom and no pop on a recitation either.",
    "audio": "No music under a recitation.",
}
PLANNERS = ("editor", "captions", "graphics", "audio")      # The members that plan with a model.
MERGE_ORDER = ("editor", "audio", "captions", "graphics")   # Structure first, then what sits on it.
DIRECTOR_TRANSCRIPT = 3000   # Characters of the transcript the Director reads (its beginning).
FACE_TIMES = 12              # Sampled times at most for the Graphics member's faces.
LISTED = 60                  # Graphics and sound clips listed for a member at most.
NO_TRANSCRIPT = "There is no transcript for these clips."
ONE_PLANNER_NOTE = ("Cutroom's own model runs on the processor here, so one planner made this plan instead of the "
                    "team: a team reads several long requests, which takes many minutes on the processor.")


def role_instructions(name: str, recitation: bool) -> str:
    """A member's instructions, with its recitation line (ROLE_RECITATION) only for a video with recitation."""
    text = ROLES[name].instructions
    return f"{text} {ROLE_RECITATION[name]}" if recitation and name in ROLE_RECITATION else text


def role_of(command_id: str, tags=()) -> str:
    """The member whose command family ``command_id`` is in (the longest matching prefix); a command no family
    names goes to the first member (in MERGE_ORDER) whose catalog tags it carries, else to the Editor."""
    best, length = "", 0
    for name in PLANNERS:
        for prefix in ROLES[name].families:
            if command_id.startswith(prefix) and len(prefix) > length:
                best, length = name, len(prefix)
    if best:
        return best
    return next((name for name in MERGE_ORDER if set(tags) & set(ROLES[name].tags)), "editor")


def role_commands(role: str, goal: str, project=None) -> list:
    """The commands a member may use for ``goal``: the goal's own (auto_plan.commands_for, by its catalog tags) that
    are the member's - with ``project``, only those that video can use. Every command of the goal is one member's
    only, and every command that moves timeline time is the Editor's: the others plan after it, on its cut."""
    return [spec for spec in auto_plan.commands_for(goal, project) if role_of(spec.id, spec.goals) == role]


def _clock_text(ms) -> str:
    return f"{int(ms) / 1000:.2f}"


def _box_text(box) -> str:
    x, y, width, height = box
    return f"x {x:.0f}, y {y:.0f}, {width:.0f} x {height:.0f}"


def role_context(role: str, project, ctx: Context, *, cancel_event=None) -> str:
    """What a member reads beside the commands, the rules and the project: the Graphics member the graphics on
    screen and the faces, the Audio member the sound's levels and the mix's loudness; "" for the others (the
    Editor and Captions read the transcript, which their prompt carries)."""
    reads = ROLES[role].reads
    if "graphics" in reads:
        return _graphics_context(project, ctx, cancel_event)
    if "levels" in reads:
        return _levels_context(project, ctx)
    return ""


def _graphics_context(project, ctx: Context, cancel_event=None) -> str:
    """The graphics on screen (each graphic clip's canvas box at its middle, with its role: caption, title or
    graphic) and the faces at sampled times (four across the sequence and the middles of the graphics; vision's
    face_boxes, when this run has picture analysis)."""
    import vision
    lines = [f"Graphics on screen (canvas {project.width} x {project.height}; clip, role, time, box at its middle):"]
    middles, more = [], 0
    try:
        for clip in sorted(project.clips, key=lambda item: (item.start_ms, item.id)):
            if clip.is_group or project.source(clip.source_id).graphic is None:
                continue
            middle = clip.start_ms + clip.duration_ms // 2
            for clip_id, box, kind in vision.graphic_boxes(project, middle):
                if clip_id != clip.id:
                    continue
                middles.append(middle)
                if len(lines) > LISTED:
                    more += 1
                    continue
                lines.append(f"- {clip.id} ({kind}), {_clock_text(clip.start_ms)}-{_clock_text(clip.end_ms)} s: "
                             f"{_box_text(box)}")
    except Exception as error:  # noqa: BLE001 - context helps a plan but never blocks one
        lines.append(f"(The graphics could not be read: {type(error).__name__}: {error}.)")
    if more:
        lines.append(f"... and {more} more graphics.")
    if len(lines) == 1:
        lines.append("- none")
    store = ctx.vision_store
    if store is None or not callable(getattr(store, "available", None)) or not store.available():
        lines.append("Faces: not looked at (this run has no picture analysis).")
        return "\n".join(lines)
    spread = [round(project.duration_ms * (part + 0.5) / 4) for part in range(4)] if project.duration_ms > 0 else []
    times = sorted(set(spread + middles[:max(0, FACE_TIMES - len(spread))]))
    lines.append("Faces on screen (canvas boxes) at sampled times:")
    try:
        for at_ms in times:
            if cancel_event is not None and cancel_event.is_set():
                raise Stopped()
            boxes = vision.face_boxes(project, store, at_ms, cancel_event)
            lines.append(f"- at {_clock_text(at_ms)} s: "
                         + ("; ".join(_box_text(box) for box in boxes) if boxes else "no face"))
    except Stopped:
        raise
    except Exception as error:  # noqa: BLE001 - as above
        if cancel_event is not None and cancel_event.is_set():
            raise Stopped() from error
        lines.append(f"(The faces could not be read: {type(error).__name__}: {error}.)")
    return "\n".join(lines)


def _levels_context(project, ctx: Context) -> str:
    """The sound as it is: each track's level, mute and ducking, each sound clip's gain, fades, volume keys and
    clean-up, and the mix's measured loudness when the goal measures it (ctx.measure_loudness)."""
    lines = ["Sound levels (dB; fades in ms):"]
    sounding = [clip for clip in sorted(project.clips, key=lambda item: (item.start_ms, item.id))
                if not clip.is_group and clip.sound and project.source(clip.source_id).has_audio]
    used = {clip.track_id for clip in sounding}
    for track in project.tracks:
        if track.id not in used:
            continue
        extras = [word for word, on in (("muted", track.muted), ("solo", track.solo)) if on]
        if track.duck_under and track.duck_ratio:
            extras.append(f"ducked under {track.duck_under} (ratio {track.duck_ratio:g})")
        if track.bus:
            extras.append(f"bus {track.bus}")
        lines.append(f"- track {track.id} ({track.name}): gain {track.gain_db:+.1f} dB"
                     + (", " + ", ".join(extras) if extras else ""))
    for clip in sounding[:LISTED]:
        parts = [f"gain {clip.audio_gain_db:+.1f} dB", f"fades {clip.audio_fade_in_ms}/{clip.audio_fade_out_ms}"]
        if clip.volume_keys:
            parts.append(f"{len(clip.volume_keys)} volume keys")
        if clip.audio_processing:
            cleanup = sorted(clip.audio_processing.items())
            parts.append("clean-up " + ", ".join(f"{key} {value}" for key, value in cleanup))
        if not clip.enabled:
            parts.append("switched off")
        lines.append(f"- {clip.id}: {clip.track_id}, {_clock_text(clip.start_ms)}-{_clock_text(clip.end_ms)} s, "
                     f"{project.source(clip.source_id).name}: " + ", ".join(parts))
    if len(sounding) > LISTED:
        lines.append(f"... and {len(sounding) - LISTED} more sound clips.")
    if not sounding:
        lines.append("- no clip with sound")
    measured = None
    if callable(ctx.measure_loudness) and sounding:
        try:
            measured = ctx.measure_loudness(project)
        except Exception:  # noqa: BLE001 - a measurement helps a plan but never blocks one
            measured = None
    if measured:
        lines.append(f"The mix measures {measured[0]:.1f} LUFS integrated, true peak {measured[1]:.1f} dBTP.")
    else:
        lines.append("The mix's loudness was not measured for this plan.")
    return "\n".join(lines)


def _without_transcript(prompt: str) -> str:
    """A member that does not read the words: its prompt's last line says whose they are, not that there are none."""
    body = prompt.rstrip("\n")
    if body.endswith(NO_TRANSCRIPT):
        return (body[:-len(NO_TRANSCRIPT)] + "The transcript is for the Editor and the Captions member; your part "
                "does not need it.\n")
    return prompt


def director_schema(roles, skill_ids=(), *, short_text: bool = False) -> dict:
    """The Director's answer: a summary, the members in the order their work matters most with a brief each, and
    (when skills are offered) the skills that fit. ``short_text`` caps the texts for a model on this PC."""
    summary = {"type": "string", "maxLength": 300} if short_text else {"type": "string"}
    brief = {"type": "string", "maxLength": 200} if short_text else {"type": "string"}
    properties = {"summary": summary,
                  "roles": {"type": "array", "items": {
                      "type": "object", "additionalProperties": False, "required": ["role", "brief"],
                      "properties": {"role": {"type": "string", "enum": list(roles)}, "brief": brief}}}}
    required = ["summary", "roles"]
    if skill_ids:
        properties["skills"] = {"type": "array", "items": {"type": "string", "enum": list(skill_ids)}}
        required.append("skills")
    return {"type": "object", "additionalProperties": False, "required": required, "properties": properties}


def director_request(project, goal: str, ctx: Context, offered: dict) -> str:
    """What the Director reads: the goal, the members it may choose (their work and how many commands each has for
    the goal), the skills for the goal, the owner's memories and wishes, and the project with the beginning of its
    transcript."""
    from vidu_memory import prompt_text as memory_text
    title = auto_plan.GOALS[goal][0]
    recitation = auto_plan.has_recitation(project)
    lines = [f"Goal: {title}. {auto_plan.goal_task(goal, project, recitation=recitation)}", "",
             "The members you may choose (role: their work):"]
    lines += [f"- {name}: {ROLES[name].job} ({count} commands for this goal)" for name, count in offered.items()]
    if ctx.skills:
        lines += ["", "Skills for this goal (id: name - what it teaches):"]
        lines += [f"- {entry['id']}: {entry.get('name', entry['id'])} - {entry.get('description', '')}"
                  for entry in ctx.skills]
    for part in (memory_text(ctx.memories), auto_plan.recitation_text(ctx.extra, recitation)):
        if part:
            lines += ["", part]
    # Packed (more of the talk in the same characters), without the delivery tags: the Director chooses members.
    transcript, _shortened = auto_plan.packed_transcript(project, max_chars=DIRECTOR_TRANSCRIPT, maps=False)
    lines += ["", auto_plan.project_brief(project, max_clips=LISTED), "",
              "The transcript's beginning (timeline seconds, start-end):" if transcript else NO_TRANSCRIPT,
              transcript]
    return "\n".join(lines)


def director_choice(answer, offered, skill_ids=()) -> tuple[str, list[tuple[str, str]], list[str]]:
    """(summary, [(member, brief)] in the Director's order, [skill ids]) from its answer: only members it was offered
    and skills it was shown, each once. No member chosen means nothing to plan."""
    if not isinstance(answer, dict):
        raise ProviderError("The Director's answer is not a choice of members.", retryable=True)
    chosen, seen = [], set()
    items = answer.get("roles") if isinstance(answer.get("roles"), list) else []
    for item in items:
        if isinstance(item, dict):
            name, brief = str(item.get("role", "")).strip().casefold(), str(item.get("brief", "")).strip()[:400]
        elif isinstance(item, str):
            name, brief = item.strip().casefold(), ""
        else:
            continue
        if name in offered and name not in seen:
            seen.add(name)
            chosen.append((name, brief))
    picked = answer.get("skills") if isinstance(answer.get("skills"), list) else []
    skills = []
    for ident in picked:
        if isinstance(ident, str) and ident in skill_ids and ident not in skills:
            skills.append(ident)
    return str(answer.get("summary", ""))[:1000], chosen, skills


def _real_ids(aliases, text: str) -> str:
    """A model's words with the stand-in ids (c1, m1...) turned back into the real ids: a brief goes on to members
    who plan on another copy of the project, where the stand-ins differ."""
    if not text or not aliases.to_real:
        return text
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(aliases.to_real, key=len, reverse=True))) + r")\b")
    return pattern.sub(lambda match: aliases.to_real[match.group(1)], text)


def _texts(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in _texts(item)]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _texts(item)]
    return []


def _number(args: dict, key: str):
    value = args.get(key)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _target(step: Step, project) -> tuple:
    """What a step changes, for the merge: (its command family - auto_plan.group_of -, the clips it names, the
    track it adds to when it names no clip, its timeline span or None for the whole sequence)."""
    args = step.args if isinstance(step.args, dict) else {}
    clips = set()
    for key, value in args.items():
        if key.endswith("clip_id") and isinstance(value, str):
            clips.add(value)
        elif key.endswith("clip_ids") and isinstance(value, list):
            clips |= {item for item in value if isinstance(item, str)}
    track = None if clips else args.get("track_id")
    start, end, duration = _number(args, "start_ms"), _number(args, "end_ms"), _number(args, "duration_ms")
    span = None
    if start is not None and end is not None:
        span = (start, max(end, start + 1))
    elif start is not None and duration is not None:
        span = (start, start + max(1, duration))
    else:
        point = next((_number(args, key) for key in ("position_ms", "at_ms") if _number(args, key) is not None), None)
        ranges = [item for item in args.get("ranges") or [] if isinstance(item, (list, tuple)) and len(item) == 2
                  and all(isinstance(value, (int, float)) for value in item)]
        spans = [(clip.start_ms, clip.end_ms) for clip in project.clips if clip.id in clips]
        if point is not None:
            span = (point, point + 1)
        elif ranges:
            span = (min(item[0] for item in ranges), max(item[1] for item in ranges))
        elif spans:
            span = (min(item[0] for item in spans), max(item[1] for item in spans))
    return auto_plan.group_of(step.cmd), frozenset(clips), track, span


def _conflict(first: tuple, second: tuple) -> bool:
    """Two steps at overlapping times that change the same thing: the same family of change on the same clip (a
    zoom and a level on one clip are no conflict), two additions to the same track, or two changes of the same
    family to the whole sequence."""
    family, clips, track, span = first
    other_family, other_clips, other_track, other_span = second
    if clips or other_clips:
        same = family == other_family and bool(clips & other_clips)
    elif track is not None and other_track is not None:
        same = track == other_track
    else:
        same = family == other_family and track == other_track
    return same and (span is None or other_span is None or (span[0] < other_span[1] and other_span[0] < span[1]))


def _cuts_protected(step: Step, base, ctx: Context, derived: bool = False) -> bool:
    """Whether the step, alone on a copy of the project its member planned on, cuts a protected range (``derived``:
    by the rule for a goal that makes a new sequence, as in validate_steps)."""
    import copy
    twin = copy.copy(step)
    twin.error = ""
    after = _apply(base, [twin], ctx.placeholders, derived=derived)
    return bool(rules_engine.protected_problems(base, after, derived=derived))


def _remembered(step: Step, names: list) -> bool:
    """Whether the owner's memories shaped the step: a remembered spelling corrected it, or it writes a name the
    owner taught (a spelling's right form, a person)."""
    if getattr(step, "spelled", None):
        return True
    words = [text.casefold() for text in _texts(step.args)]
    return any(name.casefold() in text for name in names if name.strip() for text in words)


def merge(plans: dict, order: list, ctx: Context, *, bases: dict, derived: bool = False) -> tuple[list, list[str]]:
    """The members' steps ({member: [Step]}) as one plan, in the fixed order (MERGE_ORDER: the Editor's structure
    first, then the sound, the captions and the graphics on it). Two steps of different members conflict when they
    change the same thing at the same time (_conflict: on one clip, or on one track); the fixed priorities decide
    which stays: the one that keeps every protected range whole, then the one the owner's memories shaped, then the
    one of the member the Director put first (``order``). The other stays in the plan with the reason as its error -
    shown unticked, never applied, and not sent back to the model (``conflict``). ``bases``: {member: the project it
    planned on}. ``derived``: the goal makes a new sequence, where taking a protected range out completely is no
    cut. Returns (the merged steps, each conflict in words)."""
    merged = [step for name in MERGE_ORDER for step in plans.get(name, [])]
    owner = {}
    for name in MERGE_ORDER:
        for step in plans.get(name, []):
            step.role = name
            owner[id(step)] = name
    rank = {name: index for index, name in enumerate(order)}
    store = ctx.memory_store
    names = store.names(ctx.project_id, ctx.channel) if store is not None else []
    targets = {id(step): _target(step, bases[owner[id(step)]]) for step in merged if not step.error}
    lines = []
    for later_index, later in enumerate(merged):
        for earlier_index in range(later_index):
            earlier = merged[earlier_index]
            if later.error:
                break
            if earlier.error or owner[id(earlier)] == owner[id(later)]:
                continue
            if not _conflict(targets[id(earlier)], targets[id(later)]):
                continue
            first, second = owner[id(earlier)], owner[id(later)]
            cut_first = _cuts_protected(earlier, bases[first], ctx, derived)
            cut_second = _cuts_protected(later, bases[second], ctx, derived)
            if cut_first != cut_second:
                winner, loser = (later, earlier) if cut_first else (earlier, later)
                why = "it cuts a protected range, and protected ranges come first"
            elif _remembered(earlier, names) != _remembered(later, names):
                winner, loser = (earlier, later) if _remembered(earlier, names) else (later, earlier)
                why = "the owner's memories shaped the other step"
            else:
                winner, loser = (earlier, later) if rank.get(first, 99) <= rank.get(second, 99) else (later, earlier)
                why = f"the Director put {ROLES[owner[id(winner)]].title} first"
            number = merged.index(winner) + 1
            loser.error = (f"Left out: step {number} ({ROLES[owner[id(winner)]].title}) changes the same "
                           f"{'clip' if targets[id(loser)][1] else 'track' if targets[id(loser)][2] else 'sequence'}"
                           f" at the same time; {why}.")
            loser.conflict = True
            lines.append(f"Step {merged.index(loser) + 1} ({ROLES[owner[id(loser)]].title}, {loser.cmd}) left out "
                         f"for step {number} ({ROLES[owner[id(winner)]].title}, {winner.cmd}): {why}.")
    return merged, lines


def _finding_roles(finding, rules: dict, order: list, planned: list) -> list:
    """The members a finding goes back to: the one whose rules it is (by the rule's check, then its area), else
    every member that planned steps (each fixes what its commands can), else the first member."""
    rule = rules.get(finding.rule_id)
    check = str((rule.action or {}).get("check", "")) if rule is not None else ""
    area = rule.area if rule is not None else ""
    for name in order:
        if check and check in ROLES[name].checks:
            return [name]
    for name in order:
        if area and area in ROLES[name].areas:
            return [name]
    return planned or list(order[:1])


def _route(merged: list, findings: list, plans: dict, order: list, rules: list) -> dict:
    """What goes back to which member in a fix round: each failed step (not one left out in a conflict) to the
    member that planned it, numbered as in its own plan, and each finding (_finding_roles), as lines."""
    lines: dict[str, list] = {}
    for step in merged:
        if step.error and not getattr(step, "conflict", False):
            own = plans[step.role]
            number = next(index for index, item in enumerate(own) if item is step) + 1
            lines.setdefault(step.role, []).append(f"- step {number} ({step.cmd}): {step.error}")
    by_id = {rule.id: rule for rule in rules}
    planned = [name for name in order if plans.get(name)]
    for finding in findings[:20]:
        for name in _finding_roles(finding, by_id, order, planned):
            lines.setdefault(name, []).append(f"- {finding.text} (rule {finding.rule_id})")
    return lines


def _together(jobs: list, cancel_event=None) -> list:
    """The results of ``jobs`` [(provider, function)], in order: jobs on the same provider one at a time (one model
    on this PC: the same server, one request at a time), the jobs of different providers in parallel. The first
    failure is raised once all have ended (a cancel before any other)."""
    groups: dict[int, list[int]] = {}
    for index, (provider, _work) in enumerate(jobs):
        groups.setdefault(id(provider), []).append(index)
    results, errors = [None] * len(jobs), [None] * len(jobs)

    def run_group(indexes):
        for index in indexes:
            if cancel_event is not None and cancel_event.is_set():
                errors[index] = Stopped()
                return
            try:
                results[index] = jobs[index][1]()
            except BaseException as error:  # noqa: BLE001 - raised again in the caller's thread
                errors[index] = error
                return
    if len(groups) <= 1:
        for indexes in groups.values():
            run_group(indexes)
    else:
        threads = [threading.Thread(target=run_group, args=(indexes,), daemon=True) for indexes in groups.values()]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    failure = next((error for error in errors if isinstance(error, Stopped)), None) or \
        next((error for error in errors if error is not None), None)
    if failure is not None:
        raise failure
    return results


@dataclass
class _Member:
    """One member's part of a team run."""
    role: str
    provider: object
    brief: str = ""
    base: object = None            # The project it plans on: the Editor's draft for the members after the Editor.
    specs: list = field(default_factory=list)
    context: str = ""
    system: str = ""
    prompt: str = ""
    notes: list = field(default_factory=list)
    aliases: object = None
    summary: str = ""
    steps: list = field(default_factory=list)
    failure: str = ""              # Why its last request failed ("" when it answered); its previous plan stays.


class _Team:
    """One team run (run_team): the Director, the members' plans, the merge, and the Critic's checks."""

    def __init__(self, provider, project, goal: str, ctx: Context, *, roles, providers, limits, progress,
                 cancel_event, resume_event, sequence: str, clock):
        self.provider, self.project, self.goal, self.ctx = provider, project, goal, ctx
        self.roles, self.providers = roles, dict(providers or {})
        self.limits = limits or limits_for(getattr(provider, "id", ""))
        self.progress, self.cancel_event, self.resume_event, self.clock = progress, cancel_event, resume_event, clock
        self.trace = Trace(f"run-{uuid.uuid4().hex[:10]}", goal, getattr(provider, "id", ""),
                           getattr(provider, "model", ""), getattr(project, "name", ""),
                           sequence or getattr(project, "sequence_name", ""), time.strftime("%Y-%m-%d %H:%M:%S"),
                           limits=asdict(self.limits))
        self.trace._t0 = clock()
        self.paused = [0.0]
        self.tokens = 0
        self.members: dict[str, _Member] = {}
        self.order: list[str] = []
        self.draft = None
        self.director_summary = ""
        self.skills_text = ""
        self.skills_avoid: list = []
        self.maps = _maps(ctx, cancel_event)  # The cached speech maps: delivery tags and cut edges.
        from vidu_memory import prompt_text as memory_text
        # The memories and the owner's wishes go to every member; the rules each member reads are its own (prepare).
        self.shared = "\n\n".join(part for part in (memory_text(ctx.memories), ctx.extra) if part)
        self.facts = auto_plan.project_facts(project)
        self.recitation = auto_plan.has_recitation(project)  # The members' recitation words only when it has some.

    def wait(self) -> None:
        _wait(self.resume_event, self.cancel_event, self.paused)

    def teller(self, title: str):
        progress = self.progress

        def tell(words, fraction=None):
            if progress is None:
                return
            if fraction is None:
                progress(f"{title}: {words}")
            else:
                progress(f"{title}: {words}", fraction)
        return tell

    # -- the Director
    def direct(self, offered: dict) -> list[tuple[str, str]]:
        director = self.providers.get("director", self.provider)
        if cpu_model(director):
            return self.by_rules(offered)
        aliases = auto_plan.Aliases(self.project)
        request = aliases.text(director_request(self.project, self.goal, self.ctx, offered))
        skill_ids = [entry["id"] for entry in self.ctx.skills]
        schema = director_schema(list(offered), skill_ids, short_text=auto_plan.short_answers(director))
        system = ROLES["director"].instructions
        self.wait()
        tell = self.teller("Director")
        tell("Choosing the members for the goal...")
        started = self.clock()
        answer = auto_plan.ask(director, system, request, schema, progress=tell, cancel_event=self.cancel_event,
                               what="the Director's choice")
        used = _usage(director, system, request, answer)
        self.tokens += used
        summary, chosen, skills = director_choice(answer, offered, skill_ids)
        chosen = [(name, _real_ids(aliases, brief)) for name, brief in chosen]
        self.director_summary = summary
        self.trace.skills = skills
        self.trace.team = [{"role": name, "brief": brief,
                            "provider": getattr(self.providers.get(name, self.provider), "id", "")}
                           for name, brief in chosen]
        decisions = ([summary] if summary else []) + [f"{ROLES[name].title}: {brief}" if brief else ROLES[name].title
                                                      for name, brief in chosen]
        decisions += [f"Skills: {', '.join(skills)}"] if skills else []
        decisions += [] if chosen else ["No member chosen: there is nothing to plan."]
        self.trace.add("plan", "The Director's choice of members and skills", started, self.clock, role="director",
                       inputs={"goal": self.goal, "request": request, "members_offered": offered,
                               "skills_offered": skill_ids, "provider": getattr(director, "id", "")},
                       decisions=decisions, rules=[rule.id for rule in self.ctx.rules if rule.active],
                       memories=[memory.id for memory in self.ctx.memories], tokens=used)
        return chosen

    def by_rules(self, offered: dict) -> list[tuple[str, str]]:
        """The members chosen without a Director round (its model reads on the processor, cpu_model; audit item 8):
        every member with commands this video can use (``offered``), in the fixed order; the skills as the run was
        given them."""
        started = self.clock()
        chosen = [(name, "") for name in PLANNERS if name in offered]
        self.trace.skills = [entry["id"] for entry in self.ctx.skills if entry.get("loaded")]
        self.trace.team = [{"role": name, "brief": "", "provider": getattr(self.providers.get(name, self.provider),
                                                                           "id", "")} for name, _brief in chosen]
        self.trace.add("plan", "The members chosen by Cutroom's rules (no Director round)", started, self.clock,
                       role="director", inputs={"goal": self.goal, "members_offered": offered},
                       decisions=["The Director's model reads on the processor, so Cutroom chose every member with "
                                  "commands this video can use."] + [ROLES[name].title for name, _brief in chosen])
        return chosen

    # -- the members
    def prepare(self, member: _Member, base) -> None:
        role = ROLES[member.role]
        member.base = base
        member.specs = role_commands(member.role, self.goal, self.project)  # Those this video can use.
        member.context = role_context(member.role, base, self.ctx, cancel_event=self.cancel_event)
        brief = f"The Director's brief for you: {member.brief}" if member.brief else ""
        examples = _examples(self.ctx, self.goal, {spec.id for spec in member.specs})  # This member's commands.
        compact = auto_plan.compact_for(member.provider)
        rules = rules_engine.prompt_text(rules_for(self.ctx.rules, member.specs), compact=compact)  # Its own rules.
        extra = "\n\n".join(part for part in (rules, self.shared, examples, member.context, brief) if part)
        reads_words = "transcript" in role.reads
        prompt, notes = _prompt(base, self.goal, member.specs, extra=extra,
                                max_transcript=self.ctx.max_transcript if reads_words else 0,
                                skills_text=self.skills_text, speech_maps=self.maps, compact=compact)
        if not reads_words:
            prompt, notes = _without_transcript(prompt), []
        member.aliases = auto_plan.Aliases(base)
        member.prompt, member.notes = member.aliases.text(prompt), notes
        member.system = auto_plan.SYSTEM + "\n\n" + role_instructions(member.role, self.recitation)

    def ask(self, member: _Member, problems: str, rounds: int) -> dict:
        """One member's request (its first plan, or its corrected plan with ``problems``); runs on any thread."""
        role = ROLES[member.role]
        allowed = {spec.id for spec in member.specs}
        schema = auto_plan.plan_schema(allowed, short_text=auto_plan.short_answers(member.provider),
                                       beats=self.goal in auto_plan.BEAT_GOALS)
        request = member.prompt
        if problems:
            previous = auto_plan.answer_json(member.summary, member.steps)
            request = (f"{member.prompt}\n\nYour previous plan:\n{member.aliases.text(previous)}\n\nCutroom checked "
                       f"the team's merged plan on a copy of the project and found, for your part:\n"
                       f"{member.aliases.text(problems)}\nReturn your whole corrected plan.")
        tell = self.teller(role.title)
        tell("Asking the model for a plan..." if not problems else f"Fixing the plan (round {rounds})...")
        started = self.clock()
        record = {"member": member, "started": started, "request": request, "problems": problems, "tokens": 0,
                  "failure": "", "moved": []}
        try:
            answer = auto_plan.ask(member.provider, member.system, request, schema, progress=tell,
                                   cancel_event=self.cancel_event, what=f"the plan ({role.title})")
            summary, steps = auto_plan.steps_from_answer(answer, allowed, self.ctx.known)
        except ProviderError as error:
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise Stopped() from error
            member.failure = record["failure"] = str(error)
            record["ended"] = self.clock()
            return record
        record["tokens"] = _usage(member.provider, member.system, request, answer)
        member.aliases.restore_steps(steps)
        record["planned"] = _commands(steps)  # As the model wrote them, before the cut edges move.
        for index, _command, ids in spell_steps(steps, self.ctx):
            steps[index].spelled = ids
        # The cut times on the measured sound and the frame grid, on the timeline the member planned on.
        record["moved"] = _snap(member.base, steps, self.ctx, self.maps, derived=self.goal in auto_plan.DERIVED_GOALS)
        for step in steps:
            step.role = member.role
            step.parse_error = step.error  # Its own fault from the answer; the checks' errors come back each round.
        member.summary, member.steps, member.failure = summary, steps, ""
        record["ended"] = self.clock()
        return record

    def note(self, record: dict, rounds: int) -> None:
        """A member's request and answer in the trace (in the fixed order, whichever finished first)."""
        member = record["member"]
        role = ROLES[member.role]
        self.tokens += record["tokens"]
        if rounds == 0:
            title = f"{role.title}: the plan"
        elif record["problems"]:
            title = f"{role.title}: the corrected plan, round {rounds}"
        else:
            title = f"{role.title}: the plan on the Editor's new cut, round {rounds}"
        failed = record["failure"]
        remembered = sorted({ident for step in member.steps for ident in getattr(step, "spelled", [])})
        self.trace.add(
            "plan" if rounds == 0 else "fix", title, record["started"], lambda: record["ended"], role=member.role,
            inputs={"goal": self.goal, "round": rounds, "brief": member.brief,
                    "instructions": role_instructions(member.role, self.recitation),
                    "commands_offered": [spec.id for spec in member.specs], "context": member.context,
                    "skills": list(self.trace.skills), "skills_characters": len(self.skills_text),
                    "problems": record["problems"], "prompt_characters": len(record["request"]),
                    "provider": getattr(member.provider, "id", ""), "model": getattr(member.provider, "model", "")},
            commands=[] if failed else record.get("planned", _commands(member.steps)),
            decisions=[f"{role.title} could not plan: {failed}"] if failed else
            ([member.summary] if member.summary else []) + record["moved"],
            memories=[] if failed else remembered,
            tokens=record["tokens"])

    def plan(self, asking: dict, rounds: int, check_ctx: dict) -> None:
        """The members' requests of one round: the Editor first, on the project; then the others on the Editor's
        draft - every one of them again, fresh, when the Editor's corrected cut changed the draft."""
        records = []
        editor = self.members.get("editor")
        if editor is not None and "editor" in asking:
            self.wait()
            if editor.base is None:
                self.prepare(editor, self.project)
            records.append(self.ask(editor, asking["editor"], rounds))
            draft = _draft(self.project, editor.steps, self.ctx, check_ctx)
            if self.draft is not None and draft != self.draft:
                for name, member in self.members.items():
                    if name != "editor":
                        member.base = None
                        asking[name] = ""
            self.draft = draft
        if self.draft is None:
            self.draft = self.project
        others = [name for name in MERGE_ORDER if name != "editor" and name in self.members and name in asking]
        self.wait()
        for name in others:
            if self.members[name].base is None:
                self.prepare(self.members[name], self.draft)
        jobs = [(self.members[name].provider,
                 lambda member=self.members[name], problems=asking[name]: self.ask(member, problems, rounds))
                for name in others]
        records += _together(jobs, self.cancel_event)
        for record in records:
            self.note(record, rounds)
        if rounds == 0 and self.members and all(member.failure for member in self.members.values()):
            raise ProviderError(next(member.failure for member in self.members.values()))

    # -- the run
    def run(self) -> tuple[Plan, Trace]:
        offered = {name: len(role_commands(name, self.goal, self.project)) for name in PLANNERS
                   if self.roles is None or name in self.roles}
        offered = {name: count for name, count in offered.items() if count}
        if not offered:
            raise ProviderError(f"No member of the team has commands for the goal '{self.goal}'.")
        chosen = self.direct(offered)
        self.order = [name for name, _brief in chosen]
        self.members = {name: _Member(name, self.providers.get(name, self.provider), brief) for name, brief in chosen}
        if self.ctx.skills_for is not None and self.ctx.skills:
            loaded = self.ctx.skills_for(list(self.trace.skills))  # The Director's choice loads only those.
            self.skills_text, self.skills_avoid = (loaded[0] or ""), list(loaded[1] or [])
        else:  # The skills as the run was given them (the Director's choice cannot load others).
            self.skills_text, self.skills_avoid = self.ctx.skills_text, list(self.ctx.skills_avoid)
            given = [entry["id"] for entry in self.ctx.skills if entry.get("loaded")]
            self.trace.skills = given if self.skills_text else []
        check_ctx = _check_context(self.project, self.ctx, self.goal)
        asking = {name: "" for name in self.members}  # Each member's problems to fix ("": its first plan).
        rounds, outcome, unfixable = 0, "ready", ""
        while True:
            self.plan(asking, rounds, check_ctx)
            self.wait()
            started = self.clock()
            for member in self.members.values():
                for step in member.steps:
                    step.error, step.conflict = getattr(step, "parse_error", step.error), False
            plans = {name: member.steps for name, member in self.members.items()}
            merged, conflicts = merge(plans, self.order, self.ctx,
                                      bases={name: member.base for name, member in self.members.items()},
                                      derived=check_ctx["derived"])
            self.trace.add("merge", "The members' plans merged (Editor, Audio, Captions, Graphics)", started,
                           self.clock, commands=[{"cmd": step.cmd, "args": step.args, "reason": step.reason,
                                                  "confidence": step.confidence, "role": step.role}
                                                 for step in merged],
                           decisions=conflicts or ["No two members' steps change the same thing at the same time."])
            self.wait()
            started = self.clock()
            lowered, by_skills = _lower_avoided(merged, self.ctx.rules, self.skills_avoid)
            result, judged = validate_steps(self.project, merged, self.ctx, check_ctx)
            spelled = [(index, step) for index, step in enumerate(merged) if getattr(step, "spelled", None)]
            self.trace.add("act", "Checked every step on a copy of the project", started, self.clock,
                           commands=[{"step": index + 1, "cmd": step.cmd, "ok": not step.error, "error": step.error,
                                      "role": step.role} for index, step in enumerate(merged)],
                           decisions=[f"Step {index + 1} ({step.cmd}): remembered spelling applied"
                                      for index, step in spelled]
                           + [f"Step {index + 1}: proposed unticked (rule {rule_id})" for index, rule_id in lowered]
                           + [f"Step {index + 1}: proposed unticked (a skill avoids {merged[index].cmd})"
                              for index in by_skills],
                           rules=sorted({rule_id for ids in judged.values() for rule_id in ids}
                                        | {rule_id for _index, rule_id in lowered}),
                           memories=sorted({ident for _index, step in spelled for ident in step.spelled}))
            self.wait()
            started = self.clock()
            problems, seen_ctx = look(self.project, result, self.ctx, check_ctx,
                                      changed_ranges(self.project, result), cancel_event=self.cancel_event)
            self.trace.add("observe", "The Critic checked the merged draft against every rule", started, self.clock,
                           inputs=_seen_summary(seen_ctx, problems), role="critic",
                           observations=[finding.text for finding in problems[:30]] + seen_ctx["notes"],
                           rules=sorted({finding.rule_id for finding in problems}))
            own_rules = _self_checked(self.ctx.rules)
            to_fix = for_model(problems, rules_engine.fixes(result, [finding for finding in problems
                                                                     if finding.rule_id not in own_rules],
                                                            self.ctx.rules), self.ctx.rules)
            routed = _route(merged, to_fix, plans, self.order, self.ctx.rules) if self.members else {}
            if not routed:
                break  # Nothing left for the members (Cutroom's own fixes are added below).
            unfixable = "" if to_fix else auto_plan.unfixable_note(merged, self.facts)
            if unfixable:
                break  # Every failure needs what the video lacks (no words, no sound): no round can fix it.
            elapsed = self.clock() - self.trace._t0 - self.paused[0]
            if rounds >= self.limits.fix_rounds:
                outcome = "limit:fix rounds"
            elif elapsed >= self.limits.time_s:
                outcome = "limit:time"
            elif self.tokens >= self.limits.tokens:
                outcome = "limit:tokens"
            if outcome != "ready":
                break
            rounds += 1
            asking = {name: "\n".join(lines) for name, lines in routed.items()}
        notes = []
        for name in self.order:
            for line in self.members[name].notes:
                if line not in notes:
                    notes.append(line)
        notes += [f"{ROLES[name].title} could not plan: {self.members[name].failure}" for name in self.order
                  if self.members[name].failure]
        summary = " ".join(([self.director_summary] if self.director_summary else [])
                           + [f"{ROLES[name].title}: {self.members[name].summary}" for name in self.order
                              if self.members[name].summary])[:1000]
        plan = _hand_over(self.project, self.provider, self.goal, summary, merged, notes, result=result,
                          problems=problems, seen_ctx=seen_ctx, ctx=self.ctx, limits=self.limits, trace=self.trace,
                          rounds=rounds, tokens=self.tokens, outcome=outcome, paused=self.paused, clock=self.clock,
                          resume_event=self.resume_event, cancel_event=self.cancel_event, role="critic",
                          unfixable=unfixable)
        return plan, self.trace


def _draft(project, steps: list, ctx: Context, check_ctx: dict):
    """The project after ``steps`` as the validator keeps them (the Editor's cut, which the other members plan on);
    the steps themselves are left unmarked."""
    import copy
    twins = []
    for step in steps:
        twin = copy.copy(step)
        twin.error = getattr(step, "parse_error", step.error)
        twins.append(twin)
    result, _judged = validate_steps(project, twins, ctx, check_ctx)
    return result


def run_team(provider, project, goal: str, ctx: Context, *, roles=None, providers=None, limits: Limits | None = None,
             progress=None, cancel_event=None, resume_event=None, sequence: str = "",
             clock=time.monotonic) -> tuple[Plan, Trace]:
    """A team plans one Auto Edit goal (docs/PHASE_C_SKILLS.md section 3); returns the merged plan for review and
    its trace.

    The Director chooses the members and the skills (a schema-held answer: the members in the order their work
    matters most, a one-line brief each); the Editor plans the cuts first, on the project, and the other members
    on its cut, each with its own instructions, commands (role_commands) and context (role_context) - one at a time
    on one provider, in parallel when their providers differ; their steps merge in the fixed order with the fixed
    priorities (merge); the Critic is the observe and fix loop of run(): the merged draft checked on a copy against
    every rule and the picture, what a member can fix sent back to that member (at most Limits.fix_rounds rounds),
    then Cutroom's own fixes. Every request, answer and the merge are in the trace.

    ``roles``: the members the Director may choose from (default: every one with commands for the goal);
    ``providers``: {role: provider} for members on another model - "director" included - (default: ``provider``
    for all); ``limits``: the run's limits, which the whole team shares (default: limits_for the provider).

    On Cutroom's own model reading on the processor (cpu_model) the team costs minutes - a Director round and a
    prompt per member, each read from its start (audit item 8): when every model of the team is that one, one
    planner plans (run) and its plan says so; when only the Director's is, the members are chosen by rules
    (_Team.by_rules). On the graphics card, Ollama or a paid service the team stays."""
    if goal not in auto_plan.GOALS:
        raise ProviderError(f"Unknown Auto Edit goal '{goal}'.")
    if ctx.playbook:  # The brief and a playbook: short closed questions; Cutroom compiles the edit (no members).
        return playbook_run(provider, project, goal, ctx, limits=limits, progress=progress,
                            cancel_event=cancel_event, resume_event=resume_event, sequence=sequence, clock=clock)
    if ctx.recipe and goal == "polish":
        # The recipe is one request for the words; Cutroom builds the rest (no Director, no members' plans).
        return recipe_run(provider, project, ctx, limits=limits, progress=progress, cancel_event=cancel_event,
                          resume_event=resume_event, sequence=sequence, clock=clock)
    if all(cpu_model(item) for item in (provider, *(providers or {}).values())):
        plan, trace = run(provider, project, goal, ctx, limits=limits, progress=progress, cancel_event=cancel_event,
                          resume_event=resume_event, sequence=sequence, clock=clock)
        plan.notes.insert(0, ONE_PLANNER_NOTE)
        trace.note = " ".join(plan.notes)
        return plan, trace
    project = auto_plan.plan_base(project, goal)  # As run(): a derived goal plans on its new sequence's start.
    team = _Team(provider, project, goal, ctx, roles=roles, providers=providers, limits=limits, progress=progress,
                 cancel_event=cancel_event, resume_event=resume_event, sequence=sequence, clock=clock)
    return team.run()


def rule_uses(trace: Trace) -> dict:
    """Usage statistics for the rule store from a finished run: in effect, blocked steps, findings."""
    uses: dict[str, dict] = {}
    for step in trace.steps:
        for rule_id in step.rules:
            entry = uses.setdefault(rule_id, {"used": 0, "blocked": 0, "found": 0})
            if step.kind == "act":
                entry["blocked"] += 1
            elif step.kind == "observe":
                entry["found"] += 1
    for rule_id in trace.rules_used:
        uses.setdefault(rule_id, {"used": 0, "blocked": 0, "found": 0})["used"] = 1
    return uses


def report_failure(data_dir, goal: str, provider_id: str, error: Exception | str, *, role: str = ROLE) -> None:
    """A failed run writes an issue report (the agent role is part of it: "planner", or "team" for run_team)."""
    try:
        from issue_reports import IssueReports
        IssueReports(data_dir).report(category="model", title=f"Auto Edit ({role}) could not plan", severity="warning",
                                      where=f"agent_runtime / {goal}", what_ran={"goal": goal, "provider": provider_id,
                                                                                 "role": role},
                                      what_happened={"error": str(error)},
                                      next_step="See the Why tab of the run; check the model settings and retry.")
    except Exception:  # noqa: BLE001 - reporting must never break the window
        pass


__all__ = ["Context", "DIRECTOR_TRANSCRIPT", "FeedbackHistory", "Limits", "MERGE_ORDER", "ONE_PLANNER_NOTE",
           "OWN_ROUNDS", "PLANNERS", "ROLE", "ROLES",
           "Role", "Stopped", "Trace", "TraceStep", "TraceStore", "changed_ranges", "cpu_model", "critic",
           "director_choice", "director_request", "director_schema", "for_model", "limits_for", "look", "merge",
           "new_findings", "own_fix", "report_failure", "role_commands", "role_context", "role_of", "rule_roles",
           "rule_uses", "rules_for", "rules_run", "run", "run_team", "self_fix", "spell_steps", "validate_steps"]
