"""Sync clips by the start timecode cameras write into their files.

The first stream/format "timecode" tag (HH:MM:SS:FF, or HH:MM:SS;FF for
drop-frame) is read with ffprobe and converted to real milliseconds at the
file's frame rate (SMPTE drop-frame numbering for 29.97 / 59.94). The target
clip is placed so equal timecodes happen at the same timeline moment.
"""

from __future__ import annotations

from fractions import Fraction
import json
import re
import subprocess

import media_engine as engine
import proc_guard

TIMECODE = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})([:;.])(\d{2,3})$")


def timecode_to_ms(text: str, fps) -> int:
    """Real milliseconds of a start timecode at the media frame rate."""
    match = TIMECODE.match(text.strip())
    if not match:
        raise ValueError(f"'{text}' is not an HH:MM:SS:FF timecode.")
    hours, minutes, seconds, separator, frames = match.groups()
    hours, minutes, seconds, frames = int(hours), int(minutes), int(seconds), int(frames)
    rate = Fraction(fps).limit_denominator(1001)
    nominal = round(float(rate))
    if minutes > 59 or seconds > 59 or frames >= nominal:
        raise ValueError(f"Timecode '{text}' is out of range for {float(rate):.3f} fps.")
    count = ((hours * 60 + minutes) * 60 + seconds) * nominal + frames
    if separator in ";." and rate.denominator == 1001 and nominal in (30, 60):
        drop = 2 if nominal == 30 else 4
        total_minutes = hours * 60 + minutes
        count -= drop * (total_minutes - total_minutes // 10)
    return round(count * 1000 / rate)


def source_timecode(path) -> str | None:
    ffmpeg, ffprobe = engine.discover_tools()
    result = proc_guard.run([ffprobe, "-v", "error", "-show_entries", "stream_tags=timecode:format_tags=timecode",
                             "-of", "json", str(path)], capture_output=True, text=True, timeout=60,
                            **engine._process_options())
    if result.returncode != 0:
        return None
    data = json.loads(result.stdout or "{}")
    for holder in [*data.get("streams", []), data.get("format", {})]:
        value = (holder.get("tags") or {}).get("timecode")
        if value:
            return value
    return None


def sync_start_by_timecode(project, reference_id: str, target_id: str) -> int:
    """New timeline start for the target so equal camera timecodes line up."""
    if reference_id == target_id:
        raise ValueError("Choose two different clips.")
    clips = [project.clip(reference_id), project.clip(target_id)]
    stamps = []
    for clip in clips:
        source = project.source(clip.source_id)
        if clip.is_group or source.media_type == "Graphic" or not source.path:
            raise ValueError("Choose camera clips (media files) to sync by timecode.")
        if getattr(clip, "speed", 1.0) != 1.0:
            raise ValueError("Sync by timecode needs clips at 100% speed.")
        text = source_timecode(source.path)
        if not text:
            raise ValueError(f"'{source.name}' has no timecode in its file. Use Sync by Sound instead.")
        stamps.append(timecode_to_ms(text, source.fps or project.frame_rate))
    reference, target = clips
    start = reference.start_ms - reference.in_ms + target.in_ms + (stamps[1] - stamps[0])
    if start < 0:
        raise ValueError(f"The target would start {-start} ms before the timeline start. Move the reference later first.")
    return start
