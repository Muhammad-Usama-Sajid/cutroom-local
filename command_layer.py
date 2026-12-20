"""One command layer (owner's Continue Build Instructions, section 1): every change to a project is a named command.

The Editor's editing methods ARE the commands. Each is registered with an id ("timeline.split"), a plain-language
description, a "use when" line, typed parameters (taken from the method's signature, with ranges and choices where
given), a result, whether it can be reversed, goal tags and a test example (command_catalog.py holds that metadata).
install() wraps the methods in place - wrap, don't rebuild: a menu, a dialog, an extension or Auto Edit calling
editor.split_clip(...) goes through one path (run, time, record, log) and behaves exactly as before; only the
outermost call of a nested chain is recorded.

Kept small on purpose (the owner's rule: look up, validate, run, record the inverse, log - nothing else; Fable
reviews every change to it). The inverse is the undo step the command's change went into: Editor._change keeps
exactly what the command touched (history_patch.py) and names the command on that step. The independent project
validator, the round-trip tests and the stress tests check it from outside.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import functools
import hashlib
import inspect
import json
import time
import traceback
import typing
from typing import Any, Callable

API_VERSION = 1


@dataclass(frozen=True)
class Param:
    name: str
    kind: str                     # "int", "float", "str", "bool", "list", "dict", "object" or "any"
    required: bool = True
    default: Any = None
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple = ()
    description: str = ""

    def as_dict(self) -> dict:
        data = {"name": self.name, "type": self.kind, "required": self.required}
        if not self.required:
            data["default"] = self.default if _jsonable(self.default) else repr(self.default)
        for key in ("minimum", "maximum", "description"):
            if getattr(self, key) not in (None, ""):
                data[key] = getattr(self, key)
        if self.choices:
            data["choices"] = list(self.choices)
        return data


@dataclass(frozen=True)
class CommandSpec:
    id: str                       # "area.verb", stable: plans, recipes and logs refer to it
    method: str                   # Editor method it wraps
    title: str
    description: str
    use_when: str
    params: tuple[Param, ...]
    result: str
    reversible: bool = True
    destructive: bool = False     # Removes or replaces content: AI plans always need review
    goals: tuple[str, ...] = ()
    example: dict = field(default_factory=dict)   # {"fixture": name, "args": {...}, "expect": "..."}

    def as_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "description": self.description, "use_when": self.use_when,
                "params": [p.as_dict() for p in self.params], "result": self.result, "reversible": self.reversible,
                "destructive": self.destructive, "goals": list(self.goals), "example": self.example}


@dataclass
class CommandRecord:
    """One executed command, as kept in the editor's command history and written to the execution log."""
    id: str
    args: dict
    source: str
    started: float
    duration_ms: float
    changed: bool
    revision_before: int
    revision_after: int
    error: str = ""
    group: str = ""
    trace: str = ""               # Traceback of an unexpected failure (for issue reports)


REGISTRY: dict[str, CommandSpec] = {}
_BY_METHOD: dict[str, CommandSpec] = {}
_LISTENERS: list[Callable[[CommandRecord, Any, Any], None]] = []  # (record, project_before, project_after)
# Watchers see the editor and both ends of an outermost command: (editor, "before", record) with the arguments
# bound and the revision before it, then (editor, "after", record) with the result (the write-ahead command
# journal, command_journal.py, puts the first on disk before the command runs).
_WATCHERS: list[Callable[[Any, str, CommandRecord], None]] = []


class CommandError(ValueError):
    """A command could not be found or its arguments are not valid; safe to show the user."""


def _jsonable(value) -> bool:
    try:
        json.dumps(value)
        return True
    except (TypeError, ValueError):
        return False


_KINDS = {int: "int", float: "float", str: "str", bool: "bool", list: "list", dict: "dict", tuple: "list"}


def _kind_of(annotation) -> str:
    if isinstance(annotation, str):
        text = annotation.replace(" ", "")
        for name, kind in (("bool", "bool"), ("int", "int"), ("float", "float"), ("str", "str"), ("list", "list"),
                           ("dict", "dict"), ("tuple", "list")):
            if text.split("|")[0].startswith(name):
                return kind
        return "object" if annotation else "any"
    origin = typing.get_origin(annotation) or annotation
    return _KINDS.get(origin, "any" if annotation is inspect.Parameter.empty else "object")


