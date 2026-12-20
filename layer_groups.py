"""Visual parenting data/affine pose operations; no UI or media writes."""
from copy import deepcopy
import math


MAX_PARENT_DEPTH = 16


def ancestors(project, clip, by_id=None):
    if not clip.parent_id:
        return
    by_id = by_id if by_id is not None else {c.id: c for c in project.clips}
    seen = {clip.id}
    while clip.parent_id:
        parent = by_id.get(clip.parent_id)
        if parent is None or not parent.is_group:
            raise ValueError("A layer parent must refer to an existing visual group.")
        if parent.id in seen or len(seen) > MAX_PARENT_DEPTH:
            raise ValueError("Layer parenting has a cycle or exceeds 16 levels.")
        seen.add(parent.id)
        yield parent
        clip = parent


def descendants(project, group_id):
    by_id = {c.id: c for c in project.clips}
    for clip in project.clips:
        if any(parent.id == group_id for parent in ancestors(project, clip, by_id)):
            yield clip


def reconcile_spans(project):
    """Children retain absolute timeline time; group bounds follow their content.

    Extending an existing group's beginning compensates its animation offset,
    preserving its prior global clock. Moving a whole group moves all children
    first, so its local animation moves with the group instead.
    """
    children = {}
    for clip in project.clips:
        children.setdefault(clip.parent_id, []).append(clip)
    done, visiting = set(), set()
    def visit(group, depth=0):
        if group.id in visiting or depth > MAX_PARENT_DEPTH:
            raise ValueError("Layer parenting has a cycle or exceeds 16 levels.")
        if group.id in done:
            return
        visiting.add(group.id)
        members = children.get(group.id, [])
        for member in members:
            if member.is_group:
                visit(member, depth+1)
        if members:
            start, end = min(c.start_ms for c in members), max(c.end_ms for c in members)
            group.effect_offset_ms += start-group.start_ms
            group.start_ms, group.duration_ms = start, end-start
        visiting.remove(group.id)
        done.add(group.id)
    for group in project.clips:
        if group.is_group:
            visit(group)


def create_group(project, name, clip_ids):
    from effects import Graphic, new_effect
    from project import Clip, Editor, MAX_TIME_MS, Source, Track, new_id
    if not isinstance(name, str) or not name.strip() or len(name) > 128:
        raise ValueError("Give the group a name of 1–128 characters.")
    if not clip_ids or len(set(clip_ids)) != len(clip_ids):
        raise ValueError("Choose one or more distinct visual layers.")
    members = [project.clip(cid) for cid in clip_ids]
    parent_index = {c.id: c for c in project.clips}
    for clip in members:
        Editor._unlocked(project, clip.track_id, clip, parent_index)
        if project.track(clip.track_id).kind != "Video":
            raise ValueError("Visual groups contain video, graphic or group layers.")
        if any(parent.id in clip_ids for parent in ancestors(project, clip, parent_index)):
            raise ValueError("Select either a group or its children, not both.")
    source_id, track_id, group_id = new_id(), new_id(), new_id()
    project.sources.append(Source(source_id, "", name.strip(), "Graphic", MAX_TIME_MS, True, False,
        project.width, project.height, graphic=Graphic(kind="null", text="", x=0, y=0, width=1, height=1)))
    project.tracks.append(Track(track_id, name.strip(), "Video"))
    start, end = min(c.start_ms for c in members), max(c.end_ms for c in members)
    project.clips.append(Clip(group_id, source_id, track_id, start, 0, end-start,
                              [new_effect("transform")], is_group=True))
    for clip in members:
        clip.parent_id = group_id
    return group_id


def multiply(a, b):
    return (a[0]*b[0]+a[2]*b[1], a[1]*b[0]+a[3]*b[1],
            a[0]*b[2]+a[2]*b[3], a[1]*b[2]+a[3]*b[3],
            a[0]*b[4]+a[2]*b[5]+a[4], a[1]*b[4]+a[3]*b[5]+a[5])


def inverse(m):
    determinant = m[0]*m[3]-m[1]*m[2]
    a, b, c, d = m[3]/determinant, -m[1]/determinant, -m[2]/determinant, m[0]/determinant
    return a, b, c, d, -a*m[4]-c*m[5], -b*m[4]-d*m[5]


IDENTITY = (1, 0, 0, 1, 0, 0)


