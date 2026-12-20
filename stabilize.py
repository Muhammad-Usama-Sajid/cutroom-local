"""Stabilize a clip by rendering NEW media (render-and-replace).

Two-pass FFmpeg vid.stab over the clip's own source range: pass 1 measures the
camera motion, pass 2 smooths it (``smoothing`` frames), zooms just enough to
hide moving edges and lightly sharpens; encoded at high quality (x264 CRF 14)
with the clip's sound. The original file is only read; the new file gets a
unique name in the given folder and is never written over. A temporal
stabiliser is not run inside the live graph, so paused frames stay exact:
the stabilised clip is ordinary media afterwards.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import uuid

import media_engine as engine
import proc_guard


def stabilize_clip_media(project, clip_id: str, folder, *, smoothing: int = 20, cancel_event=None,
                         progress=None) -> Path:
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or source.media_type != "Video" or not source.has_video:
        raise ValueError("Select a video clip to stabilize.")
    if getattr(clip, "speed", 1.0) != 1.0:
        raise ValueError("Stabilize clips at 100% speed (set speed after stabilizing).")
    if type(smoothing) is not int or not 2 <= smoothing <= 120:
        raise ValueError("Smoothing must be 2 to 120 frames.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "clip"
    final = folder / f"{stem} stabilized {uuid.uuid4().hex[:8]}.mp4"
    staging = folder / f".stabilize-{uuid.uuid4().hex}"
    staging.mkdir()
    ffmpeg, _ffprobe = engine.discover_tools()
    window = ["-ss", engine._seconds(clip.in_ms), "-t", engine._seconds(clip.duration_ms), "-i", source.path]
    options = {**engine._process_options(), "cwd": str(staging)}  # Relative .trf path: no filter escaping.
    try:
        engine._check_cancel(cancel_event)
        detect = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", *window, "-map", "0:v:0",
                                 "-vf", "vidstabdetect=shakiness=6:accuracy=15:result=motion.trf", "-f", "null", "-"],
                                capture_output=True, text=True, timeout=7200, **options)
        if detect.returncode != 0:
            raise engine.MediaError(f"Motion analysis failed: {detect.stderr.strip()[-300:]}")
        if progress:
            progress(45)
        engine._check_cancel(cancel_event)
        audio = ["-map", "0:a:0", "-c:a", "aac", "-b:a", "320k"] if source.has_audio else []
        render = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", *window, "-map", "0:v:0", *audio,
                                 "-vf", f"vidstabtransform=input=motion.trf:smoothing={smoothing}:optzoom=1:"
                                        "interpol=bicubic,unsharp=5:5:0.6:3:3:0.3",
                                 "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p",
                                 "-movflags", "+faststart", "out.mp4"],
                                capture_output=True, text=True, timeout=7200, **options)
        if render.returncode != 0:
            raise engine.MediaError(f"Stabilized render failed: {render.stderr.strip()[-300:]}")
        engine._check_cancel(cancel_event)
        os.rename(staging / "out.mp4", final)  # Unique name: never replaces an existing file.
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    if progress:
        progress(100)
    return final
