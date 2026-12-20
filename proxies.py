"""Preview proxies: smaller all-intra copies of video media for the PREVIEW only.

Paused frames, prepared playback and timeline ranges may read a proxy instead of
heavy (4K phone) footage; export, frame export and every other render always read
the original file. A proxy is used only when all of these hold:

* its name carries the original's file identity (path, size, times), so a changed
  or replaced original never matches an old proxy;
* its video (and first audio) packet timing, relative to the file start that the
  renderer seeks from, was verified IDENTICAL to the original's when it was made
  (the encoder keeps the source time base; audio is stream-copied, bit exact);
* it keeps the original's exact display aspect ratio (scaled after rotation).

A proxied project is an ordinary project whose source paths point at proxies, so
the existing cache identities (file versions of the paths actually read) keep
proxy frames apart from original frames automatically. The original is only read.
"""

from __future__ import annotations

from copy import copy
from dataclasses import replace
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import uuid

import colour_management
import media_engine as engine

PROXY_VERSION = 1
PROXY_SHORT_SIDE = 540


def proxy_dimensions(width: int, height: int, short_side: int = PROXY_SHORT_SIDE) -> tuple[int, int] | None:
    """Largest even size with EXACTLY the same aspect ratio and the short side at
    most ``short_side``; None when that would not make the picture smaller."""
    if width <= 0 or height <= 0:
        return None
    divisor = math.gcd(width, height)
    unit_w, unit_h = width // divisor, height // divisor
    factor = short_side // min(unit_w, unit_h)
    if (unit_w % 2 or unit_h % 2) and factor % 2:
        factor -= 1  # An odd unit needs an even factor for even dimensions.
    if factor < 1 or factor * unit_w >= width:
        return None
    return factor * unit_w, factor * unit_h


def _identity(path) -> str:
    from frame_identity import file_version
    description = [PROXY_VERSION, PROXY_SHORT_SIDE, list(file_version(path))]
    return hashlib.sha256(json.dumps(description).encode("utf-8")).hexdigest()[:40]


def proxy_path(directory, path) -> Path:
    return Path(directory) / f"proxy_{_identity(path)}.mov"


def ready_proxy(directory, source) -> Path | None:
    """The verified proxy for this source's CURRENT file, or None."""
    if source.media_type != "Video" or source.is_composition or not source.path:
        return None
    try:
        candidate = proxy_path(directory, source.path)
    except (OSError, engine.MediaError):
        return None
    return candidate if candidate.is_file() and candidate.stat().st_size else None


def proxied_project(project, directory):
    """(project, count): a shallow copy reading ready proxies for video sources.
    The given project is not modified; without proxies it is returned as is."""
    sources, count = [], 0
    for source in project.sources:
        proxy = ready_proxy(directory, source)
        if proxy is None or not colour_management.proxy_matches(source):
            # No proxy, or an HDR file the owner gave another look or colour space in the Media Bin: the proxy holds
            # the natural tone map, so the preview reads the original.
            sources.append(source)
        else:
            if getattr(source, "is_hdr", False):
                # The proxy was tone-mapped when it was made: it is Rec.709 SDR now (color_input "" = detected).
                sources.append(replace(source, path=str(proxy), color_transfer="bt709",
                                       color_primaries="bt709", color_space="bt709", color_input=""))
            else:
                sources.append(replace(source, path=str(proxy)))
            count += 1
    if not count:
        return project, 0
    result = copy(project)
    result.sources = sources
    return result, count


def _probe(path, cancel_event=None):
    _ffmpeg, ffprobe = engine.discover_tools()
    result = engine._run_probe([ffprobe, "-v", "error", "-show_entries",
                                "format=start_time:stream=index,codec_type,time_base,sample_aspect_ratio",
                                "-show_entries", "packet=stream_index,pts", "-of", "json", str(path)],
                               cancel_event=cancel_event, timeout=1800)
    if result.returncode:
        raise engine.MediaError(f"Could not inspect {Path(path).name}: {result.stderr.strip()[-300:]}")
    return json.loads(result.stdout)


def packet_timing(info) -> dict[str, list[Fraction]]:
    """Sorted packet presentation times of the first video and first audio stream,
    relative to the file's start time (what input seeking measures from)."""
    start = Fraction(info.get("format", {}).get("start_time", "0") or "0")
    timing = {}
    for kind in ("video", "audio"):
        stream = next((s for s in info.get("streams", []) if s.get("codec_type") == kind), None)
        if stream is None:
            continue
        base = Fraction(stream["time_base"])
        times = sorted(Fraction(int(p["pts"])) * base - start for p in info.get("packets", [])
                       if p.get("stream_index") == stream["index"] and p.get("pts") not in (None, "N/A"))
        # FFmpeg prints start_time with microsecond precision.
        timing[kind] = [round(t * 1_000_000) for t in times]
    return timing


def make_proxy(source, directory, *, cancel_event=None, progress=None) -> Path:
    """Create (or reuse) and verify the preview proxy of one video source."""
    if source.media_type != "Video" or source.is_composition or not source.path:
        raise ValueError("Proxies are made for video media only.")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    final = proxy_path(directory, source.path)
    if final.is_file() and final.stat().st_size:
        return final
    size = proxy_dimensions(int(source.width or 0), int(source.height or 0))
    if size is None:
        raise ValueError(f"{Path(source.path).name} is already small; no proxy is needed.")
    original = _probe(source.path, cancel_event)
    video = next((s for s in original.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"{Path(source.path).name} has no picture.")
    if video.get("sample_aspect_ratio", "1:1") not in ("1:1", "0:1", "N/A"):
        raise ValueError(f"{Path(source.path).name} has non-square pixels; it is previewed from the original.")
    temporary = directory / f".pending-proxy-{uuid.uuid4().hex}.mov"
    log = directory / f".proxy-{uuid.uuid4().hex}.log"
    ffmpeg, _ffprobe = engine.discover_tools()
    # HDR files become Rec.709 SDR proxies (the natural look, whatever the Media Bin's colour choice: proxied_project
    # reads the original for another choice). Other proxies keep the file's colours; the shared graph converts them
    # (a camera log, Rec.2020: colour_management.input_filters) exactly as it converts the original.
    tone_map = engine.hdr_tone_map_filters(source)
    command = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", "-i", source.path,
               "-map", "0:v:0", "-map", "0:a?", "-copyts", "-avoid_negative_ts", "disabled",
               "-fps_mode", "passthrough", "-enc_time_base:v", "demux",
               "-vf", f"{tone_map}scale={size[0]}:{size[1]}:flags=bicubic,setsar=1",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", "1", "-bf", "0",
               "-pix_fmt", "yuv420p", "-c:a", "copy",
               *(["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"] if tone_map else []),
               "-progress", "pipe:1", "-stats_period", "0.25", "-nostats", str(temporary)]
    try:
        engine._run_render(command, max(1, int(source.duration_ms or 1)), log, cancel_event, progress)
        made = _probe(temporary, cancel_event)
        if packet_timing(made) != packet_timing(original):
            raise engine.MediaError(f"The proxy of {Path(source.path).name} would not match the original's frame "
                                    "timing, so the preview keeps using the original.")
        os.replace(temporary, final)
    finally:
        for leftover in (temporary, log):
            try:
                leftover.unlink()
            except OSError:
                pass
    if progress:
        progress(100)
    return final
