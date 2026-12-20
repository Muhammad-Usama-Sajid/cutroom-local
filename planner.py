"""Rules-based Auto Edit planning from measured media activity (no models).

The planner only PROPOSES cuts: every proposal is a reviewable list of source
ranges. Creating a draft is one transactional edit in the caller and the full
length sequence is never modified. Silence detection and scene changes come
from the local FFmpeg install that rendering already uses.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from media_engine import MediaError, RenderCancelled, discover_tools, probe_media
import proc_guard
from project import Clip, Project, new_id
from edit_plan import AutoEditPlan, validate_draft_ranges

_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*([\d.]+)")
# A scene cut candidate reported by 'select=gt(scene..)' with -vf print.
_SCENE_CUT = re.compile(r"pts_time:\s*([\d.]+)")
# Every frame's scene score, as 'select=gte(scene,0),metadata=print' writes it (the time, then the score).
_SCENE_SCORE = re.compile(r"pts_time:\s*([\d.]+)[^\n]*\n\s*lavfi\.scene_score=([\d.]+)")
_BLACK = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")
_FREEZE_START = re.compile(r"freeze_start:\s*([\d.]+)")
_FREEZE_END = re.compile(r"freeze_end:\s*([\d.]+)")
MAX_WINDOWS = 64
# Scene detection (plan v2 B5, section 6.4 row 7): the level a frame's scene score must reach comes from the
# recording's own change distribution (median + SCENE_SPREAD x the median absolute deviation), never under
# SCENE_FLOOR (noise and a head's movement never count) nor over SCENE_CEILING (a hard cut in busy footage still
# counts); with fewer than SCENE_MIN_FRAMES scores the fixed threshold is used. A spike that comes back within
# FLASH_FRAMES frames is a flash, not a cut, and two cuts closer than MIN_SHOT_MS keep the stronger one.
SCENE_FLOOR = 0.12
SCENE_CEILING = 0.6
SCENE_SPREAD = 8.0
SCENE_MIN_FRAMES = 30
FLASH_FRAMES = 4
MIN_SHOT_MS = 400


def _subprocess_options() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def _run_analysis(arguments: list[str], cancel_event=None, *, timeout: float = 180):
    """Run a local analyzer with bounded cancellation and no pipe deadlocks."""
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Operation cancelled.")
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = proc_guard.popen(arguments, stdout=stdout, stderr=stderr, **_subprocess_options())
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if cancel_event is not None and cancel_event.is_set():
                    raise RenderCancelled("Operation cancelled.")
                if time.monotonic() >= deadline:
                    raise MediaError("Media analysis timed out.")
                if cancel_event is not None:
                    cancel_event.wait(0.1)
                else:
                    time.sleep(0.1)
            if cancel_event is not None and cancel_event.is_set():
                raise RenderCancelled("Operation cancelled.")
            stdout.seek(0)
            stderr.seek(0)
            return subprocess.CompletedProcess(arguments, process.returncode, stdout.read(), stderr.read())
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)


def speech_segments(path: str | Path, cancel_event=None, *, threshold_dB: float | None = None,
                    min_pause_s: float = 0.4, min_speech_ms: int = 500) -> list[tuple[int, int]]:
    """Speech spans in ms: the complement of the pauses of at least ``min_pause_s``.

    With ``threshold_dB`` None (default) the recording's speech map (speech_map.py, cached) gives the pauses, so a
    fan, a crowd or steady music is not counted as speech and a soft voice is; without a recognised voice they
    are the stretches quieter than a level measured from the background. When no map can be made, or with a
    ``threshold_dB`` given, FFmpeg silencedetect at that level (the old fixed -35 dB) gives them: its activity is
    not necessarily speech (music and noise can exceed the threshold).
    """
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Operation cancelled.")
    if threshold_dB is None:
        import speech_map
        found = speech_map.get_map(path, cancel_event)
        if found is not None:
            pauses, method = speech_map.pause_spans(found, 0, found.duration_ms, round(min_pause_s * 1000))
            if method:
                speech, cursor = [], 0
                for start, end, _why in pauses + [(found.duration_ms, found.duration_ms, "")]:
                    if start - cursor >= min_speech_ms:
                        speech.append((cursor, start))
                    cursor = max(cursor, end)
                return _merge(speech, gap_ms=250)
        threshold_dB = -35.0  # The old fixed silence test.
    ffmpeg, _ffprobe = discover_tools()
    arguments = [
        ffmpeg, "-hide_banner", "-nostdin", "-i", str(path),
        "-map", "0:a:0",
        "-af", f"silencedetect=noise={threshold_dB:g}dB:d={min_pause_s:g}",
        "-f", "null", "-",
    ]
    result = _run_analysis(arguments, cancel_event)
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        if "matches no streams" in message:
            return []  # No audio: no speech anywhere.
        raise MediaError(f"Activity analysis failed: {message[-400:]}")
    text = result.stderr.decode("utf-8", errors="replace")
    silence: list[tuple[int, int]] = []
    sil_start: float | None = None
    for line in text.splitlines():
        match = _SILENCE_START.search(line)
        if match:
            sil_start = max(0.0, float(match.group(1)))
            continue
        match = _SILENCE_END.search(line)
        if match and sil_start is not None:
            end = float(match.group(1))
            if end > sil_start:
                silence.append((round(sil_start * 1000), round(end * 1000)))
            sil_start = None
    total = read_duration_ms(path, cancel_event)
    if sil_start is not None:
        silence.append((round(sil_start * 1000), total))
    speech: list[tuple[int, int]] = []
    cursor = 0
    for start, end in sorted(silence):
        if start > cursor and start - cursor >= min_speech_ms:
            speech.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < total and total - cursor >= min_speech_ms:
        speech.append((cursor, total))
    return _merge(speech, gap_ms=250)


def scene_scores(path: str | Path, cancel_event=None) -> list[tuple[int, float]]:
    """Every frame's scene score (FFmpeg's, 0..1: how much the picture changed from the frame before) as
    [(ms, score)] in time order, from one pass of the scene filter over the file."""
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Operation cancelled.")
    ffmpeg, _ffprobe = discover_tools()
    arguments = [
        ffmpeg, "-hide_banner", "-nostdin", "-i", str(path),
        "-map", "0:v:0",
        "-vf", "select='gte(scene,0)',metadata=print:file=-",
        "-an", "-f", "null", "-",
    ]
    result = _run_analysis(arguments, cancel_event)
    if result.returncode:
        raise MediaError(f"Scene analysis failed: {result.stderr.decode('utf-8', errors='replace')[-400:]}")
    text = result.stdout.decode("utf-8", errors="replace") + result.stderr.decode("utf-8", errors="replace")
    scores = {}
    for when, score in _SCENE_SCORE.findall(text):
        scores[round(float(when) * 1000)] = float(score)
    return sorted(scores.items())


def adaptive_threshold(scores, *, fallback: float = 0.29) -> float:
    """The level a scene score must reach to be a cut in THIS recording: median + SCENE_SPREAD x MAD of its
    scores, held between SCENE_FLOOR and SCENE_CEILING; ``fallback`` with fewer than SCENE_MIN_FRAMES scores."""
    values = sorted(float(score) for _ms, score in scores)
    if len(values) < SCENE_MIN_FRAMES:
        return float(fallback)
    middle = values[len(values) // 2]
    spread = sorted(abs(value - middle) for value in values)[len(values) // 2]
    return min(SCENE_CEILING, max(SCENE_FLOOR, middle + SCENE_SPREAD * spread))


def pick_cuts(scores, *, threshold: float = 0.29, min_shot_ms: int = MIN_SHOT_MS, flash: bool = True) -> list[int]:
    """The cuts in a list of (ms, scene score): the frames over the adaptive level (adaptive_threshold;
    ``threshold`` when there are too few scores), 0 excluded; a spike that comes back within FLASH_FRAMES frames
    (a flash, a camera flash, a single bad frame) is not a cut, and of two cuts closer than ``min_shot_ms`` the
    stronger is kept. Pure: tests feed it synthetic scores."""
    scores = [(int(ms), float(score)) for ms, score in scores]
    level = adaptive_threshold(scores, fallback=threshold)
    cuts: list[tuple[int, float]] = []
    skip_until = -1
    for index, (ms, score) in enumerate(scores):
        if index <= skip_until or ms <= 0 or score <= level:
            continue
        if flash:
            following = [other for _ms, other in scores[index + 1:index + 1 + FLASH_FRAMES]]
            if following and max(following) > level:
                # The picture jumped and jumped again at once: a flash, not a new shot.
                skip_until = index + FLASH_FRAMES
                continue
        if cuts and ms - cuts[-1][0] < min_shot_ms:
            if score > cuts[-1][1]:
                cuts[-1] = (ms, score)
            continue
        cuts.append((ms, score))
    return [ms for ms, _score in cuts]


def scene_changes(path: str | Path, cancel_event=None, *, threshold: float = 0.29,
                  limit: int | None = MAX_WINDOWS, min_shot_ms: int = MIN_SHOT_MS, flash: bool = True) -> list[int]:
    """Scene-change positions in ms, 0 excluded, from FFmpeg's scene filter: the first ``limit`` of them (the Short
    planner's MAX_WINDOWS), or every one with ``limit=None`` (style learning measures a whole reference). The level
    adapts to the recording (adaptive_threshold; ``threshold`` is the fixed level for a very short file), a flash
    is not a cut (``flash``), and a shot is at least ``min_shot_ms`` long (pick_cuts). Style learning passes
    ``min_shot_ms=0``: a fast reference's 300 ms shots are its style, not cuts too close for a Short."""
    cuts = pick_cuts(scene_scores(path, cancel_event), threshold=threshold, min_shot_ms=min_shot_ms, flash=flash)
    return cuts if limit is None else cuts[:limit]


