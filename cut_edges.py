"""Cut edges on the measured sound, then on the frame grid (plan version 2, B5: section 6.4 row 9).

A model plans its cuts from the transcript's times, and whisper's times are off by tens to a few hundred
milliseconds: a cut written 0.15 s after a line's end can clip a word's tail or keep a breath of the next word.
Where a plan's times become commands (snap_steps, before its steps are checked), every cut time a step carries is
moved:

1. To the measured sound. The recording's speech map (speech_map.py, made once and cached) says where the voice
   really starts and stops. A cut inside speech within SNAP_WINDOW_MS of where the voice stops or starts moves out
   of the speech into the pause beside it, keeping the handle (the rule "Never cut inside a word": 150 ms) beside
   the speech that stays; a cut already in a pause keeps that handle too. A cut deep inside speech moves to the
   nearest gap between two words (transcript_words): a cut never lands inside a word.
2. To the frame grid of the sequence (fractional rates included: 30000/1001), with the preview's own arithmetic
   (timecode.frame_of / ms_of): the start of a removed range goes to the next frame and its end to the frame before
   (the range only shrinks, so the speech that stays never loses a frame); a single cut point to the nearest frame.

The steps run in order and each one's times are timeline times after the steps before it, so the plan is replayed
on a scratch copy while its times are moved. A move that would empty a range, make two ranges overlap, leave the
clip or cut a protected range (recitation, quotations) is not made; nothing else of a step changes.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from fractions import Fraction

SNAP_WINDOW_MS = 400    # A cut this close to where the voice starts or stops moves to that edge.
HANDLE_MS = 150         # Kept beside the speech that stays (rules_engine "cutting.handle_ms").
NEAR_MS = 3000          # The speech looked at around a cut.
WORD_EDGE_MS = 20       # A cut this close to a word's edge is not inside it.
MAX_MOVE_MS = 700       # A move further than this is not a correction of the transcript's timing.
MIN_RANGE_MS = 40

RANGES = {"timeline.extract": ("start_ms", "end_ms"), "timeline.lift": ("start_ms", "end_ms")}
POINTS = {"clip.split": "position_ms", "timeline.cut_all": "at_ms", "clip.roll": "boundary_ms"}
SOURCE_TIMES = {"clip.ripple_trim": ("new_in", "new_out"), "clip.trim": ("in_ms", "out_ms")}
CUT_COMMANDS = set(RANGES) | set(POINTS) | set(SOURCE_TIMES) | {"timeline.extract_many",
                                                                 "timeline.ripple_trim_to_playhead"}


@dataclass
class Move:
    """One time a step carried, moved: the step's index in the plan, where in its arguments, before and after
    (ms), and why ("sound": to the measured sound, "word": out of a word, "frame": onto the frame grid)."""
    step: int
    where: str
    before: int
    after: int
    why: str


def map_lookup(cancel_event=None):
    """source -> its speech map (speech_map.get_map, cached per recording), None when there is none (no sound, no
    file, FFmpeg failed) - the cut then moves only out of words and onto the frame grid."""
    def lookup(source):
        path = getattr(source, "path", "")
        if not path or not getattr(source, "has_audio", False) or getattr(source, "media_type", "") == "Graphic":
            return None
        try:
            import speech_map
            return speech_map.get_map(path, cancel_event)
        except Exception:  # noqa: BLE001 - a missing map only means the transcript's times are used as they are
            return None
    return lookup


# ----------------------------------------------------------------------------- the frame grid
def frame_of(ms, rate: Fraction) -> int:
    """The frame showing at ``ms`` (timecode.frame_of: the nearest frame, an exact half to the even one)."""
    numerator, denominator = Fraction(ms) * rate.numerator, 1000 * rate.denominator
    value = numerator / denominator
    whole = int(value)
    rest = value - whole
    if rest > Fraction(1, 2) or (rest == Fraction(1, 2) and whole % 2):
        whole += 1
    return whole


def ms_of(frame: int, rate: Fraction) -> int:
    """Where a frame starts in whole ms (timecode.ms_of)."""
    return (2 * frame * 1000 * rate.denominator + rate.numerator) // (2 * rate.numerator)


def on_grid(ms: int, rate: Fraction, direction: int = 0) -> int:
    """``ms`` on the frame grid: the nearest frame start (0), the next one (1) or the one before (-1)."""
    frame = frame_of(ms, rate)
    at = ms_of(frame, rate)
    if direction > 0 and at < ms:
        at = ms_of(frame + 1, rate)
    elif direction < 0 and at > ms:
        at = ms_of(frame - 1, rate)
    return at


# ----------------------------------------------------------------------------- the sound and the words
class _Speech:
    """What one recording says about its sound: the speech map (or None) and its words, sorted."""

    def __init__(self, source, lookup):
        self.map = lookup(source)
        words = getattr(source, "transcript_words", None) or []
        self.words = sorted((int(item[0]), int(item[1])) for item in words if len(item) >= 2)
        self.starts = [start for start, _end in self.words]

    def usable(self) -> bool:
        return self.map is not None or bool(self.words)

    def runs(self, at: float) -> list[tuple[int, int]]:
        """The voice's runs (source ms) within NEAR_MS of ``at``."""
        if self.map is None:
            return []
        first = max(0, int(at) - NEAR_MS)
        try:
            if not self.map.has_voice(first, 2 * NEAR_MS):
                return []
            return [(first + start, first + end) for start, end in self.map.speech_runs(first, 2 * NEAR_MS)]
        except Exception:  # noqa: BLE001 - an unreadable map is no map
            return []

    def word_at(self, at: float):
        index = bisect.bisect_right(self.starts, at) - 1
        if index >= 0 and self.words[index][0] + WORD_EDGE_MS < at < self.words[index][1] - WORD_EDGE_MS:
            return index
        return None


