"""CMX 3600 EDL export (Module 8 interchange).

Writes the edit decisions other editors/colour tools can conform to:
- the lowest Video track (V1) as picture events, "B" when the clip also plays
  its own sound, "V" after Unlink;
- the first two Audio tracks as "A" / "A2" events;
- constant speed as an M2 line; FROM CLIP NAME / SOURCE FILE comments.
Other video tracks, graphics, compositions and visual groups have no source
reel and are skipped and counted, never silently approximated. Timecode is
NON-DROP at the rounded sequence rate (e.g. 30 for 29.97).
"""

from __future__ import annotations

from pathlib import Path
import re


def _timecode(ms: float, rate, base: int) -> str:
    frames = round(ms * rate / 1000)
    seconds, frame = divmod(frames, base)
    minutes, second = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02d}:{minute:02d}:{second:02d}:{frame:02d}"


def reel_name(path: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9]", "", Path(path).stem).upper()
    return (stem or "AX")[:8]


def project_to_edl(project) -> tuple[str, dict[str, int]]:
    """Return (EDL text, skipped counts by reason)."""
    rate = project.frame_rate
    base = max(1, round(float(rate)))
    video = [t for t in project.tracks if t.kind == "Video"]
    audio = [t for t in project.tracks if t.kind == "Audio"]
    channels = {}
    if video:
        channels[video[0].id] = "V"
    for track, channel in zip(audio[:2], ("A", "A2")):
        channels[track.id] = channel
    skipped: dict[str, int] = {}
    events = []
    for clip in project.clips:
        if clip.is_group:
            continue
        source = project.source(clip.source_id)
        reason = ("disabled clips" if not getattr(clip, "enabled", True) else
                  "other video/audio tracks" if clip.track_id not in channels else
                  "graphics, compositions and stills" if (source.media_type in ("Graphic", "Image") or source.is_composition
                                                         or not source.path) else
                  "clips inside visual groups" if clip.parent_id else None)
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        channel = channels[clip.track_id]
        if channel == "V" and clip.sound and source.has_audio:
            channel = "B"
        events.append((clip.start_ms, channel, clip, source))
    order = {"V": 0, "B": 0, "A": 1, "A2": 2}  # Picture first at the same record time.
    events.sort(key=lambda item: (item[0], order[item[1]]))
    title = re.sub(r"[\r\n]", " ", project.name)[:70] or "Untitled"
    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    for number, (_start, channel, clip, source) in enumerate(events, start=1):
        reel = reel_name(source.path)
        lines.append(f"{number:03d}  {reel:<8} {channel:<5} C        "
                     f"{_timecode(clip.in_ms, rate, base)} {_timecode(clip.out_ms, rate, base)} "
                     f"{_timecode(clip.start_ms, rate, base)} {_timecode(clip.end_ms, rate, base)}")
        if clip.speed != 1.0:
            lines.append(f"M2   {reel:<8} {float(rate) * clip.speed:05.1f}    {_timecode(clip.in_ms, rate, base)}")
        lines.append(f"* FROM CLIP NAME: {Path(source.path).name}")
        lines.append(f"* SOURCE FILE: {source.path}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n", skipped