# ----------------------------------------------------------------------------- black and frozen parts (B5, row 8)
def still_parts(path: str | Path, cancel_event=None, *, black_s: float = 0.4, freeze_s: float = 2.0,
                pix_th: float = 0.10, noise: float = 0.003) -> dict:
    """The stretches of a recording with nothing to see: {"black": [(ms, ms)], "frozen": [(ms, ms)]} in source
    time - black for at least ``black_s`` (FFmpeg blackdetect, pixels under ``pix_th`` of full) and a frozen
    picture for at least ``freeze_s`` (freezedetect, frames within ``noise`` of each other). A screen recording's
    pauses and a tutorial's dead time are found here without a model."""
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Operation cancelled.")
    ffmpeg, _ffprobe = discover_tools()
    arguments = [
        ffmpeg, "-hide_banner", "-nostdin", "-i", str(path),
        "-map", "0:v:0",
        "-vf", f"blackdetect=d={black_s:g}:pix_th={pix_th:g},freezedetect=n={noise:g}:d={freeze_s:g}",
        "-an", "-f", "null", "-",
    ]
    result = _run_analysis(arguments, cancel_event)
    if result.returncode:
        raise MediaError(f"Picture analysis failed: {result.stderr.decode('utf-8', errors='replace')[-400:]}")
    text = result.stdout.decode("utf-8", errors="replace") + result.stderr.decode("utf-8", errors="replace")
    return parse_still_parts(text, read_duration_ms(path, cancel_event))