def _place(at: float, role: str, gap_start: float, gap_end: float, handle: int) -> float:
    """``at`` inside the pause [gap_start, gap_end], with ``handle`` ms beside the speech that stays: the speech
    before a range's start ("out"), after a range's end ("in"), or on both sides of a single cut ("point")."""
    middle = (gap_start + gap_end) / 2
    low = min(gap_start + handle, middle) if role in ("out", "point") else gap_start
    high = max(gap_end - handle, middle) if role in ("in", "point") else gap_end
    return min(max(at, low), high)


def snap_source(at: float, role: str, speech: _Speech, handle: int = HANDLE_MS) -> tuple[float, str]:
    """(source ms, why) for a cut at source time ``at``: on the measured sound (see the module text), else out of
    a word; why is "" when it stays."""
    runs = speech.runs(at)
    inside = next((index for index, (start, end) in enumerate(runs) if start < at < end), None)
    if inside is not None:
        start, end = runs[inside]
        to_end, to_start = end - at, at - start
        if to_end <= SNAP_WINDOW_MS and to_end <= to_start:  # Where the voice stops: into the pause after it.
            following = runs[inside + 1][0] if inside + 1 < len(runs) else end + NEAR_MS
            return _place(end, role, end, following, handle), "sound"
        if to_start <= SNAP_WINDOW_MS:  # Where the voice starts: into the pause before it.
            previous = runs[inside - 1][1] if inside > 0 else start - NEAR_MS
            return _place(start, role, previous, start, handle), "sound"
        # Deep inside speech: the gap between two words below.
    elif runs:  # In a pause: the handle beside the speech that stays.
        previous = max((end for _start, end in runs if end <= at), default=at - NEAR_MS)
        following = min((start for start, _end in runs if start >= at), default=at + NEAR_MS)
        moved = _place(at, role, previous, following, handle)
        return moved, "sound" if moved != at else ""
    word = speech.word_at(at)
    if word is not None:  # Out of the word, into the nearer gap beside it (the handle kept where it fits).
        start, end = speech.words[word]
        if at - start <= end - at:
            previous = speech.words[word - 1][1] if word > 0 else start - NEAR_MS
            return _place(start, role, min(previous, start), start, handle), "word"
        following = speech.words[word + 1][0] if word + 1 < len(speech.words) else end + NEAR_MS
        return _place(end, role, end, max(end, following), handle), "word"
    return at, ""