def params_of(function, overrides: dict | None = None) -> tuple[Param, ...]:
    """Parameters from the method's signature; overrides add ranges, choices and descriptions."""
    overrides = overrides or {}
    params = []
    for name, parameter in inspect.signature(function).parameters.items():
        if name == "self" or parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        extra = overrides.get(name, {})
        required = parameter.default is inspect.Parameter.empty
        params.append(Param(name, extra.get("kind", _kind_of(parameter.annotation)), required,
                            None if required else parameter.default, extra.get("minimum"), extra.get("maximum"),
                            tuple(extra.get("choices", ())), extra.get("description", "")))
    return tuple(params)


def register(spec: CommandSpec) -> CommandSpec:
    if spec.id in REGISTRY and REGISTRY[spec.id].method != spec.method:
        raise CommandError(f"Command id already used: {spec.id}")
    REGISTRY[spec.id] = spec
    _BY_METHOD[spec.method] = spec
    return spec


def unregister(command_id: str) -> None:
    """Remove a command (extensions being removed, tests). The wrapped method stays callable as before."""
    spec = REGISTRY.pop(command_id, None)
    if spec is not None and _BY_METHOD.get(spec.method) is spec:
        del _BY_METHOD[spec.method]


def get(command_id: str) -> CommandSpec:
    try:
        return REGISTRY[command_id]
    except KeyError as error:
        raise CommandError(f"Unknown command: {command_id}") from error


def add_listener(listener: Callable[[CommandRecord, Any, Any], None]) -> None:
    """Called after every recorded command (the execution log and issue reports attach here)."""
    if listener not in _LISTENERS:
        _LISTENERS.append(listener)


def remove_listener(listener) -> None:
    if listener in _LISTENERS:
        _LISTENERS.remove(listener)


def add_watcher(watcher: Callable[[Any, str, CommandRecord], None]) -> None:
    """Called with (editor, "before", record) before every outermost command runs and (editor, "after", record)
    after it; the record of "before" has no result yet (duration 0, revisions equal)."""
    if watcher not in _WATCHERS:
        _WATCHERS.append(watcher)


def remove_watcher(watcher) -> None:
    if watcher in _WATCHERS:
        _WATCHERS.remove(watcher)


def _tell_watchers(editor, phase: str, record: CommandRecord) -> None:
    for watcher in tuple(_WATCHERS):
        try:
            watcher(editor, phase, record)
        except Exception:  # A watcher (the journal) must never break an edit.
            pass


# ----------------------------------------------------------------------------- wrapping the Editor
def _wrap(spec: CommandSpec, original: Callable) -> Callable:
    signature = inspect.signature(original)

    @functools.wraps(original)
    def command(editor, *args, **kwargs):
        if getattr(editor, "_command_depth", 0):
            return original(editor, *args, **kwargs)  # Inside another command: part of it, not recorded.
        editor._command_depth = 1
        editor._active_command = spec.id  # The undo step its changes go into lists it (Editor._change).
        editor._command_serial = getattr(editor, "_command_serial", 0) + 1
        source = getattr(editor, "_command_source", "") or "direct"
        before, revision = editor.project, editor.revision
        try:
            bound = signature.bind(editor, *args, **kwargs).arguments
            arguments = {k: v for k, v in bound.items() if k != "self"}
        except TypeError:
            arguments = {"args": list(args), **kwargs}
        if _WATCHERS:
            _tell_watchers(editor, "before", CommandRecord(spec.id, arguments, source, time.time(), 0.0, False,
                                                            revision, revision, "",
                                                            getattr(editor, "_command_group", "") or ""))
        started = time.perf_counter()
        error = trace = ""
        try:
            return original(editor, *args, **kwargs)
        except Exception as failure:
            error = f"{type(failure).__name__}: {failure}"
            if not isinstance(failure, ValueError):  # Refusals need no traceback; bugs do.
                trace = traceback.format_exc()
            raise
        finally:
            editor._command_depth = 0
            editor._active_command = ""
            record = CommandRecord(spec.id, arguments, source, time.time(), (time.perf_counter() - started) * 1000,
                                   editor.revision != revision, revision, editor.revision, error,
                                   getattr(editor, "_command_group", "") or "", trace)
            history = getattr(editor, "command_history", None)
            if history is not None:
                history.append(record)
                del history[:-500]
            for listener in tuple(_LISTENERS):
                try:
                    listener(record, before, editor.project)
                except Exception:  # A listener (log, issue report) must never break an edit.
                    pass
            if _WATCHERS:
                _tell_watchers(editor, "after", record)

    command.__command_spec__ = spec
    command.__wrapped_command__ = original
    return command