def parse_still_parts(text: str, duration_ms: int) -> dict:
    """blackdetect's and freezedetect's lines as {"black": [(ms, ms)], "frozen": [(ms, ms)]}; a freeze still
    running at the end closes at ``duration_ms``."""
    black = [(round(float(start) * 1000), round(float(end) * 1000)) for start, end in _BLACK.findall(text)]
    frozen: list[tuple[int, int]] = []
    start_ms = None
    for line in text.splitlines():
        match = _FREEZE_START.search(line)
        if match:
            start_ms = round(float(match.group(1)) * 1000)
            continue
        match = _FREEZE_END.search(line)
        if match and start_ms is not None:
            end_ms = round(float(match.group(1)) * 1000)
            if end_ms > start_ms:
                frozen.append((start_ms, end_ms))
            start_ms = None
    if start_ms is not None and duration_ms > start_ms:
        frozen.append((start_ms, int(duration_ms)))
    return {"black": sorted((s, e) for s, e in black if e > s), "frozen": sorted(frozen)}


def _without(ranges, holes):
    """The parts of ``ranges`` that no range of ``holes`` covers."""
    result = []
    for start, end in ranges:
        pieces = [(start, end)]
        for hole_start, hole_end in holes:
            kept = []
            for piece_start, piece_end in pieces:
                if hole_end <= piece_start or hole_start >= piece_end:
                    kept.append((piece_start, piece_end))
                    continue
                if piece_start < hole_start:
                    kept.append((piece_start, hole_start))
                if hole_end < piece_end:
                    kept.append((hole_end, piece_end))
            pieces = kept
        result += pieces
    return sorted(result)


