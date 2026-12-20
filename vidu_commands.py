"""Vidu's registered commands (owner's Build Addendum r3 section 12.4: rule.create, rule.update, rule.disable,
rule.delete, rule.suggest and rule.approve are registered commands with test examples, so the Self-Test covers them;
section 2.4: an explicit "remember this" command).

They change Vidu's data, not the project: they are logged like every command but make no undo step (their own undo
is the rule and memory history: rollback in the Rules and Memory tabs). An Editor finds the data through its
``vidu`` attribute (the Self-Test and the tests give each fixture its own temporary data) or, in the app, through
Editor.vidu_default, which the window sets to the owner's data.
"""

from __future__ import annotations

import atexit
from pathlib import Path
import shutil
import tempfile

from vidu import AGENT_NAME


class ViduData:
    """Everything Vidu learns, for one data folder: rules, memory, suggestions, the run log (all under
    <data>/vidu) and the record of corrections (<data>/ai, ai_learning.Learning)."""

    def __init__(self, data_dir: Path | str, *, learning=None, tools=None):
        from ai_learning import Learning
        from auto_plan import ToolMemory
        from rules_engine import RuleStore
        from vidu_memory import MemoryStore
        from vidu_suggestions import RunLog, Suggestions
        self.data_dir = Path(data_dir)
        self.folder = self.data_dir / "vidu"
        self.learning = learning or Learning(self.data_dir)
        self.tools = tools or ToolMemory(self.data_dir)
        self.rules = RuleStore(self.folder)
        self.memory = MemoryStore(self.folder)
        self.runs = RunLog(self.folder)
        self.suggestions = Suggestions(self.folder, self.learning, self.rules, self.memory, self.runs)
        self.migrate()

    def migrate(self) -> int:
        """Once: the preferences accepted in What Auto Edit Learned (step 9) become rules (approved suggestions)."""
        marker = self.folder / "migrated-preferences"
        if marker.exists():
            return 0
        count = 0
        try:
            preferences = self.learning._read("preferences.json")
        except Exception:  # noqa: BLE001 - nothing to migrate
            preferences = {}
        for item in preferences.get("items", []):
            ident = str(item.get("id", ""))
            kind, _sep, rest = ident.partition(":")
            goal, _sep, command = rest.partition(":")
            if kind not in ("avoid", "add") or not goal or not command:
                continue
            try:
                self.rules.create({
                    "id": "", "name": f"{'Avoid' if kind == 'avoid' else 'Always'} '{command}' ({goal})",
                    "description": item.get("text", ""), "kind": "preference" if kind == "avoid" else "procedure",
                    "area": "Your rules", "scope": {"type": "goal", "value": goal},
                    "action": {"avoid_command" if kind == "avoid" else "add_command": command},
                    "status": "active" if item.get("enabled", True) else "disabled", "source": "suggestion",
                    "basis": f"Accepted in What Auto Edit Learned ({item.get('created', '')}): {item.get('why', '')}"})
                count += 1
            except ValueError:
                continue
        data = self.suggestions._read()
        for ident in preferences.get("decided", []):
            accepted = any(item.get("id") == ident for item in preferences.get("items", []))
            data["decisions"].setdefault(ident, {"status": "approved" if accepted else "rejected", "count": 0,
                                                 "date": "migrated"})
        self.suggestions._write(data)
        self.folder.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{count} preference(s) became rules.\n", encoding="utf-8")
        return count


def _vidu(editor) -> ViduData:
    data = getattr(editor, "vidu", None) or getattr(type(editor), "vidu_default", None)
    if data is None:
        raise ValueError(f"{AGENT_NAME}'s rules and memory are not open here.")
    return data


# ----------------------------------------------------------------------------- the commands (Editor methods)
def rule_create(self, name: str, description: str, kind: str = "preference", action: dict | None = None,
                scope: dict | None = None, area: str = "Your rules", priority: int = 50) -> str:
    """Create a rule of the owner's (active at once). Returns its id."""
    return _vidu(self).rules.create({"id": "", "name": name, "description": description, "kind": kind,
                                     "area": area, "scope": scope or {"type": "all"}, "action": action or {},
                                     "priority": priority, "source": "owner"}).id


