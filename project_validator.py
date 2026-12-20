"""Independent project validator (owner's command-layer safeguards, Continue Build Instructions section 1).

Written separately from the command layer and from Project.validate on purpose: it re-checks the invariants an
edit must never break, so a bug in a command (or in the layer that runs it) is caught from outside.

    check(project)                -> list[Violation]   full check (tests, stress tests, Self-Test)
    quick_check(project)          -> list[Violation]   the light subset run on every save and open
    check_change(before, after)   -> list[Violation]   adds the change rules (protected ranges for automatic edits)
    protected_cuts(before, after) -> list[tuple]       only the protected ranges an automatic edit broke

Invariants: every clip has a positive duration, a non-negative start and In, and points at an existing source,
track and parent; clips of the same parent never overlap on one track; media clips stay inside their source; sound
lives on audio tracks or with its picture; keyframe times are strictly increasing; the project survives save and
reopen unchanged; an automatic edit leaves every protected source range on the timeline in full (a new sequence made
from the open one may leave such a range out completely, never show it in part); only media with sound has a kind of
sound, and the master volume stays between -60 and +12 dB; a marker has a known colour and a length of 0 or more.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

TOLERANCE_MS = 2  # Rounding between rational frame times and integer milliseconds.
# A marker's colours, written out here on purpose (this module checks the project from outside).
MARKER_COLOURS = ("purple", "red", "orange", "yellow", "green", "cyan", "blue", "pink")


@dataclass(frozen=True)
class Violation:
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def _clips(project):
    return list(getattr(project, "clips", []))


def quick_check(project) -> list[Violation]:
    """Cheap structural invariants (references, durations, overlaps): run on save and open."""
    problems: list[Violation] = []
    sources = {s.id: s for s in project.sources}
    tracks = {t.id: t for t in project.tracks}
    clips = {c.id: c for c in _clips(project)}
    for clip in clips.values():
        if clip.duration_ms <= 0:
            problems.append(Violation("duration", f"Clip {clip.id} has a duration of {clip.duration_ms} ms."))
        if clip.start_ms < 0 or clip.in_ms < 0:
            problems.append(Violation("negative-time", f"Clip {clip.id} starts at {clip.start_ms} ms, In {clip.in_ms} ms."))
        if clip.source_id not in sources:
            problems.append(Violation("missing-source", f"Clip {clip.id} points at a missing source."))
        if clip.track_id not in tracks:
            problems.append(Violation("missing-track", f"Clip {clip.id} is on a missing track."))
        if clip.parent_id and clip.parent_id not in clips:
            problems.append(Violation("missing-parent", f"Clip {clip.id} has a missing parent group."))
    lanes: dict[tuple, list] = {}
    for clip in clips.values():
        lanes.setdefault((clip.track_id, clip.parent_id or ""), []).append(clip)
    for (track_id, _parent), members in lanes.items():
        members.sort(key=lambda c: (c.start_ms, c.id))
        for previous, current in zip(members, members[1:]):
            if current.start_ms < previous.start_ms + previous.duration_ms - TOLERANCE_MS:
                problems.append(Violation("overlap", f"Clips {previous.id} and {current.id} overlap on track {track_id}."))
    return problems


def check(project) -> list[Violation]:
    """Every invariant, including save and reopen."""
    problems = quick_check(project)
    sources = {s.id: s for s in project.sources}
    tracks = {t.id: t for t in project.tracks}
    for clip in _clips(project):
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if source is None or track is None:
            continue
        if source.media_type in ("Video", "Audio") and not getattr(clip, "is_group", False):
            speed = float(getattr(clip, "speed", 1.0) or 1.0)
            used = clip.in_ms + clip.duration_ms * speed
            if source.duration_ms and used > source.duration_ms + TOLERANCE_MS + speed:
                problems.append(Violation("past-source", f"Clip {clip.id} reads {used:.0f} ms of a "
                                                         f"{source.duration_ms} ms source."))
        if track.kind == "Audio" and source.media_type in ("Graphic", "Image"):
            problems.append(Violation("picture-on-audio", f"Clip {clip.id} puts a picture on audio track {track.id}."))
        for effect in getattr(clip, "effects", []):
            for parameter, keys in (getattr(effect, "keyframes", {}) or {}).items():
                times = [key.time_ms for key in keys]
                if any(b <= a for a, b in zip(times, times[1:])):
                    problems.append(Violation("keyframe-order", f"Clip {clip.id}, {effect.kind}.{parameter}: keyframe "
                                                                "times are not strictly increasing."))
    # Schema 14: the kind of sound belongs to media with sound; the master volume stays in its range.
    for source in project.sources:
        kind = getattr(source, "sound_type", "")
        if kind not in ("", "dialogue", "music", "effects", "ambience"):
            problems.append(Violation("sound-type", f"Media {source.id} has an unknown kind of sound {kind!r}."))
        elif kind and (source.media_type == "Graphic" or not source.has_audio):
            problems.append(Violation("sound-type", f"Media {source.id} has no sound but a kind of sound {kind!r}."))
    # Schema 15: a marker has a known colour and a length that is 0 (a point) or more (a range).
    for marker in getattr(project, "markers", []):
        colour, length = getattr(marker, "color", "purple"), getattr(marker, "duration_ms", 0)
        if colour not in MARKER_COLOURS:
            problems.append(Violation("marker", f"Marker {marker.id} has an unknown colour {colour!r}."))
        if type(length) is not int or length < 0:
            problems.append(Violation("marker", f"Marker {marker.id} has a length of {length!r} ms."))
    master = getattr(project, "master_gain_db", 0.0)
    if isinstance(master, bool) or not isinstance(master, (int, float)) or not -60.0 <= master <= 12.0:
        problems.append(Violation("master-gain", f"The master volume {master!r} dB is outside -60 to +12 dB."))
    try:
        from project import Project
        reopened = Project.from_dict(json.loads(json.dumps(project.to_dict())))
        if reopened.to_dict() != project.to_dict():
            problems.append(Violation("reopen", "Saving and reopening the project changes it."))
    except Exception as error:  # noqa: BLE001 - any failure here is itself the violation
        problems.append(Violation("reopen", f"The project cannot be saved and reopened: {type(error).__name__}: {error}"))
    return problems


def _shown(project, source_id) -> list[tuple[int, int]]:
    """Source ranges of ``source_id`` visible on the timeline (enabled top-level clips)."""
    spans = []
    for clip in _clips(project):
        if clip.source_id == source_id and getattr(clip, "enabled", True):
            speed = float(getattr(clip, "speed", 1.0) or 1.0)
            spans.append((clip.in_ms, round(clip.in_ms + clip.duration_ms * speed)))
    return sorted(spans)


def _covered(spans, start, end) -> bool:
    position = start
    for a, b in spans:
        if a <= position + TOLERANCE_MS and b > position:
            position = max(position, b)
        if position >= end - TOLERANCE_MS:
            return True
    return position >= end - TOLERANCE_MS


def _absent(spans, start, end) -> bool:
    """Whether nothing of [start, end) is shown (a sliver within the rounding tolerance does not count)."""
    return all(b <= start + TOLERANCE_MS or a >= end - TOLERANCE_MS for a, b in spans)


def protected_cuts(before, after, *, derived: bool = False) -> list[tuple]:
    """The protected source ranges an automatic edit broke - (source, start ms, end ms) - comparing the open
    sequences of ``before`` and ``after``. On the open timeline a range that was fully there must still be fully
    there. ``derived``: ``after`` shows a new sequence made from the one ``before`` shows (a Short is an excerpt, and
    the long sequence keeps everything), so such a range may also be left out completely - never shown in part.
    Only the clips are compared (no other check runs), so this is cheap enough to ask after every step."""
    cuts = []
    for source in before.sources:
        ranges = getattr(source, "protected_ranges", []) or []
        if not ranges:
            continue
        was, now = _shown(before, source.id), _shown(after, source.id)
        for start, end in ranges:
            if not _covered(was, start, end) or _covered(now, start, end):
                continue
            if derived and _absent(now, start, end):
                continue
            cuts.append((source, start, end))
    return cuts


def protected_violations(before, after, *, derived: bool = False) -> list[Violation]:
    """protected_cuts as violations (the change rule of check_change on its own, without the full check)."""
    if derived:
        return [Violation("protected-range", f"{source.name}: only part of the protected range {start}-{end} ms is "
                                             "left; a new sequence keeps a protected range whole or leaves it out "
                                             "completely.")
                for source, start, end in protected_cuts(before, after, derived=True)]
    return [Violation("protected-range", f"{source.name}: the protected range {start}-{end} ms was cut by an "
                                         "automatic edit.")
            for source, start, end in protected_cuts(before, after)]


def check_change(before, after, *, automatic: bool = False, derived: bool = False) -> list[Violation]:
    """``after`` alone, plus: an automatic edit (Auto Edit, recipes) never cuts a protected source range that was
    fully on the timeline before it. ``derived`` (with ``automatic``): the edit built a new sequence from the open
    one, where a protected range is whole or left out completely (protected_cuts)."""
    problems = check(after)
    if automatic:
        problems += protected_violations(before, after, derived=derived)
    return problems


__all__ = ["Violation", "check", "quick_check", "check_change", "protected_cuts", "protected_violations"]
