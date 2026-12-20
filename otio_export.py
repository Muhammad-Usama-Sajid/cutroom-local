"""OpenTimelineIO (.otio) export, written as plain JSON (no new dependency).

Schema versions are the long-standing ones every OTIO reader accepts
(Timeline.1, Stack.1, Track.1, Clip.1 with media_reference, Gap.1,
ExternalReference.1, MissingReference.1, LinearTimeWarp.1, Marker.2,
TimeRange.1, RationalTime.1); newer readers upgrade Clip.1 themselves.

Times use the sequence rate. Tracks are listed bottom-up (OTIO Stack order).
A video track whose clips carry sound gets a matching audio track named
"<track> sound", because in OTIO picture and sound live on separate tracks.
Generated layers (titles, shapes, nested compositions, adjustment layers)
have no media file: they are written as named gaps and counted as skipped.
"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path


def _time(ms, rate):
    value = ms * rate / 1000
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": round(value, 6)}


def _range(start_ms, duration_ms, rate):
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": _time(start_ms, rate), "duration": _time(duration_ms, rate)}


def _item(schema, name, start_ms, duration_ms, rate, **extra):
    return {"OTIO_SCHEMA": schema, "name": name, "metadata": {}, "source_range": _range(start_ms, duration_ms, rate),
            "effects": [], "markers": [], "enabled": True, **extra}


def _reference(source, rate):
    if not source.path:
        return {"OTIO_SCHEMA": "MissingReference.1", "name": source.name, "metadata": {}, "available_range": None}
    return {"OTIO_SCHEMA": "ExternalReference.1", "name": source.name, "metadata": {},
            "available_range": None if source.is_still else _range(0, source.duration_ms, rate),
            "target_url": Path(source.path).resolve().as_uri()}


def _children(project, clips, rate, skipped, *, sound):
    children, cursor = [], 0
    for clip in sorted(clips, key=lambda c: c.start_ms):
        source = project.source(clip.source_id)
        if clip.start_ms > cursor:
            children.append(_item("Gap.1", "", 0, clip.start_ms - cursor, rate))
        elif clip.start_ms < cursor:
            skipped["overlapping clip"] += 1  # Cannot happen in a valid project; kept defensive.
            continue
        generated = source.media_type == "Graphic"
        if generated:
            if not sound:
                kind = source.graphic.kind if source.graphic else "graphic"
                skipped[f"generated layer ({kind})"] += 1
            children.append(_item("Gap.1", f"{'GFX' if not sound else 'gap'}: {clip.label or source.name}",
                                  0, clip.duration_ms, rate))
        else:
            speed = float(getattr(clip, "speed", 1.0))
            # source_range: start in media time, duration = length ON THE TRACK (OTIO lays out
            # tracks by it and does not apply time warps); LinearTimeWarp states the speed.
            item = _item("Clip.1", clip.label or source.name, clip.in_ms, clip.duration_ms, rate,
                         media_reference=_reference(source, rate))
            item["metadata"] = {"cutroom": {"clip_id": clip.id, "speed": speed}}
            item["enabled"] = bool(getattr(clip, "enabled", True))
            if speed != 1.0:
                item["effects"].append({"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "", "metadata": {},
                                        "effect_name": "LinearTimeWarp", "time_scalar": speed})
            children.append(item)
        cursor = clip.end_ms
    return children


def _track(name, kind, children):
    return {"OTIO_SCHEMA": "Track.1", "name": name, "metadata": {}, "source_range": None, "effects": [],
            "markers": [], "enabled": True, "kind": kind, "children": children}


def project_to_otio(project) -> tuple[str, dict]:
    """(JSON text, {reason: count} of things that could not be exported as media)."""
    rate = float(project.frame_rate)
    skipped = Counter()
    top = [c for c in project.clips if not c.is_group and not c.parent_id]
    if any(c.parent_id and not c.is_group for c in project.clips):
        skipped["layer inside a visual group"] += sum(1 for c in project.clips if c.parent_id and not c.is_group)
    video, audio = [], []
    for track in project.tracks:
        clips = [c for c in top if c.track_id == track.id]
        if track.kind == "Video":
            if not any(c.is_group for c in project.clips if c.track_id == track.id) or clips:
                video.append(_track(track.name, "Video", _children(project, clips, rate, skipped, sound=False)))
            sounding = [c for c in clips if c.sound and project.source(c.source_id).has_audio
                        and project.source(c.source_id).media_type != "Graphic"]
            if sounding:
                audio.append(_track(f"{track.name} sound", "Audio",
                                    _children(project, sounding, rate, Counter(), sound=True)))
        else:
            audio.append(_track(track.name, "Audio", _children(project, clips, rate, skipped, sound=True)))
    # Marker colours, lengths and comments (UI_GAP row 25) carry over: Cutroom's eight colours are all OTIO
    # MarkerColor names.
    markers = [{"OTIO_SCHEMA": "Marker.2", "name": marker.name, "metadata": {},
                "color": str(getattr(marker, "color", "red") or "red").upper(),
                "comment": str(getattr(marker, "comment", "") or ""),
                "marked_range": _range(marker.position_ms, int(getattr(marker, "duration_ms", 0) or 0), rate)}
               for marker in sorted(project.markers, key=lambda m: m.position_ms)]
    timeline = {
        "OTIO_SCHEMA": "Timeline.1", "name": project.name,
        "metadata": {"cutroom": {"width": project.width, "height": project.height, "fps": str(project.fps)}},
        "global_start_time": _time(0, rate),
        "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "metadata": {}, "source_range": None,
                   "effects": [], "markers": markers, "enabled": True, "children": video + audio},
    }
    return json.dumps(timeline, indent=2, ensure_ascii=False) + "\n", dict(skipped)