# ----------------------------------------------------------------------------- a step's times
def _speed(clip) -> float:
    return float(getattr(clip, "speed", 1.0) or 1.0)


class _Snapper:
    def __init__(self, lookup, handle: int):
        self.lookup, self.handle = lookup, handle
        self.speech: dict[str, _Speech] = {}

    def of(self, source) -> _Speech:
        if source.id not in self.speech:
            self.speech[source.id] = _Speech(source, self.lookup)
        return self.speech[source.id]

    def clip_at(self, project, at: int):
        """The heard clip with words or a speech map strictly around timeline time ``at`` (an existing edit point is
        left where it is), the first by track order."""
        order = {track.id: index for index, track in enumerate(project.tracks)}
        for clip in sorted(project.clips, key=lambda item: (order.get(item.track_id, 99), item.start_ms, item.id)):
            if clip.is_group or not getattr(clip, "enabled", True) or not getattr(clip, "sound", True):
                continue
            if not clip.start_ms < at < clip.end_ms:
                continue
            source = project.source(clip.source_id)
            if getattr(source, "has_audio", False) and self.of(source).usable():
                return clip, source
        return None, None

    def timeline(self, project, at, role: str) -> tuple[int, str]:
        """(timeline ms, why) for a timeline cut: on the sound, then on the frame grid."""
        at = int(round(at))
        moved, why = at, ""
        clip, source = self.clip_at(project, at)
        if clip is not None:
            speed = _speed(clip)
            source_at = clip.in_ms + (at - clip.start_ms) * speed
            new, why = snap_source(source_at, role, self.of(source), self.handle)
            if why:
                candidate = int(round(clip.start_ms + (new - clip.in_ms) / speed))
                if clip.start_ms < candidate < clip.end_ms and abs(candidate - at) <= MAX_MOVE_MS:
                    moved = candidate
                else:
                    why = ""
        grid = on_grid(moved, project.frame_rate, {"out": 1, "in": -1}.get(role, 0))
        if grid != moved:
            why = why or "frame"
        return grid, why


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _refused(project, start: int, end: int) -> bool:
    """Whether removing [start, end) would cut a protected range (Editor._refuse_protected_cut)."""
    from project import Editor
    try:
        Editor._refuse_protected_cut(project, start, end)
    except ValueError:
        return True
    return False


def _snap_range(project, snapper, start, end):
    """((new start, why), (new end, why)) of a removed range, or None when the range is better left as it was."""
    first, first_why = snapper.timeline(project, start, "out")
    last, last_why = snapper.timeline(project, end, "in")
    if last - first < MIN_RANGE_MS or (_refused(project, first, last) and not _refused(project, int(start), int(end))):
        return None
    return (first, first_why), (last, last_why)


