"""Shot matching: make one clip's colour match a reference clip.

Both clips are rendered through the normal paused-frame path (target as shot,
effects bypassed; reference as it looks now, effects on) at a small size. Per
RGB channel the target's mean/spread is mapped onto the reference's:
out = k*in + b with k = s_ref/s_src and b = m_ref - k*m_src. That is exactly a
Color Wheels effect (out = in*gain + lift*(1-in)) with lift = b, gain = k + b,
gamma 1, inserted FIRST in the target's stack, so the result stays a normal,
editable, undoable effect and later effects still apply on top.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import math
import tempfile

import media_engine as engine

SAMPLE_HEIGHT = 180


def _solo(project, clip_id):
    """A copy of the project showing only this clip (its track visible)."""
    snapshot = deepcopy(project)
    clip = snapshot.clip(clip_id)
    clip.parent_id = ""  # Its group is not part of the sample.
    snapshot.clips = [clip]
    for track in snapshot.tracks:
        track.hidden = track.id != clip.track_id and track.kind == "Video"
        if track.id == clip.track_id:
            track.hidden = False
            track.matte_mode = ""
    snapshot.sources = [s for s in snapshot.sources if s.id == clip.source_id]
    return snapshot, clip


def angle_frames(project, at_ms: int, folder, *, height: int = 180, cancel_event=None) -> list[tuple[str, str]]:
    """[(track_id, png path)] of every picture clip under ``at_ms`` (stacked multicam angles),
    each rendered ALONE through the normal paused-frame path (bottom track first)."""
    order = [t.id for t in project.tracks]
    angles = sorted((c for c in project.clips if not c.is_group and not c.parent_id
                     and project.track(c.track_id).kind == "Video" and c.start_ms <= at_ms < c.end_ms
                     and project.source(c.source_id).media_type != "Graphic"),
                    key=lambda c: order.index(c.track_id))
    frames = []
    for clip in angles:
        snapshot, solo = _solo(project, clip.id)
        solo.enabled = True  # Preview every angle, including ones disabled by earlier cuts.
        path = Path(folder) / f"angle-{clip.track_id}.png"
        engine.render_frame(snapshot, at_ms, path, height=min(height, project.height), overwrite=True,
                            cancel_event=cancel_event)
        frames.append((clip.track_id, str(path)))
    return frames


def channel_stats(project, clip_id, position_ms=None, *, bypass_effects=False, cancel_event=None):
    """[(mean, spread)] for R, G, B in 0..1 of one clip's frame (middle by default)."""
    from PySide6.QtGui import QImage
    snapshot, clip = _solo(project, clip_id)
    if snapshot.source(clip.source_id).media_type not in ("Video", "Image"):
        raise ValueError("Choose picture clips (video or image) to match.")
    at = clip.start_ms + clip.duration_ms // 2 if position_ms is None else position_ms
    if not clip.start_ms <= at < clip.end_ms:
        raise ValueError("The sample time is outside the clip.")
    with tempfile.TemporaryDirectory(prefix="cutroom-match-") as folder:
        path = engine.render_frame(snapshot, at, Path(folder) / "frame.png", height=min(SAMPLE_HEIGHT, project.height),
                                   bypass_effects=bypass_effects, cancel_event=cancel_event)
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    width, height = image.width(), image.height()
    data = bytes(image.constBits())
    stride = image.bytesPerLine()
    sums, squares, count = [0.0] * 3, [0.0] * 3, 0
    for y in range(height):
        row = data[y * stride:y * stride + width * 3]
        for channel in range(3):
            values = row[channel::3]
            sums[channel] += sum(values)
            squares[channel] += sum(v * v for v in values)
        count += width
    stats = []
    for channel in range(3):
        mean = sums[channel] / count / 255
        variance = max(0.0, squares[channel] / count / 65025 - mean * mean)
        stats.append((mean, math.sqrt(variance)))
    return stats


def wheel_params(source_stats, reference_stats) -> dict:
    """Color Wheels parameters mapping source mean/spread onto the reference's."""
    params = {}
    for name, (m_src, s_src), (m_ref, s_ref) in zip("rgb", source_stats, reference_stats):
        k = 1.0 if s_src < 1e-3 or s_ref < 1e-3 else min(4.0, max(0.25, s_ref / s_src))
        b = m_ref - k * m_src
        lift = min(0.5, max(-0.5, b))
        gain = min(4.0, max(0.0, k + lift))
        params[f"lift_{name}"] = round(lift, 4)
        params[f"gain_{name}"] = round(gain, 4)
        params[f"gamma_{name}"] = 1.0
    return params


def white_balance_params(stats) -> dict:
    """Grey-world white balance: per-channel gains so the frame's average is neutral
    (channel means equal to their average); lift 0, gamma 1, gains clamped 0.25..4."""
    means = [mean for mean, _spread in stats]
    target = sum(means) / 3
    if target < 0.02:
        raise ValueError("The frame is too dark to judge its colour.")
    params = {}
    for name, mean in zip("rgb", means):
        params[f"gain_{name}"] = round(min(4.0, max(0.25, target / max(mean, 1e-3))), 4)
        params[f"lift_{name}"] = 0.0
        params[f"gamma_{name}"] = 1.0
    return params


def auto_white_balance_params(project, clip_id, *, cancel_event=None) -> dict:
    """Worker-side: sample the clip as shot (effects bypassed) and compute grey-world gains."""
    return white_balance_params(channel_stats(project, clip_id, bypass_effects=True, cancel_event=cancel_event))


def match_params(project, target_id, reference_id, *, cancel_event=None) -> dict:
    """Worker-side: render both frames and compute the Color Wheels values."""
    if target_id == reference_id:
        raise ValueError("Choose a different clip as the colour reference.")
    source = channel_stats(project, target_id, bypass_effects=True, cancel_event=cancel_event)
    reference = channel_stats(project, reference_id, cancel_event=cancel_event)
    return wheel_params(source, reference)
