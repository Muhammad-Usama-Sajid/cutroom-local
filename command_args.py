"""JSON arguments to Python objects for commands run from plans, the CLI and agents.

Most command parameters are plain JSON (numbers, text, lists). A few take objects in Python: a media record
(Source), a title or shape (Graphic), effects (Effect), a composition (Project). Plans give these as JSON:
    Source   {"path": "D:/talk.mp4"} (probed) or a full Source record
    Graphic  a Graphic record ({"kind": "text", "text": "...", ...})
    Effect   a list of effect records
    Project  a project record (compositions)
Everything else passes through unchanged and is checked by command_layer.validate.
"""

from __future__ import annotations

import inspect


def _annotation_text(spec, name: str) -> str:
    from project import Editor
    function = getattr(Editor, spec.method)
    original = getattr(function, "__wrapped_command__", function)
    parameter = inspect.signature(original).parameters.get(name)
    if parameter is None or parameter.annotation is inspect.Parameter.empty:
        return ""
    annotation = parameter.annotation
    return annotation if isinstance(annotation, str) else getattr(annotation, "__name__", str(annotation))


def _source(value):
    from project import Source
    if isinstance(value, Source):
        return value
    if isinstance(value, dict) and set(value) <= {"path"} and value.get("path"):
        from media_engine import probe_media
        return probe_media(value["path"])
    if isinstance(value, str):
        from media_engine import probe_media
        return probe_media(value)
    if isinstance(value, dict):
        return Source.from_dict(value) if hasattr(Source, "from_dict") else Source(**value)
    raise ValueError("A media argument needs a file path or a media record.")


def _graphic(value):
    from effects import Graphic, graphic_from_dict
    if isinstance(value, Graphic):
        return value
    if isinstance(value, dict):
        return graphic_from_dict(value)
    raise ValueError("A graphic argument needs a graphic record.")


def _effects(value):
    from effects import Effect, effect_from_dict
    if not isinstance(value, list):
        raise ValueError("Effects must be a list of effect records.")
    return [item if isinstance(item, Effect) else effect_from_dict(item) for item in value]


def _project(value):
    from project import Project
    if isinstance(value, Project):
        return value
    if isinstance(value, dict):
        return Project.from_dict(value)
    raise ValueError("A composition argument needs a project record.")


def coerce(spec, args: dict) -> dict:
    """Turn JSON values into the objects the command's method expects."""
    converted = dict(args)
    for name, value in args.items():
        text = _annotation_text(spec, name)
        if value is None:
            continue
        if "Source" in text:
            converted[name] = _source(value)
        elif "Graphic" in text:
            converted[name] = _graphic(value)
        elif "Effect" in text:
            converted[name] = _effects(value)
        elif text.startswith("Project") or name == "child":
            converted[name] = _project(value)
    return converted


__all__ = ["coerce"]
