"""Time stretch with three engines: the FFmpeg filter chains for a clip's speed, Speed Up Quiet Parts and the
rate conform (plan version 2, Phase C "Time stretch (three engines)"; section 6.4 "speed up quiet parts instead
of cutting"). What FFmpeg 9 on this PC offers and the licences: docs/research/time-stretch.md.

Sound engines (SOUND_ENGINES), for the sound of a clip whose speed is not 100 %:
  "atempo"      FFmpeg's atempo: the pitch is kept; always there. Outside 0.5-2.0 it is chained in 2x and 0.5x
                stages, because one atempo above 2 skips samples instead of blending them.
  "rubberband"  Rubber Band Library through FFmpeg's rubberband filter (GPL, fine for Cutroom's GPL plan): the
                pitch is kept and speech stays clearer; only where the local FFmpeg has the filter
                (has_rubberband()), else atempo stands in.
  "pitch"       asetrate then aresample: the pitch follows the speed (the old tape sound).
Picture engines (PICTURE_ENGINES; a clip's ``speed_interpolation`` field names them sampling / blend / flow):
  "frames"      setpts only; the sequence's fps step drops or repeats frames: exact and cheap.
  "blend"       framerate: slow motion blends the two neighbouring source frames by their distance in time.
  "motion"      minterpolate: in-between frames invented from motion estimation; slow; the best look.

media_engine._build_graph calls picture_chain() and sound_chain() for every clip whose speed is not 1.0, so the
paused frame, the live preview and the export share ONE chain. Live playback keeps "frames" for "motion" (it
cannot run at playback speed); "blend" is cheap enough to play live. The picture engine is the clip's own field.
The sound engine is the clip's ``speed_sound`` when the project carries that field, else the app-wide default
(default_sound_engine(): kept in the environment like the RNNoise model, so a render in another process sees it).

Two Editor commands live here and are attached to project.Editor when this module is imported (project.py keeps
its own list): speed_up_ranges (timeline.speed_up_many, Speed Up Quiet Parts) and conform_clip_rate
(clip.conform_rate, a 23.976 fps file in a 24 fps sequence as a 1.001x speed with the sound stretched to match).
"""

from __future__ import annotations

from copy import deepcopy
import os
import subprocess

import proc_guard

SOUND_ENGINES = ("atempo", "rubberband", "pitch")
PICTURE_ENGINES = ("frames", "blend", "motion")
# A clip's speed_interpolation (project.SPEED_INTERPOLATIONS) <-> the picture engine names used here.
PICTURE_OF_INTERPOLATION = {"sampling": "frames", "blend": "blend", "flow": "motion"}
INTERPOLATION_OF_PICTURE = {engine: name for name, engine in PICTURE_OF_INTERPOLATION.items()}
SOUND_ENGINE_LABELS = {
    "atempo": "Keep the pitch (atempo)",
    "rubberband": "Keep the pitch (Rubber Band, best for speech)",
    "pitch": "Pitch follows the speed (tape)",
}
PICTURE_ENGINE_LABELS = {
    "frames": "Frames (drop or repeat; exact, cheap)",
    "blend": "Blend (soft slow motion)",
    "motion": "Motion (invented in-between frames; slow to render)",
}
SOUND_ENV = "CUTROOM_SPEED_SOUND"   # The app-wide sound engine, as audio_cleanup.MODEL_ENV carries the model.
SAMPLE_RATE = 48000                 # media_engine resamples every clip to 48 kHz before its own chain.
SPEED_LIMITS = (0.25, 4.0)          # project.py: a clip's speed is 25-400 %.
QUIET_SPEED_LIMITS = (1.25, 4.0)    # Speed Up Quiet Parts (8x needs the clip limit raised: question for the owner).
MINTERPOLATE = "minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
_RUBBERBAND = None


# ----- what the local FFmpeg offers --------------------------------------------------------------------------------
def has_rubberband() -> bool:
    """Whether the local FFmpeg has the rubberband filter (one probe per process; False without FFmpeg)."""
    global _RUBBERBAND
    if _RUBBERBAND is None:
        try:
            import media_engine as engine
            ffmpeg, _ffprobe = engine.discover_tools()
            result = proc_guard.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                                    timeout=60, **engine._process_options())
            _RUBBERBAND = any(line.split()[1:2] == ["rubberband"] for line in result.stdout.splitlines())
        except Exception:  # No FFmpeg, or one that cannot list its filters: atempo stands in.
            _RUBBERBAND = False
    return _RUBBERBAND