def snap_step(project, index: int, step, snapper) -> list[Move]:
    """Move the cut times of one step (its arguments change in place) on ``project``, the timeline the step runs
    on. Returns the moves."""
    args = step.args if isinstance(step.args, dict) else None
    if args is None or step.cmd not in CUT_COMMANDS:
        return []
    moves = []

    def note(where, before, after, why):
        if int(after) != before:
            moves.append(Move(index, where, int(before), int(after), why or "frame"))
    if step.cmd in RANGES:
        first, last = RANGES[step.cmd]
        if _number(args.get(first)) and _number(args.get(last)) and args[last] > args[first]:
            snapped = _snap_range(project, snapper, args[first], args[last])
            if snapped is not None:
                (start, why_start), (end, why_end) = snapped
                note(first, args[first], start, why_start)
                note(last, args[last], end, why_end)
                args[first], args[last] = start, end
    elif step.cmd == "timeline.extract_many":
        ranges = args.get("ranges")
        if isinstance(ranges, list):
            done = []
            for number, item in enumerate(ranges):
                snapped = None
                if (isinstance(item, (list, tuple)) and len(item) == 2 and all(map(_number, item))
                        and item[1] > item[0]):
                    snapped = _snap_range(project, snapper, item[0], item[1])
                if snapped is None:
                    done.append(item)
                    continue
                (start, why_start), (end, why_end) = snapped
                note(f"ranges[{number}][0]", item[0], start, why_start)
                note(f"ranges[{number}][1]", item[1], end, why_end)
                done.append([start, end])
            ordered = sorted(list(item) for item in done
                             if isinstance(item, (list, tuple)) and len(item) == 2 and all(map(_number, item)))
            if any(later[0] < earlier[1] for earlier, later in zip(ordered, ordered[1:])):
                return []  # Moved, two ranges would overlap: the step keeps the model's times.
            args["ranges"] = done
    elif step.cmd in POINTS or step.cmd == "timeline.ripple_trim_to_playhead":
        key = POINTS.get(step.cmd, "at_ms")
        role = {"start": "in", "end": "out"}.get(args.get("side"), "point") if key == "at_ms" and \
            step.cmd == "timeline.ripple_trim_to_playhead" else "point"
        if _number(args.get(key)):
            at, why = snapper.timeline(project, args[key], role)
            note(key, args[key], at, why)
            args[key] = at
    else:
        moves += _snap_source_step(project, index, step, snapper)
    return moves


def _snap_source_step(project, index: int, step, snapper) -> list[Move]:
    """clip.ripple_trim / clip.trim: their in and out are source times of the named clip. Both move on the sound;
    then the out-point moves so the clip lasts whole frames (it ends on the grid where it starts on it)."""
    args = step.args
    first, last = SOURCE_TIMES[step.cmd]
    clip_id = args.get("clip_id")
    if not (isinstance(clip_id, str) and _number(args.get(first)) and _number(args.get(last))):
        return []
    try:
        clip = project.clip(clip_id)
        source = project.source(clip.source_id)
    except (KeyError, ValueError):
        return []
    if clip.is_group or _speed(clip) != 1.0:
        return []
    speech = snapper.of(source)
    moves = []
    new_in, new_out = float(args[first]), float(args[last])
    if speech.usable() and getattr(source, "has_audio", False):
        moved_in, why_in = snap_source(new_in, "in", speech, snapper.handle)
        moved_out, why_out = snap_source(new_out, "out", speech, snapper.handle)
        if why_in and abs(moved_in - new_in) <= MAX_MOVE_MS:
            new_in, in_why = moved_in, why_in
        else:
            in_why = ""
        if why_out and abs(moved_out - new_out) <= MAX_MOVE_MS:
            new_out, out_why = moved_out, why_out
        else:
            out_why = ""
    else:
        in_why = out_why = ""
    new_in, new_out = int(round(new_in)), int(round(new_out))
    end = on_grid(clip.start_ms + (new_out - new_in), project.frame_rate, 1)
    gridded = new_in + (end - clip.start_ms)
    if gridded <= getattr(source, "duration_ms", gridded) or not getattr(source, "duration_ms", 0):
        out_why = out_why or ("frame" if gridded != new_out else "")
        new_out = gridded
    if new_out - new_in < MIN_RANGE_MS:
        return []
    for key, before, after, why in ((first, args[first], new_in, in_why), (last, args[last], new_out, out_why)):
        if int(after) != int(before):
            moves.append(Move(index, key, int(before), int(after), why or "frame"))
    args[first], args[last] = new_in, new_out
    return moves


