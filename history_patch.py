"""Undo history that keeps only what each command changed (owner's Continue Build Instructions, section 1 item 3).

"Undo and redo rebuilt on commands. Each command records its inverse. A group of commands (an Auto Edit apply, a
recipe run) is one undo step." Until now every step of history held a whole copy of the project: 50 renames on the
1-hour benchmark project held 148 MB. A step now holds an inverse patch - the earlier values of exactly the project
fields, clips, tracks, sources, markers and dictionary entries its command touched - and undo rebuilds the earlier
project from the current one. The patch is worked out from the projects before and after the command, so every
command, extension edit and Auto Edit plan gets an exact inverse without hand-written undo code.

    patch = make_patch(before, after)           # {} when nothing changed
    restored, redo = apply_patch(after, patch)  # restored equals before, list and key order included;
                                                # apply_patch(restored, redo) gives after again

Committed projects are never changed in place (Editor._change edits copies of the records it reaches and shares
the others), so a rebuilt project shares its unchanged clips with the project it replaces, and a patch only ever
holds values that are in no live project. make_patch and apply_patch look closely only at the records that are not
the very same objects (at C speed for the others): a step's cost follows its change, not the project's size.
"""

from __future__ import annotations

from dataclasses import fields
from itertools import compress, repeat
from operator import is_, is_not
from typing import Any


class _Missing:
    __slots__ = ()

    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()  # "This field or key did not exist" (patches never hold it as a real value).


class HistoryMismatch(RuntimeError):
    """The project is not the one this patch was made for (it was changed outside the editor)."""


class HistoryStep:
    """One step of undo (or redo) history.

    patch     leads from the current project to the neighbouring state (None while a group is still open)
    snapshot  the whole neighbouring project: an open group's starting point, or a check copy (Editor.check_history)
    commands  ids of the registered commands this step holds, in order (a group holds several)
    """
    __slots__ = ("label", "patch", "snapshot", "commands", "serial")

    def __init__(self, label: str, patch: dict | None = None, snapshot: Any = None, commands: list | None = None):
        self.label = label
        self.patch = patch
        self.snapshot = snapshot
        self.commands = list(commands or ())
        self.serial = 0  # The command run that last added to this step (so one run is listed once).

    def __repr__(self) -> str:
        return f"HistoryStep({self.label!r}, commands={self.commands})"


_FIELDS: dict[type, tuple[str, ...]] = {}


def _field_names(cls: type) -> tuple[str, ...]:
    names = _FIELDS.get(cls)
    if names is None:
        names = _FIELDS[cls] = tuple(item.name for item in fields(cls))
    return names


def _ids(items: list) -> list | None:
    """The ids of a list of records with unique text ids, or None for any other kind of list. At C speed: a long
    talk's history step looks at thousands of clips that its command did not change."""
    if not all(hasattr(kind, "__dataclass_fields__") for kind in set(map(type, items))):
        return None
    ids = list(map(getattr, items, repeat("id"), repeat(None)))
    if ids and set(map(type, ids)) != _TEXT:
        return None
    return ids if len(set(ids)) == len(ids) else None


_TEXT = {str}


def _data(item) -> dict:
    """A record's data attributes; underscore attributes are caches and never part of history."""
    return {name: value for name, value in item.__dict__.items() if name[:1] != "_"}


def _item_patch(before, after) -> tuple:
    """How to rebuild record ``before`` from ``after`` (same id): its differing fields, or the whole record."""
    if type(before) is not type(after) or not hasattr(before, "__dict__") or not hasattr(after, "__dict__"):
        return ("whole", before)
    old, new = _data(before), _data(after)
    if old.keys() != new.keys():
        return ("whole", before)
    return ("fields", {name: value for name, value in old.items()
                       if value is not new[name] and value != new[name]})


def _list_patch(before: list, after: list) -> tuple:
    old_ids, new_ids = _ids(before), _ids(after)
    if old_ids is None or new_ids is None:
        return ("value", before)
    if old_ids == new_ids:
        now_items = after
    else:
        current = dict(zip(new_ids, after))
        now_items = list(map(current.get, old_ids, repeat(MISSING)))
    changes = {}
    # Only the records that are not the very same objects can differ (a change shares what it did not touch).
    for position in compress(range(len(before)), map(is_not, now_items, before)):
        identifier, item, now = old_ids[position], before[position], now_items[position]
        if now is MISSING:
            changes[identifier] = ("whole", item)
        elif now != item:
            changes[identifier] = _item_patch(item, now)
    return ("list", None if old_ids == new_ids else tuple(old_ids), changes)


def _dict_patch(before: dict, after: dict) -> tuple:
    changes = {key: value for key, value in before.items()
               if key not in after or (after[key] is not value and after[key] != value)}
    return ("dict", None if list(before) == list(after) else tuple(before), changes)