def available_sound_engines() -> tuple[str, ...]:
    """The sound engines this PC can run, in the order the dialogs list them."""
    return tuple(name for name in SOUND_ENGINES if name != "rubberband" or has_rubberband())


def default_sound_engine() -> str:
    """The app-wide sound engine (SOUND_ENV), "atempo" unless the owner chose another one."""
    name = os.environ.get(SOUND_ENV, "")
    return name if name in SOUND_ENGINES else "atempo"


def set_default_sound_engine(name: str) -> None:
    """Choose the app-wide sound engine for every sped clip without one of its own ("atempo" clears it)."""
    if name not in SOUND_ENGINES:
        raise ValueError("The sound engine must be atempo, rubberband or pitch.")
    if name == "atempo":
        os.environ.pop(SOUND_ENV, None)
    else:
        os.environ[SOUND_ENV] = name


def sound_engine_of(clip) -> str:
    """The sound engine a clip renders with: its own ``speed_sound`` when the project carries that field, else
    the app-wide default; rubberband without the filter falls back to atempo."""
    name = getattr(clip, "speed_sound", "") or default_sound_engine()
    if name not in SOUND_ENGINES:
        name = "atempo"
    if name == "rubberband" and not has_rubberband():
        name = "atempo"
    return name


def picture_engine_of(clip) -> str:
    """The picture engine of a clip's slow motion, from its speed_interpolation field (frames when unknown)."""
    return PICTURE_OF_INTERPOLATION.get(getattr(clip, "speed_interpolation", "sampling"), "frames")


# ----- the chains ---------------------------------------------------------------------------------------------------
def _number(value: float) -> str:
    return repr(round(float(value), 6))


def atempo_stages(speed: float) -> list[float]:
    """The atempo factors that multiply to ``speed``, each within 0.5-2.0 (2x stages above 2, 0.5x below 0.5)."""
    stages, remaining = [], float(speed)
    while remaining > 2.0 + 1e-9:
        stages.append(2.0)
        remaining /= 2.0
    while remaining < 0.5 - 1e-9:
        stages.append(0.5)
        remaining /= 0.5
    if abs(remaining - 1.0) > 1e-9 or not stages:
        stages.append(remaining)
    return stages


def sound_filters(speed: float, engine: str = "atempo", sample_rate: int = SAMPLE_RATE, duration=None) -> list[str]:
    """The audio filters that play sound at ``speed`` with one engine ([] at 100 %). ``duration`` (the stretched
    length in seconds: a clip's timeline length, a number or FFmpeg's "4.000") pads and trims the result to exactly
    that: every atempo stage drops a tail of about 23 ms (measured: two 0.5 stages lose 66 ms, two 2.0 stages run
    2 ms over) and rubberband at 0.25 loses 14 ms."""
    if engine not in SOUND_ENGINES:
        raise ValueError("The sound engine must be atempo, rubberband or pitch.")
    speed = float(speed)
    if not 0 < speed:
        raise ValueError("The speed must be positive.")
    if abs(speed - 1.0) < 1e-9:
        return []
    if engine == "rubberband":
        filters = [f"rubberband=tempo={_number(speed)}"]
    elif engine == "pitch":
        filters = [f"asetrate={round(sample_rate * speed)}", f"aresample={sample_rate}"]
    else:
        filters = [f"atempo={_number(stage)}" for stage in atempo_stages(speed)]
    if duration is not None:
        length = duration if isinstance(duration, str) else f"{float(duration):.3f}"
        filters += [f"apad=whole_dur={length}", f"atrim=duration={length}"]
    return filters


def between_frames_filter(engine: str, fps) -> str:
    """The filter that fills a slow motion's frames in between at the sequence rate, by engine (speed_interpolation
    names accepted); "frames" gives the plain fps step. speed_curve's smooth ramp uses it as well."""
    engine = PICTURE_OF_INTERPOLATION.get(engine, engine)
    if engine not in PICTURE_ENGINES:
        raise ValueError("The picture engine must be frames, blend or motion.")
    if engine == "blend":
        return f"framerate=fps={fps}"
    if engine == "motion":
        return MINTERPOLATE.format(fps=fps)
    return f"fps={fps}"


