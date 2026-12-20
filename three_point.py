"""Insert and Overwrite edits (source In/Out -> playhead on the target track).

Insert: clips spanning the playhead are split on every unlocked track, then
everything at/after the playhead on unlocked tracks moves right by the new
clip's length (keeps sync across tracks; locked tracks are left alone).
Overwrite: the new clip replaces whatever is under it on the target track;
overlapped clips are trimmed, split or removed. Trims are speed-aware and keep
existing animation on the timeline (effect clocks are shifted with the trim).
Both are used through Editor methods, i.e. one undoable change each.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path


def _source_range(project, source_id):
    source = project.source(source_id)
    if source.is_still and not source.source_out_ms and not source.source_in_ms:
        return source, source.source_in_ms, 5000
    duration = (source.source_out_ms or source.duration_ms) - source.source_in_ms
    if duration <= 0:
        raise ValueError(f"{source.name} has no selected media (set Source In/Out).")
    return source, source.source_in_ms, duration


def _check_track(project, source, track):
    if track.kind == "Video" and not source.has_video:
        raise ValueError(f"{source.name} has no picture for {track.name}.")
    if track.kind == "Audio" and not source.has_audio:
        raise ValueError(f"{source.name} has no sound for {track.name}.")


def _cut_start(clip, delta):
    """Remove `delta` ms from the clip's start, keeping timeline animation."""
    speed = getattr(clip, "speed", 1.0)
    clip.start_ms += delta
    clip.in_ms += delta if speed == 1.0 else round(delta * speed)
    clip.effect_offset_ms += delta
    clip.duration_ms -= delta


def _split(project, clip, position, new_id):
    right = deepcopy(clip)
    right.id = new_id()
    offset = position - clip.start_ms
    _cut_start(right, offset)
    clip.duration_ms = offset
    project.clips.append(right)
    return right


def _refuse_structured(project, clips):
    for clip in clips:
        if clip.is_group or clip.parent_id:
            raise ValueError("Insert/Overwrite cannot cut through grouped or parented layers. Edit the group itself.")


def insert_edit(project, source_id, track_id, position_ms, *, editor_cls, new_id, clip_cls):
    track = project.track(track_id)
    editor_cls._unlocked(project, track_id)
    source, in_ms, duration = _source_range(project, source_id)
    _check_track(project, source, track)
    unlocked = {t.id for t in project.tracks if not t.locked}
    spanning = [c for c in project.clips if c.track_id in unlocked and c.start_ms < position_ms < c.end_ms]
    _refuse_structured(project, spanning)
    for clip in spanning:
        editor_cls._anchor_fades(clip)
        _split(project, clip, position_ms, new_id)
    later = [c for c in project.clips if c.track_id in unlocked and c.start_ms >= position_ms]
    _refuse_structured(project, [c for c in later if c.parent_id])
    for clip in later:
        clip.start_ms += duration
    clip = clip_cls(new_id(), source_id, track_id, position_ms, in_ms, duration)
    project.clips.append(clip)
    return clip.id


def overwrite_edit(project, source_id, track_id, position_ms, *, editor_cls, new_id, clip_cls):
    track = project.track(track_id)
    editor_cls._unlocked(project, track_id)
    source, in_ms, duration = _source_range(project, source_id)
    _check_track(project, source, track)
    start, end = position_ms, position_ms + duration
    overlapped = [c for c in project.clips if c.track_id == track_id and c.start_ms < end and start < c.end_ms]
    _refuse_structured(project, overlapped)
    for clip in overlapped:
        editor_cls._anchor_fades(clip)
        if clip.start_ms < start and clip.end_ms > end:          # Spans both edges: keep both sides.
            right = _split(project, clip, end, new_id)
            clip.duration_ms = start - clip.start_ms
            del right  # Already appended.
        elif clip.start_ms < start:                              # Overlaps the new clip's start.
            clip.duration_ms = start - clip.start_ms
        elif clip.end_ms > end:                                  # Overlaps the new clip's end.
            _cut_start(clip, end - clip.start_ms)
        else:                                                    # Fully covered.
            project.clips.remove(clip)
    clip = clip_cls(new_id(), source_id, track_id, position_ms, in_ms, duration)
    project.clips.append(clip)
    return clip.id


def freeze_frame(project, clip_id, position_ms, image_source, hold_ms, *, editor_cls, new_id, clip_cls):
    """Split the clip at the playhead and insert a still hold of that frame.

    The hold keeps the clip's effects (same look) with its effect clock at the
    frozen moment; later clips on unlocked tracks ripple right to keep sync.
    The still source is added to the bin in the same undoable change.
    """
    clip = project.clip(clip_id)
    editor_cls._unlocked(project, clip.track_id, clip)
    if clip.is_group or clip.parent_id or project.track(clip.track_id).kind != "Video":
        raise ValueError("Select a picture clip (not a group) to freeze a frame.")
    if not clip.start_ms <= position_ms < clip.end_ms:
        raise ValueError("Place the playhead inside the selected clip.")
    if type(hold_ms) is not int or not 40 <= hold_ms <= 60000:
        raise ValueError("The hold must last 0.04 to 60 seconds.")
    project.sources.append(image_source)
    unlocked = {t.id for t in project.tracks if not t.locked}
    if clip.start_ms < position_ms:
        spanning = [c for c in project.clips if c.track_id in unlocked and c.start_ms < position_ms < c.end_ms]
        _refuse_structured(project, spanning)
        for other in spanning:
            editor_cls._anchor_fades(other)
            _split(project, other, position_ms, new_id)
    for other in [c for c in project.clips if c.track_id in unlocked and c.start_ms >= position_ms]:
        other.start_ms += hold_ms
    hold = clip_cls(new_id(), image_source.id, clip.track_id, position_ms, 0, hold_ms, deepcopy(clip.effects))
    for effect in hold.effects:
        effect.id = new_id()
    hold.effect_offset_ms = clip.effect_offset_ms + (position_ms - clip.start_ms)
    project.clips.append(hold)
    return hold.id


def frame_source_time(clip, position_ms):
    """Source time (ms) shown by the clip at the timeline position (speed-aware)."""
    local = position_ms - clip.start_ms
    return clip.in_ms + (local if getattr(clip, "speed", 1.0) == 1.0 else round(local * clip.speed))


def extract_frame(source_path, source_ms, destination, cancel_event=None):
    """Exact source frame (accurate seek) to a PNG; never overwrites."""
    import subprocess
    import proc_guard
    import media_engine as engine
    destination = Path(destination)
    if destination.exists():
        raise ValueError("The frame file already exists.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg, _ = engine.discover_tools()
    engine._check_cancel(cancel_event)
    result = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-n", "-ss", f"{source_ms / 1000:.3f}",
                             "-i", str(source_path), "-frames:v", "1", "-update", "1", str(destination)],
                            capture_output=True, timeout=120, **engine._process_options())
    if result.returncode or not destination.is_file():
        raise engine.MediaError("The frame could not be extracted: " + result.stderr.decode("utf-8", "replace")[-300:])
    return destination
