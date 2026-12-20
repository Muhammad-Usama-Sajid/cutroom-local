"""'Vidu noticed' suggestions, the inbox and the "What's improving" report (owner's Build Addendum r3 section 12.3;
order of work step 10, Phase A).

When Vidu suggests (nothing becomes a rule without the owner's approval):
  - the owner corrects the same kind of decision again and again: after at least MIN_TIMES plans across at least
    MIN_PROJECTS projects (unticked proposals of a goal -> "avoid", the same change made by hand after a goal's plan
    -> "add"), from the record of ai_learning.Learning; one plan is one correction, however many of its proposals
    were unticked or hand edits followed it;
  - a self-check problem keeps coming back across runs (the run log, <data>/vidu/runs.jsonl): the planner is then
    told to check that rule before it answers;
  - a name's spelling is corrected in a caption or title: "Remember that X is spelled Y?" (a memory, saved only
    when the owner confirms; one correction is enough).
  (Edits that keep differing from the active Learn profile, and published-video results, become sources when Auto
  Edit plans with a Learn profile and when retention-aware editing exists - SKIPPED.md.)

A card shows what Vidu noticed in one sentence, the evidence (the corrections with project names, times and
before / after pictures where they were captured), the proposed rule in plain words and its exact form, its scope,
and a preview: what it would have changed on a recent project (a dry run). The owner approves (a rule or a memory),
edits then approves, rejects (not proposed again unless the evidence grows to STRONGER times what it was) or
reminds later (next session). The inbox holds the cards; at most SESSION_LIMIT new ones are announced per session,
after a review, never as pop-ups during editing.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import threading
import time
import uuid

MIN_TIMES = 3
MIN_PROJECTS = 2
SESSION_LIMIT = 3
STRONGER = 2.0           # A rejected pattern returns only with twice the evidence it had.
RECURRING_RUNS = 3       # A self-check problem in this many runs (of at least MIN_PROJECTS projects).
SESSION = uuid.uuid4().hex[:8]


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Suggestion:
    id: str                         # Stable for its pattern ("avoid:clean_talk:transition.add").
    kind: str                       # avoid / add / recurring / spelling / retire
    sentence: str                   # What Vidu noticed, in one plain sentence.
    proposal: dict                  # The rule (rules_engine.Rule fields) or the memory to store.
    target: str = "rule"            # rule / memory / retire
    evidence: list = field(default_factory=list)   # {"project", "sequence", "time", "at_ms", "what", "pictures"}
    count: int = 0
    projects: int = 0
    preview: dict = field(default_factory=dict)    # {"ok", "lines", "project"} from preview()

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Suggestion":
        return cls(**{key: value for key, value in data.items() if key in cls.__dataclass_fields__})

    def plain_rule(self) -> str:
        if self.target == "memory":
            return self.proposal.get("text", "")
        return f"{self.proposal.get('name', '')}: {self.proposal.get('description', '')}"

    def exact(self) -> str:
        keys = ("kind", "scope", "action", "condition") if self.target != "memory" else ("kind", "data", "scope")
        return json.dumps({key: self.proposal.get(key) for key in keys if self.proposal.get(key) is not None},
                          ensure_ascii=False, sort_keys=True)

    def scope_text(self) -> str:
        scope = self.proposal.get("scope") or {"type": "all"}
        kind, value = scope.get("type", "all"), scope.get("value", "")
        return {"all": "all videos", "user": "everywhere", "goal": f"the goal '{_goal_title(value)}'",
                "recipe": f"the recipe '{value}'", "brand_kit": f"the Brand Kit '{value}'",
                "channel": f"the channel '{value}'", "project": "this project"}.get(kind, "all videos")


def _goal_title(goal: str) -> str:
    try:
        from auto_plan import GOALS
        return GOALS.get(goal, (goal,))[0]
    except Exception:  # noqa: BLE001
        return goal


def _title(command_id: str) -> str:
    try:
        import command_catalog
        import command_layer
        command_catalog.install_commands()
        spec = command_layer.REGISTRY.get(command_id)
        return spec.title if spec else command_id
    except Exception:  # noqa: BLE001
        return command_id


class RunLog:
    """<data>/vidu/runs.jsonl: one line per Auto Edit run (goal, project, outcome, findings per rule, what was
    applied) - the self-check history for suggestions and the "What's improving" report."""

    KEEP = 2000

    def __init__(self, folder: Path | str):
        self.path = Path(folder) / "runs.jsonl"
        self._lock = threading.Lock()

    def append(self, entry: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(json.dumps({"time": _now(), **entry}, ensure_ascii=False) + "\n")

    def entries(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-self.KEEP:]
        except OSError:
            return []
        result = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                result.append(entry)
        return result

    def mark_applied(self, run_id: str, applied: int) -> None:
        self.append({"type": "applied", "run": run_id, "applied": applied})


class Suggestions:
    """Builds the cards from the records and keeps the owner's decisions (<data>/vidu/suggestions.json)."""

    def __init__(self, folder: Path | str, learning, rules, memory, runs: RunLog | None = None):
        self.folder = Path(folder)
        self.path = self.folder / "suggestions.json"
        self.learning, self.rules, self.memory = learning, rules, memory
        self.runs = runs or RunLog(folder)
        self._lock = threading.RLock()

    # ----- the decisions file
    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("decisions", {})
                data.setdefault("pending", [])
                data.setdefault("shown", {})
                return data
        except (OSError, ValueError):
            pass
        return {"decisions": {}, "pending": [], "shown": {}}

    def _write(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)

    # ----- spelling corrections (one is enough; saved only when confirmed)
    def note_spelling(self, wrong: str, right: str, *, project: str = "", at_ms: int = 0, before: str = "",
                      after: str = "", pictures: list | None = None) -> Suggestion | None:
        """A caption or title correction that looks like a spelling: a card asking to remember it."""
        ident = f"spelling:{wrong.casefold()}->{right.casefold()}"
        if any(memory.kind == "spelling" and right.casefold() == str(memory.data.get("right", "")).casefold()
               and wrong.casefold() in {item.casefold() for item in memory.data.get("wrong", [])}
               for memory in self.memory.items()):
            return None  # Already remembered.
        with self._lock:
            data = self._read()
            if data["decisions"].get(ident, {}).get("status") == "rejected":
                return None
            evidence = {"project": project, "time": _now(), "at_ms": at_ms, "what": f"'{before}' -> '{after}'",
                        "pictures": pictures or []}
            for item in data["pending"]:
                if item["id"] == ident:
                    item["evidence"] = (item.get("evidence", []) + [evidence])[-5:]
                    item["count"] = int(item.get("count", 1)) + 1
                    self._write(data)
                    return Suggestion.from_dict(item)
            from vidu import text
            from vidu_memory import spelling_text
            card = Suggestion(ident, "spelling", text("remember_spelling", wrong=wrong, right=right),
                              {"id": "", "kind": "spelling", "text": spelling_text([wrong], right), "source": "correction",
                               "data": {"right": right, "wrong": [wrong]}, "tags": ["captions", "lower thirds", "names"],
                               "scope": {"type": "user"}}, "memory", [evidence], 1, 1 if project else 0)
            data["pending"].append(card.to_dict())
            self._write(data)
            return card

    # ----- patterns from the records
    def _corrections(self) -> list[Suggestion]:
        entries = self.learning.entries() if self.learning is not None else []
        unticked, followed = defaultdict(list), defaultdict(dict)
        for number, entry in enumerate(entries):
            goal = entry.get("goal")
            if entry.get("type") == "plan":
                # One plan (one review) counts once per kind of proposal, however many of them were unticked.
                seen = set()
                for proposal in entry.get("proposals", []):
                    command = proposal.get("cmd")
                    if not proposal.get("kept") and command and command not in seen:
                        seen.add(command)
                        unticked[(goal, command)].append({**entry, "at_ms": proposal.get("at_ms", 0),
                                                          "what": proposal.get("reason", "")})
            elif entry.get("type") == "after" and entry.get("cmd"):
                # Hand edits count once per plan they follow (the run id from ai_learning.record_plan); a record
                # without it, from before the id was kept, counts on its own.
                followed[(goal, entry["cmd"])].setdefault(entry.get("run") or f"#{number}", entry)
        added = {key: list(by_plan.values()) for key, by_plan in followed.items()}
        cards = []
        for kind, groups in (("avoid", unticked), ("add", added)):
            for (goal, command), found in groups.items():
                projects = {item.get("project_id") or item.get("project") or "" for item in found} - {""}
                if not goal or len(found) < MIN_TIMES or len(projects) < MIN_PROJECTS:
                    continue
                title, goal_title = _title(command), _goal_title(goal)
                if kind == "avoid":
                    sentence = (f"You unticked '{title}' {len(found)} times in {len(projects)} projects when "
                                f"{goal_title} proposed it.")
                    proposal = {"name": f"Avoid '{title}' in {goal_title}", "kind": "preference", "area": "Your rules",
                                "description": f"Do not propose '{title}' for {goal_title} unless the material clearly "
                                               "needs it (it is proposed unticked).",
                                "action": {"avoid_command": command}, "scope": {"type": "goal", "value": goal},
                                "source": "suggestion"}
                else:
                    sentence = (f"After {goal_title}, you added '{title}' by hand {len(found)} times in "
                                f"{len(projects)} projects.")
                    common = Counter(json.dumps(item.get("args", {}), sort_keys=True) for item in found).most_common(1)
                    args = json.loads(common[0][0]) if common and common[0][1] >= 2 else {}
                    proposal = {"name": f"Always '{title}' after {goal_title}", "kind": "procedure",
                                "area": "Your rules", "description": f"Also do '{title}' when {goal_title} runs; the "
                                                                     "editor adds it afterwards every time.",
                                "action": {"add_command": command, **({"args": args} if args else {})},
                                "scope": {"type": "goal", "value": goal}, "source": "suggestion"}
                evidence = [{"project": item.get("project", ""), "sequence": item.get("sequence", ""),
                             "time": item.get("time", ""), "at_ms": item.get("at_ms", 0),
                             "what": item.get("what") or title, "pictures": item.get("pictures", [])}
                            for item in found[-6:]]
                cards.append(Suggestion(f"{kind}:{goal}:{command}", kind, sentence, proposal, "rule", evidence,
                                        len(found), len(projects)))
        return cards

    def _recurring(self) -> list[Suggestion]:
        runs = [entry for entry in self.runs.entries() if entry.get("type", "run") == "run"]
        seen = defaultdict(list)
        for entry in runs:
            for rule_id, count in (entry.get("findings") or {}).items():
                if count:
                    seen[(entry.get("goal", ""), rule_id)].append(entry)
        cards = []
        rules = {rule.id: rule for rule in self.rules.rules()} if self.rules is not None else {}
        for (goal, rule_id), found in seen.items():
            projects = {item.get("project_id") or item.get("project") or "" for item in found} - {""}
            rule = rules.get(rule_id)
            if rule is None or len(found) < RECURRING_RUNS or len(projects) < MIN_PROJECTS:
                continue
            goal_title = _goal_title(goal)
            sentence = (f"The self-check found '{rule.name}' problems in {len(found)} runs of {goal_title} "
                        f"({len(projects)} projects).")
            proposal = {"name": f"Check '{rule.name}' before answering", "kind": "procedure", "area": rule.area,
                        "description": f"When planning {goal_title}, check every step against '{rule.name}' "
                                       f"({rule.description}) before answering.",
                        "action": {"instruction": f"check:{rule.id}"}, "scope": {"type": "goal", "value": goal},
                        "source": "suggestion"}
            evidence = [{"project": item.get("project", ""), "time": item.get("time", ""), "at_ms": 0,
                         "what": f"{item['findings'][rule_id]} problem(s): " + "; ".join(
                             (item.get("examples") or {}).get(rule_id, [])[:2])} for item in found[-6:]]
            cards.append(Suggestion(f"recurring:{goal}:{rule_id}", "recurring", sentence, proposal, "rule", evidence,
                                    len(found), len(projects)))
        return cards

    def _retire(self) -> list[Suggestion]:
        """Approved rules that do not seem to help: the corrections they were made for keep coming."""
        if self.rules is None or self.learning is None:
            return []
        entries = self.learning.entries()
        cards = []
        for rule in self.rules.rules():
            if rule.source != "suggestion" or not rule.active:
                continue
            command = rule.action.get("add_command") or rule.action.get("avoid_command")
            if not command:
                continue
            after, plans = [], set()
            for number, entry in enumerate(entries):
                if entry.get("time", "") > rule.created and (
                        (entry.get("type") == "after" and entry.get("cmd") == command and "add_command" in rule.action)
                        or (entry.get("type") == "plan" and "avoid_command" in rule.action and any(
                            p.get("cmd") == command and not p.get("kept") for p in entry.get("proposals", [])))):
                    plan = entry.get("run") or f"#{number}"
                    if plan not in plans:  # Once per plan, as in _corrections.
                        plans.add(plan)
                        after.append(entry)
            if len(after) < MIN_TIMES:
                continue
            cards.append(Suggestion(f"retire:{rule.id}", "retire", f"The rule '{rule.name}' does not seem to help: "
                                    f"the same correction happened {len(after)} times since it was approved.",
                                    {"rule_id": rule.id, "name": rule.name, "description": "Switch this rule off "
                                     "(it stays in the Rules tab and can be switched on again).", "kind": rule.kind,
                                     "scope": rule.scope, "action": rule.action}, "retire",
                                    [{"project": entry.get("project", ""), "time": entry.get("time", ""), "at_ms": 0,
                                      "what": _title(command)} for entry in after[-6:]], len(after),
                                    len({entry.get("project", "") for entry in after})))
        return cards

    def all(self) -> list[Suggestion]:
        """Every current card (spellings first), without decided ones; a rejected pattern only returns with
        STRONGER times its evidence."""
        with self._lock:
            data = self._read()
        decisions = data["decisions"]
        cards = [Suggestion.from_dict(item) for item in data["pending"]]
        for card in self._corrections() + self._recurring() + self._retire():
            decision = decisions.get(card.id)
            if decision:
                status = decision.get("status")
                if status in ("approved", "retired"):
                    continue
                if status == "rejected" and card.count < STRONGER * max(1, int(decision.get("count", 0))):
                    continue
            cards.append(card)
        result = []
        for card in cards:
            decision = decisions.get(card.id, {})
            if decision.get("status") == "later" and decision.get("session") == SESSION:
                continue  # Remind later: the next session.
            result.append(card)
        return result

    def inbox(self) -> list[Suggestion]:
        """What the inbox shows this session: spellings, then at most SESSION_LIMIT rule cards (most evidence first)."""
        cards = self.all()
        spellings = [card for card in cards if card.kind == "spelling"]
        rules = sorted((card for card in cards if card.kind != "spelling"), key=lambda card: -card.count)
        return spellings + rules[:SESSION_LIMIT]

    def announce(self) -> list[Suggestion]:
        """After a review: the cards not announced before (at most SESSION_LIMIT per session), for one notice."""
        with self._lock:
            data = self._read()
            shown = data["shown"].setdefault(SESSION, [])
            fresh = [card for card in self.inbox() if card.id not in shown][:max(0, SESSION_LIMIT - len(shown))]
            shown += [card.id for card in fresh]
            data["shown"] = {SESSION: shown}  # Older sessions are forgotten.
            self._write(data)
            return fresh

    # ----- previews (a dry run on a recent project)
    def preview(self, card: Suggestion, project=None, *, latest_steps: list | None = None) -> dict:
        """What the proposal would have changed on ``project`` (the open one). Rules that change plans are shown on
        the latest plan of their goal (``latest_steps``: [{"cmd", "at_ms", "reason"}])."""
        name = getattr(project, "name", "")
        try:
            if card.kind == "spelling":
                count, examples = 0, []
                from vidu_memory import Memory
                memory = Memory.from_dict({**card.proposal, "id": "preview"})
                for source in getattr(project, "sources", []) if project is not None else []:
                    graphic = getattr(source, "graphic", None)
                    if graphic is None or graphic.kind != "text":
                        continue
                    new, ids = self.memory.spell(graphic.text, memories=[memory])
                    if ids:
                        count += 1
                        examples.append(f"'{graphic.text[:60]}' -> '{new[:60]}'")
                lines = [f"{count} caption(s) or title(s) in {name} would change."] + examples[:3] if project else \
                    ["Later auto captions, lower thirds and plans would use the right spelling."]
                return {"ok": True, "lines": lines, "project": name}
            if card.kind == "avoid":
                command = card.proposal["action"]["avoid_command"]
                hits = [step for step in latest_steps or [] if step.get("cmd") == command]
                return {"ok": True, "project": name, "lines": [f"In the latest plan of this goal, {len(hits)} "
                                                               f"proposal(s) of '{_title(command)}' would have started "
                                                               "unticked."] + [
                    f"- at {_clock(step.get('at_ms', 0))}: {step.get('reason', '')}" for step in hits[:4]]}
            if card.kind == "add" and project is not None:
                import command_layer
                from project import Editor
                command = card.proposal["action"]["add_command"]
                args = card.proposal["action"].get("args")
                if not args:
                    return {"ok": True, "project": name, "lines": [f"Plans of this goal would include "
                                                                   f"'{_title(command)}' (the model fills in where)."]}
                result = command_layer.dry_run(Editor(project), command, args)
                lines = result.get("summary") or [result.get("error", "")]
                return {"ok": bool(result.get("ok")), "project": name, "lines": [str(line) for line in lines[:6]]}
            if card.kind == "recurring":
                return {"ok": True, "project": name, "lines": ["The planner would be told to check this rule before "
                                                               "it answers; the problems below came back each time:"]
                        + [f"- {item.get('what', '')}" for item in card.evidence[-3:]]}
            if card.kind == "retire":
                return {"ok": True, "project": name, "lines": ["Plans would no longer follow this rule."]}
        except Exception as error:  # noqa: BLE001 - a preview that cannot run says so
            return {"ok": False, "project": name, "lines": [f"No preview: {error}"]}
        return {"ok": False, "project": name, "lines": ["Open a recent project to preview this rule."]}

    # ----- the owner's decisions
    def _decide(self, card: Suggestion, status: str, **extra) -> None:
        with self._lock:
            data = self._read()
            data["decisions"][card.id] = {"status": status, "count": card.count, "date": _now(), **extra}
            data["pending"] = [item for item in data["pending"] if item["id"] != card.id or status == "later"]
            self._write(data)

    def approve(self, card: Suggestion, edited: dict | None = None):
        """Approve (optionally edited): a rule, a memory, or a rule switched off. Returns what was stored."""
        proposal = {**card.proposal, **(edited or {})}
        if card.target == "memory":
            stored = self.memory.add({**proposal, "id": "", "source": "correction"})
        elif card.target == "retire":
            stored = self.rules.set_status(proposal["rule_id"], "disabled")
        else:
            stored = self.rules.create({**proposal, "id": "", "source": "suggestion",
                                        "basis": f"Vidu noticed: {card.sentence}"})
        self._decide(card, "approved", stored=getattr(stored, "id", ""))
        return stored

    def reject(self, card: Suggestion) -> None:
        self._decide(card, "rejected")

    def later(self, card: Suggestion) -> None:
        self._decide(card, "later", session=SESSION)