# Undo, redo and History jumps are recorded and logged like commands (undo itself is built on the command history:
# each step holds its commands' inverse), but they are not plan commands - a plan cannot undo - so they are not
# registered and not in the catalog.
HISTORY_ACTIONS = {"undo": ("history.undo", "Undo"), "redo": ("history.redo", "Redo"),
                   "go_to_history": ("history.go_to", "Go to a History entry")}


def install(editor_class, specs) -> None:
    """Register ``specs`` and wrap their Editor methods in place (idempotent)."""
    for spec in specs:
        register(spec)
        current = getattr(editor_class, spec.method)
        original = getattr(current, "__wrapped_command__", current)
        setattr(editor_class, spec.method, _wrap(spec, original))
    for method, (command_id, title) in HISTORY_ACTIONS.items():
        current = getattr(editor_class, method, None)
        if current is not None:
            original = getattr(current, "__wrapped_command__", current)
            spec = CommandSpec(command_id, method, title, f"{title}.", "Recorded in the log; not a plan command.",
                               params_of(original), "none")
            setattr(editor_class, method, _wrap(spec, original))


@contextmanager
def source(editor, name: str):
    """Mark where the commands inside come from (menu, auto_edit, recipe, extension:<id>, cli...)."""
    previous = getattr(editor, "_command_source", "")
    editor._command_source = name
    try:
        yield editor
    finally:
        editor._command_source = previous


# ----------------------------------------------------------------------------- running by id (plans, CLI, agents)
def validate(spec: CommandSpec, args: dict) -> dict:
    """Check names, types, ranges and choices of JSON-style arguments; returns the checked arguments as given. A
    parameter left out is not filled in: the method's own default applies when it runs."""
    if not isinstance(args, dict):
        raise CommandError(f"{spec.id}: arguments must be an object.")
    known = {p.name: p for p in spec.params}
    unknown = sorted(set(args) - set(known))
    if unknown:
        raise CommandError(f"{spec.id}: unknown argument(s) {', '.join(unknown)}.")
    checked = {}
    for param in spec.params:
        if param.name not in args:
            if param.required:
                raise CommandError(f"{spec.id}: '{param.name}' is required.")
            continue
        value = args[param.name]
        if value is None and not param.required:
            checked[param.name] = value
            continue
        if param.kind == "int" and (isinstance(value, bool) or not isinstance(value, int)):
            if isinstance(value, float) and value.is_integer():
                value = int(value)
            else:
                raise CommandError(f"{spec.id}: '{param.name}' must be a whole number.")
        elif param.kind == "float" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise CommandError(f"{spec.id}: '{param.name}' must be a number.")
        elif param.kind == "str" and not isinstance(value, str):
            raise CommandError(f"{spec.id}: '{param.name}' must be text.")
        elif param.kind == "bool" and not isinstance(value, bool):
            raise CommandError(f"{spec.id}: '{param.name}' must be true or false.")
        elif param.kind == "list" and not isinstance(value, (list, tuple)):
            raise CommandError(f"{spec.id}: '{param.name}' must be a list.")
        elif param.kind == "dict" and not isinstance(value, dict):
            raise CommandError(f"{spec.id}: '{param.name}' must be an object.")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if param.minimum is not None and value < param.minimum:
                raise CommandError(f"{spec.id}: '{param.name}' must be at least {param.minimum}.")
            if param.maximum is not None and value > param.maximum:
                raise CommandError(f"{spec.id}: '{param.name}' must be at most {param.maximum}.")
        if param.choices and value not in param.choices:
            raise CommandError(f"{spec.id}: '{param.name}' must be one of {', '.join(map(str, param.choices))}.")
        checked[param.name] = value
    return checked