def rule_update(self, rule_id: str, changes: dict) -> int:
    """Change a rule (starter rules too); the previous version stays in its history. Returns the new version."""
    return _vidu(self).rules.update(rule_id, changes).version


def rule_disable(self, rule_id: str, disabled: bool = True) -> str:
    """Switch a rule off (or on again with disabled false). Returns its status."""
    return _vidu(self).rules.set_status(rule_id, "disabled" if disabled else "active").status


def rule_delete(self, rule_id: str) -> str:
    """Delete a rule (it can be restored from the Rules tab). Returns its id."""
    return _vidu(self).rules.delete(rule_id).id


def rule_suggest(self) -> list:
    """The suggestions waiting for a decision now (ids), worked out from the corrections and runs."""
    return [card.id for card in _vidu(self).suggestions.all()]


def rule_approve(self, suggestion_id: str, edited: dict | None = None) -> str:
    """Approve a waiting suggestion (optionally edited first): it becomes a rule or a memory. Returns its id."""
    data = _vidu(self)
    card = next((card for card in data.suggestions.all() if card.id == suggestion_id), None)
    if card is None:
        raise ValueError(f"There is no suggestion '{suggestion_id}' waiting.")
    return getattr(data.suggestions.approve(card, edited), "id", "")


def memory_remember(self, text: str, kind: str = "note", data: dict | None = None, tags: list | None = None,
                    project_only: bool = False) -> str:
    """Remember something the owner says (a spelling, a person and title, a term, a dislike). Returns its id."""
    scope = {"type": "project", "value": self.project.id} if project_only else {"type": "user"}
    return _vidu(self).memory.add({"id": "", "kind": kind, "text": text, "data": data or {}, "tags": tags or [],
                                   "scope": scope, "source": "remember"}).id


def memory_forget(self, memory_id: str) -> str:
    """Forget a memory (its effect is gone from the next run; the history keeps it for rollback)."""
    return _vidu(self).memory.delete(memory_id).id


METHODS = {"rule_create": rule_create, "rule_update": rule_update, "rule_disable": rule_disable,
           "rule_delete": rule_delete, "rule_suggest": rule_suggest, "rule_approve": rule_approve,
           "memory_remember": memory_remember, "memory_forget": memory_forget}


def attach(editor_class) -> None:
    """Give the Editor class Vidu's command methods (once; command_layer.install wraps them like every command)."""
    if getattr(editor_class, "vidu_default", "missing") == "missing":
        editor_class.vidu_default = None
    for name, function in METHODS.items():
        current = getattr(editor_class, name, None)
        if current is None:
            setattr(editor_class, name, function)


# ----------------------------------------------------------------------------- the fixture of their test examples
_FIXTURE_DIRS: list[Path] = []


def _cleanup() -> None:
    for folder in _FIXTURE_DIRS:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(_cleanup)


def fixture_data() -> ViduData:
    """A temporary data folder with corrections that make one suggestion: Auto Edit's 'Clean a talk' proposed an
    added transition that was unticked three times in two projects."""
    import json
    import time
    folder = Path(tempfile.mkdtemp(prefix="cutroom-vidu-fixture-"))
    _FIXTURE_DIRS.append(folder)
    (folder / "ai").mkdir(parents=True, exist_ok=True)
    lines = []
    for number, project in enumerate(("Talk 1", "Talk 2", "Talk 2")):
        lines.append(json.dumps({"type": "plan", "goal": "clean_talk", "provider": "fixture", "project": project,
                                 "project_id": project.replace(" ", "-").lower(), "sequence": "Sequence 1",
                                 "proposals": [{"cmd": "transition.add", "confidence": 0.5, "kept": False,
                                                "at_ms": 1000 * (number + 1), "reason": "A soft transition."}],
                                 "time": time.strftime("%Y-%m-%d %H:%M:%S")}))
    (folder / "ai" / "corrections.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ViduData(folder)


__all__ = ["METHODS", "ViduData", "attach", "fixture_data"]
