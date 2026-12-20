"""Export Audio Stems: one 48 kHz / 24-bit stereo WAV per audible track.

Each stem is rendered by the SAME graph as playback and export (clip gain,
fades, volume keys, track gain/pan, speed and ducking), keeping only one
track's sound, so the stems line up sample-for-sample with the mix and with
each other. Muted tracks are skipped; while any track is soloed only soloed
tracks are written, exactly like the mix. Work happens in a hidden staging
folder renamed into place only when every stem succeeded; an existing folder
is never overwritten and source media are only read.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import uuid

import media_engine as engine


def stem_tracks(project) -> list:
    """Audible tracks that carry at least one sounding clip, in track order."""
    tracks = []
    for track in project.tracks:
        if not engine._audible(project, track):
            continue
        if any(clip.track_id == track.id and not clip.is_group and clip.sound and clip.enabled
               and project.source(clip.source_id).has_audio for clip in project.clips):
            tracks.append(track)
    return tracks


def _safe(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:60] or "Track"


def render_stems(project, parent, name: str, *, cancel_event=None, progress=None) -> Path:
    """Blocking worker operation. Returns the new folder holding the WAV stems."""
    engine._check_cancel(cancel_event)
    if not isinstance(name, str) or not name.strip() or any(c in name for c in '<>:"/\\|?*') or len(name) > 120:
        raise ValueError("Choose a folder name without < > : \" / \\ | ? *.")
    parent = Path(parent).resolve()
    if not parent.is_dir():
        raise ValueError("Choose an existing folder for the stems.")
    final = parent / name.strip()
    if final.exists():
        raise ValueError(f"'{final.name}' already exists there. Choose another name; nothing is overwritten.")
    try:
        project.validate()
    except (ValueError, TypeError, AttributeError) as error:
        raise engine.MediaError(f"The timeline is not valid for rendering: {error}") from error
    if not project.clips or project.duration_ms <= 0:
        raise engine.MediaError("Add a clip to the timeline before exporting stems.")
    if any(source.is_composition for source in project.sources):
        raise engine.MediaError("Stems from nested compositions are not supported yet. Export the full mix instead.")
    tracks = stem_tracks(project)
    if not tracks:
        raise engine.MediaError("No audible track has sound to export (check mute/solo).")
    for clip in project.clips:
        source = project.source(clip.source_id)
        if source.media_type != "Graphic" and not Path(source.path).is_file():
            raise engine.MediaError(f"Media is missing or unavailable: {source.path}. Relink it, then retry.")
    estimate = len(tracks) * project.duration_ms * 48 * 2 * 3 + 16 * 1024 * 1024
    if shutil.disk_usage(parent).free < estimate:
        raise engine.MediaError("The drive is low on free space for the WAV stems. Free space or choose another drive.")
    ffmpeg, _ffprobe = engine.discover_tools()
    duration = engine._seconds(project.duration_ms)
    staging = parent / f".stems-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        for index, track in enumerate(tracks):
            engine._check_cancel(cancel_event)
            filters = staging / f".stem-{index}.filters"
            output = staging / f"{index + 1:02d} {_safe(track.name)}.wav"
            for merged in (False, True):
                # A talk cut into hundreds of pieces: one input per media file (same samples).
                arguments, graph = engine._build_graph(project, project.width, project.height, include_video=False,
                                                       stem_track=track.id, merged_audio=merged)
                command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                           *arguments, "-/filter_complex", str(filters), "-map", "[audio]", "-map_metadata", "-1",
                           "-c:a", "pcm_s24le", "-ar", "48000", "-ac", "2", "-t", duration,
                           "-progress", "pipe:1", "-stats_period", "0.25", "-nostats", str(output)]
                if engine.command_length(command) <= engine.MAX_COMMAND_CHARS:
                    break
            else:
                raise engine.MediaError("This sequence plays sound from more different files than one render can open. "
                                        "Mute tracks that are not needed or nest some of them in a composition.")
            filters.write_text(graph, encoding="utf-8")
            report = None
            if progress:
                report = lambda value, index=index: progress(min(99, (index * 100 + value) // len(tracks)))
            engine._run_render(command, project.duration_ms, staging / f".stem-{index}.log", cancel_event, report)
            filters.unlink()
            (staging / f".stem-{index}.log").unlink(missing_ok=True)
        engine._check_cancel(cancel_event)
        os.rename(staging, final)  # Fails (keeps everything) if the name appeared meanwhile.
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if progress:
        progress(100)
    return final