def make_patch(before, after) -> dict:
    """The inverse of the change ``before`` -> ``after`` (two projects): what apply_patch needs to rebuild
    ``before`` from ``after``. Empty when they are equal."""
    patch = {}
    old_state, new_state = before.__dict__, after.__dict__
    for name in _field_names(type(before)):
        old, new = old_state.get(name, MISSING), new_state.get(name, MISSING)
        if old is new or (old is not MISSING and new is not MISSING and old == new):
            continue
        if type(old) is list and type(new) is list:
            patch[name] = _list_patch(old, new)
        elif type(old) is dict and type(new) is dict:
            patch[name] = _dict_patch(old, new)
        else:
            patch[name] = ("value", old)
    return patch


def _rebuild(item, changed: dict) -> tuple:
    """A copy of ``item`` with the patched fields set back; returns (copy, the fields' values in ``item``)."""
    state = _data(item)
    undo = {}
    for name, value in changed.items():
        undo[name] = state.get(name, MISSING)
        if value is MISSING:
            state.pop(name, None)
        else:
            state[name] = value
    copy = type(item).__new__(type(item))
    copy.__dict__.update(state)
    return copy, undo


def _apply_list(name: str, current, order, changes: dict) -> tuple:
    if type(current) is not list:
        raise HistoryMismatch(f"The project's {name} are not a list any more.")
    by_id = dict(zip(map(getattr, current, repeat("id"), repeat(None)), current))
    if len(by_id) != len(current):
        raise HistoryMismatch(f"The project's {name} have repeated ids.")
    if order is None and not changes.keys() <= by_id.keys():
        raise HistoryMismatch(f"The project's {name} are not the ones this step was made for.")
    ids = order if order is not None else list(by_id)
    # Every record as it is now (at C speed); then only the positions a change or a missing record concerns.
    result, undo = list(map(by_id.get, ids, repeat(MISSING))), {}
    concerned = set(compress(range(len(ids)), map(is_, result, repeat(MISSING))))
    if changes:
        concerned.update(compress(range(len(ids)), map(changes.__contains__, ids)))
    for position in sorted(concerned):
        identifier = ids[position]
        change, item = changes.get(identifier), result[position]
        if change is not None and change[0] == "whole":
            result[position] = change[1]
            if item is not MISSING:
                undo[identifier] = ("whole", item)
            continue
        if item is MISSING:
            raise HistoryMismatch(f"{name}: {identifier} is not in the project.")
        rebuilt, fields_undo = _rebuild(item, change[1])
        result[position] = rebuilt
        undo[identifier] = ("fields", fields_undo)
    undo_order = None
    if order is not None:
        kept = set(order)
        for identifier, item in by_id.items():
            if identifier not in kept:  # Added by the change: the redo patch brings it back.
                undo[identifier] = ("whole", item)
        if list(by_id) != list(order):
            undo_order = tuple(by_id)
    return result, ("list", undo_order, undo)


def _apply_dict(name: str, current, order, changes: dict) -> tuple:
    if type(current) is not dict:
        raise HistoryMismatch(f"The project's {name} is not a dictionary any more.")
    if order is None and not changes.keys() <= current.keys():
        raise HistoryMismatch(f"The project's {name} is not the one this step was made for.")
    keys = order if order is not None else list(current)
    result, undo = {}, {}
    for key in keys:
        if key in changes:
            result[key] = changes[key]
            if key in current:
                undo[key] = current[key]
        elif key in current:
            result[key] = current[key]
        else:
            raise HistoryMismatch(f"{name}: {key!r} is not in the project.")
    undo_order = None
    if order is not None:
        for key, value in current.items():
            if key not in result:
                undo[key] = value
        if list(current) != list(order):
            undo_order = tuple(current)
    return result, ("dict", undo_order, undo)


def apply_patch(project, patch: dict) -> tuple:
    """Rebuild the project ``patch`` was made from, using ``project`` (the state right after that change).

    Returns (rebuilt project, the patch that leads back to ``project``). ``project`` itself is not changed."""
    state = _data(project)  # The lookup indexes (underscore attributes) are rebuilt on first use.
    undo = {}
    for name, entry in patch.items():
        current, kind = state.get(name, MISSING), entry[0]
        if kind == "value":
            value, undo[name] = entry[1], ("value", current)
        elif kind == "list":
            value, undo[name] = _apply_list(name, current, entry[1], entry[2])
        elif kind == "dict":
            value, undo[name] = _apply_dict(name, current, entry[1], entry[2])
        else:
            raise HistoryMismatch(f"Unknown history entry {kind!r} for {name}.")
        if value is MISSING:
            state.pop(name, None)
        else:
            state[name] = value
    rebuilt = type(project).__new__(type(project))
    rebuilt.__dict__.update(state)
    return rebuilt, undo


def patch_size(patch: dict | None) -> int:
    """How many records and values a patch holds (the History panel's tooltip and the memory tests)."""
    if not patch:
        return 0
    total = 0
    for entry in patch.values():
        total += 1 if entry[0] == "value" else max(1, len(entry[2]))
    return total


__all__ = ["MISSING", "HistoryMismatch", "HistoryStep", "make_patch", "apply_patch", "patch_size"]
