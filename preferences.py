"""Application preferences: hardware acceleration and render/preview settings.

Stored per user at <data_dir>/preferences.json (format "cutroom-local-
preferences", version 1), written atomically. Unknown or invalid values fall
back to safe defaults; a damaged file never prevents start-up.

Hardware acceleration policy (owner request, 2026-11-04):
  auto  use a hardware H.264 encoder for PREVIEW playback preparation when one
        actually encoded test frames on this machine; otherwise software.
  on    same, and also report clearly when no working encoder exists.
  off   never use hardware.
Export keeps the software encoder (libx264, highest quality per bit) unless
"use_gpu_for_export" is explicitly enabled. Effects are always evaluated by the
shared CPU graph, so previews and export keep identical pictures before
encoding; only the final compression differs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import json
import os
from pathlib import Path
import tempfile

FORMAT = "cutroom-local-preferences"
VERSION = 1
GPU_MODES = ("auto", "on", "off")
WORKSPACE_LAYOUTS = ("tabs", "side")
PREVIEW_QUALITIES = ("Auto (540p)", "360p", "540p", "720p", "Full")
# How every time field shows a time (timecode.py): "timecode" HH:MM:SS:FF or "seconds" 12.345 s.
TIME_DISPLAYS = ("timecode", "seconds")


@dataclass
class Preferences:
    gpu_mode: str = "auto"
    use_gpu_for_export: bool = False
    background_workers: int = 0      # 0 = automatic (min(8, logical CPUs))
    interactive_workers: int = 0     # 0 = automatic (min(4, logical CPUs))
    low_priority_background: bool = True
    default_preview_quality: str = "Auto (540p)"
    paused_cache_mb: int = 256
    playback_cache_mb: int = 1024
    # Preview proxies made in the background for heavy video as soon as it is imported
    # (owner's 4K phone footage): sources at least this tall get one; the export never reads a proxy.
    auto_proxies: bool = True
    auto_proxy_min_height: int = 1440
    # "tabs": Media Bin / Picture and Motion / History as tabs; "side": the Media Bin above
    # Picture and Motion in the left column (Premiere-style project + effect controls).
    workspace_layout: str = "tabs"
    # Order of work step 8: paused frames decoded and drawn in Cutroom (frame_server.py, frame_graph.py) - identical
    # pictures, no FFmpeg start per frame; FFmpeg takes over automatically for what they do not cover.
    instant_paused_frames: bool = True
    # "Review First" (vidu_review_first) is gone: AI edits apply directly with a recovery checkpoint (owner's
    # decisions P18, Q5, X2 of 12 November 2026). A file that still has it opens as before: load_preferences
    # keeps only the names it knows.
    # Step 16 (UI_GAP_LIST row 5): every time field shows timecode (the default) or seconds.
    time_display: str = "timecode"
    # Step 16 (UI_GAP_LIST row 3): selecting a clip brings its panel to the front (Properties; its Text part for a
    # title) when that panel is docked behind another tab. It never moves panels.
    auto_open_panels: bool = True
    # Step 16 batch 2 (UI_GAP_LIST row 17): how long a title made with the Type tool lasts, in ms.
    default_title_ms: int = 5000
    # UI_GAP_LIST row 4: the Home page (new video by shape, recent projects) when Cutroom starts. Off by default
    # since the owner's request of 12 November 2026: the timeline takes the first video's shape by itself, so
    # nothing asks "16:9 or 9:16?" first (File > Home... still opens it).
    show_home_at_start: bool = False
    # Plan v2 B3b: the RNNoise model file (.rnnn) the owner chose for Voice denoise ("" = none chosen).
    rnnoise_model: str = ""
    # R42 (the RTX 2060 laptop): AI models (ONNX Runtime, whisper) run on the graphics card where it works and was
    # measured faster (onnx_runtime.set_device, transcription's whisper_gpu); True keeps them on the CPU.
    ai_cpu_only: bool = False

    def validated(self) -> "Preferences":
        defaults = Preferences()
        clean = Preferences(**asdict(self))
        if clean.gpu_mode not in GPU_MODES:
            clean.gpu_mode = defaults.gpu_mode
        if clean.workspace_layout not in WORKSPACE_LAYOUTS:
            clean.workspace_layout = defaults.workspace_layout
        for name, low, high in (("background_workers", 0, 16), ("interactive_workers", 0, 16),
                                ("paused_cache_mb", 32, 8192), ("playback_cache_mb", 128, 65536),
                                ("auto_proxy_min_height", 600, 8640), ("default_title_ms", 500, 600000)):
            value = getattr(clean, name)
            if type(value) is not int or not low <= value <= high:
                setattr(clean, name, getattr(defaults, name))
        for name in ("use_gpu_for_export", "low_priority_background", "auto_proxies", "instant_paused_frames",
                     "auto_open_panels", "show_home_at_start", "ai_cpu_only"):
            if type(getattr(clean, name)) is not bool:
                setattr(clean, name, getattr(defaults, name))
        if clean.default_preview_quality not in PREVIEW_QUALITIES:
            clean.default_preview_quality = defaults.default_preview_quality
        if clean.time_display not in TIME_DISPLAYS:
            clean.time_display = defaults.time_display
        if not isinstance(clean.rnnoise_model, str) or len(clean.rnnoise_model) > 1000:
            clean.rnnoise_model = defaults.rnnoise_model
        return clean


def load_preferences(path: Path) -> Preferences:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("version") != VERSION:
            return Preferences()
        known = {f.name for f in fields(Preferences)}
        values = {key: value for key, value in data.get("values", {}).items() if key in known}
        return Preferences(**values).validated()
    except (OSError, ValueError, TypeError):
        return Preferences()


def save_preferences(path: Path, preferences: Preferences) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"format": FORMAT, "version": VERSION,
                          "values": asdict(preferences.validated())}, indent=2) + "\n"
    descriptor, name = tempfile.mkstemp(prefix=".preferences.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