def run(editor, command_id: str, args: dict | None = None, *, source_name: str = "plan"):
    """Run one registered command by id with JSON-style arguments (validated first)."""
    spec = get(command_id)
    checked = validate(spec, args or {})
    with source(editor, source_name):
        return getattr(editor, spec.method)(**checked)


def dry_run(editor, command_id: str, args: dict | None = None) -> dict:
    """What the command would change, without changing anything: it runs on a private copy."""
    from project import Editor
    spec = get(command_id)
    checked = validate(spec, args or {})
    scratch = Editor(editor.project)  # One copy: the constructor makes it (clone_data).
    before = scratch.project
    try:
        with source(scratch, "dry_run"):
            result = getattr(scratch, spec.method)(**checked)
    except Exception as error:
        return {"command": command_id, "ok": False, "error": f"{type(error).__name__}: {error}", "changes": []}
    from project_diff import describe, diff
    changes = diff(before, scratch.project)
    return {"command": command_id, "ok": True, "result": result if _jsonable(result) else repr(result),
            "changes": changes, "summary": describe(changes)}


@contextmanager
def group(editor, label: str):
    """Several commands as ONE undo step (an Auto Edit apply, a recipe run). Nested groups join the outer one."""
    if getattr(editor, "_command_group", ""):
        yield editor
        return
    editor.begin_group(label)
    try:
        yield editor
    finally:
        editor.end_group()


# ----------------------------------------------------------------------------- the catalog for AI models
def catalog() -> dict:
    """Every registered command as data (Markdown and JSON are generated from this), with a version hash."""
    commands = [REGISTRY[key].as_dict() for key in sorted(REGISTRY)]
    digest = hashlib.sha256(json.dumps(commands, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return {"format": "cutroom-command-catalog", "api_version": API_VERSION, "version": digest, "commands": commands}


def catalog_markdown(data: dict | None = None) -> str:
    data = data or catalog()
    lines = [f"# Cutroom command catalog (version {data['version']})", "",
             "Every change to a project is one of these commands. Plans list them as "
             '{"cmd": id, "args": {...}, "reason": "...", "confidence": 0-1}.', ""]
    for command in data["commands"]:
        lines += [f"## {command['id']} - {command['title']}", "", command["description"], "",
                  f"Use when: {command['use_when']}", ""]
        if command["params"]:
            lines.append("| Parameter | Type | Required | Notes |")
            lines.append("| --- | --- | --- | --- |")
            for param in command["params"]:
                notes = [param.get("description", "")]
                if "minimum" in param or "maximum" in param:
                    notes.append(f"range {param.get('minimum', '')}..{param.get('maximum', '')}")
                if "choices" in param:
                    notes.append("one of " + ", ".join(map(str, param["choices"])))
                if not param["required"]:
                    notes.append(f"default {param.get('default')}")
                lines.append(f"| {param['name']} | {param['type']} | {'yes' if param['required'] else 'no'} | "
                             f"{'; '.join(n for n in notes if n)} |")
            lines.append("")
        flags = [f"result: {command['result']}", "reversible" if command["reversible"] else "not reversible"]
        if command["destructive"]:
            flags.append("removes or replaces content: an AI edit with it is undoable and checkpointed")
        if command["goals"]:
            flags.append("goals: " + ", ".join(command["goals"]))
        lines += ["; ".join(flags), ""]
    return "\n".join(lines)


__all__ = ["API_VERSION", "Param", "CommandSpec", "CommandRecord", "CommandError", "REGISTRY", "register", "unregister",
           "get", "install", "params_of", "validate", "run", "dry_run", "group", "source", "catalog",
           "catalog_markdown", "add_listener", "remove_listener", "add_watcher", "remove_watcher"]
