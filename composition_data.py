"""Editable embedded projects, validation budgets and timing-preserving nesting."""
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
import math

MAX_DEPTH = 8
MAX_NESTED_ITEMS = 5000
_validation = ContextVar("composition_validation", default=None)


def validation_scope(function):
    @wraps(function)
    def checked(project):
        state = _validation.get()
        root = state is None
        token = _validation.set({"ids": [], "remaining": MAX_NESTED_ITEMS}) if root else None
        state = _validation.get()
        try:
            if project.id in state["ids"] or len(state["ids"]) > MAX_DEPTH:
                raise ValueError("Composition recursion is cyclic or exceeds eight nested levels.")
            if not root:
                state["remaining"] -= sum(len(v) for v in (project.clips, project.sources) if isinstance(v, list))
                if state["remaining"] < 0:
                    raise ValueError("Nested compositions exceed the 5000-item validation budget.")
            state["ids"].append(project.id)
            try:
                return function(project)
            finally:
                state["ids"].pop()
        finally:
            if root:
                _validation.reset(token)
    return checked


def checked_project(data):
    from project import Project
    if not isinstance(data, dict):
        raise ValueError("A composition needs an editable embedded project.")
    return Project.from_dict(data)


def iter_sources(project):
    """Include embedded assets when protecting cache files/imported media."""
    for source in project.sources:
        yield source
        if source.is_composition:
            yield from iter_sources(checked_project(source.graphic.composition))


def create_composition(project, name, clip_ids):
    from effects import Graphic
    from layer_groups import descendants
    from project import Clip, Editor, Project, Source, Track, new_id
    if not isinstance(name, str) or not name.strip() or len(name) > 128 or not clip_ids:
        raise ValueError("Name the composition and select one or more layers.")
    members = [project.clip(cid) for cid in dict.fromkeys(clip_ids)]
    parent = members[0].parent_id
    if any(c.parent_id != parent for c in members):
        raise ValueError("Nest layers sharing one parent, or select complete visual groups.")
    selected = {c.id for c in members}
    for clip in members:
        if clip.is_group:
            selected.update(c.id for c in descendants(project, clip.id))
    expanded = [c for c in project.clips if c.id in selected]
    for clip in expanded:
        Editor._unlocked(project, clip.track_id, clip)
    # Source/edit positions remain milliseconds. A common integer boundary
    # preserves the original rational sequence phase without rounding clocks.
    quantum = (1000/project.frame_rate).numerator
    origin = min(c.start_ms for c in members)//quantum*quantum
    end = max(c.end_ms for c in expanded)
    child = Project.new(name.strip())
    child.width, child.height, child.fps = project.width, project.height, project.fps
    child.tracks = deepcopy(project.tracks)
    child.clips = deepcopy(expanded)
    for clip in child.clips:
        clip.start_ms -= origin
        if clip.id in {c.id for c in members}:
            clip.parent_id = ""
    used = {c.source_id for c in child.clips}
    child.sources = deepcopy([s for s in project.sources if s.id in used])
    child.validate()
    source_id, track_id, clip_id = new_id(), new_id(), new_id()
    graphic = Graphic(kind="composition", text="", composition=child.to_dict())
    project.sources.append(Source(source_id, "", name.strip(), "Graphic", end-origin, True, True,
                                  child.width, child.height, float(child.frame_rate), graphic=graphic))
    position = max(project.tracks.index(project.track(c.track_id)) for c in members)+1
    project.tracks.insert(position, Track(track_id, name.strip(), "Video"))
    project.clips = [c for c in project.clips if c.id not in selected]
    project.clips.append(Clip(clip_id, source_id, track_id, origin, 0, end-origin, parent_id=parent))
    return clip_id


def update_composition(project, source_id, child):
    child.validate()
    source = project.source(source_id)
    if not source.is_composition:
        raise ValueError("Select an editable composition.")
    from project import Editor
    for clip in project.clips:
        if clip.source_id == source_id:
            Editor._unlocked(project, clip.track_id, clip)
    source.graphic.composition = child.to_dict()
    source.name = child.name
    source.width, source.height, source.fps = child.width, child.height, float(child.frame_rate)
    source.duration_ms = max(1, child.duration_ms)
