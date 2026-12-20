"""Learning from corrections (Continue Build Instructions section 2: "Record the difference between the proposed plan
and the final timeline. Periodically suggest new rules ... for the owner to confirm"; the addendum's learning
principles: the model never retrains, nothing becomes a rule without the owner's approval, and everything learned
is visible, editable and reversible).

Recorded in <data>/ai/corrections.jsonl: each applied plan (its goal and every proposal with its confidence and
whether the owner kept it, under the plan's run id) and the changes the owner made by hand in the Auto Edit sequence
afterwards (each with the run id of the plan it follows). Suggestions come from repetition across plans (MIN_TIMES
plans or more: one plan with three unticked splits, or three hand edits after one plan, is ONE correction):

    "avoid"  a kind of proposal the owner unticks again and again for a goal
    "add"    a change the owner makes by hand after a goal's plan again and again

An accepted suggestion becomes a preference (<data>/ai/preferences.json) that every later plan for that goal is
told; a preference can be switched off or deleted at any time, and a dismissed suggestion is not offered again.

Plan version 2, B5 (section 6.4 row 10): the owner's past choices also teach the planner directly.
- examples(): a few short examples of what the owner kept, left out or changed by hand afterwards - the most
  relevant (this goal, a command offered now) and the most recent first - go into the prompt (examples_text).
- calibration(): after CALIBRATE_AFTER decisions, a simple reliability table per kind of step (the command) says
  which share of the proposals the owner accepted, for each band of the model's own confidence; the confidence the
  owner is shown becomes that share (calibrate). Below CALIBRATE_AFTER decisions nothing changes. A decision is a
  recorded proposal: accepted when it was kept and not changed by hand afterwards (a later edit of the same kind
  within CORRECTED_WITHIN_MS of where it acted, after the same plan), not accepted otherwise. The model's own
  confidence is what is recorded and binned, so the shown value never feeds back into the table.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
from pathlib import Path
import time
import uuid

MIN_TIMES = 3
CALIBRATE_AFTER = 50        # Decisions before any shown confidence changes.
KIND_MIN = 10               # Decisions of one kind of step before its row of the table is used.
BAND_MIN = 5                # Decisions in one confidence band before the band's own share is used.
BANDS = 5                   # The model's confidence in fifths: 0-0.2, 0.2-0.4, ... 0.8-1.0.
CORRECTED_WITHIN_MS = 2000  # A hand edit of the same kind this close to a kept proposal corrected it.
EXAMPLES = 4                # Past choices shown in a prompt at most.
EXAMPLE_REASON_CHARS = 70


@dataclass
class Calibration:
    """The reliability table: {command: {"all": [accepted, total], band: [accepted, total]}} over ``decisions``
    decisions in all."""
    decisions: int
    rows: dict = field(default_factory=dict)

    def confidence(self, command: str, model_confidence: float) -> float | None:
        """The share accepted for a proposal of ``command`` the model was ``model_confidence`` sure of: its band's
        share when the band has BAND_MIN decisions, else the kind's share; None when the kind has under KIND_MIN."""
        row = self.rows.get(command)
        if row is None or row["all"][1] < KIND_MIN:
            return None
        band = row.get(_band(model_confidence))
        accepted, total = band if band is not None and band[1] >= BAND_MIN else row["all"]
        return round(accepted / total, 2)


def _band(confidence: float) -> int:
    try:
        value = float(confidence)
    except (TypeError, ValueError):
        value = 0.5
    return min(BANDS - 1, max(0, int(value * BANDS)))


def _own(proposal: dict) -> bool:
    """Cutroom's own fix steps (a fade at every cut, the Brand Kit) are not the model's choices."""
    return bool(proposal.get("own")) or str(proposal.get("reason", "")).startswith("Rule '")


