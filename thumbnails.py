"""Media Bin thumbnails: one small JPEG per source version, made off-thread.

Video: a frame at 10 % of the duration (max 5 s in), scaled to WIDTH px wide.
Images: scaled copy. Audio/graphics: none (the bin shows the type instead).
Cached in <cache>/thumbnails keyed by file version (path, id, ctime, mtime,
size) and the width, bounded to MAX_FILES; source media is only read.
The width is 256 since the Media Bin's picture grid (UI_GAP row 24, tiles up to
256 px); the 128 px files made before are not reused and are removed when the
next thumbnail is made.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess

import media_engine as engine
from frame_identity import file_version
import proc_guard

WIDTH = 256
MAX_FILES = 2000


def _target(cache_dir: Path, path) -> Path:
    key = hashlib.sha256(json.dumps(file_version(path)).encode("utf-8")).hexdigest()
    return Path(cache_dir) / f"{key}-w{WIDTH}.jpg"


def cached_thumbnail(cache_dir: Path, path) -> Path | None:
    try:
        target = _target(cache_dir, path)
    except (OSError, engine.MediaError):
        return None
    return target if target.is_file() and target.stat().st_size else None


def load_or_create(cache_dir: Path, source, cancel_event=None) -> Path | None:
    """Blocking (worker thread)."""
    if source.media_type not in ("Video", "Image") or not source.path:
        return None
    cache_dir = Path(cache_dir)
    cached = cached_thumbnail(cache_dir, source.path)
    if cached is not None:
        return cached
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = _target(cache_dir, source.path)
    temporary = target.with_suffix(".tmp.jpg")
    ffmpeg, _ = engine.discover_tools()
    seek = [] if source.media_type == "Image" else ["-ss", f"{min(5.0, source.duration_ms / 10000):.3f}"]
    engine._check_cancel(cancel_event)
    result = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-y", *seek, "-i", source.path,
                             "-frames:v", "1", "-vf", f"scale={WIDTH}:-2", "-q:v", "4", str(temporary)],
                            capture_output=True, timeout=60, **engine._process_options())
    engine._check_cancel(cancel_event)
    if result.returncode or not temporary.is_file():
        temporary.unlink(missing_ok=True)
        return None
    os.replace(temporary, target)
    files = sorted(cache_dir.glob("*.jpg"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    suffix = f"-w{WIDTH}.jpg"
    current = [file for file in files if file.name.endswith(suffix)]
    for stale in [file for file in files if not file.name.endswith(suffix)] + current[MAX_FILES:]:
        stale.unlink(missing_ok=True)
    return target