def _clock(ms) -> str:
    seconds = max(0, int(ms or 0)) / 1000
    return f"{int(seconds // 60):02d}:{seconds % 60:04.1f}"


# ----------------------------------------------------------------------------- "What's improving"
KINDS_OF_CORRECTION = {"Cuts": "cuts", "Captions": "captions", "Graphics": "graphics", "Sound": "audio",
                       "Zooms and motion": "graphics", "Transitions": "cuts", "Markers and structure": "cuts",
                       "Effects and other": "graphics"}


def improving(learning, rules, memory, tools, runs: RunLog) -> dict:
    """The report's data: corrections per video by kind over time, rules used most and rules that do not seem to
    help, new tools on trial and how their proposals were received, memories never used."""
    from auto_plan import group_of
    entries = learning.entries() if learning is not None else []
    videos, current = [], None
    for entry in entries:
        if entry.get("type") == "plan":
            current = {"time": entry.get("time", ""), "project": entry.get("project", ""), "goal": entry.get("goal", ""),
                       "cuts": 0, "captions": 0, "graphics": 0, "audio": 0}
            videos.append(current)
        elif entry.get("type") == "after" and current is not None and entry.get("goal") == current["goal"]:
            current[KINDS_OF_CORRECTION.get(group_of(entry.get("cmd", "")), "graphics")] += 1
    for video in videos:
        video["total"] = video["cuts"] + video["captions"] + video["graphics"] + video["audio"]
    trend = ""
    if len(videos) >= 4:
        half = len(videos) // 2
        early = sum(v["total"] for v in videos[:half]) / half
        late = sum(v["total"] for v in videos[half:]) / (len(videos) - half)
        trend = (f"Corrections per video: {early:.1f} in the first {half} videos, {late:.1f} in the last "
                 f"{len(videos) - half}" + (" - fewer, the edits are improving." if late < early else
                                            " - not fewer yet." if late > early else " - the same."))
    all_rules = rules.rules() if rules is not None else []
    used = sorted((rule for rule in all_rules if rule.stats.get("used", 0) or rule.stats.get("found", 0)),
                  key=lambda rule: -(rule.stats.get("used", 0) + rule.stats.get("blocked", 0)))[:6]
    unhelpful = [rule for rule in all_rules if rule.active and rule.stats.get("found", 0) >= 5
                 and rule.stats.get("blocked", 0) == 0]
    trial = []
    if tools is not None:
        data = tools._read()
        trusted = set(data.get("trusted", []))
        for command in sorted(set(data.get("seen", [])) - trusted):
            kept = unticked = 0
            for entry in entries:
                for proposal in entry.get("proposals", []) if entry.get("type") == "plan" else []:
                    if proposal.get("cmd") == command:
                        kept += bool(proposal.get("kept"))
                        unticked += not proposal.get("kept")
            trial.append({"cmd": command, "title": _title(command), "kept": kept, "unticked": unticked})
    runs_done = len([entry for entry in runs.entries() if entry.get("type", "run") == "run"]) if runs else 0
    unused = [item for item in (memory.items() if memory is not None else [])
              if not item.uses and runs_done >= 3]
    return {"videos": videos[-20:], "trend": trend, "rules_used": used, "rules_unhelpful": unhelpful,
            "trial_tools": trial, "memories_unused": unused, "runs": runs_done}


__all__ = ["MIN_PROJECTS", "MIN_TIMES", "RunLog", "SESSION_LIMIT", "STRONGER", "Suggestion", "Suggestions",
           "improving"]
