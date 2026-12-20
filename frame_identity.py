"""Disposable cache identities derived from the authoritative render inputs.

No decoding, ffprobe or whole-file hashing occurs here. File replacement is
detected by resolved name + file identity + creation/change time + mtime + size.
Windows ctime is creation time: same-size in-place rewrites preserving/restoring
mtime can evade this policy. Clear Preview Cache then seek/reprepare after such
external edits. Text cache is
session-scoped because Qt fallback fonts may change between application runs.
"""

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import media_engine as engine


_font_session = uuid4().hex


def invalidate_fonts():
    global _font_session
    _font_session = uuid4().hex


def file_version(path):
    resolved = Path(path).resolve(strict=True)
    stat = resolved.stat()
    if not resolved.is_file():
        raise engine.MediaError(f"Media is not a file: {resolved}")
    return (os.path.normcase(str(resolved)), stat.st_dev, stat.st_ino,
            stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size)


def _digest(description):
    return hashlib.sha256(json.dumps(description, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def _assets(snapshot, include_audio=True):
    assets = []
    for source in snapshot.sources:
        if source.is_composition:
            from composition_data import checked_project
            child = checked_project(source.graphic.composition)
            used = {c.source_id for c in child.clips if include_audio or child.track(c.track_id).kind == "Video"}
            child.sources = [s for s in child.sources if s.id in used]
            assets.extend(_assets(child, include_audio))
        elif source.media_type == "Graphic":
            assets.append({"graphic": asdict(source.graphic),
                           "fonts": _font_session if source.graphic.kind == "text" else None})
        else:
            assets.append({"file": file_version(source.path)})
    return assets


def lut_assets(project):
    """File versions of every enabled LUT, so editing a .cube invalidates caches."""
    from composition_data import iter_sources  # noqa: F401  (compositions keep their own clips)
    paths = sorted({e.params.get("path", "") for c in project.clips for e in getattr(c, "effects", [])
                    if e.kind == "lut" and e.enabled and e.params.get("path")})
    return [file_version(path) for path in paths]


def visual_frame_identity(project, position_ms, *, height=None, bypass_effects=False):
    """Conservative proof of equal paused-render inputs, not a nominal bucket.

    The SAME snapshot builder performs input seeking, clip-boundary selection
    and effect-offset mapping for render_frame. The actual filter graph encodes
    ordered effects, keyframes/interpolation, color interpretation and rate.
    Hidden/inactive clips and audio/markers have no visual dependencies in the
    current renderer. Future audio-reactive/marker-driven visuals must add them.
    """
    snapshot, sampled_ms, duration, preroll = engine.visual_frame_snapshot(project, position_ms)
    width, output_height = engine._dimensions(snapshot, height)
    from composition_rendering import graphic_sources
    paths = {key: f"graphic:{key}" for key, _owner, _source in graphic_sources(snapshot)}
    inputs, graph = engine._build_graph(snapshot, width, output_height, source_paths=paths,
                                       include_audio=False, duration_ms=duration,
                                       frame_selection=preroll,
                                       bypass_effects=bypass_effects)
    description = {"identity_version": 1, "renderer": engine.RENDER_CACHE_VERSION,
                   "sampled_ms": str(sampled_ms), "logical_canvas": [project.width, project.height],
                   "dimensions": [width, output_height], "bypass": bool(bypass_effects),
                   "inputs": inputs, "graph": graph, "assets": _assets(snapshot, include_audio=False),
                   "luts": [] if bypass_effects else lut_assets(snapshot)}
    return _digest(description), description


def playback_cache_key(project, *, height=None, bypass_effects=False, cache_epoch="0"):
    """Audiovisual identity deliberately retains gain, routing and all metadata."""
    used = {clip.source_id for clip in project.clips}
    asset_project = type(project)()
    asset_project.sources = [source for source in project.sources if source.id in used]
    return _digest({"project": project.to_dict(), "height": height, "cache_epoch": cache_epoch,
                    "bypass": bool(bypass_effects), "renderer": engine.RENDER_CACHE_VERSION,
                    "assets": _assets(asset_project), "luts": [] if bypass_effects else lut_assets(project)})
