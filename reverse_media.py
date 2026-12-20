"""Reverse a clip by rendering NEW media (render-and-replace).

FFmpeg's reverse filters keep the whole input in memory, so the clip's source
range is reversed in short chunks (``chunk_ms``): the LAST chunk is reversed
first, each chunk's picture and sound are reversed, and the chunks are joined
in that order. Memory stays bounded by one chunk. Chunks are lossless
intermediates (FFV1 + PCM); the result is x264 CRF 14 + AAC in a new, uniquely
named file. The reversed clip is ordinary media afterwards, so split, trim,
slip and every effect behave normally. The original file is only read.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import uuid

import media_engine as engine
import proc_guard


def reverse_clip_media(project, clip_id: str, folder, *, chunk_ms: int = 5000, cancel_event=None,
                       progress=None) -> Path:
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or source.media_type not in ("Video", "Audio") or not source.path:
        raise ValueError("Select a video or audio clip to reverse.")
    if getattr(clip, "speed", 1.0) != 1.0:
        raise ValueError("Reverse clips at 100% speed (set speed afterwards).")
    from project import refuse_protected_timing
    refuse_protected_timing(project, clip, "Reversing")
    if type(chunk_ms) is not int or not 500 <= chunk_ms <= 60_000:
        raise ValueError("Chunk length must be 0.5 to 60 seconds.")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in " -_" else "_" for ch in Path(source.path).stem)[:60] or "clip"
    final = folder / f"{stem} reversed {uuid.uuid4().hex[:8]}.mp4"
    staging = folder / f".reverse-{uuid.uuid4().hex}"
    staging.mkdir()
    ffmpeg, _ffprobe = engine.discover_tools()
    options = {**engine._process_options(), "cwd": str(staging)}
    video, audio = source.has_video and source.media_type == "Video", source.has_audio
    starts = list(range(clip.in_ms, clip.in_ms + clip.duration_ms, chunk_ms))
    try:
        names = []
        for number, start in enumerate(reversed(starts)):
            engine._check_cancel(cancel_event)
            length = min(chunk_ms, clip.in_ms + clip.duration_ms - start)
            name = f"chunk{number:04d}.mkv"
            command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-ss", engine._seconds(start),
                       "-t", engine._seconds(length), "-i", source.path]
            if video:
                command += ["-map", "0:v:0", "-vf", "reverse", "-c:v", "ffv1", "-level", "3"]
            if audio:
                command += ["-map", "0:a:0", "-af", "areverse", "-c:a", "pcm_s16le"]
            result = proc_guard.run(command + [name], capture_output=True, text=True, timeout=7200, **options)
            if result.returncode != 0:
                raise engine.MediaError(f"Reversing failed: {result.stderr.strip()[-300:]}")
            names.append(name)
            if progress:
                progress(min(90, (number + 1) * 90 // len(starts)))
        (staging / "list.txt").write_text("".join(f"file '{name}'\n" for name in names), encoding="utf-8")
        engine._check_cancel(cancel_event)
        encode = (["-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p"] if video else []) + \
                 (["-c:a", "aac", "-b:a", "320k"] if audio else [])
        result = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0",
                                 "-i", "list.txt", *encode, "-movflags", "+faststart", "out.mp4"],
                                capture_output=True, text=True, timeout=7200, **options)
        if result.returncode != 0:
            raise engine.MediaError(f"Joining reversed chunks failed: {result.stderr.strip()[-300:]}")
        engine._check_cancel(cancel_event)
        os.rename(staging / "out.mp4", final)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    if progress:
        progress(100)
    return final
