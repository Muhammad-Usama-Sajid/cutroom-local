"""What changed between two projects, as data and as plain sentences (dry runs, the command log, Auto Edit review).

Lists of objects with an ``id`` (sources, tracks, clips, markers, sequences...) are compared by id: added, removed,
changed (with the fields and their before / after values) and reordered. Other fields are compared as values.
Private fields (leading underscore: caches, indexes) are ignored. Independent of the command layer on purpose.
"""

from __future__ import annotations

import dataclasses
from typing import Any

_LIMIT = 80  # Characters kept from a long value in a change description.


def _short(value: Any):
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return value if len(value) <= _LIMIT else value[:_LIMIT - 1] + "…"
    if isinstance(value, (list, tuple)):
        return f"[{len(value)} items]"
    if isinstance(value, dict):
        return f"{{{len(value)} keys}}"
    if dataclasses.is_dataclass(value):
        return f"<{type(value).__name__}{' ' + str(getattr(value, 'id', '')) if hasattr(value, 'id') else ''}>"
    text = repr(value)
    return text if len(text) <= _LIMIT else text[:_LIMIT - 1] + "…"


def _name(item) -> str:
    for attribute in ("name", "label", "text", "path"):
        value = getattr(item, attribute, "")
        if isinstance(value, str) and value:
            return value if len(value) <= 40 else value[:39] + "…"
    return ""


def _fields(item):
    return [f.name for f in dataclasses.fields(item) if not f.name.startswith("_")]


def _identified(values) -> bool:
    return isinstance(values, list) and all(dataclasses.is_dataclass(v) and hasattr(v, "id") for v in values)


def diff(before, after) -> list[dict]:
    """Structural changes from ``before`` to ``after`` (two Project objects, or any dataclasses)."""
    changes: list[dict] = []
    for name in _fields(before):
        old, new = getattr(before, name), getattr(after, name, None)
        if old == new:
            continue
        if _identified(old) and _identified(new) and (old or new):
            old_by_id, new_by_id = {v.id: v for v in old}, {v.id: v for v in new}
            for key in [v.id for v in new if v.id not in old_by_id]:
                changes.append({"kind": name, "id": key, "change": "added", "name": _name(new_by_id[key])})
            for key in [v.id for v in old if v.id not in new_by_id]:
                changes.append({"kind": name, "id": key, "change": "removed", "name": _name(old_by_id[key])})
            for item in old:
                other = new_by_id.get(item.id)
                if other is None or other == item:
                    continue
                values = {field: [_short(getattr(item, field)), _short(getattr(other, field, None))]
                          for field in _fields(item) if getattr(item, field) != getattr(other, field, None)}
                changes.append({"kind": name, "id": item.id, "change": "changed", "name": _name(other),
                                "values": values})
            kept_old = [v.id for v in old if v.id in new_by_id]
            kept_new = [v.id for v in new if v.id in old_by_id]
            if kept_old != kept_new:
                changes.append({"kind": name, "change": "reordered"})
        else:
            changes.append({"kind": "project", "field": name, "change": "changed",
                            "values": {name: [_short(old), _short(new)]}})
    return changes


_SINGULAR = {"sources": "media", "tracks": "track", "clips": "clip", "markers": "marker", "sequences": "sequence",
             "audio_buses": "audio bus"}


def describe(changes: list[dict]) -> list[str]:
    """One plain sentence per change."""
    lines = []
    for change in changes:
        kind = _SINGULAR.get(change.get("kind", ""), change.get("kind", ""))
        label = f" '{change['name']}'" if change.get("name") else ""
        if change["change"] == "added":
            lines.append(f"Added {kind}{label}.")
        elif change["change"] == "removed":
            lines.append(f"Removed {kind}{label}.")
        elif change["change"] == "reordered":
            lines.append(f"Changed the order of the {change['kind'].replace('_', ' ')}.")
        elif change.get("kind") == "project":
            for field, (old, new) in change["values"].items():
                lines.append(f"Sequence {field.replace('_', ' ')}: {old} -> {new}.")
        else:
            parts = [f"{field.replace('_', ' ')} {old} -> {new}" for field, (old, new) in change["values"].items()]
            lines.append(f"Changed {kind}{label}: " + "; ".join(parts) + ".")
    return lines


def clock_text(ms) -> str:
    """A time as m:ss.s (0:42.5)."""
    ms = max(0, int(ms))
    return f"{ms // 60000}:{ms % 60000 / 1000:04.1f}"


_TIME_FIELDS = ("start_ms", "in_ms", "duration_ms", "effect_offset_ms", "position_ms")
_QUIET_FIELDS = ("_", "id")  # Never named in a change's sentence.


def _time_value(field: str, value):
    if field.endswith("_ms") and isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value / 1000:.1f} s"
    return _short(value)


def _what_changed(old, new) -> tuple[list[str], list[str]]:
    """(the fields that changed, one phrase per field: "duration 5.0 s -> 4.0 s")."""
    fields, phrases = [], []
    for field in _fields(old):
        if field == "id":
            continue
        before, after = getattr(old, field), getattr(new, field, None)
        if before == after:
            continue
        fields.append(field)
        name = field.removesuffix("_ms").replace("_", " ")
        phrases.append(f"{name} {_time_value(field, before)} -> {_time_value(field, after)}")
    return fields, phrases