class Learning:
    def __init__(self, data_dir):
        self.folder = Path(data_dir) / "ai"

    # ----- the record
    def _append(self, entry: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / "corrections.jsonl", "a", encoding="utf-8") as stream:
            stream.write(json.dumps({**entry, "time": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False) + "\n")

    def entries(self) -> list[dict]:
        try:
            lines = (self.folder / "corrections.jsonl").read_text(encoding="utf-8").splitlines()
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

    def record_plan(self, plan, accepted: list[int], **evidence) -> str:
        """An applied plan: every proposal and whether the owner kept it. ``evidence`` (Vidu's suggestion cards,
        step 10): project, project_id, sequence, run - and each proposal keeps where it acted and why. Returns the
        plan's run id (the trace's, or one made here), which the followups of this plan carry."""
        kept = set(accepted)
        run = str(evidence.get("run") or "") or f"plan-{uuid.uuid4().hex[:12]}"
        self._append({"type": "plan", "goal": plan.goal, "provider": plan.provider,
                      **{key: value for key, value in evidence.items() if value}, "run": run, "proposals": [
                          _proposal(step, index in kept) for index, step in enumerate(plan.steps) if not step.error]})
        return run

    def record_followup(self, goal: str, command_id: str, **evidence) -> None:
        """A change the owner made by hand after a goal's plan; ``evidence``: run (the plan's id from record_plan),
        project, project_id, sequence, at_ms, args, pictures (before / after thumbnails)."""
        self._append({"type": "after", "goal": goal, "cmd": command_id,
                      **{key: value for key, value in evidence.items() if value not in (None, "", [], {})}})

    # ----- preferences and decisions
    def _read(self, name: str) -> dict:
        try:
            value = json.loads((self.folder / name).read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, name: str, value: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_text(json.dumps(value, indent=1, ensure_ascii=False), encoding="utf-8")

    def preferences(self) -> list[dict]:
        return list(self._read("preferences.json").get("items", []))

    def suggestions(self, min_times: int = MIN_TIMES) -> list[dict]:
        """Patterns seen often enough, not yet accepted or dismissed."""
        import command_layer
        decided = set(self._read("preferences.json").get("decided", []))
        unticked, followed = Counter(), defaultdict(set)
        for number, entry in enumerate(self.entries()):
            if entry.get("type") == "plan" and entry.get("chosen_by") != "cutroom":
                # One plan counts once per kind of proposal, however many of them it had unticked. A plan Cutroom's
                # own threshold applied (direct apply: chosen_by "cutroom") teaches nothing here - the owner did
                # not untick anything (architecture audit, 17 Nov 2026: the threshold fed itself).
                for command in {p.get("cmd") for p in entry.get("proposals", []) if not p.get("kept")}:
                    unticked[(entry.get("goal"), command)] += 1
            elif entry.get("type") == "after":
                # Hand edits count once per plan they follow (a record without its plan, from before the run id
                # was kept, counts on its own).
                followed[(entry.get("goal"), entry.get("cmd"))].add(entry.get("run") or f"#{number}")
        added = Counter({key: len(plans) for key, plans in followed.items()})
        result = []
        for kind, counter in (("avoid", unticked), ("add", added)):
            for (goal, command), count in counter.most_common():
                if count < min_times or not goal or not command:
                    continue
                ident = f"{kind}:{goal}:{command}"
                if ident in decided:
                    continue
                spec = command_layer.REGISTRY.get(command)
                title = spec.title if spec else command
                text = (f"Do not propose '{title}' unless the material clearly needs it." if kind == "avoid"
                        else f"Also do '{title}' when it fits; the editor usually adds it afterwards.")
                why = (f"You unticked '{title}' in {count} plans" if kind == "avoid"
                       else f"You added '{title}' by hand after {count} Auto Edit plans")
                result.append({"id": ident, "goal": goal, "kind": kind, "cmd": command, "count": count,
                               "text": text, "why": why})
        return result

    def accept(self, suggestion: dict, text: str = "") -> dict:
        data = self._read("preferences.json")
        item = {"id": suggestion["id"], "goal": suggestion["goal"], "text": (text or suggestion["text"]).strip()[:300],
                "enabled": True, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "why": suggestion.get("why", "")}
        data.setdefault("items", []).append(item)
        data["decided"] = sorted(set(data.get("decided", [])) | {suggestion["id"]})
        self._write("preferences.json", data)
        return item

    def dismiss(self, suggestion_id: str) -> None:
        data = self._read("preferences.json")
        data["decided"] = sorted(set(data.get("decided", [])) | {suggestion_id})
        self._write("preferences.json", data)

    def set_enabled(self, preference_id: str, enabled: bool) -> None:
        data = self._read("preferences.json")
        for item in data.get("items", []):
            if item.get("id") == preference_id:
                item["enabled"] = bool(enabled)
        self._write("preferences.json", data)

    def delete(self, preference_id: str) -> None:
        """Forget a preference; its pattern may be suggested again later."""
        data = self._read("preferences.json")
        data["items"] = [item for item in data.get("items", []) if item.get("id") != preference_id]
        data["decided"] = [ident for ident in data.get("decided", []) if ident != preference_id]
        self._write("preferences.json", data)

    def prompt_lines(self, goal: str) -> str:
        """What every plan for ``goal`` is told (the owner's accepted, switched-on preferences)."""
        lines = [item["text"] for item in self.preferences() if item.get("enabled") and item.get("goal") == goal]
        return ("The editor's preferences (follow them):\n" + "\n".join(f"- {line}" for line in lines)) if lines else ""

    # ----- the owner's past choices as examples, and calibrated confidence (plan v2 B5)
    def decisions(self, entries: list[dict] | None = None) -> list[dict]:
        """Every recorded proposal of a model, oldest first: {"goal", "cmd", "confidence" (the model's own),
        "kept", "corrected", "accepted", "reason", "order"} - accepted when kept and not changed by hand afterwards
        (a hand edit of the same kind of change, after the same plan, within CORRECTED_WITHIN_MS)."""
        from auto_plan import group_of
        entries = self.entries() if entries is None else entries
        edits = defaultdict(list)
        for entry in entries:
            if entry.get("type") == "after" and entry.get("run"):
                edits[entry["run"]].append((group_of(str(entry.get("cmd", ""))), _number(entry.get("at_ms"))))
        result = []
        for order, entry in enumerate(entries):
            if entry.get("type") != "plan":
                continue
            later = edits.get(entry.get("run"), [])
            by_cutroom = entry.get("chosen_by") == "cutroom"
            for proposal in entry.get("proposals", []):
                command = str(proposal.get("cmd", ""))
                if not command or _own(proposal):
                    continue
                kept = bool(proposal.get("kept"))
                if by_cutroom and not kept:
                    continue  # Left out by Cutroom's own threshold, not by the owner: no decision of his.
                at = _number(proposal.get("at_ms"))
                corrected = kept and any(group == group_of(command) and abs(where - at) <= CORRECTED_WITHIN_MS
                                         for group, where in later)
                try:
                    confidence = min(1.0, max(0.0, float(proposal.get("confidence", 0.5))))
                except (TypeError, ValueError):
                    confidence = 0.5
                result.append({"goal": entry.get("goal", ""), "cmd": command, "confidence": confidence,
                               "kept": kept, "corrected": corrected, "accepted": kept and not corrected,
                               "reason": str(proposal.get("reason", "")), "order": order})
        return result

    def calibration(self) -> Calibration | None:
        """The reliability table of the owner's decisions; None below CALIBRATE_AFTER decisions (nothing changes)."""
        decisions = self.decisions()
        if len(decisions) < CALIBRATE_AFTER:
            return None
        rows: dict = {}
        for decision in decisions:
            row = rows.setdefault(decision["cmd"], {"all": [0, 0]})
            for key in ("all", _band(decision["confidence"])):
                cell = row.setdefault(key, [0, 0])
                cell[0] += int(decision["accepted"])
                cell[1] += 1
        return Calibration(len(decisions), rows)

    def calibrate(self, steps, table: Calibration | None = None) -> list[tuple[int, float, float]]:
        """The shown confidence of each model step becomes the measured share accepted (Calibration.confidence);
        the model's own value stays in step.model_confidence. Cutroom's own fix steps and kinds without enough
        decisions keep theirs. Returns [(step index, before, after)] of the changed ones."""
        table = table if table is not None else self.calibration()
        if table is None:
            return []
        changed = []
        for index, step in enumerate(steps):
            if getattr(step, "own_fix", False):
                continue
            own = getattr(step, "model_confidence", None)
            model = step.confidence if own is None else own
            shown = table.confidence(step.cmd, model)
            if shown is None:
                continue
            step.model_confidence = model
            if shown != step.confidence:
                changed.append((index, step.confidence, shown))
                step.confidence = shown
        return changed

    def examples(self, goal: str, commands=None, limit: int = EXAMPLES) -> list[str]:
        """At most ``limit`` short lines of the owner's past choices: proposals kept, left out or changed by hand
        afterwards, and changes added by hand after a plan - this goal's first (and of those, the ones whose command
        is offered now: ``commands``), then other goals' with a command offered now; the most recent first in each."""
        from auto_plan import GOALS
        entries = self.entries()
        offered = set(commands) if commands is not None else None
        candidates = []

        def add(order: int, entry_goal: str, command: str, verdict: str, reason: str = "") -> None:
            if entry_goal == goal:
                tier = 0 if offered is None or command in offered else 1
            elif offered is not None and command in offered:
                tier = 2
            else:
                return
            reason = " ".join(reason.split())
            if len(reason) > EXAMPLE_REASON_CHARS:
                reason = reason[:EXAMPLE_REASON_CHARS - 3].rstrip() + "..."
            line = f"- {verdict}: {command}" + (f' - "{reason}"' if reason else "")
            if entry_goal != goal and entry_goal in GOALS:
                line += f" ({GOALS[entry_goal][0]})"
            candidates.append((tier, -order, line))
        for decision in self.decisions(entries):
            verdict = ("Changed by hand afterwards" if decision["corrected"] else "Kept" if decision["kept"]
                       else "Left out")
            add(decision["order"], decision["goal"], decision["cmd"], verdict, decision["reason"])
        for order, entry in enumerate(entries):
            if entry.get("type") == "after" and entry.get("cmd"):
                add(order, entry.get("goal", ""), str(entry["cmd"]), "Added by hand after a plan")
        lines, seen = [], set()
        for _tier, _order, line in sorted(candidates):
            if line not in seen:
                seen.add(line)
                lines.append(line)
            if len(lines) >= limit:
                break
        return lines

    def examples_text(self, goal: str, commands=None, limit: int = EXAMPLES) -> str:
        """The prompt's section of the owner's past choices ("" when there are none)."""
        lines = self.examples(goal, commands, limit)
        if not lines:
            return ""
        return ("The editor's past choices (the most relevant and recent first; follow the editor's taste, not "
                "these times):\n" + "\n".join(lines))


def _number(value) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _proposal(step, kept: bool) -> dict:
    """One proposal of an applied plan as recorded: the model's own confidence (the shown one too when calibration
    changed it), whether it was kept, where it acted and why; Cutroom's own fixes are marked; a beat when set."""
    own = getattr(step, "model_confidence", None)
    record = {"cmd": step.cmd, "confidence": step.confidence if own is None else own, "kept": kept,
              "at_ms": _where(step), "reason": str(step.reason)[:160]}
    if own is not None and own != step.confidence:
        record["shown"] = step.confidence
    if getattr(step, "own_fix", False):
        record["own"] = True
    if getattr(step, "beat", ""):
        record["beat"] = step.beat
    return record


def _where(step) -> int:
    """Where a proposal acts on the timeline (its first time argument), for the evidence of a suggestion."""
    args = step.args if isinstance(step.args, dict) else {}
    for key in ("start_ms", "position_ms", "at_ms"):
        if isinstance(args.get(key), int):
            return args[key]
    ranges = args.get("ranges")
    if isinstance(ranges, list) and ranges and isinstance(ranges[0], (list, tuple)) and ranges[0]:
        return int(ranges[0][0]) if isinstance(ranges[0][0], (int, float)) else 0
    return 0


__all__ = ["CALIBRATE_AFTER", "Calibration", "Learning", "MIN_TIMES"]
