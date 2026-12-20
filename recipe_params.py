"""Recipe parameters (Continue Build Instructions section 2: "A recipe is a saved command chain with parameters ...
Run it on one file or a batch; share it as a file").

When a recipe is saved from the latest changes, the clip and track ids its steps name become parameters -
"{{clip}}", "{{clip_2}}", "{{track}}" - whose defaults are the original ids. In the project the recipe came from it
runs as recorded; in another project (or on a batch of files) the run asks which clip or track each parameter is,
the selected clip first. A parameter's value replaces the whole argument it stands for (never part of a text).
"""

from __future__ import annotations

from copy import deepcopy
import re

_PLACEHOLDER = re.compile(r"^\{\{([a-z][a-z0-9_]{0,30})\}\}$")


class ParameterError(ValueError):
    """Readable; safe to show."""


def parameterize(steps: list[dict], project) -> tuple[list[dict], list[dict]]:
    """(steps with ids replaced by placeholders, the parameters) for the project the steps were recorded in."""
    clips = {clip.id: clip for clip in project.clips}
    tracks = {track.id: track for track in project.tracks}
    names: dict[str, str] = {}
    params: list[dict] = []

    def describe(kind: str, ident: str) -> str:
        if kind == "clip":
            clip = clips[ident]
            return clip.label or project.source(clip.source_id).name
        return tracks[ident].name

    def walk(value):
        if isinstance(value, str) and (value in clips or value in tracks):
            if value not in names:
                kind = "clip" if value in clips else "track"
                count = sum(1 for param in params if param["kind"] == kind)
                name = kind if count == 0 else f"{kind}_{count + 1}"
                names[value] = name
                params.append({"name": name, "kind": kind, "default": value,
                               "title": f"{kind.capitalize()} {count + 1} (was \"{describe(kind, value)}\")"})
            return "{{" + names[value] + "}}"
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        return value
    return [{**step, "args": walk(deepcopy(step.get("args", {})))} for step in steps], params


def defaults(params: list[dict], project) -> tuple[dict, list[dict]]:
    """({name: value} for parameters whose default fits this project, [parameters still to choose])."""
    clips = {clip.id for clip in project.clips}
    tracks = {track.id for track in project.tracks}
    values, missing = {}, []
    for param in params or []:
        present = clips if param.get("kind") == "clip" else tracks if param.get("kind") == "track" else set()
        if param.get("default") in present:
            values[param["name"]] = param["default"]
        else:
            missing.append(param)
    return values, missing


def for_one_clip(params: list[dict], project) -> dict:
    """Values for a project that holds one file (a batch run, a watched folder): every clip parameter is that clip,
    every track parameter its track. Defaults that fit the project win."""
    values, missing = defaults(params, project)
    main = next((clip for clip in project.clips if not clip.is_group), None)
    for param in missing:
        if main is None:
            break
        values[param["name"]] = main.id if param.get("kind") == "clip" else main.track_id
    return values


def bind(steps: list[dict], values: dict) -> list[dict]:
    """The steps with every placeholder replaced by its value."""
    def walk(value):
        if isinstance(value, str):
            match = _PLACEHOLDER.match(value)
            if match:
                if match.group(1) not in values:
                    raise ParameterError(f"Choose the {match.group(1).replace('_', ' ')} for this recipe.")
                return values[match.group(1)]
            return value
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        return value
    return [{**step, "args": walk(deepcopy(step.get("args", {})))} for step in steps]


def placeholders_in(steps: list[dict]) -> set[str]:
    found = set()

    def walk(value):
        if isinstance(value, str):
            match = _PLACEHOLDER.match(value)
            if match:
                found.add(match.group(1))
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for item in value.values():
                walk(item)
    for step in steps:
        walk(step.get("args", {}))
    return found


__all__ = ["ParameterError", "bind", "defaults", "for_one_clip", "parameterize", "placeholders_in"]