def _join_time(removed, old_clips, kept) -> int:
    """Where a removed clip's place is on the finished timeline: the new start of the first kept clip that began
    at or after it and moved up (the gap closed), else its own start shifted like the kept clip before it."""
    following = [(old.start_ms, new.start_ms) for old, new in kept if old.start_ms >= removed.start_ms]
    if following:
        old_start, new_start = min(following)
        if new_start < old_start:
            return new_start
    previous = [(old.start_ms, new.start_ms - old.start_ms) for old, new in kept if old.start_ms <= removed.start_ms]
    shift = max(previous)[1] if previous else 0
    return max(0, removed.start_ms + shift)


def _reason_for(start: int, end: int, reasons) -> str:
    """The plan step's text that acted on [start, end): an overlapping one, else the nearest within 1.5 s."""
    best, best_distance = "", None
    for item in reasons or ():
        try:
            first, last, text = int(item[0]), int(item[1]), str(item[-1])
        except (TypeError, ValueError, IndexError):
            continue
        distance = 0 if first < end and start < last else min(abs(first - end), abs(start - last))
        if distance <= 1500 and (best_distance is None or distance < best_distance):
            best, best_distance = text, distance
    return best


def timeline_changes(before, after, *, reasons=()) -> list[dict]:
    """What an edit did to the timeline, for the changes overlay (plan v2 B5, section 6.4 row 3): one record per
    clip added, removed or changed, per marker added or removed, and per sequence setting (size, frame rate) that
    changed - never a clip that only moved up after a cut - each with the range it is about on the finished
    timeline (a removed clip: the join where its place closed, 250 ms either side) and the reason of the plan
    step that acted there (``reasons``: [(start_ms, end_ms, ..., text)], auto_plan.spans' entries). Records:
    {"change": "added" | "removed" | "changed", "kind": "clip" | "marker" | "sequence", "id", "name", "start_ms",
    "end_ms" (None for a setting), "text" (one plain sentence), "reason"}, in timeline order."""
    old_clips = {clip.id: clip for clip in getattr(before, "clips", [])}
    new_clips = {clip.id: clip for clip in getattr(after, "clips", [])}
    kept = [(old_clips[key], new_clips[key]) for key in old_clips if key in new_clips]
    records = []

    def add(change, kind, item, start, end, text, name=""):
        records.append({"change": change, "kind": kind, "id": getattr(item, "id", ""), "name": name or _name(item),
                        "start_ms": start, "end_ms": end, "text": text,
                        "reason": _reason_for(start, end, reasons) if start is not None else ""})

    def clip_name(project, clip) -> str:
        source = next((s for s in getattr(project, "sources", []) if s.id == clip.source_id), None)
        return _name(clip) or (_name(source) if source is not None else clip.id)

    for key, clip in new_clips.items():
        if key not in old_clips:
            name = clip_name(after, clip)
            add("added", "clip", clip, clip.start_ms, clip.end_ms,
                f"Added clip '{name}' ({clock_text(clip.start_ms)} - {clock_text(clip.end_ms)}).", name)
    for key, clip in old_clips.items():
        if key not in new_clips:
            name = clip_name(before, clip)
            join = _join_time(clip, old_clips, kept)
            add("removed", "clip", clip, max(0, join - 250), join + 250,
                f"Removed clip '{name}' ({(clip.end_ms - clip.start_ms) / 1000:.1f} s) at {clock_text(join)}.", name)
    for old, new in kept:
        if old == new:
            continue
        fields, phrases = _what_changed(old, new)
        if fields == ["start_ms"]:
            continue  # Moved up after a cut before it: the cut is the change, not this clip.
        name = clip_name(after, new)
        add("changed", "clip", new, new.start_ms, new.end_ms,
            f"Changed clip '{name}' ({clock_text(new.start_ms)} - {clock_text(new.end_ms)}): {'; '.join(phrases)}.",
            name)
    old_markers = {marker.id: marker for marker in getattr(before, "markers", [])}
    new_markers = {marker.id: marker for marker in getattr(after, "markers", [])}
    for key, marker in new_markers.items():
        if key not in old_markers:
            length = max(1, int(getattr(marker, "duration_ms", 0) or 0))
            add("added", "marker", marker, marker.position_ms, marker.position_ms + length,
                f"Added marker '{marker.name}' at {clock_text(marker.position_ms)}.", marker.name)
    for key, marker in old_markers.items():
        if key not in new_markers:
            add("removed", "marker", marker, max(0, marker.position_ms - 250), marker.position_ms + 250,
                f"Removed marker '{marker.name}' at {clock_text(marker.position_ms)}.", marker.name)
    for field in ("width", "height", "fps", "sequence_name"):
        old, new = getattr(before, field, None), getattr(after, field, None)
        if old != new and old is not None:
            records.append({"change": "changed", "kind": "sequence", "id": field, "name": field.replace("_", " "),
                            "start_ms": None, "end_ms": None, "reason": "",
                            "text": f"Sequence {field.replace('_', ' ')}: {_short(old)} -> {_short(new)}."})
    records.sort(key=lambda record: (record["start_ms"] is None, record["start_ms"] or 0, record["change"]))
    return records


__all__ = ["clock_text", "describe", "diff", "timeline_changes"]