def _timeline_times(step) -> list[tuple[tuple, float, str]]:
    """[(path in the arguments, ms, role)] of the timeline times a step carries; the role says which side stays:
    "out" (a removed range's start: the part before stays), "in" (its end: the part after stays) or "point"."""
    args = step.args if isinstance(step.args, dict) else {}
    times = []
    if step.cmd in RANGES:
        first, last = RANGES[step.cmd]
        if _number(args.get(first)) and _number(args.get(last)):
            times = [((first,), args[first], "out"), ((last,), args[last], "in")]
    elif step.cmd == "timeline.extract_many" and isinstance(args.get("ranges"), list):
        for number, item in enumerate(args["ranges"]):
            if isinstance(item, (list, tuple)) and len(item) == 2 and all(map(_number, item)):
                times += [(("ranges", number, 0), item[0], "out"), (("ranges", number, 1), item[1], "in")]
    elif step.cmd in POINTS or step.cmd == "timeline.ripple_trim_to_playhead":
        key = POINTS.get(step.cmd, "at_ms")
        role = {"start": "in", "end": "out"}.get(args.get("side"), "point") \
            if step.cmd == "timeline.ripple_trim_to_playhead" else "point"
        if _number(args.get(key)):
            times = [((key,), args[key], role)]
    return times


def _put(args: dict, path: tuple, value) -> None:
    if len(path) == 1:
        args[path[0]] = value
        return
    item = list(args[path[0]][path[1]])
    item[path[2]] = value
    args[path[0]][path[1]] = item


def _anchor(project, at: float, role: str):
    """(track id, source id, source ms) of what plays at timeline time ``at`` - for a range's start, what plays
    just before it - on the first track that has a clip there; None on an empty stretch."""
    probe = at - 1 if role == "out" else at
    order = {track.id: index for index, track in enumerate(project.tracks)}
    for clip in sorted(project.clips, key=lambda item: (order.get(item.track_id, 99), item.start_ms, item.id)):
        if not clip.is_group and clip.start_ms <= probe < clip.end_ms:
            return clip.track_id, clip.source_id, clip.in_ms + (at - clip.start_ms) * _speed(clip)
    return None


def _found(project, anchor) -> float | None:
    """Where a source moment (an _anchor) plays on the timeline: on the same track first; None when it is gone."""
    if anchor is None:
        return None
    track_id, source_id, at = anchor
    candidates = [clip for clip in project.clips if not clip.is_group and clip.source_id == source_id
                  and clip.in_ms - 1 <= at <= clip.in_ms + clip.duration_ms * _speed(clip) + 1]
    candidates.sort(key=lambda clip: (clip.track_id != track_id, clip.start_ms))
    if not candidates:
        return None
    clip = candidates[0]
    return clip.start_ms + (at - clip.in_ms) / _speed(clip)


def _translate(step, planned_project, moved_project) -> list[tuple[tuple, float, str]]:
    """The step's timeline times, written on the timeline the model planned (its own earlier steps), moved onto
    the timeline the earlier steps leave now that their cuts moved: through the source moment each time shows. A
    time whose moment is gone, or a range that would turn round, stays as written. Returns [(path, the model's
    time, role)]."""
    times = _timeline_times(step)
    new = {path: _found(moved_project, _anchor(planned_project, value, role)) for path, value, role in times}
    if step.cmd == "timeline.extract_many" or step.cmd in RANGES:
        for path, value, role in times:
            if role != "out":
                continue
            end_path = path[:-1] + (1,) if len(path) == 3 else (RANGES[step.cmd][1],)
            start, end = new.get(path), new.get(end_path)
            if start is None or end is None or end - start < MIN_RANGE_MS:
                new[path] = new[end_path] = None
    for path, value, _role in times:
        if new[path] is not None:
            _put(step.args, path, int(round(new[path])))
    return times


def _run(editor, step, placeholders) -> bool:
    import command_layer
    from command_args import coerce
    import auto_plan
    try:
        spec = command_layer.get(step.cmd)
        args = coerce(spec, command_layer.validate(spec, auto_plan._resolve(step.args, placeholders or {})))
        getattr(editor, spec.method)(**args)
    except Exception:  # noqa: BLE001 - the checks after this report the step
        return False
    return True


