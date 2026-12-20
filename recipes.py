"""Recipes (owner's Continue Build Instructions, section 2): a recipe is a saved chain of commands - the same
{"cmd": id, "args": {...}} steps as a plan for the command line, the MCP server or Auto Edit.

    store = RecipeStore(data_dir / "recipes")
    steps = steps_from_history(editor.command_history, 5)     # the last 5 changes, as steps
    store.save("Clean intro", "Trim the start and add a marker", steps)
    preview_steps(editor.project, steps)                      # what it would change, on a copy
    apply_steps(editor, steps, label="Recipe: Clean intro")   # one undo step; nothing changes if a step is refused

Steps that name a clip or a track are saved with parameters (recipe_params.py): in the project they came from the
recipe runs as recorded, elsewhere the run asks which clip (or, on a batch of files, takes each file's clip).
Files: <data>/recipes/<name>.cutroom-recipe.json.
"""

from __future__ import annotations

from dataclasses import is_dataclass
import json
from pathlib import Path
import re
import time

import command_catalog
import command_layer
from command_args import coerce

SUFFIX = ".cutroom-recipe.json"
FORMAT = "cutroom-recipe"
SKIPPED_COMMANDS = ("history.",)  # Undo and redo are recorded but are not plan commands.


class RecipeError(ValueError):
    """A recipe could not be saved, read or run; safe to show."""


def _plain(value):
    from project import plain_data
    if is_dataclass(value) and not isinstance(value, type):
        return plain_data(value)
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    return value


def steps_from_history(history, count: int) -> list[dict]:
    """The last ``count`` commands that changed the project, as recipe steps (oldest first)."""
    steps = []
    for record in reversed(history or []):
        if len(steps) >= count:
            break
        if not record.changed or record.error or record.id.startswith(SKIPPED_COMMANDS):
            continue
        args = _plain(record.args)
        try:
            json.dumps(args)
        except (TypeError, ValueError):
            continue  # Arguments that cannot be written down (rare objects) are left out.
        steps.append({"cmd": record.id, "args": args})
    return list(reversed(steps))


def _slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip()
    if not slug:
        raise RecipeError("Give the recipe a name (letters, numbers, spaces).")
    return slug[:80]


class RecipeStore:
    def __init__(self, folder: Path | str):
        self.folder = Path(folder)

    def path(self, name: str) -> Path:
        return self.folder / (_slug(name) + SUFFIX)

    def names(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        return sorted(path.name[:-len(SUFFIX)] for path in self.folder.glob("*" + SUFFIX))

    def save(self, name: str, description: str, steps: list[dict], params: list[dict] | None = None) -> Path:
        if not steps:
            raise RecipeError("A recipe needs at least one step.")
        self.folder.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT, "version": 1, "name": name.strip(), "description": description.strip(),
                "created": time.strftime("%Y-%m-%d %H:%M:%S"), "steps": steps, "params": list(params or [])}
        path = self.path(name)
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        return path

    def load(self, name_or_path) -> dict:
        path = Path(name_or_path) if str(name_or_path).endswith(SUFFIX) or Path(str(name_or_path)).is_file() \
            else self.path(str(name_or_path))
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RecipeError(f"The recipe could not be read: {error}") from error
        if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("steps"), list):
            raise RecipeError("This file is not a Cutroom recipe.")
        from headless import load_plan
        load_plan(data["steps"])  # Same step rules as plans.
        return data

    def delete(self, name: str) -> None:
        self.path(name).unlink(missing_ok=True)

    def import_file(self, path) -> str:
        data = self.load(path)
        self.save(data.get("name") or Path(path).stem, data.get("description", ""), data["steps"],
                  data.get("params", []))
        return data.get("name") or Path(path).stem

    def export_file(self, name: str, target) -> Path:
        data = self.load(name)
        target = Path(target)
        if not target.name.endswith(SUFFIX):
            target = target.with_name(target.name + SUFFIX) if not target.suffix else target
        target.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        return target


def apply_steps(editor, steps: list[dict], *, label: str = "Recipe", source: str = "recipe") -> list:
    """Run the steps as ONE undo step. If a step is refused, everything the recipe did is undone and dropped (not
    left on Redo) and RecipeError says which step and why. Refused inside an open undo group: the recipe's changes
    would join that group and could not be undone on their own."""
    command_catalog.install_commands()
    if getattr(editor, "_command_group", ""):
        raise RecipeError("A recipe cannot run inside another undo group.")
    results = []
    revision = editor.revision
    failure = None
    with command_layer.group(editor, label), command_layer.source(editor, source):
        for index, step in enumerate(steps):
            try:
                spec = command_layer.get(step["cmd"])
                args = coerce(spec, command_layer.validate(spec, step.get("args", {})))
                results.append(getattr(editor, spec.method)(**args))
            except Exception as error:  # noqa: BLE001 - reported with its step; the recipe is rolled back
                failure = f"Step {index + 1} ({step.get('cmd')}) was refused: {error}"
                break
    if failure is not None:
        if editor.revision != revision:
            # The group is one step, the newest: undone and dropped, so Redo cannot bring the partial recipe back.
            editor.discard_last_step()
        raise RecipeError(failure)
    return results


def preview_steps(project, steps: list[dict]) -> list[str]:
    """What the recipe would change, worked out on a private copy (nothing changes)."""
    from project import Editor
    from project_diff import describe, diff
    scratch = Editor(project)  # The constructor makes the private copy; the caller's project is only read.
    apply_steps(scratch, steps, label="Preview", source="dry_run")
    return describe(diff(project, scratch.project))


__all__ = ["RecipeError", "RecipeStore", "apply_steps", "preview_steps", "steps_from_history"]