def static_pose(project, clip):
    from effects import EFFECT_SPECS
    effects = [e for e in clip.effects if e.enabled]
    transforms = [e for e in effects if e.kind == "transform"]
    if len(transforms) > 1 or (transforms and effects[-1] is not transforms[0]):
        raise ValueError("Keep world pose requires a single final static Transform. Keep local animation is available.")
    if any(e.keyframes for e in transforms):
        raise ValueError("Keep world pose requires static transforms. Choose Keep local animation for animated layers.")
    if clip.is_group and any(e.kind != "transform" for e in effects):
        raise ValueError("Keep world pose requires transform-only parents. Keep local animation preserves the effect stack.")
    values = dict(EFFECT_SPECS["transform"]["defaults"])
    if transforms:
        values.update(transforms[0].params)
    angle = math.radians(values["rotation"])
    a, b = values["scale"]*math.cos(angle), values["scale"]*math.sin(angle)
    x, y = values["anchor_x"]*project.width, values["anchor_y"]*project.height
    return (a, b, -b, a, x+values["x"]-a*x+b*y, y+values["y"]-b*x-a*y), values["opacity"], transforms


def world_parent_pose(project, clip):
    matrix, opacity = IDENTITY, 1.0
    for parent in ancestors(project, clip):
        transform, alpha, _ = static_pose(project, parent)
        matrix, opacity = multiply(transform, matrix), opacity*alpha
    return matrix, opacity


def set_parent(project, clip_id, parent_id, *, keep_world=False):
    from effects import new_effect
    from project import Editor
    clip = project.clip(clip_id)
    if project.track(clip.track_id).kind != "Video":
        raise ValueError("Choose a visual layer for 2D parenting.")
    Editor._unlocked(project, clip.track_id, clip)
    if parent_id:
        parent = project.clip(parent_id)
        if not parent.is_group:
            raise ValueError("Choose a visual group as the parent.")
        Editor._unlocked(project, parent.track_id, parent)
    old_pose = world_parent_pose(project, clip) if keep_world else None
    local = static_pose(project, clip) if keep_world else None
    clip.parent_id = parent_id
    list(ancestors(project, clip))
    if keep_world:
        parent_matrix, parent_opacity = world_parent_pose(project, clip)
        if parent_opacity == 0:
            raise ValueError("A fully transparent parent cannot preserve the world opacity. Choose Keep local animation.")
        desired = multiply(inverse(parent_matrix), multiply(old_pose[0], local[0]))
        effect = local[2][0] if local[2] else new_effect("transform")
        if not local[2]:
            clip.effects.append(effect)
        anchor_x, anchor_y = effect.params["anchor_x"]*project.width, effect.params["anchor_y"]*project.height
        effect.params.update(scale=math.hypot(desired[0], desired[1]), rotation=math.degrees(math.atan2(desired[1], desired[0])),
            x=desired[4]-anchor_x+desired[0]*anchor_x+desired[2]*anchor_y,
            y=desired[5]-anchor_y+desired[1]*anchor_x+desired[3]*anchor_y,
            opacity=old_pose[1]*local[1]/parent_opacity)


def ungroup(project, group_id):
    from project import Editor
    group = project.clip(group_id)
    if not group.is_group:
        raise ValueError("Select a visual group to ungroup.")
    Editor._unlocked(project, group.track_id, group)
    parent_index = {c.id: c for c in project.clips}
    for child in project.clips:
        if child.parent_id == group_id:
            Editor._unlocked(project, child.track_id, child, parent_index)
            child.parent_id = group.parent_id
    project.clips.remove(group)


def parent_bounds(project, clip, bounds, stamp):
    """Forward world-space outline, using the same global parent clock."""
    from effects import effect_value
    scale, manual = 1.0, False
    for parent in ancestors(project, clip):
        time = stamp-parent.start_ms+parent.effect_offset_ms
        for effect in parent.effects:
            if not effect.enabled or effect.kind != "transform":
                continue
            values = {name: effect_value(effect, name, time) for name in
                      ("x", "y", "scale", "rotation", "anchor_x", "anchor_y")}
            angle = math.radians(values["rotation"])
            a, b = values["scale"]*math.cos(angle), values["scale"]*math.sin(angle)
            x, y = values["anchor_x"]*project.width, values["anchor_y"]*project.height
            bounds = [(values["x"]+x+a*(cx-x)-b*(cy-y), values["y"]+y+b*(cx-x)+a*(cy-y)) for cx, cy in bounds]
            scale *= values["scale"]
            manual = True
    return bounds, scale, manual