def snap_steps(project, steps, *, maps=None, handle_ms: int = HANDLE_MS, placeholders: dict | None = None,
               derived: bool = False) -> list[Move]:
    """Move the cut times of a plan's steps (their arguments change in place) on the measured sound and the frame
    grid, each step on the timeline as the steps before it leave it (replayed on a scratch copy of ``project``).
    The model wrote a later step's times on the timeline ITS earlier steps leave; once an earlier cut has moved,
    those times are carried over through the source moment they show (_translate) before they move themselves.
    ``maps``: source -> speech map (map_lookup() when None); ``handle_ms``: the rules' handle. Steps that already
    failed are left alone. Returns the moves (before: the model's own time), in order."""
    import copy
    cutting = [index for index, step in enumerate(steps) if not step.error and step.cmd in CUT_COMMANDS]
    if not cutting:
        return []
    import command_catalog
    from project import Editor
    command_catalog.install_commands()

    def scratch(base):
        editor = Editor(base)  # The constructor makes the private copy.
        editor._command_depth = 1  # A scratch copy: nothing is recorded.
        editor.derived_build = derived
        return editor
    moved = scratch(project)   # The timeline as the moved steps leave it.
    planned = None             # As the model's own steps leave it, once they differ.
    snapper = _Snapper(maps if maps is not None else map_lookup(), int(handle_ms))
    moves: list[Move] = []
    for index, step in enumerate(steps[:cutting[-1] + 1]):
        if step.error:
            continue
        written = copy.deepcopy(step.args)
        if index in cutting:
            before = {}
            if planned is not None:
                before = {path: value for path, value, _role in _translate(step, planned.project, moved.project)}
            found = snap_step(moved.project, index, step, snapper)
            for move in found:  # Report the model's own time as "before".
                path = ("ranges", int(move.where[7:].split("]")[0]), int(move.where[-2])) \
                    if move.where.startswith("ranges[") else (move.where,)
                if path in before:
                    move.before = int(before[path])
            moves += found
            changed = {move.where for move in found}
            for path, value, _role in _timeline_times(step):
                where = path[0] if len(path) == 1 else f"ranges[{path[1]}][{path[2]}]"
                if where not in changed and path in before and int(value) != int(before[path]):
                    moves.append(Move(index, where, int(before[path]), int(value), "shift"))
        if index == cutting[-1]:
            break
        if planned is None and step.args != written:
            planned = scratch(moved.project)  # The two timelines part here: the model's step as it wrote it.
            planned_step = copy.copy(step)
            planned_step.args = written
            _run(planned, planned_step, placeholders)
        elif planned is not None:
            planned_step = copy.copy(step)
            planned_step.args = written
            _run(planned, planned_step, placeholders)
        _run(moved, step, placeholders)
    return moves


SUMMARY_WORDS = {"sound": "to the measured sound", "word": "out of a word", "frame": "onto the frame grid",
                 "shift": "along with an earlier step's moved cut"}


def summary(moves: list[Move]) -> list[str]:
    """One plain line per step whose cut times moved, for the run's trace."""
    by_step: dict[int, list[Move]] = {}
    for move in moves:
        by_step.setdefault(move.step, []).append(move)
    lines = []
    for index, items in sorted(by_step.items()):
        parts = [f"{count} {words}" for why, words in SUMMARY_WORDS.items()
                 for count in [sum(1 for move in items if move.why == why)] if count]
        lines.append(f"Step {index + 1}: cut times moved - " + ", ".join(parts) + ".")
    return lines


__all__ = ["HANDLE_MS", "Move", "SNAP_WINDOW_MS", "frame_of", "map_lookup", "ms_of", "on_grid", "snap_source",
           "snap_step", "snap_steps", "summary"]