def picture_filters(speed: float, engine: str = "frames", fps=30, live: bool = False) -> list[str]:
    """The video filters that play the picture at ``speed``: source time scaled onto the timeline (setpts) before
    the sequence's fps step; slow motion adds the engine's frames in between. ``live`` (playback) keeps
    "frames" in place of "motion", which cannot run at playback speed."""
    engine = PICTURE_OF_INTERPOLATION.get(engine, engine)
    if engine not in PICTURE_ENGINES:
        raise ValueError("The picture engine must be frames, blend or motion.")
    speed = float(speed)
    if not 0 < speed:
        raise ValueError("The speed must be positive.")
    if abs(speed - 1.0) < 1e-9:
        return []
    filters = [f"setpts=PTS/{speed!r}"]
    if speed < 1.0 and engine == "blend":
        filters.append(between_frames_filter("blend", fps))
    elif speed < 1.0 and engine == "motion" and not live:
        filters.append(between_frames_filter("motion", fps))
    return filters


def picture_chain(clip, speed: float, fps, live: bool = False) -> str:
    """media_engine's picture hook: the clip's filters as "a,b," (empty at 100 %), ready to prefix the next step."""
    return "".join(f"{item}," for item in picture_filters(speed, picture_engine_of(clip), fps, live))


def sound_chain(clip, speed: float, duration=None) -> list[str]:
    """media_engine's sound hook: the clip's audio filters for its speed with its sound engine, padded and
    trimmed to ``duration`` (the clip's timeline length) when given."""
    return sound_filters(speed, sound_engine_of(clip), duration=duration)


def chains(clip, speed: float, fps, live: bool = False, duration=None) -> dict:
    """Both chains of a clip at a speed, for the dialogs and the records."""
    return {"picture": picture_filters(speed, picture_engine_of(clip), fps, live),
            "sound": sound_chain(clip, speed, duration),
            "picture_engine": picture_engine_of(clip), "sound_engine": sound_engine_of(clip)}


# ----- rate conform -------------------------------------------------------------------------------------------------
def conform_ratio(source_fps, sequence_fps) -> float:
    """The speed that plays one source frame per sequence frame: 23.976 into 24 = 1.001, 60 into 30 = 0.5."""
    return round(float(sequence_fps) / float(source_fps), 4)


# ----- Editor commands (attached to project.Editor below) -------------------------------------------------------------
def _speed_up_range(project, start: int, end: int, factor: float) -> int:
    """One range [start, end) of the timeline played ``factor`` times faster on every unlocked track: video and
    audio clips are split at its edges and the part inside gets the speed, stills keep one clip whose edges
    move with the time around them, what follows moves up. Returns the ms saved."""
    from project import Editor, new_id
    length = end - start
    new_length = max(1, round(length / factor))
    saved = length - new_length
    if saved <= 0:
        return 0

    def mapped(time_ms: int) -> int:  # Timeline time before the change -> after it.
        if time_ms <= start:
            return time_ms
        if time_ms >= end:
            return time_ms - saved
        return start + round((time_ms - start) / factor)

    for clip in project.clips:
        if clip.end_ms > start and project.track(clip.track_id).locked:
            raise ValueError("A locked track has clips at or after this pause. Unlock it first.")
    for clip in list(project.clips):
        if clip.end_ms <= start:
            continue
        if clip.start_ms >= end:
            clip.start_ms -= saved
            continue
        source = project.source(clip.source_id)
        Editor._anchor_fades(clip)
        if source.is_still or source.is_composition:
            # A title or another still cannot take a speed: it stays one clip and loses the saved time.
            first, last = mapped(clip.start_ms), mapped(clip.end_ms)
            clip.start_ms, clip.duration_ms = first, max(1, last - first)
            continue
        if clip.speed != 1.0:
            raise ValueError(f"{source.name} already plays at {clip.speed * 100:g} % inside this pause. "
                             f"Reset it to 100 % first.")
        original = deepcopy(clip)
        inside_start, inside_end = max(original.start_ms, start), min(original.end_ms, end)
        if original.start_ms < start:
            clip.duration_ms = start - original.start_ms  # The part before keeps the clip's id.
            inside = deepcopy(original)
            inside.id = new_id()
            project.clips.append(inside)
        else:
            inside = clip
        offset = inside_start - original.start_ms
        inside.in_ms = original.in_ms + offset
        inside.effect_offset_ms = original.effect_offset_ms + offset
        inside.start_ms = mapped(inside_start)
        inside.duration_ms = max(1, mapped(inside_end) - inside.start_ms)
        inside.speed = round(factor, 4)
        inside.speed_interpolation = "sampling"
        span = inside_end - inside_start
        while inside.duration_ms > 1 and inside.out_ms > inside.in_ms + span:  # Never read past the piece.
            inside.duration_ms -= 1
        if original.end_ms > end:
            after = deepcopy(original)
            after.id = new_id()
            offset = end - original.start_ms
            after.in_ms = original.in_ms + offset
            after.effect_offset_ms = original.effect_offset_ms + offset
            after.start_ms = end - saved
            after.duration_ms = original.end_ms - end
            project.clips.append(after)
    for marker in project.markers:
        marker.position_ms = mapped(marker.position_ms)
    return saved


