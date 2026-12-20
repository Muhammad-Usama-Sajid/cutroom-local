"""Transparent PNG image-sequence export.

The timeline is rendered by the normal export path as a ProRes 4444 (alpha)
intermediate, then written as numbered RGBA PNGs (<name>_00001.png, ...) at
the sequence rate. ProRes 4444 is visually lossless, so frames can differ from
a paused PNG by a couple of levels. Everything happens in a hidden staging
folder renamed into place only on success; an existing folder is never
overwritten and cancel/failure leaves nothing.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import uuid

import media_engine as engine
import proc_guard


def export_png_sequence(project, parent, name: str, *, cancel_event=None, progress=None) -> Path:
    if not isinstance(name, str) or not name.strip() or any(c in name for c in '<>:"/\\|?*') or len(name) > 120:
        raise ValueError("Choose a folder name without < > : \" / \\ | ? *.")
    parent = Path(parent).resolve()
    if not parent.is_dir():
        raise ValueError("Choose an existing folder for the image sequence.")
    final = parent / name.strip()
    if final.exists():
        raise ValueError(f"'{final.name}' already exists there. Choose another name; nothing is overwritten.")
    staging = parent / f".sequence-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        intermediate = staging / "intermediate.mov"
        engine.render_project(project, intermediate, video_codec="prores4444", cancel_event=cancel_event,
                              progress=(lambda value: progress(min(80, value * 8 // 10))) if progress else None)
        engine._check_cancel(cancel_event)
        ffmpeg, _ffprobe = engine.discover_tools()
        result = proc_guard.run([ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-i", str(intermediate),
                                 "-map", "0:v:0", "-pix_fmt", "rgba", "-start_number", "1",
                                 str(staging / f"{name.strip()}_%05d.png")],
                                capture_output=True, text=True, timeout=7200, **engine._process_options())
        if result.returncode != 0:
            raise engine.MediaError(f"The PNG frames could not be written: {result.stderr.strip()[-300:]}")
        intermediate.unlink()
        engine._check_cancel(cancel_event)
        os.rename(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if progress:
        progress(100)
    return final
