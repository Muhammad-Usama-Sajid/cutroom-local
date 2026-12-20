"""Smooth speed ramp (continuous time remapping) by rendering NEW media.

The speed changes continuously and linearly over the clip's OUTPUT time from
``start_speed`` to ``end_speed`` (e.g. 100 % easing down to 30 % slow motion).
With s(t) = s0 + k t, the source time reached at output time t is
tau(t) = s0 t + k t^2 / 2, and the new length is D = 2 S / (s0 + s1) for a
source span S. Video: every source frame is placed at its exact output time
(inverse of tau, closed form) and the sequence rate is then sampled without
interpolation, like Clip Speed. Sound (optional) keeps its pitch: one continuous
rubberband time stretch whose tempo is re-set every <= 100 ms of output to that
slice's exact average speed, so sound and picture follow the same curve; the
sound is trimmed/padded to D. Without rubberband in the local FFmpeg, only a
silent ramp is offered. The original file is only read; the result gets a unique
name. Inside the live graph a clip stays constant-speed, so paused frames stay
exact; the ramped clip is ordinary media afterwards.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import subprocess
import uuid

import media_engine as engine
import proc_guard

MAX_SPAN_MS = 120_000
SLICE_S = 0.1


def curve(start_speed: float, end_speed: float, span_s: float):
    """(duration D, k, tau(t), inverse(tau)) of the linear speed ramp."""
    duration = 2 * span_s / (start_speed + end_speed)
    k = (end_speed - start_speed) / duration

    def tau(t):
        return start_speed * t + k * t * t / 2

    def inverse(position):
        if k == 0:
            return position / start_speed
        return (math.sqrt(max(0.0, start_speed ** 2 + 2 * k * position)) - start_speed) / k
    return duration, k, tau, inverse


_RUBBERBAND = None


def has_rubberband() -> bool:
    """Whether the local FFmpeg has the rubberband time-stretch filter (cached)."""
    global _RUBBERBAND
    if _RUBBERBAND is None:
        ffmpeg, _ffprobe = engine.discover_tools()
        result = proc_guard.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True,
                                timeout=60, **engine._process_options())
        _RUBBERBAND = any(line.split()[1:2] == ["rubberband"] for line in result.stdout.splitlines())
    return _RUBBERBAND


def speed_curve_media(project, clip_id: str, folder, *, start_speed: float, end_speed: float,
                      keep_sound: bool = True, interpolation: str = "sampling",
                      cancel_event=None, progress=None) -> tuple[Path, int]:
    """Render the clip's range with a smooth speed ramp. Returns (new file, new length ms).

    ``interpolation``: sampling (every output frame is the nearest placed source
    frame), blend or flow (minterpolate fills the frames in between on the
    ramped clock, like Clip Speed's slow motion)."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or clip.parent_id or source.media_type != "Video" or not source.has_video:
        raise ValueError("Select a top-level video clip for a smooth speed ramp.")
    if getattr(clip, "speed", 1.0) != 1.0:
        raise ValueError("Ramp clips at 100% speed (reset Clip Speed first).")
    from project import refuse_protected_timing
    refuse_protected_timing(project, clip, "A speed ramp")
    for value in (start_speed, end_speed):
        if type(value) not in (int, float) or not .25 <= value <= 4:
            raise ValueError("Ramp speeds must be between 25% and 400%.")
    from project import SPEED_INTERPOLATIONS
    if interpolation not in SPEED_INTERPOLATIONS:
        raise ValueError("Speed interpolation must be sampling, blend or flow.")
    if start_speed == end_speed:
        raise ValueError("Start and end speed are equal: use Clip Speed for a constant speed.")
    if not 200 <= clip.duration_ms <= MAX_SPAN_MS:
        raise ValueError("Smooth ramps work on clips from 0.2 to 120 seconds.")
    span = clip.duration_ms / 1000
    duration, k, tau, _inverse = curve(float(start_speed), float(end_speed), span)
    s0 = float(start_speed)
    # setpts: input time T (seconds from the in-point) -> output time t = inverse(T).
    between = f"fps={project.fps}" if interpolation == "sampling" else engine.speed_interpolation_filter(interpolation, project.fps)
    video = (f"setpts=(sqrt(max({s0!r}*{s0!r}+2*({k!r})*T\\,0))-{s0!r})/({k!r})/TB,"
             f"{between},trim=duration={duration!r},format=yuv420p")
    parts = [f"[0:v:0]{video}[v]"]
    sound = keep_sound and source.has_audio
    if sound:
        if not has_rubberband():
            raise ValueError("This FFmpeg has no rubberband filter, which a smooth ramp needs for sound. "
                             "Untick Keep sound, or install a full FFmpeg build.")
        # One continuous time stretch whose tempo is re-set at each slice's SOURCE start.
        # Measured: separately stretched 100 ms slices lose ~30 % of their length, and
        # atempo drops ~26 ms of buffered audio at every tempo change; rubberband follows
        # changing tempo without losing audio (clicks land within ~25 ms of the picture).
        count = max(1, math.ceil(duration / SLICE_S))
        bounds = [tau(duration * i / count) for i in range(count + 1)]
        bounds[-1] = span
        tempos = [(bounds[i + 1] - bounds[i]) / (duration / count) for i in range(count)]
        commands = ";".join(f"{bounds[i]:.6f} rubberband@r tempo {tempos[i]:.9f}" for i in range(count))
        parts.append(f"[0:a:0]aresample=48000,asetnsamples=n=480:p=0,asendcmd=c='{commands}',"
                     f"rubberband@r=tempo={tempos[0]:.9f},apad,atrim=duration={duration!r}[a]")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "clip"
    final = folder / f"{stem} ramp {round(start_speed * 100)}-{round(end_speed * 100)} {uuid.uuid4().hex[:8]}.mp4"
    staging = folder / f".ramp-{uuid.uuid4().hex}"
    staging.mkdir()
    (staging / "graph.txt").write_text(";".join(parts), encoding="utf-8")
    ffmpeg, _ffprobe = engine.discover_tools()
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(clip.in_ms),
               "-t", engine._seconds(clip.duration_ms), "-i", source.path,
               "-/filter_complex", str(staging / "graph.txt"), "-map", "[v]",
               *(["-map", "[a]", "-c:a", "aac", "-b:a", "320k"] if sound else ["-an"]),
               "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", "-progress", "pipe:1", "-stats_period", "0.25", "-nostats",
               str(staging / "out.mp4")]
    try:
        engine._check_cancel(cancel_event)
        # The graph file is an option value (not inside a filter), so its path needs no escaping.
        engine._run_render(command, max(1, round(duration * 1000)), staging / "log.txt", cancel_event, progress)
        engine._check_cancel(cancel_event)
        os.rename(staging / "out.mp4", final)  # Unique name: never replaces an existing file.
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    if progress:
        progress(100)
    frames = math.floor(duration * project.frame_rate)  # Whole sequence frames of picture.
    return final, max(1, math.floor(frames * 1000 / project.frame_rate))