def speed_up_ranges(self, ranges: list, speed: float = 4.0) -> int:
    """Speed Up Quiet Parts: play the timeline ``ranges`` (a talk's pauses from pause_cleanup.find_pauses)
    ``speed`` times faster instead of cutting them. On every unlocked track a video or audio clip is split at the
    range edges and the part inside gets the speed (its sound keeps the pitch); a title or another still keeps
    one clip and loses the saved time; what follows moves up, so every track stays in sync. The speech around
    the ranges is untouched, with the handles Find Pauses keeps. A range inside a protected source range
    (recitation) is refused. One undo. Returns the ms saved."""
    from project import MAX_TIME_MS

    def change(project) -> int:
        if (type(speed) not in (int, float) or isinstance(speed, bool)
                or not QUIET_SPEED_LIMITS[0] <= speed <= QUIET_SPEED_LIMITS[1]):
            raise ValueError(f"Speed up pauses between {QUIET_SPEED_LIMITS[0]:g}x and {QUIET_SPEED_LIMITS[1]:g}x.")
        try:
            cleaned = sorted((int(first), int(last)) for first, last in ranges)
        except (TypeError, ValueError):
            raise ValueError("Each range is a pair of start and end milliseconds.") from None
        if not cleaned:
            raise ValueError("Tick at least one pause to speed up.")
        previous_end = -1
        for start, end in cleaned:
            if start < 0 or end <= start or start < previous_end or end > MAX_TIME_MS:
                raise ValueError("Ranges must be positive, in order and not overlapping.")
            previous_end = end
            self._range_for_lift(project, start, end)  # Refuses a range that crosses a visual group.
            if not self.derived_build:
                self._refuse_protected_cut(project, start, end)
        return sum(_speed_up_range(project, start, end, float(speed)) for start, end in reversed(cleaned))
    return self._change(change)


def conform_clip_rate(self, clip_id: str) -> float:
    """Rate conform: play a video clip whose file has another frame rate one source frame per sequence frame
    (23.976 fps into 24 = 1.001x, 25 into 24 = 1.0417x, 60 into 30 = 0.5x) as a constant speed, with the sound
    stretched to match; the source span stays the same. Refused when the rates already agree, when the clip has
    a speed of its own, or when the rates are too far apart for 25-400 %. One undo. Returns the speed set."""
    def change(project) -> float:
        from project import Editor
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        source = project.source(clip.source_id)
        if clip.is_group or not source.has_video or source.is_still or source.is_composition:
            raise ValueError("Conform a video clip: the rate of its file against the sequence's rate.")
        source_fps = getattr(source, "fps", 0.0) or 0.0
        if not 0 < source_fps <= 1000:
            raise ValueError(f"Cutroom does not know the frame rate of {source.name}. Relink or import it again.")
        sequence_fps = float(project.frame_rate)
        ratio = conform_ratio(source_fps, sequence_fps)
        if ratio == 1.0:
            raise ValueError(f"{source.name} already runs at the sequence's rate ({sequence_fps:g} fps).")
        if not SPEED_LIMITS[0] <= ratio <= SPEED_LIMITS[1]:
            raise ValueError(f"{source_fps:g} fps into {sequence_fps:g} fps needs {ratio:g}x, outside 25-400 %.")
        if clip.speed != 1.0:
            raise ValueError("Reset this clip's speed to 100 % before conforming it.")
        from project import refuse_protected_timing
        refuse_protected_timing(project, clip, "Conforming the rate")  # 25 -> 24 fps plays a recitation 4 % faster.
        span = clip.out_ms - clip.in_ms
        Editor._anchor_fades(clip)
        clip.speed = ratio
        clip.duration_ms = max(1, round(span / ratio))
        if clip.out_ms > clip.in_ms + span:  # Rounding must never read past the old Out.
            clip.duration_ms -= 1
        return ratio
    return self._change(change)


METHODS = {"speed_up_ranges": speed_up_ranges, "conform_clip_rate": conform_clip_rate}


def attach(editor_class) -> None:
    """Give the Editor the timeline.speed_up_many and clip.conform_rate command methods (command_catalog.specs
    calls this, as for the other modules' commands, and wraps them after)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def _attach_at_import() -> None:
    from project import Editor
    attach(Editor)


_attach_at_import()