def first_pass(project, clip_id: str, parts: dict, *, min_cut_ms: int = 400, min_speed_ms: int = 1500,
               keep_ms: int = 80) -> dict:
    """A screen recording's or a tutorial's first pass without a model, for one video clip: the black stretches
    of its media (``parts``, still_parts) become cuts and the frozen stretches become speed-ups, both on the
    timeline, with the moving parts kept as they are. {"cut": [(start_ms, end_ms, why)], "speed_up": [(start_ms,
    end_ms, why)], "notes": [...]}. A black part inside the clip keeps ``keep_ms`` on either side (the frame it
    fades from); one at the clip's very start or end goes whole. Frozen parts shorter than ``min_speed_ms`` and
    black parts shorter than ``min_cut_ms`` are left alone (a long still pause is the time worth saving)."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if getattr(clip, "is_group", False) or source.media_type != "Video":
        raise ValueError("Select a video clip for the first pass (black and frozen parts are found in its picture).")
    speed = float(getattr(clip, "speed", 1.0) or 1.0)

    def on_timeline(ms: int) -> int:
        return clip.start_ms + round((ms - clip.in_ms) / speed)

    inside = [(max(clip.in_ms, s), min(clip.out_ms, e)) for s, e in parts.get("black", []) if e > clip.in_ms
              and s < clip.out_ms]
    cuts = []
    for start, end in inside:
        first = start if start <= clip.in_ms else start + keep_ms
        last = end if end >= clip.out_ms else end - keep_ms
        if last - first >= min_cut_ms:
            cuts.append((on_timeline(first), on_timeline(last),
                         f"Black picture for {(end - start) / 1000:.1f} s."))
    frozen = [(max(clip.in_ms, s), min(clip.out_ms, e)) for s, e in parts.get("frozen", []) if e > clip.in_ms
              and s < clip.out_ms]
    speed_ups = []
    for start, end in _without(frozen, inside):
        if end - start >= min_speed_ms:
            speed_ups.append((on_timeline(start), on_timeline(end),
                              f"Frozen picture for {(end - start) / 1000:.1f} s."))
    notes = []
    if not cuts and not speed_ups:
        notes.append("No black or frozen stretch long enough was found in this clip: the picture keeps moving.")
    return {"cut": cuts, "speed_up": speed_ups, "notes": notes}


def apply_first_pass(editor, found: dict, *, speed: float = 4.0) -> dict:
    """Put a first pass on the timeline as one undo: the cuts through Editor.extract_ranges, then the speed-ups
    (moved up by the cuts before them) through Editor.speed_up_ranges when this build has it (time_stretch.py
    attaches it); without it the frozen parts are left as they are, with a note. Returns {"removed_ms",
    "saved_ms", "notes"}."""
    import command_layer
    cuts = sorted((int(item[0]), int(item[1])) for item in found.get("cut", []))
    speed_ups = sorted((int(item[0]), int(item[1])) for item in found.get("speed_up", []))
    notes = list(found.get("notes", []))
    try:
        import time_stretch  # noqa: F401 - attaches Editor.speed_up_ranges when this build has it.
    except ImportError:
        pass
    faster = getattr(editor, "speed_up_ranges", None)
    if speed_ups and not callable(faster):
        notes.append("Speed up is not in this build (time_stretch), so the frozen parts were left as they are.")
        speed_ups = []
    if not cuts and not speed_ups:
        raise ValueError("Nothing to cut or speed up. " + " ".join(notes))
    removed = saved = 0
    with command_layer.group(editor, "First pass: black and frozen parts"):
        if cuts:
            removed = editor.extract_ranges(cuts)
        if speed_ups:
            moved = []
            for start, end in speed_ups:
                before = sum(cut_end - cut_start for cut_start, cut_end in cuts if cut_end <= start)
                moved.append((start - before, end - before))
            saved = faster(moved, speed)
    return {"removed_ms": int(removed or 0), "saved_ms": int(saved or 0), "notes": notes}


def _merge(segments: list[tuple[int, int]], gap_ms: int) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in segments:
        if merged and start <= merged[-1][1] + gap_ms:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def window_scores(
    speech: list[tuple[int, int]], total_ms: int, window_ms: int = 20_000,
) -> list[tuple[float, int, int]]:
    """Score sliding windows: speech inside + a small lead-in of quiet.

    A window earns one point per ms of speech, up to 0.8 * the window length;
    windows without any speech score 0. Windows beyond the media end are
    clipped. Returns (score, start_ms, scored_end_ms) with scored_end clipped
    to the total duration.
    """
    if type(total_ms) is not int or total_ms <= 0:
        raise ValueError("Activity windows need a positive media duration.")
    window_ms = min(max(1_000, int(window_ms)), total_ms)
    results = []
    step = max(1_000, window_ms // 4)
    for start in range(0, max(1, total_ms - window_ms + 1), step):
        end = min(start + window_ms, total_ms)
        spoken = sum(max(0, min(s_end, end) - max(s_start, start))
                     for s_start, s_end in speech)
        score = min(spoken, window_ms * 4 // 5) / max(1, window_ms)
        if spoken:
            results.append((round(score, 4), start, end))
    results.sort(key=lambda item: (-item[0], item[1]))
    return results[:MAX_WINDOWS]


def propose_short(
    speech: list[tuple[int, int]], total_ms: int, *, cuts: int = 2,
    cut_ms: int = 20_000, window_ms: int = 20_000, lead_ms: int = 300,
) -> list[tuple[int, int]]:
    """Propose up to `cuts` non-overlapping speech-centered source ranges.

    Rules: score windows, take the best ones in time order, then shrink each
    range to `cut_ms` of dense speech with `lead_ms` of quiet lead-in. The
    proposal is review data only; nothing is written here.
    """
    candidates = window_scores(speech, total_ms, window_ms=window_ms)
    chosen: list[tuple[int, int]] = []
    for _score, start, end in candidates:
        if len(chosen) >= max(1, cuts):
            break
        dense = _merge(search_best(speech, start, end, cut_ms), 250)
        span = dense[0] if dense else (start, min(end, start + cut_ms))
        begin = max(start, span[0] - lead_ms)
        finish = min(end, total_ms, begin + cut_ms)
        if finish <= begin or any(begin < prior_end and finish > prior_start
                                  for prior_start, prior_end in chosen):
            continue
        chosen.append((begin, finish))
    chosen.sort()
    return chosen


def search_best(speech: list[tuple[int, int]], start_ms: int, end_ms: int, cut_ms: int):
    """Densest cut-length span inside one scored window."""
    inside = [segment for segment in speech if segment[0] < end_ms and segment[1] > start_ms]
    if not inside:
        return [(start_ms, start_ms + cut_ms)]
    best = None
    bounds = sorted({point for segment in inside for point in segment} | {start_ms, end_ms})
    for anchor in bounds:
        span = (anchor, min(end_ms, anchor + cut_ms))
        if span[1] <= span[0]:
            continue
        spoken = sum(max(0, min(s_end, span[1]) - max(s_start, span[0])) for s_start, s_end in speech)
        if best is None or spoken > best[0] or (spoken == best[0] and span[0] < best[1][0]):
            best = (spoken, span)
    return [best[1]]


def plan_summary(plan: list[tuple[int, int]]) -> str:
    if not plan:
        return "No audio activity found on this media."
    total = sum(end - start for start, end in plan)
    return f"{len(plan)} cut(s), {total / 1000:.1f} s total (source ranges, ms): {plan}"


def build_draft(name: str, source_path: str | Path, plan: list[tuple[int, int]], *,
                protected: tuple[tuple[int, int], ...] = (), cancel_event=None) -> Project:
    """Build an editable draft PROJECT from proposed source ranges.

    The draft is complete standalone project data (own source record, trimmed
    clips on V1). The caller keeps the original project untouched and decides
    where to save the draft.
    """
    if not plan:
        raise ValueError("There are no proposed ranges to draft.")
    info = probe_media(Path(source_path), cancel_event=cancel_event)
    return draft_from_source(name, info, plan, protected=protected)


def draft_from_source(name, info, plan, *, protected=()):
    """Build from an already imported source snapshot, with no UI-thread I/O."""
    info = deepcopy(info)
    validate_draft_ranges(plan, info.duration_ms, protected=protected)
    draft = Project.new(name)
    if not info.has_video:
        raise ValueError("Short drafts require a video source.")
    if not (16 <= info.width <= 7680 and 16 <= info.height <= 7680
            and info.width % 2 == 0 and info.height % 2 == 0):
        raise ValueError("The source dimensions cannot be used for a draft sequence.")
    draft.width, draft.height = info.width, info.height
    draft.fps = max(1, min(120, round(info.fps or 30)))
    draft.sources = [info]
    cursor = 0
    for in_ms, out_ms in plan:
        length = out_ms - in_ms
        draft.clips.append(Clip(new_id(), info.id, "v1", cursor, in_ms, length))
        cursor += length
    draft.validate()
    return draft


def apply_draft_review(draft: Project, review: AutoEditPlan) -> Project:
    """Create the approved snapshot; leave both the source project and input alone."""
    review.validate()
    if len(draft.sources) != 1 or draft.sources[0].id != review.source_id:
        raise ValueError("The review does not belong to this draft source.")
    if draft.sources[0].duration_ms != review.source_duration_ms:
        raise ValueError("The reviewed source duration changed. Analyze it again.")
    result = draft_from_source(draft.name, draft.sources[0], review.accepted_ranges(),
                               protected=review.protected_ranges)
    result.width, result.height, result.fps = draft.width, draft.height, draft.fps
    result.sources[0].protected_ranges = deepcopy(review.protected_ranges)
    result.auto_edit_plan = deepcopy(review)
    result.validate()
    return result


def proposal_report(media_name: str, speech: list[tuple[int, int]], scenes: list[int],                    plan: list[tuple[int, int]]) -> str:
    """Full review text for the planner dialog: activity facts + proposal."""
    def span_text(spans: list[tuple[int, int]]) -> str:
        return ", ".join(f"{start / 1000:.2f}s-{end / 1000:.2f}s" for start, end in spans) or "none"
    lines = [
        f"Media: {media_name}",
        f"Audio activity spans (not speech detection): {span_text(speech)}",
        f"Scene changes: " + (", ".join(f"{cue / 1000:.2f}s" for cue in scenes) or "none"),
        "",
        "Proposed Short draft (review the ranges, then save as a NEW project:",
        "the full-length sequence and the original file are never changed):",
        f"  {plan_summary(plan)}",
    ]
    return "\n".join(lines)


def read_duration_ms(path: str | Path, cancel_event=None) -> int:
    """Media duration in ms via ffprobe (planner sidecalls keep the engine's tools)."""
    ffmpeg, ffprobe = discover_tools()
    arguments = [
        ffprobe, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ]
    result = _run_analysis(arguments, cancel_event, timeout=60)
    if result.returncode:
        raise MediaError(f"Could not read the media duration: {result.stderr.decode('utf-8', errors='replace')[-300:]}")
    try:
        return round(float(result.stdout.decode("ascii", errors="ignore").strip()) * 1000)
    except ValueError as error:
        raise MediaError("The media duration could not be parsed.") from error
