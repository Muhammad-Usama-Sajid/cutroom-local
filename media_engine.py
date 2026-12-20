"""Local probing and the shared, offline sequence-preview/MP4 renderer.

Call its blocking functions from a worker. Editable graphics use a separate
QtGui image rasterizer, never UI widgets. Source media is opened read-only by
FFmpeg; only temporary outputs and a
successfully completed destination are written. Sequence and source times use
integer milliseconds. FFmpeg normalizes variable-rate sources to the project's
constant frame rate, and all rendered audio uses a 48 kHz stereo timebase.
"""

from __future__ import annotations

from collections.abc import Callable
import contextlib
from copy import deepcopy
from fractions import Fraction
import json
import logging
import math
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

from media_bin import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from effects import EFFECT_SPECS, effect_value
from project import Project, Source
from native_color import native_color_filters as _native_color_filters
from native_transform import native_transform_filters as _native_transform_filters
from easing import ITERATIONS as EASING_ITERATIONS, expression as easing_expression
import proc_guard  # Every FFmpeg / ffprobe this starts ends with Cutroom (a Windows job; plan v2 B1).
import time_stretch  # The speed chains (three sound engines, three picture engines): one chain for every path.


EXPORT_PRESETS = {
    "High": {"crf": 18, "preset": "veryfast", "audio_bitrate": "192k",
             "description": "H.264 CRF 18 (higher quality), AAC 192 kb/s"},
    "Standard": {"crf": 23, "preset": "veryfast", "audio_bitrate": "192k",
                 "description": "H.264 CRF 23 (balanced), AAC 192 kb/s"},
    "Small File": {"crf": 28, "preset": "veryfast", "audio_bitrate": "192k",
                   "description": "H.264 CRF 28 (smaller file), AAC 192 kb/s"},
}

# Sound-only exports (Export > Format "Sound only: ..."): the picture is not rendered at all,
# the sound is the sequence's full mix (volume keys, fades, audio effects, buses) at 48 kHz stereo.
SOUND_EXPORTS = {
    "mp3": {"suffix": ".mp3", "args": ["-c:a", "libmp3lame", "-b:a", "320k"],
            "label": "MP3 320 kb/s (podcasts, phones, WhatsApp)"},
    "m4a": {"suffix": ".m4a", "args": ["-c:a", "aac", "-b:a", "256k"],
            "label": "AAC 256 kb/s .m4a (Apple devices, music sites)"},
    "wav": {"suffix": ".wav", "args": ["-c:a", "pcm_s24le", "-rf64", "auto"],
            "label": "WAV 24-bit (lossless, for other editors)"},
    "flac": {"suffix": ".flac", "args": ["-c:a", "flac"],
             "label": "FLAC (lossless, about half the size of WAV)"},
}

# The export's loudness pass (plan v2 section 6.3 row 6; export_loudness_pass): the true-peak limit every target
# is paired with, -1 dBTP as the streaming sites ask.
LOUDNESS_TRUE_PEAK_DB = -1.0

# Preview caches are disposable; a renderer change must not reuse old pixels.
RENDER_CACHE_VERSION = 6

# Sound inputs are opened this long before a clip's In point and trimmed in the graph, so the
# audio frame FFmpeg drops after an input seek falls before the clip (see _build_graph).
AUDIO_PREROLL_MS = 200

# The existing geq expressions are pointwise (including their per-pixel st/ld
# temporaries). Allow slice workers without changing the graph or evaluator.
# Keep a fixed small cap rather than FFmpeg's unbounded machine-wide default;
# paused preview and export must use the same policy.
RENDER_FILTER_THREADS = max(1, min(4, os.cpu_count() or 1))
# Background renders (playback/range preparation, export) may use up to eight
# slice workers: measured 12.55 -> 7.90 s median for the heavy 2 s fixture on
# 8 logical CPUs with bit-exact decoded output (benchmarks/worker-cap-4-vs-8.json).
# They run at below-normal OS priority so the UI and interactive paused frames
# (which keep RENDER_FILTER_THREADS) win any contention.
BACKGROUND_FILTER_THREADS = max(1, min(8, os.cpu_count() or 1))
BACKGROUND_LOW_PRIORITY = True  # Preferences may turn this off.
# An export the owner waits for (render_project(foreground=True): Export Media) runs at normal priority. Measured
# 15 Nov 2026 with a busy processor: below normal, a 4K clip's FFmpeg took 19-25 s for what took 3.5-4.3 s at
# normal priority (it waits for every other program). Previews, preparation and analysis stay below normal.
_FOREGROUND = threading.local()
# The H.264 encoder's threads: 2 up to 1080p (unchanged; the filters cost far more there), more above it - a
# 2160 x 4096 export encoded 12.9 frames a second on 2 threads and 25-28 with x264's own count (14 Nov 2026 audit).
ENCODER_THREADS_SMALL = 2
ENCODER_SMALL_PIXELS = 1920 * 1088
LARGE_DECODER_THREADS = 4  # Decoder threads of a video or picture sequence larger than 1080p.


def encoder_threads(width: int, height: int) -> int:
    """libx264 threads for a width x height export: x264's own choice above 1080p (1.5 per logical CPU, at most 16)."""
    if width * height <= ENCODER_SMALL_PIXELS:
        return ENCODER_THREADS_SMALL
    return max(ENCODER_THREADS_SMALL, min(16, (os.cpu_count() or 2) * 3 // 2))
_HEAVY_RENDER_LOCK = threading.Lock()

# Performance hints only, never project timing authority. Bound and version them
# by the actual file; old projects need at most one worker-side metadata probe.
_SOURCE_TIMEBASES = {}
_TIMEBASE_LOCK = threading.Lock()
_TIMEBASE_EPOCH = 0
_FRAMEWISE_8BIT_FORMATS = {"yuv420p", "yuv422p", "yuv444p", "rgb24", "bgr24",
                         "rgba", "bgra", "argb", "abgr", "gbrp", "gbrap"}


def _media_stamp(path):
    resolved = Path(path).resolve(strict=True)
    stat = resolved.stat()
    return (os.path.normcase(str(resolved)), stat.st_dev, stat.st_ino,
            stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size)


def clear_timebase_hints():
    global _TIMEBASE_EPOCH
    with _TIMEBASE_LOCK:
        _TIMEBASE_EPOCH += 1
        _SOURCE_TIMEBASES.clear()


def _remember_timebase(stamp, text, pixel_format=None, *, expected_epoch=None):
    try:
        value = Fraction(text)
        if value <= 0:
            return
    except (ValueError, TypeError, ZeroDivisionError):
        return
    with _TIMEBASE_LOCK:
        if expected_epoch is not None and expected_epoch != _TIMEBASE_EPOCH:
            return
        _SOURCE_TIMEBASES[stamp] = (value, pixel_format)
        while len(_SOURCE_TIMEBASES) > 512:
            _SOURCE_TIMEBASES.pop(next(iter(_SOURCE_TIMEBASES)))


def _ensure_timebase(source, cancel_event):
    if source.media_type != "Video":
        return
    stamp = _media_stamp(source.path)
    with _TIMEBASE_LOCK:
        epoch = _TIMEBASE_EPOCH
        if stamp in _SOURCE_TIMEBASES:
            return
    _ffmpeg, ffprobe = discover_tools()
    result = _run_probe([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                         "stream=time_base,pix_fmt", "-of", "json", source.path], cancel_event=cancel_event)
    if not result.returncode and stamp == _media_stamp(source.path):
        try:
            stream = json.loads(result.stdout)["streams"][0]
            _remember_timebase(stamp, stream["time_base"], stream.get("pix_fmt"), expected_epoch=epoch)
        except (ValueError, KeyError, IndexError, TypeError):
            pass  # A missing hint retains the original-In reference path.


def _safe_seek(source, sample_ms, remaining_ms, frame_duration, *, any_format=False):
    """(seek_ms, seek_ticks): an integer-ms input seek at or before ``sample_ms`` whose
    length is a whole number of the source's ticks, or (0, 0) to decode from the In point.

    ``any_format`` accepts every source with a known timebase (export parts seek
    whatever they can); paused frames keep the verified 8-bit set."""
    if source.media_type != "Video":
        return 0, 0
    with _TIMEBASE_LOCK:
        hint = _SOURCE_TIMEBASES.get(_media_stamp(source.path))
    if hint is None or (not any_format and hint[1] not in _FRAMEWISE_8BIT_FORMATS):
        return 0, 0
    timebase = hint[0]
    # An integer-ms shift whose duration is an exact number of input ticks.
    # It also survives FFmpeg's microsecond option parsing. Restoring those
    # integer ticks BEFORE CFR/effects preserves the original phase exactly.
    quantum_ms = (timebase * 1000).numerator
    if remaining_ms <= quantum_ms + 2*frame_duration:
        return 0, 0  # Retain the original EOF behavior near the clip's tail.
    seek_ms = math.floor(sample_ms/quantum_ms)*quantum_ms
    return seek_ms, int(Fraction(seek_ms, 1000)/timebase)


HARDWARE_DECODE = True  # Exports decode large H.264 / H.265 sources on the NVIDIA card when its test passed.
HARDWARE_DECODE_LIMITS = {"h264": 4096, "hevc": 8192}  # NVDEC's largest side (RTX 20 series and newer).
_SOURCE_DECODE: dict = {}  # media stamp -> (codec, pixel format, coded width, coded height)
_DECODE_LOCK = threading.Lock()


def _hardware_decodable(source, cancel_event=None) -> str | None:
    """The codec when an export may decode this video on the NVIDIA card: larger than 1080p (smaller ones decode
    fast enough on the processor and the card's start costs more), H.264 or H.265 in 8-bit 4:2:0 within NVDEC's
    size, and the PC's decode test passed (hardware.decode_test: the very same frames as the processor's decoder).
    None: software decoding."""
    if (not HARDWARE_DECODE or source.media_type != "Video" or source.is_still
            or (source.width or 0) * (source.height or 0) <= ENCODER_SMALL_PIXELS):
        return None
    try:
        stamp = _media_stamp(source.path)
    except OSError:
        return None
    with _DECODE_LOCK:
        hint = _SOURCE_DECODE.get(stamp)
    if hint is None:
        _ffmpeg, ffprobe = discover_tools()
        try:
            result = _run_probe([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                 "stream=codec_name,pix_fmt,width,height", "-of", "json", source.path],
                                cancel_event=cancel_event)
        except RenderCancelled:
            raise
        except (MediaError, OSError):
            return None
        try:
            stream = json.loads(result.stdout)["streams"][0] if not result.returncode else {}
            hint = (str(stream.get("codec_name", "")), str(stream.get("pix_fmt", "")),
                    int(stream.get("width") or 0), int(stream.get("height") or 0))
        except (ValueError, KeyError, IndexError, TypeError):
            hint = ("", "", 0, 0)
        with _DECODE_LOCK:
            _SOURCE_DECODE[stamp] = hint
            while len(_SOURCE_DECODE) > 512:
                _SOURCE_DECODE.pop(next(iter(_SOURCE_DECODE)))
    codec, pixel_format, coded_w, coded_h = hint
    if codec not in HARDWARE_DECODE_LIMITS or pixel_format != "yuv420p":
        return None
    if not 0 < max(coded_w, coded_h) <= HARDWARE_DECODE_LIMITS[codec]:
        return None
    import hardware
    return codec if hardware.decode_test(codec, cancel_event) else None


def _card_decode_wanted(project, cancel_event=None) -> bool:
    """True when a render of ``project`` should decode on the NVIDIA card: one of its videos can
    (_hardware_decodable) and the card is not busy with other work (hardware.card_busy: then the decode would wait
    for it)."""
    from composition_data import iter_sources
    used = {clip.source_id for clip in project.clips}
    if not any(source.id in used and _hardware_decodable(source, cancel_event) for source in iter_sources(project)):
        return False
    import hardware
    return not hardware.card_busy()


def _can_select_early(source):
    if source.media_type == "Graphic":
        return True  # Our Qt rasterizer creates a static 8-bit RGBA image.
    with _TIMEBASE_LOCK:
        hint = _SOURCE_TIMEBASES.get(_media_stamp(source.path))
    return bool(hint and hint[1] in _FRAMEWISE_8BIT_FORMATS)


class MediaError(RuntimeError):
    """An actionable local-media or render error, safe to show in the UI."""


class RenderCancelled(MediaError):
    """The caller cancelled a render before its output was committed."""


def _process_options() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


# Windows refuses a process command line over 32 767 characters (measured: 32 764
# plus the program path). Every clip is one ``-i`` input, so a long talk cut into
# hundreds of pieces, or hundreds of captions, exceeds it: such renders are split
# into frame-exact parts (render_project) or played in consecutive windows
# (live_playback). The same budget applies on every platform so a sequence
# renders the same way everywhere.
MAX_COMMAND_CHARS = 30_000


def command_length(command) -> int:
    """Characters of the command line FFmpeg would receive (Windows quoting rules)."""
    return len(subprocess.list2cmdline([str(item) for item in command]))


def physical_memory_bytes() -> int:
    """Installed RAM (8 GB when it cannot be read)."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                            ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                            ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                            ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                            ("ullAvailExtendedVirtual", ctypes.c_uint64)]
            status = Status(dwLength=ctypes.sizeof(Status))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
        else:
            return int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        pass
    return 8 * 1024**3


def available_memory_bytes() -> int | None:
    """Memory a new process can still take: on Windows the commit charge left (RAM plus page file not yet
    promised to programs - an allocation past it fails with "Cannot allocate memory" however much RAM is free);
    elsewhere the free RAM. None when it cannot be read."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                            ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                            ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                            ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
                            ("ullAvailExtendedVirtual", ctypes.c_uint64)]
            status = Status(dwLength=ctypes.sizeof(Status))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullAvailPageFile)
        else:
            return int(os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        pass
    return None


# One FFmpeg process holds every input of its part at once: each still / raster keeps its
# decoded frame plus its scaled and padded copies, a video input its decoder's reference
# frames. Measured on 7.8 GB: 181 raster inputs at 1080x1920 initialise (in 13 s), 241
# fail with "Cannot allocate memory". A part may use this share of RAM (estimated per
# input by _input_memory); the command-line budget bounds parts as well.
PART_MEMORY_FRACTION = 0.25
PART_MEMORY_BYTES = min(3 * 1024**3, max(512 * 1024**2, int(physical_memory_bytes() * PART_MEMORY_FRACTION)))
# A full-canvas perspective warp of the fast path (a keyed Transform, fast_effects): its sample table and the
# frames of the warp and of its alpha's warp. Measured 20 Nov 2026 at 1080 x 1920: about 85 MB per warp, ten
# frames of the render (scratchpad memfix/synth.py: 1 warp 123 MB, 12 warps 1 063 MB, 24 warps 2 089 MB).
WARP_FRAMES = 10
SUBJECT_FRAMES = 17  # The person mask's chain of a video clip (_input_memory).
EFFECT_FRAMES = 2    # Each other effect of a video clip or picture (_input_memory).
_LOW_MEMORY = threading.local()  # .on: a render once more after "Cannot allocate memory" (render_project).


def _part_memory_budget() -> int:
    """The memory one part's FFmpeg may take by _input_memory: half of PART_MEMORY_BYTES in a render run once
    more after running out of memory (shorter parts)."""
    return PART_MEMORY_BYTES // 2 if getattr(_LOW_MEMORY, "on", False) else PART_MEMORY_BYTES


def _canvas_warps(clip) -> int:
    """Full-canvas perspective warps the fast path draws for the clip: one per keyed Transform, one per run of
    them drawn as one (fast_effects.transform_runs). 0 on the exact path (it draws no perspective)."""
    if not getattr(_FAST_EFFECTS, "enabled", False):
        return 0
    from fast_effects import GEOMETRY, transform_runs
    effects = [effect for effect in clip.effects if effect.enabled]
    keyed = sum(1 for effect in effects
                if effect.kind == "transform" and any(effect.keyframes.get(name) for name in GEOMETRY))
    return keyed - sum(end - first - 1 for first, end in transform_runs(effects).items())


def _input_memory(project, clip, source, render_width: int, render_height: int, raster_size=None) -> int:
    """Estimated bytes one clip's inputs keep alive in a render process.

    ``raster_size`` is the size graphics were rasterized at (the sequence size
    unless the caller made smaller ones, as live playback does). A video or
    picture adds its fast-path warps (_canvas_warps, WARP_FRAMES each)."""
    render = render_width * render_height * 4
    if source.is_composition:
        return 64 * 1024**2
    if source.media_type == "Graphic":
        from composition_rendering import highlighted
        raster_width, raster_height = raster_size or (project.width, project.height)
        native = raster_width * raster_height * 4
        frames = 3 * max(native, render)
        return frames * (2 if highlighted(source.graphic) else 1)
    native = int(source.width or project.width) * int(source.height or project.height)
    warps = _canvas_warps(clip) * WARP_FRAMES * render
    # Each other effect writes its own frames (a colour step at 16 bits twice the size): measured 20 Nov 2026, a
    # 1080 x 1920 talk piece with colour wheels and a colour step kept 40 MB more (scratchpad memfix/pieces.py).
    steps = sum(1 for effect in clip.effects if effect.enabled
                and effect.kind not in ("transform", "subject", "xfade")) * EFFECT_FRAMES * render
    if source.is_still:
        return 3 * max(native * 4, render) + warps + steps
    # The person mask's chain (the mask, its blur, the half-size background blend, the merge): the proof's talk
    # pieces kept about 140 MB more each than the same pieces without it (IMG_7233, 20 Nov 2026).
    subject = SUBJECT_FRAMES * render if _subject_settings(clip, source) is not None else 0
    # ~10 decoder / reference frames at 1.5 B/px plus the fitted copies.
    return native * 15 + 3 * render + subject + warps + steps


def _window_grain(project) -> int:
    """Frames per render-part unit (about one second).

    Part lengths are multiples of this, so each part lasts a whole number of
    microseconds (the concat demuxer's clock) and of 48 kHz samples: parts
    join without any timestamp rounding."""
    num, den = project.frame_rate.numerator, project.frame_rate.denominator
    step = math.lcm(num // math.gcd(num, den * 1_000_000), num // math.gcd(num, den * 48_000))
    return step * max(1, round(project.frame_rate / step))


def _window_fit(project, spans: dict, fixed: int, budget: int, render_size=None, memory_budget=None,
                raster_size=None):
    """``fits(a, b)`` for _fitted_windows, priced without building a graph.

    A picture command for frame window [a, b) is the fixed part plus the inputs
    of the clips visible in it; ``spans`` (from _build_graph's input_spans of a
    windowless picture-only build) holds each clip's own arguments, which are
    the same in every window. Exact: the command is the space-joined tokens.
    With ``render_size`` the window's inputs must also fit ``memory_budget``
    (PART_MEMORY_BYTES) by _input_memory (graphics rasterized at ``raster_size``)."""
    lengths = {clip_id: command_length(args) + 1 for clip_id, args in spans.items() if args}
    memory = {}
    if render_size is not None:
        memory = {clip.id: _input_memory(project, clip, project.source(clip.source_id), *render_size, raster_size=raster_size)
                  for clip in project.clips if clip.id in lengths}
    limit = _part_memory_budget() if memory_budget is None else memory_budget
    # Each clip's visibility and frame span are worked out once, here: _fitted_windows asks fits() for many
    # windows, and checking every clip again for each (with the frame rate's fractions) took 16 s before Play of a
    # 3200-clip sequence (benchmarks/engine_profile.py "long", plan v2 B4). The same test as
    # _visible_picture(project, clip, (a, b)): visible on its own, and max(a, first) < min(b, end).
    rate = project.frame_rate
    frames = [(clip.id, math.ceil(clip.start_ms*rate/1000), math.ceil(clip.end_ms*rate/1000))
              for clip in project.clips if clip.id in lengths and _visible_picture(project, clip)]

    def fits(a: int, b: int) -> bool:
        visible = [clip_id for clip_id, first, end in frames if max(a, first) < min(b, end)]
        if fixed + sum(lengths[clip_id] for clip_id in visible) > budget:
            return False
        return sum(memory[clip_id] for clip_id in visible) <= limit if memory else True
    return fits


FRAME_COUNTED_EFFECTS = {"corner_pin", "transform_3d"}  # Animated warps clocked by perspective's frame count.


def _frame_counted(clip) -> bool:
    """True when one of the clip's effects is clocked by perspective's input frame count (it
    has no time variable): the animated warps, and with the live stand-ins on (fast exports)
    a Transform with keyframed geometry and a Shake too (fast_effects.animated_geometry_filters
    and shake_filters count (in-1) frames; found 2026-11-06: a windowed fast export restarted
    them at the window, frames differed by a mean of 19-96)."""
    fast = getattr(_FAST_EFFECTS, "enabled", False)
    for effect in clip.effects:
        if not effect.enabled:
            continue
        if effect.kind in FRAME_COUNTED_EFFECTS and any(effect.keyframes.values()):
            return True
        if fast and effect.kind == "transform":
            from fast_effects import GEOMETRY
            if any(effect.keyframes.get(name) for name in GEOMETRY):
                return True
        if fast and effect.kind == "shake":
            values = {**EFFECT_SPECS["shake"]["defaults"], **effect.params}
            if float(values["amount"]) != 0 or float(values["tilt"]) != 0:
                return True
    return False


def _counted_by_transform_only(clip) -> bool:
    """True when the only frame-counted effects of the clip are fast-path Transforms (no Shake, Corner Pin or 3D
    Layer): their warp's counter can start at a still's skipped frames (fast_effects frame_base)."""
    for effect in clip.effects:
        if not effect.enabled:
            continue
        if effect.kind in FRAME_COUNTED_EFFECTS and any(effect.keyframes.values()):
            return False
        if effect.kind == "shake":
            values = {**EFFECT_SPECS["shake"]["defaults"], **effect.params}
            if float(values["amount"]) != 0 or float(values["tilt"]) != 0:
                return False
    return True


COUNTED_SKIP = True  # Tests turn it off to build the old graph (every frame from the In point fitted and warped).
COUNTED_SKIP_EFFECTS = frozenset({"transform", "color", "white_balance", "lut", "curves", "color_wheels",
                                  "hsl_secondary", "fade", "crop"})  # Effects that read no frame count nor history.
COUNTED_SKIP_MARGIN = 2  # Frames kept before the part's first one (the source's first frame may sit a slot late).


def _counted_skip(clip, source, local_window, project) -> int:
    """How many of a video clip's first frames (after its CFR step) a render part may drop before the fit and the
    effects: a clip whose fast Transform counts perspective's input frames decodes from its In point (it cannot
    seek, _window_seeks), and before this every earlier frame was also fitted and warped. Dropping a COUNT of frames
    keeps the count exact: the warp's counter starts at that number (fast_effects frame_base), so every kept frame
    gets the very value it had. Only clips at normal speed whose effects read no frame count or history (a Grain's
    noise or a Shake would change) and 8-bit sources (the fit commutes with the CFR step, as for paused frames).
    0: nothing is dropped."""
    if (not COUNTED_SKIP or local_window is None or source.media_type != "Video" or source.is_still
            or getattr(clip, "speed", 1.0) != 1.0 or not getattr(_FAST_EFFECTS, "enabled", False)):
        return 0
    effects = [effect for effect in clip.effects if effect.enabled]
    if not effects or any(effect.kind not in COUNTED_SKIP_EFFECTS for effect in effects):
        return 0
    if not _frame_counted(clip) or not _selects_early(source):
        return 0
    return max(0, local_window[0] - COUNTED_SKIP_MARGIN)


def _selects_early(source) -> bool:
    """_can_select_early after the source's format hint was read (a part's clip that cannot seek never asked)."""
    try:
        _ensure_timebase(source, None)
    except (OSError, MediaError):
        return False
    return _can_select_early(source)


def _window_seeks(project, first: int, cancel_event=None) -> tuple[dict, dict]:
    """(clip_seeks, clip_offsets) for a picture render window starting at frame ``first``.

    Inputs of clips that began before the window seek to it instead of decoding
    everything from their In point: video by a verified tick-exact seek
    (_safe_seek with the source's probed timebase; unknown timebases decode from
    In), stills by placing their one frame at the window. Frame-exact: the ticks
    are restored before CFR and effects, as paused frames do."""
    seeks, offsets = {}, {}
    if first <= 0:
        return seeks, offsets
    frame_duration = 1000 / project.frame_rate
    start_ms = first * frame_duration
    for clip in project.clips:
        if clip.is_group or not getattr(clip, "enabled", True):
            continue
        source, track = project.source(clip.source_id), project.track(clip.track_id)
        if track.kind != "Video" or source.is_composition or not source.has_video:
            continue
        if not clip.start_ms < start_ms < clip.end_ms:
            continue
        if _frame_counted(clip) and not (source.is_still and _counted_by_transform_only(clip)):
            # Their clock counts frames from the chain's first frame (perspective has no
            # time variable), so a seeked chain would restart the animation: decode from In.
            # (A still whose only counted effect is the fast Transform is placed at the window: its warp's
            # counter starts at the frames it skipped, _build_graph's frame_base.)
            continue
        delta = start_ms - clip.start_ms
        if source.media_type == "Graphic":
            from graphics_renderer import is_animated
            if is_animated(source.graphic):
                # An image sequence at the sequence rate: whole frames are exact ticks (1/fps).
                rate = getattr(clip, "speed", 1.0)
                factor = Fraction(rate).limit_denominator(10000) if rate != 1.0 else 1
                frames_in = int(delta * factor * project.frame_rate / 1000)
                if frames_in > 0:
                    seeks[clip.id] = (Fraction(frames_in * 1000) / project.frame_rate, frames_in)
                continue
        if source.is_still:
            # On the clip's own frame grid: the frame a full render shows at the window is the clip's last frame
            # at or before it. Placed off the grid (a clip that starts between frames), the CFR step would snap
            # the one frame to the next slot and the window's frame would show nothing of the clip.
            frames_in = math.floor(delta * project.frame_rate / 1000)
            offsets[clip.id] = Fraction(frames_in * 1000) / project.frame_rate
            continue
        if source.media_type != "Video":
            continue
        _ensure_timebase(source, cancel_event)
        rate = getattr(clip, "speed", 1.0)
        factor = Fraction(rate).limit_denominator(10000) if rate != 1.0 else 1
        seek_ms, seek_ticks = _safe_seek(source, delta*factor, (clip.duration_ms - delta)*factor,
                                         frame_duration*factor, any_format=True)
        if seek_ms:
            seeks[clip.id] = (seek_ms, seek_ticks)
    return seeks, offsets


def _fitted_windows(first: int, stop: int, grain: int, fits, rate=30.0) -> list[tuple[int, int]]:
    """Consecutive frame windows covering [first, stop) whose commands fit.

    ``fits(a, b)`` says whether the render of [a, b) fits the command-line
    budget; it never gets easier with a longer window, so each window is the
    longest fitting one (binary search over ``grain`` units; the last window
    ends at ``stop``). ``rate`` only words the error."""
    windows: list[tuple[int, int]] = []
    start = first
    while start < stop:
        units = -(-(stop - start) // grain)
        if fits(start, stop):
            windows.append((start, stop))
            break
        if not fits(start, min(stop, start + grain)):
            raise MediaError(
                f"Too many clips and graphics overlap around {start / float(rate):.1f} s for one render. "
                "Nest some of them in a composition, or mute what is not needed, then retry.")
        low, high = 1, units
        while high - low > 1:
            middle = (low + high) // 2
            if fits(start, min(stop, start + grain * middle)):
                low = middle
            else:
                high = middle
        end = min(stop, start + grain * low)
        windows.append((start, end))
        start = end
    return windows


_TOOLS_CACHE: tuple[str, str] | None = None


def bundled_tool_dirs() -> list[Path]:
    """Folders that may hold a shipped ffmpeg/ffprobe, most specific first.

    ``CUTROOM_FFMPEG_DIR`` (explicit), the ``ffmpeg`` folder next to the
    installed executable (PyInstaller build), then one next to this module
    (a checkout with a local copy)."""
    folders = []
    configured = os.environ.get("CUTROOM_FFMPEG_DIR")
    if configured:
        folders.append(Path(configured))
    if getattr(sys, "frozen", False):
        folders.append(Path(sys.executable).resolve().parent / "ffmpeg")
    folders.append(Path(__file__).resolve().parent / "ffmpeg")
    return folders


def discover_tools() -> tuple[str, str]:
    """Locate FFmpeg/ffprobe: a bundled copy first, then PATH; cached while both exist.

    shutil.which scans every PATH entry x PATHEXT on Windows (measured several
    ms per call); every render and probe asked again.
    """
    global _TOOLS_CACHE
    if _TOOLS_CACHE is not None and all(os.path.isfile(path) for path in _TOOLS_CACHE):
        return _TOOLS_CACHE
    suffix = ".exe" if os.name == "nt" else ""
    ffmpeg = ffprobe = None
    for folder in bundled_tool_dirs():
        candidate_ffmpeg, candidate_ffprobe = folder / f"ffmpeg{suffix}", folder / f"ffprobe{suffix}"
        if candidate_ffmpeg.is_file() and candidate_ffprobe.is_file():
            ffmpeg, ffprobe = str(candidate_ffmpeg), str(candidate_ffprobe)
            break
    if not ffmpeg:
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
    if ffmpeg and ffprobe:
        _TOOLS_CACHE = (ffmpeg, ffprobe)
    if not ffmpeg or not ffprobe:
        raise MediaError(
            "FFmpeg and ffprobe were not found (bundled folder or PATH). Make the existing local "
            "FFmpeg installation available, then restart Cutroom Local."
        )
    return ffmpeg, ffprobe


def _number(value: object, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (ValueError, TypeError):
        return default
    return result if math.isfinite(result) else default


def _rate(value: object) -> float:
    try:
        numerator, denominator = str(value).split("/")
        return _number(numerator) / _number(denominator)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _file_type(path: Path) -> str:
    suffix = path.suffix.lower()
    for extensions, kind in (
        (VIDEO_EXTENSIONS, "Video"),
        (AUDIO_EXTENSIONS, "Audio"),
        (IMAGE_EXTENSIONS, "Image"),
    ):
        if suffix in extensions:
            return kind
    raise MediaError(f"Unsupported media file type: {suffix or 'no extension'}.")


# Ogg is one container for both: Theora picture (.ogv) or sound only (.ogg / .oga). The streams inside decide.
OGG_EXTENSIONS = frozenset({".ogv", ".ogg", ".oga"})
_STILL_CODECS = frozenset({"mjpeg", "png", "bmp", "gif", "webp", "tiff"})


def _is_cover_picture(stream: dict, kind: str) -> bool:
    """A picture stream that is only the file's cover art, not video: ffprobe marks it attached_pic (the cover
    of an MP3, M4A or FLAC, reported at 90000 fps), or in a sound file it is a single-frame still picture."""
    disposition = stream.get("disposition")
    if isinstance(disposition, dict) and _number(disposition.get("attached_pic")) == 1:
        return True
    if kind != "Audio" or str(stream.get("codec_name") or "").lower() not in _STILL_CODECS:
        return False
    frames = stream.get("nb_frames")
    return frames in (None, "", "N/A") or _number(frames) <= 1


def _run_probe(command, *, cancel_event=None, timeout=30):
    """Bounded real in-flight probing, with both pipes drained and child reaped."""
    _check_cancel(cancel_event)
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, **_process_options())
    deadline = time.monotonic() + timeout
    try:
        while True:
            _check_cancel(cancel_event)
            if time.monotonic() >= deadline:
                raise MediaError("Media inspection timed out. Try a shorter or repaired file.")
            try:
                stdout, stderr = process.communicate(timeout=.1)
                _check_cancel(cancel_event)
                return subprocess.CompletedProcess(command, process.returncode,
                    stdout.decode("utf-8", errors="replace"), stderr.decode("utf-8", errors="replace"))
            except subprocess.TimeoutExpired:
                pass
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=2)


def probe_media(path: str | Path, media_type: str | None = None, *, cancel_event=None) -> Source:
    """Inspect a local file with ffprobe, without decoding it in the UI thread.

    Images are stills with a default five-second duration (the timeline can
    extend them). HDR PQ/HLG footage is recorded as such (colour metadata on
    the Source, a warning for the bin) and tone-mapped to Rec.709 SDR by the
    shared graph (hdr_tone_map_filters); it is never shown washed out.
    """
    _check_cancel(cancel_event)
    try:
        resolved = Path(path).resolve(strict=True)
        if not resolved.is_file():
            raise MediaError("The selected path is not a regular file.")
        inspected_version = _media_stamp(resolved)
    except (OSError, ValueError) as error:
        raise MediaError(f"Cannot access media: {path}. {error}") from error
    actual_type = _file_type(resolved)
    ogg = resolved.suffix.lower() in OGG_EXTENSIONS
    if media_type is not None and media_type != actual_type and not ogg:
        raise MediaError("The media type does not match the file's extension.")
    kind = actual_type
    _ffmpeg, ffprobe = discover_tools()
    command = [
        ffprobe,
        "-v", "error",
        "-show_entries",
        "stream=index,codec_type,codec_name,nb_frames,width,height,pix_fmt,avg_frame_rate,r_frame_rate,duration,"
        "start_time,time_base,color_transfer,color_primaries,color_space:stream_tags=rotate:"
        "stream_side_data=rotation:stream_disposition=attached_pic:format=duration,start_time",
        "-of", "json",
        str(resolved),
    ]
    try:
        result = _run_probe(command, cancel_event=cancel_event)
    except subprocess.TimeoutExpired as error:
        raise MediaError("Media inspection timed out. Try a shorter or repaired file.") from error
    except OSError as error:
        raise MediaError(f"Could not run ffprobe: {error}") from error
    if result.returncode:
        detail = result.stderr.strip()[-1200:]
        raise MediaError(f"The file could not be read as media. {detail}")
    try:
        metadata = json.loads(result.stdout)
        streams = metadata.get("streams", [])
        if not isinstance(streams, list):
            raise ValueError("Invalid stream metadata")
    except (ValueError, TypeError, AttributeError) as error:
        raise MediaError("ffprobe returned invalid media information.") from error
    # Cover art is not video: a sound file with a cover stays a sound file (no picture, no 90000 fps).
    video = next(
        (stream for stream in streams if isinstance(stream, dict) and stream.get("codec_type") == "video"
         and not _is_cover_picture(stream, "Audio" if ogg else kind)),
        None,
    )
    if ogg:
        kind = "Video" if video else "Audio"
        if media_type is not None and media_type not in (kind, actual_type):
            raise MediaError("The media type does not match the file's contents.")
    audio = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"),
        None,
    )
    if kind in {"Video", "Image"} and not video:
        raise MediaError("No readable picture stream was found in this file.")
    if kind == "Audio" and not audio:
        raise MediaError("No readable audio stream was found in this file.")
    color_transfer = str(video.get("color_transfer") or "") if video else ""
    color_primaries = str(video.get("color_primaries") or "") if video else ""
    color_space = str(video.get("color_space") or "") if video else ""
    warning = ""
    if color_transfer in HDR_TRANSFERS:
        warning = ("HDR (PQ/HLG) footage: shown and exported tone-mapped to Rec.709 SDR (mid-tones kept, "
                   "highlights compressed). The original file is never changed.")
    width = int(_number(video.get("width"))) if video else 0
    height = int(_number(video.get("height"))) if video else 0
    if video and (width <= 0 or height <= 0):
        raise MediaError("The file has no valid picture dimensions.")
    rotation = 0.0
    if video:
        rotation = _number(video.get("tags", {}).get("rotate"))
        for side_data in video.get("side_data_list", []):
            if "rotation" in side_data:
                rotation = _number(side_data["rotation"])
        if round(rotation) % 180 == 90:
            width, height = height, width
    duration = max(
        [_number(metadata.get("format", {}).get("duration"))]
        + [_number(stream.get("duration")) for stream in streams]
    )
    duration_ms = 5000 if kind == "Image" else round(duration * 1000)
    if duration_ms <= 0:
        raise MediaError("The file has no usable duration. Try a repaired copy.")
    fps = 0.0
    if inspected_version != _media_stamp(resolved):
        raise MediaError("Media changed during inspection. Import the updated file again.")
    if video:
        fps = _rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate"))
        _remember_timebase(inspected_version, video.get("time_base"), video.get("pix_fmt"))
    return Source(
        id=uuid4().hex,
        path=str(resolved),
        name=resolved.name,
        media_type=kind,
        duration_ms=duration_ms,
        has_video=video is not None,
        has_audio=audio is not None and kind != "Image",
        width=width,
        height=height,
        fps=fps,
        warning=warning,
        color_transfer=color_transfer,
        color_primaries=color_primaries,
        color_space=color_space,
    )


HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
_ZSCALE_PRIMARIES = {"bt2020": "2020", "bt709": "709", "smpte432": "smpte432", "smpte431": "smpte431"}
_ZSCALE_MATRICES = {"bt2020nc": "2020_ncl", "bt2020c": "2020_cl", "bt709": "709", "bt470bg": "470bg", "smpte170m": "170m"}


def hdr_tone_map_filters(source) -> str:
    """Filters (ending with a comma) that bring PQ / HLG footage to Rec.709 SDR, or "".

    Measured on 5 Nov 2026 with SDR patches round-tripped through PQ / BT.2020
    10-bit: decoded naively, mid grey 117 came out 84 and white 235 came out
    123 (the washed-out HDR look); through this chain grey 117 -> 117, dark
    39 -> 39, white 235 -> 231, red stays red. mobius keeps everything below
    about 70 nits unchanged and compresses 100-1000 nits into the top of the
    SDR range; desat=0 keeps hues. The same chain feeds paused frames, live
    playback, proxies and export, so they agree.
    """
    transfer = getattr(source, "color_transfer", "")
    if transfer not in HDR_TRANSFERS:
        return ""
    primaries = _ZSCALE_PRIMARIES.get(getattr(source, "color_primaries", ""), "2020")
    matrix = _ZSCALE_MATRICES.get(getattr(source, "color_space", ""), "2020_ncl")
    return (f"zscale=tin={transfer}:pin={primaries}:min={matrix}:rin=tv:t=linear:npl=100:p=709,format=gbrpf32le,"
            "tonemap=mobius:param=0.7:peak=10:desat=0,zscale=t=709:p=709,format=gbrp,")


def source_colour_filters(source) -> str:
    """Filters (ending with a comma) that bring a source's picture into the Rec.709 working space, or "": the ONE
    colour hook of the shared graph (colour_management.input_filters, plan v2 C20). Rec.709 / sRGB media and graphics
    get "", HDR with the natural look gets hdr_tone_map_filters (byte for byte as before), camera logs, Rec.2020 and
    the ACES film looks get a baked OpenColorIO LUT."""
    import colour_management
    return colour_management.input_filters(source)


def _seconds(milliseconds: int) -> str:
    if isinstance(milliseconds, Fraction):
        return f"{float(milliseconds / 1000):.9f}"
    return f"{milliseconds / 1000:.3f}"


def _same_path(first: Path, second: Path) -> bool:
    if os.path.normcase(str(first.resolve())) == os.path.normcase(str(second.resolve())):
        return True
    try:
        return first.samefile(second)
    except OSError:
        return False


def _dimensions(project: Project, height: int | None) -> tuple[int, int]:
    if height is None:
        return project.width, project.height
    if isinstance(height, bool) or not isinstance(height, int) or height < 2:
        raise MediaError("Preview height must be a positive, even pixel size.")
    target_height = max(2, min(height, project.height) // 2 * 2)
    target_width = max(2, round(project.width * target_height / project.height / 2) * 2)
    return target_width, target_height


def _literal(value: float) -> str:
    """Only validated numeric data enters FFmpeg's expression language."""
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise MediaError("An effect contains an invalid numeric value.")
    return format(value, ".12g")


_FRAME_CONSTANTS = threading.local()  # frame_time_ms: the clip-local time of the ONE frame being built, or None
# Effects whose keyframed values are solved per pixel (geq) and whose filters take 'enable': a few frames of them
# are built one filter per frame, each with that frame's values as constants.
PER_FRAME_EFFECTS = {"transform", "mask", "spotlight", "draw_on"}
PER_FRAME_LIMIT = 6
GATED_EFFECTS = {"transform", "crop", "color", "fade", "mask", "blur"}
WINDOW_BASE_SKIP = True   # A render window's base starts one frame before the window.
WINDOW_SEEKS = True       # A paused frame of a composition project seeks its inputs to the frame.
# A still's effects that give the same pixels on every frame run ONCE on its one picture, before it is cloned
# (a title with Glow and Drop Shadow cost 134 ms of every exported frame; benchmarks/engine_profile.py "title").
STILL_EFFECTS_ONCE = True
CLOCKED_EFFECTS = {"fade", "grain", "shake"}  # Their filters read the clip clock even without keyframes.


def _same_on_every_frame(effects) -> bool:
    """True when each effect's filters have no time in them: no keyframes anywhere (a mask run's members
    included) and no kind that reads the clock. Such effects on a still give the same picture on every frame."""
    for effect in effects:
        for member in getattr(effect, "members", None) or (effect,):
            if member.kind in CLOCKED_EFFECTS or _animated(member):
                return False
    return True


def _exact_literal(value) -> str:
    """A double written with 17 digits, so FFmpeg reads back the very double the Python sampler computed."""
    try:
        value = float(value)  # effect_value answers a Fraction for a linear segment on an exact clock.
    except (TypeError, ValueError) as error:
        raise MediaError("An effect contains an invalid numeric value.") from error
    if not math.isfinite(value):
        raise MediaError("An effect contains an invalid numeric value.")
    return format(value, ".17g")


def _animated(effect) -> bool:
    return any(effect.keyframes.get(name) for name in effect.keyframes)


def _animated_expression(effect, parameter: str, offset_ms: int = 0, easing=easing_expression) -> str:
    """The parameter's keyframe curve on the clip clock T; ``easing`` writes a cubic segment's
    solve (easing.expression, scratch registers 2-6, unless the caller keeps values there).
    While one frame is being built (_effect_filters with ``frame_time_ms``), the value is a constant sampled by
    effects.effect_value - the same arithmetic as the expression's solve - so no solve runs per pixel."""
    frames = effect.keyframes.get(parameter, [])
    if not frames:
        return _literal(effect.params.get(parameter, EFFECT_SPECS[effect.kind]["defaults"][parameter]))
    frame_time_ms = getattr(_FRAME_CONSTANTS, "frame_time_ms", None)
    if frame_time_ms is not None:
        return _exact_literal(effect_value(effect, parameter, float(frame_time_ms) + offset_ms))
    clock = f"(T*1000+({offset_ms}))"
    result = _literal(frames[-1].value)
    for left, right in reversed(list(zip(frames, frames[1:]))):
        unit = f"clip(({clock}-({left.time_ms}))/{right.time_ms-left.time_ms},0,1)"
        if left.interpolation == "hold":
            value = _literal(left.value)
        else:
            if left.interpolation == "ease_in_out":
                unit = f"({unit})*({unit})*(3-2*({unit}))"
            elif left.interpolation == "cubic":
                unit = easing(unit, left.curve, _literal)
            value = f"({_literal(left.value)}+({_literal(right.value-left.value)})*({unit}))"
        result = f"if(lt({clock},{right.time_ms}),{value},{result})"
    return result


def _geq(*, red="r(X,Y)", green="g(X,Y)", blue="b(X,Y)", alpha="alpha(X,Y)") -> str:
    return f"geq=r='{red}':g='{green}':b='{blue}':a='{alpha}'"


def _linear_expression(terms, constant=0.0):
    """Fold static coefficients before FFmpeg evaluates millions of pixels."""
    parts = [f"({_literal(coefficient)})*({expression})"
             for coefficient, expression in terms if coefficient != 0]
    if constant != 0:
        parts.append(f"({_literal(constant)})")
    return "+".join(parts) or "0"


def lut_filter_path(path: str) -> str:
    """Two-level filtergraph escaping for a .cube path (apostrophes are refused)."""
    return "'" + str(Path(path).resolve()).replace("\\", "/").replace(":", "\\:") + "'"


def _chroma_key_filters(values) -> list[str]:
    """Pointwise key on the straight-alpha RGB canvas.

    FFmpeg's colorkey REPLACES alpha (masked/padded pixels would reappear), so
    the key is a geq that MULTIPLIES the existing alpha: distance from the
    screen colour (normalised RGB, like colorkey) below ``similarity`` is
    transparent, ramping to opaque over ``softness``. despill then removes the
    screen colour cast without touching alpha."""
    key = {"green": (0, 255, 0), "blue": (0, 0, 255)}[values["screen"]]
    distance = ("sqrt((pow(r(X,Y)-{0},2)+pow(g(X,Y)-{1},2)+pow(b(X,Y)-{2},2))/195075)").format(*key)
    similarity, softness = float(values["similarity"]), float(values["softness"])
    matte = (f"clip(({distance}-{_literal(similarity)})/{_literal(softness)},0,1)" if softness > 0
             else f"gt({distance},{_literal(similarity)})")
    filters = [_geq(red="r(X,Y)", green="g(X,Y)", blue="b(X,Y)", alpha=f"alpha(X,Y)*{matte}")]
    if float(values["spill"]) > 0:
        filters.append(f"despill=type={values['screen']}:mix={_literal(float(values['spill']))}:alpha=0")
        filters.append("format=gbrap")
    return filters


def _draw_on_filters(effect, values, offset_ms: int, ratio: float, width: int, height: int,
                     region=None) -> list[str]:
    """Draw On (plan v2 B6 row 6): the layer's alpha is multiplied by the reveal - 1 behind the front, 0 ahead
    of it, a ramp of ``softness`` px across it. The front moves across the box (canvas fractions) in the chosen
    direction as the keyframed ``progress`` goes 0 -> 1; "clockwise" sweeps the angle around the box's centre
    (0 at the top), "from_centre" grows a circle (a box at least DRAW_ON_BAND_RATIO times wider than tall opens
    from its centre line to both ends, a tall one up and down). At progress 0 nothing shows, at 1 everything (an overshoot
    easing past 1 is clipped), so the box only sets the path of the front. With ``region`` (a sprite box,
    sprite_layers.py) the picture is that box of the canvas: X and Y become canvas places (X+x, Y+y, exact
    integers), so every pixel gets the very value it gets on the whole canvas."""
    progress = f"clip({_animated_expression(effect, 'progress', offset_ms)},0,1)"
    x0, y0 = float(values["x"]) * width, float(values["y"]) * height
    w, h = max(1.0, float(values["w"]) * width), max(1.0, float(values["h"]) * height)
    x1, y1, cx, cy = x0 + w, y0 + h, x0 + w / 2, y0 + h / 2
    soft = max(1e-3, float(values["softness"]) * ratio)
    direction = values["direction"]
    p, s = "ld(2)", _literal(soft)
    if direction == "left_to_right":
        front = f"(({_literal(x0)})+{p}*({_literal(w)})-X)/{s}"
    elif direction == "right_to_left":
        front = f"(X-(({_literal(x1)})-{p}*({_literal(w)})))/{s}"
    elif direction == "top_to_bottom":
        front = f"(({_literal(y0)})+{p}*({_literal(h)})-Y)/{s}"
    elif direction == "bottom_to_top":
        front = f"(Y-(({_literal(y1)})-{p}*({_literal(h)})))/{s}"
    elif direction == "from_centre" and w >= DRAW_ON_BAND_RATIO * h:
        # A wide band opens from its centre line to both ends along its long side (the owner's report, 15 Nov:
        # a circle showed its middle as a round hole); a tall one from the middle up and down.
        front = f"({p}*({_literal(w / 2)})-abs(X-({_literal(cx)})))/{s}"
    elif direction == "from_centre" and h >= DRAW_ON_BAND_RATIO * w:
        front = f"({p}*({_literal(h / 2)})-abs(Y-({_literal(cy)})))/{s}"
    elif direction == "from_centre":
        radius = math.hypot(w / 2, h / 2)
        front = f"({p}*({_literal(radius)})-hypot(X-({_literal(cx)}),Y-({_literal(cy)})))/{s}"
    else:
        # The angle from the box's centre, 0 at the top, growing clockwise on the screen (Y points down);
        # mirrored in X for counterclockwise. Softness in angle units at the box's half size.
        dx = f"X-({_literal(cx)})" if direction == "clockwise" else f"({_literal(cx)})-X"
        angle = f"mod(atan2({dx},({_literal(cy)})-Y)+2*PI,2*PI)"
        front = f"({p}*2*PI-{angle})/{_literal(soft / max(1.0, max(w, h) / 2))}"
    factor = f"if(lte({p},0),0,if(gte({p},1),1,clip({front}+0.5,0,1)))"
    factor = _shift_xy(factor, region)
    return [_geq(alpha=f"st(2,{progress});alpha(X,Y)*({factor})")]


CROPPED_RASTERS = True     # Exports' still rasters hold only their box (graphics_renderer.render_graphic crop=True).
# Animated graphics (particles, noise, Lottie...) are drawn at the render size (paused frames and exports alike),
# not at the sequence size and shrunk on every frame (decision 66, 15 Nov 2026): a 2160 x 4096 particle sequence
# cost 90-150 ms a frame to decode and shrink for a 1080 x 2048 export. Still titles keep their size (drawn once).
RASTERS_AT_RENDER_SIZE = True
DRAW_ON_BAND_RATIO = 1.5  # "From centre" on a box this much longer than wide opens along its long side.
DRAW_ON_PER_FRAME = True   # Tests turn it off to build the old graph (the keyed progress solved per pixel).
DRAW_ON_FRAME_LIMIT = 1800  # Frames of a moving front built one filter each; a longer reveal keeps the solve.


def _draw_on_frames(effect, clip, project, width: int, height: int, label: str, fps: str, local_window,
                    region=None) -> list[str] | None:
    """Keyed Draw On for a whole clip (or a render window of it) without its progress solved per pixel: before,
    each pixel of each frame ran the cubic easing's 24-step solve (about 6 s a frame at 1080 x 2048 in the
    owner's motion title, 14 Nov 2026). The progress of each frame is sampled once here, the same number the
    expression gives at that frame (effects.effect_value, as paused frames use), and:
    - a frame where it is 0 or less shows nothing: its alpha is set to 0 (lutrgb, gated to those frames);
    - a frame where it is 1 or more shows everything: no filter;
    - a frame in between gets its own filter with the progress as a constant, enabled on that frame only.
    None (keep the expression) when more than DRAW_ON_FRAME_LIMIT frames are in between."""
    rate = project.frame_rate
    offset = getattr(clip, "effect_offset_ms", 0)
    last = math.ceil(clip.duration_ms * rate / 1000)
    first_frame, last_frame = (0, last) if local_window is None else (
        max(0, local_window[0]), min(last, local_window[1]))
    hidden, moving = [], []
    for frame_index in range(first_frame, last_frame + 1):
        progress = float(effect_value(effect, "progress", float(frame_index * 1000 / rate) + offset))
        if progress <= 0:
            hidden.append(frame_index)
        elif progress < 1:
            moving.append(frame_index)
    if len(moving) > DRAW_ON_FRAME_LIMIT:
        return None
    frame = f"floor(t*({fps})+0.5)"
    filters = []
    runs = []
    for frame_index in hidden:
        if runs and runs[-1][1] == frame_index - 1:
            runs[-1][1] = frame_index
        else:
            runs.append([frame_index, frame_index])
    if runs:
        gate = "+".join(f"between({frame},{a},{b})" for a, b in runs)
        filters.append(f"lutrgb=a=0:enable='{gate}'")
    for frame_index in moving:
        items = _effect_filters(effect, clip, project, width, height, f"{label}f{frame_index}",
                                frame_time_ms=frame_index * 1000 / rate, region=region)
        filters += [item + f":enable='eq({frame},{frame_index})'" for item in items]
    return filters


def _remove_logo_filters(values, width: int, height: int) -> list[str]:
    """Remove Static Logo (plan v2 B6 row 13): FFmpeg's delogo over the rectangle (canvas fractions -> pixels of
    this canvas). delogo needs the rectangle at least one pixel inside the frame, so it is clamped there; a
    rectangle that leaves nothing to fill gives no filter."""
    x0 = max(1, int(round(float(values["x"]) * width)))
    y0 = max(1, int(round(float(values["y"]) * height)))
    x1 = min(width - 2, int(round((float(values["x"]) + float(values["w"])) * width)))
    y1 = min(height - 2, int(round((float(values["y"]) + float(values["h"])) * height)))
    if x1 - x0 < 1 or y1 - y0 < 1:
        return []
    return [f"delogo=x={x0}:y={y0}:w={x1 - x0}:h={y1 - y0}:show={1 if values['show'] else 0}"]


_HSL_RANGES = {"reds": "r", "yellows": "y", "greens": "g", "cyans": "c", "blues": "b", "magentas": "m",
               "skin (reds + yellows)": "r+y"}


def _hsl_secondary_filters(values) -> list[str]:
    """Hue/saturation/intensity shift limited to one colour range (FFmpeg
    huesaturation on the RGB canvas; alpha untouched). Neutral = no filter."""
    shifts = [float(values[name]) for name in ("hue_shift", "sat_shift", "intensity")]
    if shifts == [0.0, 0.0, 0.0]:
        return []
    return [f"huesaturation=hue={_literal(shifts[0])}:saturation={_literal(shifts[1])}:"
            f"intensity={_literal(shifts[2])}:colors={_HSL_RANGES[values['colors']]}:"
            f"strength={_literal(float(values['strength']))}"]


def _curves_filters(values) -> list[str]:
    """Optional look preset, then a monotone (pchip) master curve through
    0/0, 0.25/shadows, 0.5/midtones, 0.75/highlights, 1/1. Neutral = no filter."""
    points = [float(values[name]) for name in ("shadows", "midtones", "highlights")]
    neutral_points = points == [0.25, 0.5, 0.75]
    if values["look"] == "none" and neutral_points:
        return []
    options = [] if values["look"] == "none" else [f"preset={values['look']}"]
    if not neutral_points:
        coordinates = " ".join(f"{x}/{_literal(y)}" for x, y in zip(("0.25", "0.5", "0.75"), points))
        options.append(f"master='0/0 {coordinates} 1/1'")
    options.append("interp=pchip")
    return ["curves=" + ":".join(options)]


def _color_wheel_filters(values) -> list[str]:
    """Per-channel lift/gamma/gain: out = (in*gain + lift*(1-in))^(1/gamma).
    Neutral values add no filter at all; alpha is untouched."""
    expressions = {}
    for channel in "rgb":
        lift, gamma, gain = (float(values[f"{stage}_{channel}"]) for stage in ("lift", "gamma", "gain"))
        if (lift, gamma, gain) == (0.0, 1.0, 1.0):
            continue
        graded = f"clip((val/255)*{_literal(gain)}+{_literal(lift)}*(1-val/255),0,1)"
        if gamma != 1.0:
            graded = f"pow({graded},{_literal(1/gamma)})"
        expressions[channel] = f"{channel}='clip(255*{graded},0,255)'"
    return [f"lutrgb={':'.join(expressions.values())}"] if expressions else []


def _luma_key_filters(values) -> list[str]:
    """Rec.709 luma key that multiplies existing alpha (never re-shows pixels)."""
    luma = "(0.2126*r(X,Y)+0.7152*g(X,Y)+0.0722*b(X,Y))/255"
    threshold, softness = float(values["threshold"]), float(values["softness"])
    signed = f"({luma}-{_literal(threshold)})" if values["key_out"] == "dark" else f"({_literal(threshold)}-{luma})"
    matte = f"clip({signed}/{_literal(softness)},0,1)" if softness > 0 else f"gt({signed},0)"
    return [_geq(red="r(X,Y)", green="g(X,Y)", blue="b(X,Y)", alpha=f"alpha(X,Y)*{matte}")]


def _vignette_filters(values) -> list[str]:
    """Darken RGB toward the frame edges (alpha untouched). Distance is 0 at the
    centre and 1 in the corners; darkening ramps (smoothstep) from ``size`` over
    ``softness``. Expressed in canvas fractions, so preview = export framing."""
    amount = float(values["amount"])
    if amount == 0:
        return []
    distance = "hypot((X-W/2)/(W/2),(Y-H/2)/(H/2))/sqrt(2)"
    ramp = f"clip(({distance}-{_literal(float(values['size']))})/{_literal(float(values['softness']))},0,1)"
    factor = f"(1-{_literal(amount)}*{ramp}*{ramp}*(3-2*{ramp}))"
    return [_geq(red=f"r(X,Y)*{factor}", green=f"g(X,Y)*{factor}", blue=f"b(X,Y)*{factor}")]


def _grain_filters(values, offset_ms: int, fps: float, ratio: float) -> list[str]:
    """Monochrome film grain from a stateless hash of (pixel cell, frame number),
    so a paused frame, a segment and a full export get identical grain; split
    clips keep their grain clock through ``effect_offset_ms``."""
    amount = float(values["amount"])
    if amount == 0:
        return []
    cell = _literal(max(float(values["size"]) * ratio, 1e-3))
    frame = f"floor((T*1000+({offset_ms}))*{_literal(fps)}/1000+0.5)"
    seed = f"sin(floor(X/{cell})*12.9898+floor(Y/{cell})*78.233+mod({frame},100000)*7.137)*43758.5453"
    delta = f"{_literal(amount * 510)}*(({seed})-floor({seed})-0.5)"
    return [_geq(red=f"clip(r(X,Y)+{delta},0,255)", green=f"clip(g(X,Y)+{delta},0,255)",
                 blue=f"clip(b(X,Y)+{delta},0,255)")]


def _glow_filters(values, ratio: float, label: str) -> list[str]:
    """Bright areas (above ``threshold``) blurred and screen-blended back onto
    RGB; the layer's own alpha is kept (c3 = first input)."""
    intensity = float(values["intensity"])
    if intensity == 0:
        return []
    low = float(values["threshold"]) * 255
    lift = f"clip((val-{_literal(low)})*255/{_literal(255 - low)},0,255)"
    sigma = float(values["radius"]) * ratio
    bright = f"lutrgb=r='{lift}':g='{lift}':b='{lift}'" + (f",gblur=sigma={_literal(sigma)}:planes=7" if sigma else "")
    blend = ":".join([*(f"c{plane}_mode=screen:c{plane}_opacity={_literal(intensity)}" for plane in range(3)),
                      "c3_mode=normal:c3_opacity=1"])
    return [f"split[{label}a][{label}b];[{label}b]{bright}[{label}c];[{label}a][{label}c]blend={blend}"]


def _drop_shadow_filters(values, ratio: float, label: str) -> list[str]:
    """A black copy of the layer's alpha, offset and blurred, composited UNDER
    the layer with the same straight-alpha overlay used between tracks."""
    opacity = float(values["opacity"])
    if opacity == 0:
        return []
    angle = math.radians(float(values["angle"]))
    dx = float(values["distance"]) * ratio * math.cos(angle)
    dy = float(values["distance"]) * ratio * math.sin(angle)
    source = f"(X-({_literal(dx)}))", f"(Y-({_literal(dy)}))"
    inside = f"between({source[0]},0,W-1)*between({source[1]},0,H-1)"
    shadow = _geq(red="0", green="0", blue="0",
                  alpha=f"{_literal(opacity)}*if({inside},alpha({source[0]},{source[1]}),0)")
    sigma = float(values["blur"]) * ratio
    if sigma:
        shadow += f",gblur=sigma={_literal(sigma)}:planes=8"
    return [f"split[{label}a][{label}b];[{label}b]{shadow}[{label}c];"
            f"[{label}c][{label}a]overlay=x=0:y=0:format=auto"]


SHAKE_WAVES = (  # (frequency multiple, phase): incommensurate, so the motion never visibly repeats.
    ((1.0, 1.3), (2.17, 0.7), (3.71, 2.9)),
    ((1.13, 4.1), (2.53, 1.9), (3.29, 5.3)),
    ((0.91, 2.2), (1.87, 3.6), (2.71, 0.4)),
)
SHAKE_WEIGHTS = (0.5, 0.3, 0.2)


def shake_offsets(values, seconds: float, ratio: float = 1.0):
    """Reference (dx px, dy px, angle rad) of Camera Shake at clip-clock time."""
    phase = 2 * math.pi * float(values["frequency"]) * seconds
    noise = [sum(w * math.sin(phase * m + p) for w, (m, p) in zip(SHAKE_WEIGHTS, waves)) for waves in SHAKE_WAVES]
    amount = float(values["amount"]) * ratio
    return amount * noise[0], amount * noise[1], math.radians(float(values["tilt"])) * noise[2]


def _shake_filters(values, offset_ms: int, ratio: float, width: int, height: int) -> list[str]:
    """Smooth deterministic shake (translation + optional rotation) by inverse
    mapping on the RGBA canvas; a function of the clip clock only, so paused
    frame, segment and export agree and splits keep the motion. 'zoom' scales
    up just enough to hide the moving edges; 'transparent' leaves them clear."""
    amount = float(values["amount"]) * ratio
    angle = math.radians(float(values["tilt"]))
    if amount == 0 and angle == 0:
        return []
    phase = f"(2*PI*{_literal(float(values['frequency']))}*(T*1000+({offset_ms}))/1000)"
    def noise(waves):
        return "+".join(f"{_literal(w)}*sin({phase}*{_literal(m)}+{_literal(p)})"
                        for w, (m, p) in zip(SHAKE_WEIGHTS, waves))
    zoom = 1.0
    if values["edges"] == "zoom":
        shortest, longest = min(width, height), max(width, height)
        zoom = 1 + 2 * amount / shortest + 2 * math.sin(angle) * longest / shortest
    prefix = (f"st(0,{_literal(amount)}*({noise(SHAKE_WAVES[0])}));"
              f"st(1,{_literal(amount)}*({noise(SHAKE_WAVES[1])}));"
              f"st(3,(X-W/2-ld(0))/{_literal(zoom)});st(4,(Y-H/2-ld(1))/{_literal(zoom)});")
    if angle:
        prefix += (f"st(2,{_literal(angle)}*({noise(SHAKE_WAVES[2])}));"
                   "st(5,W/2+ld(3)*cos(ld(2))+ld(4)*sin(ld(2)));st(6,H/2-ld(3)*sin(ld(2))+ld(4)*cos(ld(2)));")
    else:
        prefix += "st(5,W/2+ld(3));st(6,H/2+ld(4));"
    alpha = "alpha(ld(5),ld(6))"
    if values["edges"] == "transparent":
        alpha += "*between(ld(5),0,W-1)*between(ld(6),0,H-1)"
    return [_geq(red=prefix + "r(ld(5),ld(6))", green=prefix + "g(ld(5),ld(6))", blue=prefix + "b(ld(5),ld(6))",
                 alpha=prefix + alpha)]


def lens_source(values, x: float, y: float, width: int, height: int):
    """Reference inverse map of Lens Distortion: the source point shown at output (x, y)."""
    curvature, zoom = float(values["curvature"]), _lens_zoom(values)
    nx, ny = (x - width / 2) / (width / 2), (y - height / 2) / (height / 2)
    factor = (1 + curvature * (nx * nx + ny * ny) / 2) / zoom
    return width / 2 + (x - width / 2) * factor, height / 2 + (y - height / 2) * factor


def _lens_zoom(values):
    zoom = float(values["zoom"])
    if values["edges"] == "zoom" and float(values["curvature"]) > 0:
        zoom *= 1 + float(values["curvature"])  # Corner (r^2 = 2) maps inside the frame.
    return zoom


def _lens_filters(values) -> list[str]:
    """Radial (barrel +, pincushion -) distortion by inverse mapping in canvas
    fractions, so preview size = export framing. 'transparent' clears samples
    from outside the picture; 'zoom' scales in just enough to fill the frame."""
    curvature, zoom = float(values["curvature"]), _lens_zoom(values)
    if curvature == 0 and zoom == 1:
        return []
    prefix = ("st(0,(X-W/2)/(W/2));st(1,(Y-H/2)/(H/2));"
              f"st(2,(1+{_literal(curvature)}*(ld(0)*ld(0)+ld(1)*ld(1))/2)/{_literal(zoom)});"
              "st(3,W/2+(X-W/2)*ld(2));st(4,H/2+(Y-H/2)*ld(2));")
    alpha = "alpha(ld(3),ld(4))"
    if values["edges"] == "transparent":
        alpha += "*between(ld(3),0,W-1)*between(ld(4),0,H-1)"
    return [_geq(red=prefix + "r(ld(3),ld(4))", green=prefix + "g(ld(3),ld(4))", blue=prefix + "b(ld(3),ld(4))",
                 alpha=prefix + alpha)]


def speed_interpolation_filter(mode: str, fps) -> str:
    """The frames in between for slow motion, at the sequence rate: ``blend``
    mixes the two neighbouring source frames by their distance in time (framerate),
    ``flow`` builds motion-compensated frames (minterpolate, bidirectional motion
    estimation, overlapped blocks). Both run on the stretched clock, so the following
    fps step is a no-op. The one place for the filters: time_stretch (speed_curve
    uses this name too)."""
    return time_stretch.between_frames_filter(mode, fps)


def _stylize_look(values) -> str:
    """The native filter of one Stylize look on the straight-alpha canvas."""
    look = values["look"]
    if look == "invert":
        return "negate"  # negate_alpha stays off: alpha untouched.
    if look == "sepia":
        return "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131:0"
    if look == "posterize":
        step = 255 / (max(2, round(float(values["levels"]))) - 1)
        rule = f"'round(val/{_literal(step)})*{_literal(step)}'"
        return f"lutrgb=r={rule}:g={rule}:b={rule}"
    if look == "solarize":
        rule = "'if(gt(val,128),255-val,val)'"
        return f"lutrgb=r={rule}:g={rule}:b={rule}"
    # edges: Sobel gradient magnitude per colour plane (white edges on black);
    # the alpha plane is left out so masks and fades survive.
    return "sobel=planes=7"


def _stylize_filters(effect, values, offset: int, label: str) -> list[str]:
    """Stylize looks on the straight-alpha canvas; ``amount`` blends with the original."""
    styled = _stylize_look(values)
    animated = bool(effect.keyframes.get("amount"))
    if not animated and float(values["amount"]) >= 1.0:
        return [styled]
    if not animated and float(values["amount"]) <= 0.0:
        return []
    # Mix the look over the original: blend's first input is the top layer (A),
    # weighted by the amount, the original (B) fills the rest. A static amount
    # is the native opacity; an animated one is a per-pixel expression on T
    # (both inputs carry the same alpha, so the alpha plane is unchanged).
    if animated:
        amount = _animated_expression(effect, "amount", offset)
        mix = f"blend=all_expr='A*({amount})+B*(1-({amount}))'"
    else:
        mix = f"blend=all_mode=normal:all_opacity={_literal(float(values['amount']))}"
    return [f"split[{label}o][{label}s];[{label}s]{styled}[{label}st];[{label}st][{label}o]{mix}"]


def _corner_pin_filters(effect, values, offset: int, project, width: int, height: int, label: str,
                        frame_time_ms: float | None = None) -> list[str]:
    """Map the picture onto a quadrilateral (canvas fractions); corners may be animated.

    perspective replicates edge pixels outside the quadrilateral, so the alpha is
    warped separately with a one-pixel transparent ring: outside stays empty and
    the quadrilateral's border is interpolated (soft edge). perspective has no
    time variable: an animated clock runs on the frame number (or on the
    selected frame's time when one frame is rendered)."""
    names = ("x0", "y0", "x1", "y1", "x2", "y2", "x3", "y3")
    animated = any(effect.keyframes.get(name) for name in names)
    if not animated and all(values[name] == EFFECT_SPECS["corner_pin"]["defaults"][name] for name in names):
        return []
    clock = _warp_clock(project, frame_time_ms)
    parts = []
    for name in names:
        size = width if name[0] == "x" else height
        if effect.keyframes.get(name):
            # Quoted: the keyframe expression holds commas, which otherwise end the filter.
            parts.append(f"{name}='({_animated_expression(effect, name, offset).replace('T*1000', clock)})*{size}'")
        else:
            parts.append(f"{name}={_literal(float(values[name]) * size)}")
    return _perspective_warp(parts, animated and frame_time_ms is None, label)


def _warp_clock(project, frame_time_ms) -> str:
    """The clip clock (ms) inside perspective: it has no time variable, so an animated
    warp counts its input frames (from 1), and a single selected frame uses its time."""
    period = 1000 / float(project.frame_rate)
    return _literal(float(frame_time_ms)) if frame_time_ms is not None else f"(in-1)*{_literal(period)}"


def _perspective_warp(parts: list[str], per_frame: bool, label: str) -> list[str]:
    """perspective with corner options ``parts`` (x0..y3 = where the picture's corners land).
    perspective replicates edge pixels outside the quadrilateral, so the alpha is warped
    separately with a one-pixel transparent ring: outside stays empty, the border is soft."""
    warp = ("perspective=" + ":".join(parts) + ":sense=destination:interpolation=linear"
            + (":eval=frame" if per_frame else ""))
    return [f"split[{label}c][{label}m];[{label}c]{warp}[{label}w];"
            f"[{label}m]crop=iw-2:ih-2:1:1,pad=iw+2:ih+2:1:1:color=black@0,alphaextract,{warp}[{label}ma];"
            f"[{label}w][{label}ma]alphamerge"]


LAYER_3D_PARAMS = ("rotation_x", "rotation_y", "rotation_z", "position_z", "anchor_x", "anchor_y", "field_of_view")


def layer_3d_corners(values: dict, width: float, height: float) -> list[tuple[float, float]]:
    """Where a full-canvas layer's corners land (top-left, top-right, bottom-left,
    bottom-right) for the 3D Transform values: rotate about the anchor - tilt about X
    (positive: top edge away), turn about Y (positive: right edge away), roll about Z
    (positive: clockwise) - push back by position_z and project through a camera on the
    canvas centre (as After Effects' default camera: the z = 0 plane at 1:1) with the
    focal length of the horizontal field of view. Points behind the camera are held just
    in front of it."""
    a, b, c = (math.radians(float(values[name])) for name in ("rotation_x", "rotation_y", "rotation_z"))
    ax, ay = float(values["anchor_x"]) * width, float(values["anchor_y"]) * height
    mx, my = width / 2, height / 2
    focal = (width / 2) / math.tan(math.radians(float(values["field_of_view"])) / 2)
    corners = []
    for cx, cy in ((0.0, 0.0), (width, 0.0), (0.0, height), (width, height)):
        px, py = cx - ax, cy - ay
        y1, z1 = py * math.cos(a), -py * math.sin(a)
        x2, z2 = px * math.cos(b) - z1 * math.sin(b), px * math.sin(b) + z1 * math.cos(b)
        depth = z2 + float(values["position_z"])
        scale = focal / max(focal + depth, focal * 0.05)
        corners.append((mx + (ax - mx + x2 * math.cos(c) - y1 * math.sin(c)) * scale,
                        my + (ay - my + x2 * math.sin(c) + y1 * math.cos(c)) * scale))
    return corners


def _layer_3d_cubic(unit: str, curve, literal) -> str:
    """easing.expression's bisection for the 3D warp on registers 7-9 only (low, high, step; the
    Bezier value is recomputed rather than stored): the warp keeps its seven parameters in
    registers 0-6 while a keyframe's cubic solve runs. easing.expression scratches 2-6, which
    clobbered them (found 2026-11-06: a cubic key on depth, anchor or field of view rendered a
    wrong card). FFmpeg's expressions have ten registers (0-9; higher indexes are clipped)."""
    if curve[0] == curve[1] and curve[2] == curve[3]:
        return unit
    middle = "((ld(7)+ld(8))/2)"

    def bezier(a, c):
        return (f"(3*(1-{middle})*(1-{middle})*{middle}*({literal(a)})+3*(1-{middle})*{middle}*{middle}*({literal(c)})"
                f"+{middle}*{middle}*{middle})")
    solve = (f"st(7,0);st(8,1);st(9,0);while(lt(ld(9),{EASING_ITERATIONS}),"
             f"if(lt({bezier(curve[0], curve[2])},{unit}),st(7,{middle}),st(8,{middle}));st(9,ld(9)+1));"
             f"{bezier(curve[1], curve[3])}")
    return f"if(lte({unit},0),0,if(gte({unit},1),1,({solve})))"


def _layer_3d_filters(effect, values, offset: int, project, width: int, height: int, label: str,
                      frame_time_ms: float | None = None) -> list[str]:
    """3D Transform as a perspective warp: static values use layer_3d_corners; animated ones
    the same formula as FFmpeg expressions per frame (st/ld registers keep it short)."""
    animated = any(effect.keyframes.get(name) for name in LAYER_3D_PARAMS)
    defaults = EFFECT_SPECS["transform_3d"]["defaults"]
    if not animated:
        if all(float(values[name]) == float(defaults[name]) for name in LAYER_3D_PARAMS
               if name not in ("anchor_x", "anchor_y", "field_of_view")):
            return []  # Flat and in place, whatever the anchor or lens.
        corners = layer_3d_corners(values, width, height)
        parts = [f"{axis}{index}={_literal(round(point[0 if axis == 'x' else 1], 4))}"
                 for index, point in enumerate(corners) for axis in ("x", "y")]
        return _perspective_warp(parts, False, label)
    clock = _warp_clock(project, frame_time_ms)

    def value(name):
        if effect.keyframes.get(name):
            return f"({_animated_expression(effect, name, offset, easing=_layer_3d_cubic).replace('T*1000', clock)})"
        return _literal(float(values[name]))
    # Registers 0-6 hold the parameters, each evaluated once (angles in radians, the anchor in
    # pixels, depth, focal length); a cubic keyframe's solve scratches 7-9 only, which afterwards
    # hold y1, then z1 / depth / the projection scale, and x2.
    prologue = (f"st(0,({value('rotation_x')})*PI/180);st(1,({value('rotation_y')})*PI/180);"
                f"st(2,({value('rotation_z')})*PI/180);st(3,({value('anchor_x')})*{width});"
                f"st(4,({value('anchor_y')})*{height});st(5,{value('position_z')});"
                f"st(6,{_literal(width / 2)}/tan(({value('field_of_view')})*PI/360));")
    mx, my = _literal(width / 2), _literal(height / 2)
    parts = []
    for index, (cx, cy) in enumerate(((0, 0), (width, 0), (0, height), (width, height))):
        common = (f"{prologue}st(7,({cy}-ld(4))*cos(ld(0)));st(8,-({cy}-ld(4))*sin(ld(0)));"
                  f"st(9,({cx}-ld(3))*cos(ld(1))-ld(8)*sin(ld(1)));"
                  f"st(8,({cx}-ld(3))*sin(ld(1))+ld(8)*cos(ld(1))+ld(5));"
                  "st(8,ld(6)/max(ld(6)+ld(8),ld(6)*0.05));")
        parts.append(f"x{index}='{common}{mx}+(ld(3)-{mx}+ld(9)*cos(ld(2))-ld(7)*sin(ld(2)))*ld(8)'")
        parts.append(f"y{index}='{common}{my}+(ld(4)-{my}+ld(9)*sin(ld(2))+ld(7)*cos(ld(2)))*ld(8)'")
    return _perspective_warp(parts, frame_time_ms is None, label)


MAX_HIGHLIGHT_WORDS = 80
# Folder for cached graphic rasters shared by paused frames, range renders and exports
# (set by the window to <cache>/rasters; None = temporary files next to the output).
RASTER_CACHE_DIR = None


HIGHLIGHT_POP_MS = 240      # A popped word grows 30 % and settles over this long.
HIGHLIGHT_BOUNCE_MS = 300   # A bouncing word rises by a third of its height and settles over this long.


def _highlight_overlays(graph, source, clip, highlight_input: str, fit: str, ratio: float,
                        width: int, height: int, current_label: str, label: str, *, fps: str = "30",
                        frame_time_ms=None, time_offset_ms=0, region=None) -> str:
    """Spoken-word highlight: the highlight raster is fitted exactly like the plain
    one, split per word, each word's box cropped and overlaid onto the picture
    only while that word is current (overlay enable on the clip clock, shifted
    by the clip's In point). Native filters, so live playback keeps it.

    ``highlight_animation`` moves the current word, still natively: "grow" scales
    its crop once; "bounce" lifts the overlay with a ``t`` expression; "pop" pads
    the crop with transparent margins and zooms into it with zoompan (fixed output
    size, so the overlay never sees a frame size change) on the branch's frame
    count (``in``/fps = the clip clock, CFR after the fit). A single selected
    frame has no count, so ``frame_time_ms`` makes the zoom a constant; a still
    placed into a render part (``time_offset_ms``) shifts the count's origin.

    ``region`` (x, y, w, h): the picture and the highlight are that sprite box of the canvas (sprite_layers.py;
    its box holds every word, _highlight_reach): the words are cut and placed relative to it."""
    from graphics_renderer import word_boxes, word_windows
    graphic = source.graphic
    boxes = word_boxes(graphic)
    duration = source.duration_ms if source.duration_ms > 0 else clip.in_ms + clip.duration_ms
    windows = word_windows(graphic, duration)
    left_edge, top_edge, right_edge, bottom_edge = ((0, 0, width, height) if region is None else
                                                    (region[0], region[1], region[0] + region[2],
                                                     region[1] + region[3]))
    words = []
    for (left, top, right, bottom), (start, end) in list(zip(boxes, windows))[:MAX_HIGHLIGHT_WORDS]:
        x, y = max(left_edge, math.floor(left * ratio)), max(top_edge, math.floor(top * ratio))
        w = min(right_edge, math.ceil(right * ratio)) - x
        h = min(bottom_edge, math.ceil(bottom * ratio)) - y
        if w >= 1 and h >= 1 and end > start:
            words.append((x - left_edge, y - top_edge, w, h, start, end))
    if not words:
        return current_label
    animation = getattr(graphic, "highlight_animation", "") or ""
    graph.append(f"{highlight_input}{fit}[{label}]")
    graph.append(f"[{label}]split={len(words)}" + "".join(f"[{label}_{n}]" for n in range(len(words))))
    offset = clip.in_ms / 1000
    for n, (x, y, w, h, start, end) in enumerate(words):
        word_label = f"{label}c{n}"
        graph.append(f"[{label}_{n}]crop={w}:{h}:{x}:{y}[{word_label}]")
        window = f"between(t+{_literal(offset)},{_literal(start / 1000)},{_literal(end / 1000)})"
        place_x, place_y = str(x), str(y)
        if animation == "grow":
            grown_w, grown_h = max(1, round(w * 1.15)), max(1, round(h * 1.15))
            graph.append(f"[{word_label}]scale={grown_w}:{grown_h}:flags=bicubic[{label}g{n}]")
            word_label = f"{label}g{n}"
            place_x, place_y = str(x - (grown_w - w) // 2), str(y - (grown_h - h) // 2)
        elif animation == "pop":
            padded_w, padded_h = max(1, round(w * 1.3)), max(1, round(h * 1.3))
            pad_x, pad_y = (padded_w - w) // 2, (padded_h - h) // 2
            if frame_time_ms is not None:
                clock = _literal((frame_time_ms + time_offset_ms) / 1000 + offset)
            else:
                clock = f"(in/({fps})+{_literal(time_offset_ms / 1000 + offset)})"
            progress = f"min(1,max(0,({clock}-{_literal(start / 1000)})/{_literal(HIGHLIGHT_POP_MS / 1000)}))"
            # zoompan numbers its output from 0: give the frames back their place on the clip
            # clock (the selected frame's index, or a placed still's first frame).
            base = round(((frame_time_ms or 0) + time_offset_ms) * Fraction(fps) / 1000)
            graph.append(f"[{word_label}]pad={padded_w}:{padded_h}:{pad_x}:{pad_y}:color=black@0,"
                         f"zoompan=z='1+0.3*sin(PI*{progress})':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':"
                         f"d=1:s={padded_w}x{padded_h}:fps={fps}" + (f",setpts=PTS+{base}" if base else "")
                         + f"[{label}p{n}]")
            word_label = f"{label}p{n}"
            place_x, place_y = str(x - pad_x), str(y - pad_y)
        elif animation == "bounce":
            rise = max(1, round(h * 0.35))
            progress = f"min(1,max(0,(t+{_literal(offset)}-{_literal(start / 1000)})/{_literal(HIGHLIGHT_BOUNCE_MS / 1000)}))"
            place_y = f"'{y}-round({rise}*sin(PI*{progress}))'"
        graph.append(f"[{current_label}][{word_label}]overlay=x={place_x}:y={place_y}:format=auto:eof_action=pass:"
                     f"repeatlast=0:shortest=0:enable='{window}'[{label}o{n}]")
        current_label = f"{label}o{n}"
    return current_label


def _highlight_reach(graphic, drawn, project):
    """sprite_layers.raster_box ``drawn`` (raster pixels) grown to hold every spoken word's box as
    _highlight_overlays draws it: 1.3 times its size for "pop", 1.15 for "grow", lifted by 35 % of its height for
    "bounce", plus a pixel. None stays None (the whole canvas)."""
    if drawn is None or drawn[2] <= drawn[0] or drawn[3] <= drawn[1]:
        return drawn  # The whole canvas, or nothing drawn (plan keeps the whole canvas).
    from graphics_renderer import word_boxes
    left, top, right, bottom, raster_w, raster_h = drawn
    factor = raster_w / project.width  # Word boxes are in sequence pixels.
    animation = getattr(graphic, "highlight_animation", "") or ""
    grow = {"pop": 0.15, "grow": 0.075}.get(animation, 0.0)
    for word_left, word_top, word_right, word_bottom in word_boxes(graphic)[:MAX_HIGHLIGHT_WORDS]:
        across, down = (word_right - word_left) * grow, (word_bottom - word_top) * grow
        lift = (word_bottom - word_top) * 0.35 if animation == "bounce" else 0.0
        left = min(left, math.floor((word_left - across) * factor) - 1)
        top = min(top, math.floor((word_top - down - lift) * factor) - 1)
        right = max(right, math.ceil((word_right + across) * factor) + 1)
        bottom = max(bottom, math.ceil((word_bottom + down) * factor) + 1)
    return (max(0, left), max(0, top), min(raster_w, right), min(raster_h, bottom), raster_w, raster_h)


def _shift_xy(expression: str, region) -> str:
    """X and Y of a sprite box (sprite_layers.py) as canvas places: X+x and Y+y, exact integers, so a formula
    written for the canvas gives every pixel the very value it gets there."""
    if region is None or not (region[0] or region[1]):
        return expression
    expression = re.sub(r"\bX\b", f"(X+{region[0]})", expression)
    return re.sub(r"\bY\b", f"(Y+{region[1]})", expression)


def _reveal_filter(graphic, clip, ratio: float, region=None) -> str:
    """Typewriter: after n = floor(clock * cps) characters only their boxes are visible.
    Per line, the visible interval is the union of its revealed character boxes, built
    as step expressions on n (clip clock, so splits keep the timing)."""
    from graphics_renderer import reveal_boxes
    boxes = reveal_boxes(graphic)
    count = f"floor((T*1000+({getattr(clip, 'effect_offset_ms', 0)}))*{_literal(float(graphic.reveal_cps))}/1000)"
    lines = {}
    for number, (left, top, right, bottom) in enumerate(boxes):
        lines.setdefault((round(top, 3), round(bottom, 3)), []).append((number, left, right))
    terms = []
    for (top, bottom), chars in lines.items():
        low, high = "100000", "-100000"  # Nothing revealed on this line yet.
        lo_seen, hi_seen = math.inf, -math.inf
        steps = []
        for number, left, right in chars:
            lo_seen, hi_seen = min(lo_seen, left), max(hi_seen, right)
            steps.append((number + 1, lo_seen, hi_seen))
        for needed, lo, hi in steps:  # Ascending: the outermost test is the largest count.
            low = f"if(gte(ld(0),{needed}),{_literal(lo * ratio)},{low})"
            high = f"if(gte(ld(0),{needed}),{_literal(hi * ratio)},{high})"
        # Half-open bands: adjacent lines share a boundary row.
        terms.append(f"gte(Y,{_literal(top * ratio)})*lt(Y,{_literal(bottom * ratio)})*between(X,{low},{high})")
    visible = _shift_xy("+".join(terms) or "0", region)
    return _geq(alpha=f"st(0,{count});alpha(X,Y)*gt({visible},0)")


REVEAL_PER_FRAME = True  # Tests turn it off to build the old graph (the character count worked out per pixel).
REVEAL_GROUP_LIMIT = 400  # Distinct character counts built one filter each; more keep the expression.


def _reveal_frames(graphic, clip, ratio: float, project, fps: str, local_window, region=None) -> str | None:
    """The typewriter reveal without its nested if-chains per pixel: the character count of each frame is worked out
    here with FFmpeg's own arithmetic (T = frame x the chain's time base after its fps step), and each run of frames
    with the same count gets one filter with that count's visible boxes as constants, enabled on those frames only -
    the same pixels as _reveal_filter. None (keep the expression) for more than REVEAL_GROUP_LIMIT runs."""
    from graphics_renderer import reveal_boxes
    boxes = reveal_boxes(graphic)
    rate = project.frame_rate
    period = rate.denominator / rate.numerator  # av_q2d of the time base the fps step gives.
    offset = getattr(clip, "effect_offset_ms", 0)
    cps = float(_literal(float(graphic.reveal_cps)))
    last = math.ceil(clip.duration_ms * rate / 1000)
    first_frame, last_frame = (0, last) if local_window is None else (
        max(0, local_window[0]), min(last, local_window[1]))
    runs = []  # [count, first frame, last frame]
    for frame_index in range(first_frame, last_frame + 1):
        count = min(len(boxes), math.floor((frame_index * period * 1000 + offset) * cps / 1000))
        if runs and runs[-1][0] == count:
            runs[-1][2] = frame_index
        else:
            runs.append([count, frame_index, frame_index])
    if not runs or len(runs) > REVEAL_GROUP_LIMIT:
        return None
    lines = {}
    for number, (left, top, right, bottom) in enumerate(boxes):
        lines.setdefault((round(top, 3), round(bottom, 3)), []).append((number, left, right))
    frame = f"floor(t*({fps})+0.5)"
    filters = []
    for count, start, stop in runs:
        terms = []
        for (top, bottom), chars in lines.items():
            shown = [(left, right) for number, left, right in chars if number + 1 <= count]
            if not shown:
                continue  # between(X,100000,-100000): nothing on this line yet.
            low, high = min(left for left, _right in shown), max(right for _left, right in shown)
            terms.append(f"gte(Y,{_literal(top * ratio)})*lt(Y,{_literal(bottom * ratio)})*"
                         f"between(X,{_literal(low * ratio)},{_literal(high * ratio)})")
        gate = f"enable='between({frame},{start},{stop})'"
        if terms:
            filters.append(_geq(alpha=f"alpha(X,Y)*gt({_shift_xy('+'.join(terms), region)},0)") + f":{gate}")
        else:
            filters.append(f"lutrgb=a=0:{gate}")
    return ",".join(filters)


def spotlight_factor(effect, values, offset, ratio, width, height) -> tuple[str, str]:
    """(register prefix, brightness factor 0..1 expression) of a Spotlight: 1 inside the
    elliptical spot, ``outside`` beyond it, feathered - the mask's ellipse coverage."""
    shaped = {**values, "shape": "ellipse", "invert": False, "expand": 0.0, "combine": "intersect"}
    prefix, coverage = _mask_coverage(effect, shaped, offset, ratio, width, height)
    outside = (_animated_expression(effect, "outside", offset) if effect.keyframes.get("outside")
               else _literal(float(values["outside"])))
    return prefix, f"({outside}+(1-({outside}))*({coverage}))"


def mask_coverage_expression(effect, values, offset, ratio, width, height) -> tuple[str, str]:
    """(register prefix, coverage 0..1 expression) of a mask effect or a run of
    adjacent masks with combine modes, in the pixel coordinates of a
    ``width`` x ``height`` plane (``ratio`` scales feather / expand pixels)."""
    members = getattr(effect, "members", None)
    if not members:
        return _mask_coverage(effect, values, offset, ratio, width, height)
    # Every term sets the registers it reads before reading them, so terms
    # are self-contained and evaluation order between them cannot matter.
    combined = None
    for member in members:
        member_values = dict(EFFECT_SPECS["mask"]["defaults"])
        member_values.update(member.params)
        prefix, coverage = _mask_coverage(member, member_values, offset, ratio, width, height)
        term = f"({prefix}{coverage})"
        mode = member_values["combine"]
        if combined is None:
            # Nothing above: add/intersect start from the mask itself;
            # subtract cuts the mask out of the full picture.
            combined = f"(1-{term})" if mode == "subtract" else term
        elif mode == "add":
            combined = f"clip({combined}+{term},0,1)"
        elif mode == "subtract":
            combined = f"clip({combined}-{term},0,1)"
        else:
            combined = f"({combined})*{term}"
    return "", combined


def _mask_coverage(effect, values, offset, ratio, width, height) -> tuple[str, str]:
    """(register prefix, coverage 0..1 expression) of one rectangle/ellipse mask."""
    if any(effect.keyframes.values()):
        def scaled(name, multiplier):
            keys = effect.keyframes.get(name, [])
            if not keys:
                return _literal(values[name]*multiplier)
            if all(k.value == keys[0].value for k in keys):
                return _literal(keys[0].value*multiplier)
            return f"({_animated_expression(effect, name, offset)})*{_literal(multiplier)}"
        # Curve scratch registers 2..6 never overwrite mask geometry.
        prefix = (f"st(0,{scaled('x',width)});st(1,{scaled('y',height)});"
                  f"st(7,{scaled('w',width)});st(8,{scaled('h',height)});st(9,{scaled('feather',ratio)});")
        if values["shape"] == "ellipse":
            radius = "sqrt(pow((X-(ld(0)+ld(7)/2))/(ld(7)/2),2)+pow((Y-(ld(1)+ld(8)/2))/(ld(8)/2),2))"
            distance = f"(1-({radius}))*min(ld(7),ld(8))/2"
        else:
            distance = "min(min(X-ld(0),ld(0)+ld(7)-X),min(Y-ld(1),ld(1)+ld(8)-Y))"
        if effect.keyframes.get("expand") or values["expand"]:
            # Mask expansion grows (+) or shrinks (-) the edge in project pixels.
            distance = f"({distance})+({scaled('expand', ratio)})"
        coverage = f"if(gt(ld(9),0),clip(({distance})/ld(9)+0.5,0,1),gte({distance},0))"
        if values["invert"]:
            coverage = f"1-({coverage})"
        return prefix, coverage
    x, y = values["x"] * width, values["y"] * height
    mask_width, mask_height = values["w"] * width, values["h"] * height
    feather = values["feather"] * ratio
    if values["shape"] == "ellipse":
        center_x, center_y = x + mask_width / 2, y + mask_height / 2
        radius = f"sqrt(pow((X-{_literal(center_x)})/{_literal(mask_width/2)},2)+pow((Y-{_literal(center_y)})/{_literal(mask_height/2)},2))"
        distance = f"(1-({radius}))*{_literal(min(mask_width, mask_height)/2)}"
    else:
        distance = f"min(min(X-{_literal(x)},{_literal(x+mask_width)}-X),min(Y-{_literal(y)},{_literal(y+mask_height)}-Y))"
    if values["expand"]:
        distance = f"({distance})+{_literal(values['expand'] * ratio)}"
    coverage = f"clip(({distance})/{_literal(feather)}+0.5,0,1)" if feather else f"gte({distance},0)"
    if values["invert"]:
        coverage = f"(1-({coverage}))"
    return "", coverage


class _MaskRun:
    """Adjacent mask effects rendered together because one uses a combine mode."""
    kind = "mask"
    enabled = True

    def __init__(self, members):
        self.members = members
        self.params, self.keyframes = {}, {}


def mask_steps(effects) -> list:
    """Group adjacent enabled masks into one step when any of them combines by
    add/subtract; masks that all intersect stay separate (original graph)."""
    steps, run = [], []

    def flush():
        if run and any(m.params.get("combine", "intersect") != "intersect" for m in run):
            steps.append(_MaskRun(list(run)))
        else:
            steps.extend(run)
        run.clear()
    for effect in effects:
        if effect.kind == "mask":
            run.append(effect)
            continue
        flush()
        steps.append(effect)
    flush()
    return steps


_FAST_EFFECTS = threading.local()


@contextlib.contextmanager
def fast_effects():
    """Live playback only: native stand-ins for the exact per-pixel effects.

    Thread-local, so graphs built for paused frames, prepared previews, exports
    and cache identities on other threads are never affected (see fast_effects.py)."""
    previous = getattr(_FAST_EFFECTS, "enabled", False)
    _FAST_EFFECTS.enabled = True
    try:
        yield
    finally:
        _FAST_EFFECTS.enabled = previous


def _effect_filters(effect, clip, project: Project, width: int, height: int, label: str = "fx",
                    frame_time_ms: float | None = None, region=None, frame_base: int = 0) -> list[str]:
    """One effect's filters; with ``frame_time_ms`` (the clip-local time of the one frame being built) every
    keyframed parameter is the constant sampled at that time, so a cubic easing is solved once in Python
    instead of once per pixel (a template's fade-in cost 135 s a frame before; found by the Self-Test).
    ``region`` (x, y, w, h): the picture is that box of the width x height canvas (a sprite layer,
    sprite_layers.py); only the effects sprite_layers.plan accepts are asked for it."""
    previous = getattr(_FRAME_CONSTANTS, "frame_time_ms", None)
    _FRAME_CONSTANTS.frame_time_ms = frame_time_ms if (frame_time_ms is not None and _animated(effect)) else None
    try:
        return _effect_filters_build(effect, clip, project, width, height, label, frame_time_ms=frame_time_ms,
                                     region=region, frame_base=frame_base)
    finally:
        _FRAME_CONSTANTS.frame_time_ms = previous


def _effect_filters_build(effect, clip, project: Project, width: int, height: int, label: str = "fx",
                          frame_time_ms: float | None = None, region=None, frame_base: int = 0) -> list[str]:
    """Apply one ordered effect on a fixed-size, straight-alpha RGB canvas.

    ``label`` must be unique per clip/effect in the graph: glow and drop shadow
    return a split/merge sub-graph as their LAST filter, using it for labels.
    ``frame_time_ms`` is the clip-local time of the single selected frame when
    one frame is rendered (filters without a time variable need it)."""
    values = dict(EFFECT_SPECS[effect.kind]["defaults"])
    values.update(effect.params)
    if effect.kind in ("subject", "blur_object", "recolour_object"):
        return []  # Applied before every other effect with its mask input (_subject_merge / _object_merge).
    if effect.kind == "xfade":
        return []  # Drawn where the layer meets what is beneath it (_xfade_layer), not on the layer itself.
    if getattr(_FAST_EFFECTS, "enabled", False):
        from fast_effects import fast_filters
        fast = fast_filters(effect, values, clip, project, width, height, label, region, frame_base)
        if fast is not None:
            return fast
    if effect.kind == "sharpen":
        amount = float(values["amount"])
        return [f"cas=strength={_literal(amount)}"] if amount else []  # gbrap-native; alpha plane untouched.
    if effect.kind == "vignette":
        return _vignette_filters(values)
    if effect.kind == "denoise":
        strength = float(values["amount"])
        if strength == 0:
            return []
        # Spatial-only (frame-local) non-local means on RGB; nlmeans has no alpha
        # plane, so the layer's alpha is split off and merged back unchanged.
        # nlmeans accepts strengths 1..30: amounts below 1 are its lightest setting.
        strength = min(30.0, max(1.0, strength))
        return [f"split[{label}a][{label}b];[{label}a]format=gbrp,nlmeans=s={_literal(strength)}:p=5:r=9[{label}c];"
                f"[{label}b]alphaextract[{label}d];[{label}c][{label}d]alphamerge,format=gbrap"]
    if effect.kind == "pixelate":
        block = float(values["block"]) * width / project.width
        if block < 2:
            return []
        across, down = max(1, math.ceil(width / block)), max(1, math.ceil(height / block))
        # Area-average each block, then enlarge with hard edges (same canvas size, alpha averaged too).
        return [f"scale={across}:{down}:flags=area", f"scale={width}:{height}:flags=neighbor"]
    if effect.kind == "lens":
        return _lens_filters(values)
    if effect.kind == "shake":
        return _shake_filters(values, getattr(clip, "effect_offset_ms", 0), width / project.width, width, height)
    if effect.kind in {"grain", "glow", "drop_shadow"}:
        ratio = width / project.width
        if effect.kind == "grain":
            return _grain_filters(values, getattr(clip, "effect_offset_ms", 0), float(project.frame_rate), ratio)
        if effect.kind == "glow":
            return _glow_filters(values, ratio, label)
        return _drop_shadow_filters(values, ratio, label)
    if effect.kind == "draw_on":
        return _draw_on_filters(effect, values, getattr(clip, "effect_offset_ms", 0), width / project.width, width,
                                height, region)
    if effect.kind == "remove_logo":
        return _remove_logo_filters(values, width, height)
    if effect.kind == "lut":
        # Pointwise 3D LUT on the shared RGB canvas (same graph for preview/export).
        return [f"lut3d=file={lut_filter_path(values['path'])}:interp=tetrahedral"] if values["path"] else []
    if effect.kind == "chroma_key":
        return _chroma_key_filters(values)
    if effect.kind == "luma_key":
        return _luma_key_filters(values)
    if effect.kind == "color_wheels":
        return _color_wheel_filters(values)
    if effect.kind == "curves":
        return _curves_filters(values)
    if effect.kind == "hsl_secondary":
        return _hsl_secondary_filters(values)
    if effect.kind == "flip":
        # Exact pixel mirroring on the canvas (alpha travels with the pixels); same in live playback.
        return [name for name, flag in (("hflip", values["horizontal"]), ("vflip", values["vertical"])) if flag]
    if effect.kind == "spotlight":
        prefix, factor = spotlight_factor(effect, values, getattr(clip, "effect_offset_ms", 0), width / project.width, width, height)
        return [_geq(red=prefix + f"r(X,Y)*({factor})", green=prefix + f"g(X,Y)*({factor})", blue=prefix + f"b(X,Y)*({factor})")]
    if effect.kind == "white_balance":
        gains = [float(values[name]) for name in ("red", "green", "blue")]
        if gains == [1.0, 1.0, 1.0]:
            return []
        # Exact per-channel gains, clipped at white; alpha untouched. Native, so live playback keeps it.
        return ["lutrgb=" + ":".join(f"{channel}='clip(val*{_literal(gain)},0,255)'" for channel, gain in zip("rgb", gains))]
    if effect.kind == "stylize":
        return _stylize_filters(effect, values, getattr(clip, "effect_offset_ms", 0), label)
    if effect.kind == "corner_pin":
        return _corner_pin_filters(effect, values, getattr(clip, "effect_offset_ms", 0), project, width, height,
                                   label, frame_time_ms)
    if effect.kind == "transform_3d":
        return _layer_3d_filters(effect, values, getattr(clip, "effect_offset_ms", 0), project, width, height,
                                 label, frame_time_ms)
    offset = getattr(clip, "effect_offset_ms", 0)
    ratio = width / project.width
    if effect.kind == "transform":
        if not effect.keyframes and all(values[key] == default for key, default in EFFECT_SPECS["transform"]["defaults"].items()):
            return []
        native = _native_transform_filters(values, effect.keyframes, _literal)
        if native is not None:
            return native
        opacity = _animated_expression(effect, "opacity", offset)
        if not any(effect.keyframes.get(name) for name in ("x", "y", "scale", "rotation", "anchor_x", "anchor_y")):
            # Same inverse mapping as the animated path, reduced once to a
            # 2x3 affine matrix. Opacity may still be animated independently.
            angle = math.radians(values["rotation"])
            cosine = math.cos(angle) / values["scale"]
            sine = math.sin(angle) / values["scale"]
            anchor_x, anchor_y = values["anchor_x"] * width, values["anchor_y"] * height
            origin_x = anchor_x + values["x"] * ratio
            origin_y = anchor_y + values["y"] * height / project.height
            sample_x = _linear_expression(((cosine, "X"), (sine, "Y")),
                                          anchor_x - cosine * origin_x - sine * origin_y)
            sample_y = _linear_expression(((-sine, "X"), (cosine, "Y")),
                                          anchor_y + sine * origin_x - cosine * origin_y)
        else:
            x = f"({_animated_expression(effect, 'x', offset)})*{_literal(ratio)}"
            y = f"({_animated_expression(effect, 'y', offset)})*{_literal(height / project.height)}"
            scale = _animated_expression(effect, "scale", offset)
            angle = f"({_animated_expression(effect, 'rotation', offset)})*{_literal(math.pi/180)}"
            anchor_x = (f"({_animated_expression(effect, 'anchor_x', offset)})*{width}" if effect.keyframes.get("anchor_x")
                        else _literal(values["anchor_x"]*width))
            anchor_y = (f"({_animated_expression(effect, 'anchor_y', offset)})*{height}" if effect.keyframes.get("anchor_y")
                        else _literal(values["anchor_y"]*height))
            dx, dy = f"(X-{anchor_x}-({x}))", f"(Y-{anchor_y}-({y}))"
            sample_x = f"(({dx})*cos({angle})+({dy})*sin({angle}))/({scale})+{anchor_x}"
            sample_y = f"(-({dx})*sin({angle})+({dy})*cos({angle}))/({scale})+{anchor_y}"
        prefix = f"st(0,{sample_x});st(1,{sample_y});"
        bounds = "between(ld(0),0,W-1)*between(ld(1),0,H-1)"
        return [_geq(
            red=prefix + "r(ld(0),ld(1))",
            green=prefix + "g(ld(0),ld(1))",
            blue=prefix + "b(ld(0),ld(1))",
            alpha=prefix + f"if({bounds},alpha(ld(0),ld(1))*({opacity}),0)",
        )]
    if effect.kind == "crop":
        if not any(values.values()):
            return []
        left, right = values["left"] * width, (1 - values["right"]) * width
        top, bottom = values["top"] * height, (1 - values["bottom"]) * height
        inside = f"gte(X,{_literal(left)})*lt(X,{_literal(right)})*gte(Y,{_literal(top)})*lt(Y,{_literal(bottom)})"
        return [_geq(alpha=f"alpha(X,Y)*({inside})")]
    if effect.kind == "color":
        if values == EFFECT_SPECS["color"]["defaults"]:
            return []
        gain = 2 ** values["exposure"]
        temperature, contrast, saturation = values["temperature"], values["contrast"], values["saturation"]
        gains = (gain * (1 + temperature * 0.25), gain, gain * (1 - temperature * 0.25))
        luma = (0.2126, 0.7152, 0.0722)
        channels = []
        rows, biases = [], []
        for output in range(3):
            weights = [(saturation if index == output else 0) + (1 - saturation) * luma[index]
                       for index in range(3)]
            terms = [(weight * contrast * channel_gain, f"{name}(X,Y)")
                     for weight, channel_gain, name in zip(weights, gains, ("r", "g", "b"))]
            bias = sum(weight * channel_gain * 127.5 * (1 - contrast)
                       for weight, channel_gain in zip(weights, gains))
            rows.append([weight * contrast * channel_gain for weight, channel_gain in zip(weights, gains)])
            biases.append(bias)
            # Clip only after the whole matrix: clipping intermediate channels
            # would change exposure/saturation and straight-alpha edge colors.
            channels.append(f"clip({_linear_expression(terms, bias)},0,255)")
        native = _native_color_filters(rows, biases, _literal)
        if native is not None:
            return native
        return [_geq(red=channels[0], green=channels[1], blue=channels[2])]
    if effect.kind == "fade":
        factors = []
        clock = f"(T*1000+({offset}))"
        if values["in_ms"]:
            factors.append(f"clip({clock}/{_literal(values['in_ms'])},0,1)")
        if values["out_ms"]:
            end = values.get("end_ms") or (clip.duration_ms + offset)
            factors.append(f"clip(({_literal(end)}-{clock})/{_literal(values['out_ms'])},0,1)")
        return [_geq(alpha="alpha(X,Y)*" + "*".join(factors))] if factors else []
    if effect.kind == "mask":
        prefix, coverage = mask_coverage_expression(effect, values, offset, ratio, width, height)
        return [_geq(alpha=prefix + f"alpha(X,Y)*({coverage})")]
    if effect.kind == "blur":
        if effect.keyframes.get("radius"):
            if frame_time_ms is None:
                return _keyed_blur_filters(effect, clip, project, ratio, label)
            # One frame: the radius sampled at its time (the same number the whole render uses there).
            values["radius"] = float(effect_value(effect, "radius", float(frame_time_ms) + offset))
        sigma = values["radius"] * ratio
        return [f"gblur=sigma={_literal(sigma)}:planes=15"] if sigma else []
    raise MediaError(f"The effect {effect.kind} is not supported by this renderer.")


BLUR_RUN_LIMIT = 600  # Stretches of one keyed blur built as a filter each; more follow a sendcmd curve.


def _keyed_blur_filters(effect, clip, project, ratio: float, label: str) -> list[str]:
    """A keyed Gaussian Blur (a blur-to-sharp opening): the radius of each clip frame sampled once
    (effects.effect_value, as a paused frame samples it), and one gblur per stretch of frames with the same
    radius, enabled on those frames only (a radius of 0 is no filter: the frame passes untouched). More than
    BLUR_RUN_LIMIT stretches: one gblur whose sigma a sendcmd sets on every frame from the keys' curve (a cubic
    easing in short straight pieces, fast_effects.ramp_expression)."""
    rate = project.frame_rate
    offset = getattr(clip, "effect_offset_ms", 0)
    last = math.ceil(clip.duration_ms * rate / 1000)
    runs: list[list] = []
    for frame_index in range(last + 1):
        sigma = float(effect_value(effect, "radius", float(frame_index * 1000 / rate) + offset)) * ratio
        if runs and runs[-1][2] == sigma and runs[-1][1] == frame_index - 1:
            runs[-1][1] = frame_index
        else:
            runs.append([frame_index, frame_index, sigma])
    runs[-1][1] = 1 << 30  # The last value holds after the clip's last whole frame too.
    runs = [run for run in runs if run[2] > 0]
    if len(runs) > BLUR_RUN_LIMIT:
        from fast_effects import ramp_expression
        keys = [type(key)(key.time_ms, key.value * ratio, key.interpolation, key.curve)
                for key in effect.keyframes["radius"]]
        curve = ramp_expression(keys, f"(T*1000+({offset}))")
        # Both directions: gblur fixes its vertical sigma to the first one unless it is set too.
        return [f"sendcmd=c='0-1000000000 [expr] gblur@{label} sigma {curve}, [expr] gblur@{label} sigmaV {curve}'",
                f"gblur@{label}=sigma=0:sigmaV=0:planes=15"]
    fps = str(project.fps)
    frame = f"floor(t*({fps})+0.5)"
    return [f"gblur=sigma={_literal(sigma)}:planes=15:enable='between({frame},{first},{stop})'"
            for first, stop, sigma in runs]


def _subject_settings(clip, source, bypass_effects=False):
    """The Subject Isolation settings that change the picture, or None: the clip needs a
    person mask (Clip.subject_mask) and an enabled "subject" effect that removes or
    changes the background."""
    if bypass_effects or source.media_type != "Video" or not getattr(clip, "subject_mask", None):
        return None
    effect = next((e for e in getattr(clip, "effects", []) if e.enabled and e.kind == "subject"), None)
    if effect is None:
        return None
    values = {**EFFECT_SPECS["subject"]["defaults"], **effect.params}
    if values["background"] != "remove" and not (values["background_blur"] or values["background_dim"]
                                                  or values["background_desaturate"]):
        return None  # Keep the background unchanged: nothing to do.
    return values


OBJECT_MASK_EFFECTS = ("blur_object", "recolour_object")


def _object_effects(clip, source, bypass_effects=False) -> list:
    """The enabled Blur Object / Recolour Object effects of a video clip with a mask (Clip.subject_mask, an object
    mask from object_mask.py or a person mask), in the clip's order; [] when there is nothing to do."""
    if bypass_effects or source.media_type != "Video" or not getattr(clip, "subject_mask", None):
        return []
    return [effect for effect in getattr(clip, "effects", []) if effect.enabled and effect.kind in OBJECT_MASK_EFFECTS]


def _object_merge(graph, picture_label: str, mask_input: str, mask_filter: str, effect, ratio: float, width: int,
                  height: int, label: str, mask_size=None) -> str:
    """Blur Object / Recolour Object: a changed copy of the fitted picture shows only inside the mask (fitted
    exactly like the picture, as in _subject_merge); outside it the picture and its own alpha stay as they were."""
    values = {**EFFECT_SPECS[effect.kind]["defaults"], **effect.params}
    feather = float(values["feather"]) * ratio
    upscale = min(width / mask_size[0], height / mask_size[1]) if mask_size else 1.0
    feather_filter = f"gblur=sigma={_literal(feather / upscale)}," if feather > 0 and mask_size else ""
    graph.append(f"{mask_input}{mask_filter}format=gray,{feather_filter}"
                 f"scale=w={width}:h={height}:force_original_aspect_ratio=decrease:"
                 f"force_divisible_by=2,format=gray,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
                 + (f",gblur=sigma={_literal(feather)}" if feather > 0 and not mask_size else "") + f"[{label}m]")
    if effect.kind == "blur_object":
        sigma = float(values["radius"]) * ratio
        change = f"gblur=sigma={_literal(sigma)}:planes=7" if sigma > 0 else "null"
    else:
        saturation = max(0.0, 1.0 + float(values["sat_shift"]))
        change = (f"format=yuva444p,hue=h={_literal(float(values['hue_shift']))}:s={_literal(saturation)},"
                  "format=gbrap")
    graph.append(f"[{picture_label}]split=3[{label}a][{label}b][{label}al]")
    graph.append(f"[{label}b]{change}[{label}t]")
    graph.append(f"[{label}t][{label}m]alphamerge[{label}fg]")
    graph.append(f"[{label}a][{label}fg]overlay=x=0:y=0:format=gbrp,format=gbrap[{label}ov]")
    graph.append(f"[{label}al]alphaextract[{label}aa]")
    graph.append(f"[{label}ov][{label}aa]alphamerge[{label}]")
    return label


def _subject_merge(graph, picture_label: str, mask_input: str, mask_filter: str, values: dict, ratio: float,
                   width: int, height: int, label: str, mask_size=None) -> str:
    """Merge the person mask into the fitted picture before the clip's effects.

    The mask is fitted exactly like the picture (same scale-to-fit and centring; the
    stored mask keeps the source's aspect ratio) and becomes the picture's alpha
    (alphamerge). "remove" stops there - the background is transparent; otherwise a
    copy of the picture, blurred / dimmed / desaturated, goes underneath.

    The blur leaves the person out of the background (normalized convolution:
    blur(picture x (1 - mask)) / blur(1 - mask), with blend multiply / divide), so
    bright hair or clothes do not glow into the blurred wall around them - a plain
    blur of the whole frame showed a white halo around grey hair on a real portrait."""
    feather = float(values["feather"]) * ratio
    # Feathered at the mask's own (small) size before it is scaled up: the same softness in
    # frame pixels for a fraction of the work.
    upscale = min(width / mask_size[0], height / mask_size[1]) if mask_size else 1.0
    feather_filter = f"gblur=sigma={_literal(feather / upscale)}," if feather > 0 and mask_size else ""
    graph.append(f"{mask_input}{mask_filter}format=gray,{feather_filter}"
                 f"scale=w={width}:h={height}:force_original_aspect_ratio=decrease:"
                 f"force_divisible_by=2,format=gray,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
                 + (f",gblur=sigma={_literal(feather)}" if feather > 0 and not mask_size else "") + f"[{label}m]")
    if values["background"] == "remove":
        graph.append(f"[{picture_label}][{label}m]alphamerge[{label}]")
        return label
    grade = []
    desaturate, keep = float(values["background_desaturate"]), 1.0 - float(values["background_dim"])
    if desaturate or keep != 1.0:
        weights = (0.2126, 0.7152, 0.0722)
        rows = []
        for channel in range(3):
            rows.append([keep * ((1 - desaturate) * (1.0 if column == channel else 0.0) + desaturate * weights[column])
                         for column in range(3)])
        names = ("r", "g", "b")
        grade.append("colorchannelmixer=" + ":".join(
            f"{names[row]}{names[column]}={_literal(round(rows[row][column], 6))}" for row in range(3) for column in range(3)))
    blur = float(values["background_blur"]) * ratio
    graph.append(f"[{picture_label}]split[{label}a][{label}b]")
    if blur > 0:
        # Live playback blurs the background at half size (sigma halved) and scales it back:
        # measured 55 -> 90 fps at 960x540 for a 14 px blur, visually the same for a soft
        # background. Paused frames and exports keep the full-size blur.
        half = getattr(_FAST_EFFECTS, "enabled", False) and width >= 64 and height >= 64
        down = f"scale={width // 2}:{height // 2}," if half else ""
        sigma = _literal(blur / 2 if half else blur)
        graph.append(f"[{label}m]split[{label}k][{label}mi]")
        # Known limit of the 8-bit divide: a thin sliver of background inside the person (a 2 px gap
        # between arm and body) divides two small blurred values and posterizes (170 where 200
        # belongs). format=gbrpf32 on both branches fixes it exactly but measured 78 % slower at
        # 960x540 (2.2 -> 3.9 s for 120 frames, 2026-11-06); gbrp16le gave wrong values instead
        # (56 in a 32 px hole, the far background 199). So it stays 8-bit.
        graph.append(f"[{label}mi]{down}negate,format=gbrp,split[{label}i1][{label}i2]")
        graph.append(f"[{label}b]{down}format=gbrp[{label}bp]")
        graph.append(f"[{label}bp][{label}i1]blend=all_mode=multiply[{label}num]")
        graph.append(f"[{label}num]gblur=sigma={sigma}[{label}nb]")
        graph.append(f"[{label}i2]gblur=sigma={sigma}[{label}den]")
        graph.append(f"[{label}nb][{label}den]blend=all_mode=divide," + "".join(f"{item}," for item in grade)
                     + (f"scale={width}:{height}," if half else "") + f"format=gbrap[{label}bg]")
        mask_label = f"{label}k"
    else:
        graph.append(f"[{label}b]{','.join(grade)}[{label}bg]")
        mask_label = f"{label}m"
    graph.append(f"[{label}a][{mask_label}]alphamerge[{label}fg]")
    # Planar RGB overlay: the result is opaque anyway, and format=auto measured 20 % slower.
    graph.append(f"[{label}bg][{label}fg]overlay=x=0:y=0:format=gbrp,format=gbrap[{label}]")
    return label


class FrameSelection(dict):
    def __init__(self, *, global_window, duration_ms):
        super().__init__()
        self.global_window, self.duration_ms = global_window, duration_ms


def _visible_picture(project, clip, window=None):
    if clip.is_group or project.track(clip.track_id).kind != "Video" or project.track(clip.track_id).hidden:
        return False
    if not project.source(clip.source_id).has_video:
        return False
    if clip.parent_id:
        from layer_groups import ancestors
        if any(project.track(parent.track_id).hidden for parent in ancestors(project, clip)):
            return False
    if window is not None:
        first, stop = window
        return max(first, math.ceil(clip.start_ms*project.frame_rate/1000)) < min(stop, math.ceil(clip.end_ms*project.frame_rate/1000))
    return True


def _build_graph(project: Project, width: int, height: int, *, source_paths=None,
                 bypass_effects=False, include_audio=True,
                 duration_ms: int | None = None, frame_selection=None,
                 early_selection=False, render_window=None, include_video=True,
                 transparent_background=False, namespace=(), effect_window=None,
                 stem_track: str | None = None, merged_audio: bool = False,
                 input_spans: dict | None = None, clip_seeks: dict | None = None,
                 clip_offsets: dict | None = None, decoded_inputs: dict | None = None,
                 motion_overlay: dict | None = None, hardware_decode: bool = False) -> tuple[list[str], str]:
    """Build one deterministic graph for both cached preview and final export.

    ``hardware_decode`` (exports): large H.264 / H.265 videos are decoded by the NVIDIA card when this PC's
    decode test passed (_hardware_decodable): the same frames, with almost no processor time.

    ``motion_overlay`` (Export, motion_overlay.ExportOverlay.hook): the motion overlays' frames arrive as one more
    input (Cutroom's pipe) and are composited at their track's place among the layers (docs/OVERLAY.md 6.2).

    ``decoded_inputs`` {clip id: input arguments} (paused frames, frame_server.py) replaces a seeked clip's
    "-noaccurate_seek -ss In -i file" with already decoded frames timed from the clip's In point, so the graph
    does not add the seek's ticks for that clip (otherwise unchanged).

    ``stem_track`` keeps only that track's sound in [audio] AFTER ducking was
    applied with every audible track, so a ducked stem matches the mix.

    ``merged_audio`` (sound-only graphs) opens every media file once and trims
    each clip's span from an asplit branch instead of one seeked input per clip:
    the same samples, but a talk cut into hundreds of pieces stays within the
    command-line budget (MAX_COMMAND_CHARS). Only renders that would exceed it
    use this; ordinary graphs are unchanged.

    ``input_spans`` (a dict) receives each clip's own input arguments, which do
    not depend on the render window: _window_fit prices frame windows from them
    without building a graph per candidate.

    ``clip_seeks`` {clip id: (seek_ms, seek_ticks)} seeks a video input that far
    past its In point (-noaccurate_seek) and restores the ticks before CFR and
    effects, exactly as paused frames do; ``clip_offsets`` {clip id: timeline ms}
    places a still's one frame that far into its clip before cloning it. Both
    come from _window_seeks: a render part starting late in a long clip then
    starts decoding at the part instead of at the In point."""
    if any(not getattr(clip, "enabled", True) for clip in project.clips):
        # Disabled clips stay on the timeline (its length unchanged) but are never rendered.
        from copy import copy
        if duration_ms is None:
            duration_ms = project.duration_ms
        project = copy(project)
        project.clips = [clip for clip in project.clips if getattr(clip, "enabled", True)]
    if project.motion_blur_samples > 1 and include_video and not bypass_effects:
        from motion_blur import build
        return build(project, width, height, source_paths=source_paths, bypass_effects=bypass_effects,
            include_audio=include_audio, duration_ms=duration_ms, frame_selection=frame_selection,
            early_selection=False, render_window=render_window, include_video=include_video,
            transparent_background=transparent_background, namespace=namespace)
    if isinstance(frame_selection, FrameSelection):
        render_window, duration_ms = frame_selection.global_window, frame_selection.duration_ms
        frame_selection = None
    duration = _seconds(project.duration_ms if duration_ms is None else duration_ms)
    fps = str(project.fps)
    # One exact clock represents both project-frame timestamps and all integer
    # millisecond edits. Mixed link timebases let framesync round a clip offset
    # to an entire frame; using microseconds alone is also inexact for 23.976.
    clock = math.lcm(project.frame_rate.numerator, 1000)
    if clock > 2_147_483_647:
        raise MediaError("This rate needs an unsupported composition timebase. Use an integer rate or 24000/1001, 30000/1001, or 60000/1001.")
    # A render window starts the base one frame before it (frames before the window are never output; a
    # paused frame late in a long timeline would otherwise run every overlay from time zero). The clock of the
    # frames is unchanged: trim keeps timestamps.
    base_skip = (f"trim=start_frame={render_window[0] - 1},"
                 if WINDOW_BASE_SKIP and render_window is not None and render_window[0] > 1 else "")
    graph = [
        f"color=c={'black@0' if transparent_background else 'black'}:s={width}x{height}:r={fps}:d={duration},"
        + base_skip + ("format=gbrap," if transparent_background else "") + f"settb=1/{clock}[base]",
    ]
    active_window = render_window if render_window is not None else effect_window
    if render_window is not None:
        first, stop = render_window
        tick = clock / project.frame_rate
        start_tick, stop_tick = int(first*tick), int(stop*tick)
        # Keep the cheap global base clock intact. Framesync may need future
        # base timestamps to initialize a late first source frame, even when
        # the requested interval itself contains only black. Expensive source
        # effects are windowed below; final trim emits only selected samples.
    if active_window is not None:
        first, stop = active_window
    if include_audio:
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={duration}[silence]")
    arguments: list[str] = []
    pictures: list[tuple[int, int, str, int, int]] = []
    sounds: list[str] = ["[silence]"]
    blend_modes: dict[str, str] = {}  # picture label -> blend mode (normal keeps the plain overlay)
    sound_tracks: dict[str, str] = {}  # sound label -> track id (for ducking)
    track_order = {track.id: index for index, track in enumerate(project.tracks)}
    input_index = 0
    picture_clips = {}
    grouped = any(c.is_group for c in project.clips)
    mattes = any(getattr(track, "matte_mode", "") for track in project.tracks)
    sprite_places: dict[str, tuple[int, int]] = {}  # picture label -> where its sprite box sits (sprite_layers.py)
    merged_groups: dict[str, dict] = {}
    if merged_audio and include_audio and not include_video:
        from composition_rendering import scoped as _scoped
        for clip in project.clips:
            if clip.is_group:
                continue
            source, track = project.source(clip.source_id), project.track(clip.track_id)
            if source.is_composition or source.is_still or not (source.has_audio and clip.sound and _audible(project, track)):
                continue
            path = (source_paths or {}).get(_scoped(namespace, source.id), source.path)
            group = merged_groups.setdefault(path, {"index": None, "first_in": clip.in_ms, "last_out": clip.out_ms,
                                                    "count": 0, "used": 0})
            group["first_in"] = min(group["first_in"], clip.in_ms)
            group["last_out"] = max(group["last_out"], clip.out_ms)
            group["count"] += 1
    # Asked once, not once per clip: per clip it walked every source (3200 clips: 5 million checks, 11 s of a 12 s
    # graph; benchmarks/engine_profile.py "long", plan v2 B4).
    any_composition = any(s.is_composition for s in project.sources)
    for node_index, clip in enumerate(project.clips):
        if clip.is_group:
            continue  # Transparent composition node; no media decoding/raster.
        source = project.source(clip.source_id)
        track = project.track(clip.track_id)
        visible = include_video and _visible_picture(project, clip, active_window)
        if source.media_type == "Graphic" and source.graphic is not None and source.graphic.kind == "adjustment":
            if visible:
                # No media: its effects are applied to the layers below at composite time.
                label = f"adjust{node_index}"
                pictures.append((track_order[track.id], clip.start_ms, label, clip.start_ms, clip.end_ms))
                picture_clips[label] = clip
            continue
        if not include_video and not (include_audio and source.has_audio and clip.sound and _audible(project, track)):
            continue
        if source.is_composition and not visible and not (include_audio and source.has_audio and clip.sound and _audible(project, track)):
            continue
        if (grouped or active_window is not None) and not visible and not (include_audio and source.has_audio and clip.sound and _audible(project, track)):
            continue
        index = node_index if any_composition else input_index
        source = project.source(clip.source_id)
        track = project.track(clip.track_id)
        clip_duration = _seconds(clip.duration_ms)
        speed = getattr(clip, "speed", 1.0)
        # Source span read for this clip (timeline duration x speed).
        source_duration = clip_duration if speed == 1.0 else _seconds(clip.out_ms - clip.in_ms)
        clip_start = _seconds(clip.start_ms)
        clip_end = _seconds(clip.end_ms)
        # A graphic's raster is one picture unless it arrives as a sequence (below): an imported Lottie animation
        # (lottie_import) is not a still for the timeline, but its paused-frame raster is one picture too.
        still = source.is_still or (source.media_type == "Graphic" and not source.is_composition)
        video_input, audio_input = f"[{input_index}:v:0]", f"[{input_index}:a:0]"
        audio_head = f"atrim=start=0:duration={source_duration},"
        needs_sound = bool(include_audio and source.has_audio and clip.sound and _audible(project, track))
        span_ms = clip.duration_ms if speed == 1.0 else clip.out_ms - clip.in_ms
        highlight_input = None
        subject_values = None
        object_effects = []
        first_argument = len(arguments)
        if source.is_composition:
            from composition_rendering import inline
            # One frame of the parent (a paused frame, picture only): the child renders the frames that one can
            # show, not every frame from its start. (A render part's window stays as before: the child's sound
            # clock must not be cut there.)
            child_window = (_child_window(source, clip, project, first, stop)
                            if active_window is not None and stop - first == 1 and not needs_sound else None)
            child_arguments, child_graph, count, video_input, audio_input = inline(
                project, source, clip, width, height, input_index, f"comp{index}_", namespace,
                source_paths, bypass_effects, visible, needs_sound, effect_window=child_window)
            arguments += child_arguments
            graph.append(child_graph)
            input_index += count
        else:
            from composition_rendering import highlighted, scoped
            path = (source_paths or {}).get(scoped(namespace, source.id), source.path)
            # An animated graphic arrives as an image sequence (f%06d.png at the sequence rate):
            # a picture stream like a video's, seeked by frame, not a cloned still.
            sequence = source.media_type == "Graphic" and "%06d" in str(path)
            if sequence:
                still = False
            sound_input = needs_sound and not still
            if visible or not sound_input:
                # The picture input, seeked to the In point (time zero = In). A sound-only
                # clip in a picture graph (hidden track, audio file) keeps its one input too.
                # A still decodes one frame: one decoder thread keeps one frame buffer, not two
                # (hundreds of caption rasters in one process would otherwise run out of memory).
                # Pictures larger than 1080p decode on more threads (the same pixels): a 2160 x 4096 PNG
                # sequence cost 150 ms a frame on one thread, a 4K video 60 ms on two (14 Nov 2026).
                large = (source.width or 0) * (source.height or 0) > ENCODER_SMALL_PIXELS
                arguments += ["-threads", "1" if still or (sequence and not large) else
                              str(LARGE_DECODER_THREADS) if large else "2"]
                if (hardware_decode and not still and not sequence and not (decoded_inputs or {}).get(clip.id)
                        and _hardware_decodable(source)):
                    arguments += ["-hwaccel", "cuda"]  # Frames come back to memory: the filters are unchanged.
                if sequence:
                    arguments += ["-framerate", fps]
                decoded = (decoded_inputs or {}).get(clip.id)
                if decoded:
                    arguments += decoded  # The seeked frames, already decoded (frame_server.py).
                else:
                    if not still:
                        seek_ms = frame_selection[clip.id][1] if frame_selection is not None else 0
                        if seek_ms:
                            arguments += ["-noaccurate_seek", "-ss", _seconds(clip.in_ms)]
                        elif clip_seeks and clip_seeks.get(clip.id, (0, 0))[0]:
                            # No -t: after a keyframe seek FFmpeg counts it from the keyframe it landed
                            # on (measured: -ss 2 -t 1.5 delivered 0-1.5 s), which would cut the clip
                            # short. The output's own trim ends the process at the window end.
                            arguments += ["-noaccurate_seek", "-ss", _seconds(clip.in_ms + clip_seeks[clip.id][0])]
                        else:
                            arguments += ["-ss", _seconds(clip.in_ms), "-t", source_duration]
                    arguments += ["-i", path]
                video_input = f"[{input_index}:v:0]"
                input_index += 1
                highlight_path = (source_paths or {}).get(scoped(namespace, source.id) + ":highlight")
                if source.media_type == "Graphic" and highlighted(source.graphic) and highlight_path:
                    # The same text in the highlight colour; its words are overlaid while spoken.
                    arguments += ["-threads", "1", "-i", highlight_path]
                    highlight_input = f"[{input_index}:v:0]"
                    input_index += 1
                subject_values = _subject_settings(clip, source, bypass_effects) if visible else None
                object_effects = _object_effects(clip, source, bypass_effects) if visible else []
                if subject_values is not None or object_effects:
                    # The person mask: one PNG per mask frame (subject_isolation). A paused frame
                    # reads the one picture it needs as a still; everything else reads the
                    # sequence from the clip's In point (or the render window) at the mask rate.
                    import subject_isolation
                    record = clip.subject_mask
                    if frame_selection is not None:
                        # The snapshot moved In forward by the input seek; the local frame counts
                        # from the original In point (the seek's ticks are restored in the chain).
                        mask_index = subject_isolation.mask_frame_index(
                            record, clip, project.frame_rate, frame_selection[clip.id][0],
                            in_ms=clip.in_ms - int(frame_selection[clip.id][1]))
                        subject_isolation.mask_pattern(record)  # Clear error when the mask is missing.
                        arguments += ["-threads", "1", "-i",
                                      str(subject_isolation.mask_folder(record["key"]) / f"f{mask_index:06d}.png")]
                        subject_mask_filter = ("select=eq(n\\,0),setpts=PTS-STARTPTS,"
                                               f"tpad=stop_mode=clone:stop_duration={clip_duration},"
                                               f"trim=duration={clip_duration},")
                    else:
                        mask_rate = Fraction(record["rate"])
                        base = math.floor(Fraction(clip.in_ms - record["in_ms"]) * mask_rate / 1000 + Fraction(1, 2))
                        skipped = 0
                        if clip_seeks and clip_seeks.get(clip.id, (0, 0))[0]:
                            skipped = max(0, math.floor(Fraction(clip_seeks[clip.id][0]) * mask_rate / 1000))
                        start = max(0, base + skipped)
                        arguments += ["-threads", "1", "-framerate", str(mask_rate), "-start_number", str(start),
                                      "-i", subject_isolation.mask_pattern(record)]
                        # Frames before the mask's first one (clip extended to the left) hold it.
                        subject_mask_filter = (f"tpad=start={-(base + skipped)}:start_mode=clone," if base + skipped < 0 else "")
                        subject_mask_filter += f"setpts=PTS+{skipped}," if skipped else ""
                        subject_mask_filter += f"trim=start=0:duration={source_duration},"
                        if speed != 1.0:
                            subject_mask_filter += f"setpts=PTS/{speed!r},"
                    subject_mask_input = f"[{input_index}:v:0]"
                    input_index += 1
            if sound_input:
                # Sound is read from its own input opened AUDIO_PREROLL_MS before the In point
                # and trimmed in the graph: after an input seek FFmpeg drops the first decoded
                # audio frame (measured: 12-21 ms silent for AAC, up to 65 ms for MP3), which
                # a seek straight to the In point would turn into a hole at every cut.
                merged = merged_groups.get(path)
                if merged is not None:
                    # Sound-only graphs over the command-line budget: one input per media file;
                    # each clip trims its own span from an asplit branch (identical samples).
                    index = node_index
                    if merged["index"] is None:
                        merged["index"] = input_index
                        merged["origin"] = max(0, merged["first_in"] - AUDIO_PREROLL_MS)
                        arguments += ["-threads", "2", *(["-ss", _seconds(merged["origin"])] if merged["origin"] else []),
                                      "-t", _seconds(merged["last_out"] - merged["origin"]), "-i", path]
                        graph.append(f"[{input_index}:a:0]asplit={merged['count']}"
                                     + "".join(f"[asrc{input_index}_{k}]" for k in range(merged["count"])))
                        input_index += 1
                    audio_input = f"[asrc{merged['index']}_{merged['used']}]"
                    merged["used"] += 1
                    offset = _seconds(clip.in_ms - merged["origin"])
                else:
                    origin_ms = max(0, clip.in_ms - AUDIO_PREROLL_MS)
                    arguments += ["-threads", "2", *(["-ss", _seconds(origin_ms)] if origin_ms else []),
                                  "-t", _seconds(clip.in_ms - origin_ms + span_ms), "-i", path]
                    audio_input = f"[{input_index}:a:0]"
                    input_index += 1
                    offset = _seconds(clip.in_ms - origin_ms)
                audio_head = f"atrim=start={offset}:duration={source_duration},asetpts=PTS-{offset}/TB,"
        if input_spans is not None:
            input_spans[clip.id] = arguments[first_argument:]

        local_window = None
        if active_window is not None:
            first_active = max(first, math.ceil(clip.start_ms*project.frame_rate/1000))
            stop_active = min(stop, math.ceil(clip.end_ms*project.frame_rate/1000))
            period = 1000 / project.frame_rate
            if first_active < stop_active:
                local_window = (math.floor((first_active*period-clip.start_ms)/period),
                                math.floor(((stop_active-1)*period-clip.start_ms)/period)+1)
        if (visible
                and (active_window is None or local_window is not None)):
            label = f"picture{index}"
            still_clone = ""  # Stills: the cloning, applied after the one picture is fitted (see below).
            restored_ticks = 0  # A moving clip's original A/V offset or render-window seek (set below).
            # A still placed at a render window: the clip-local frames it skipped (the fast warp counts from them).
            still_frames_in = (round((clip_offsets or {}).get(clip.id, 0) * project.frame_rate / 1000)
                               if still else 0)
            if still:
                offset = (clip_offsets or {}).get(clip.id, 0)
                if offset:
                    # A render part starting inside this still: its one frame is placed at the
                    # part (exact ticks of the composition clock) and cloned from there on.
                    remaining = _seconds(clip.duration_ms - offset)
                    picture_filter = (
                        f"select=eq(n\\,0),setpts=PTS-STARTPTS,settb=1/{clock},setpts=PTS+{int(offset*clock/1000)},"
                    )
                    still_clone = f"tpad=stop_mode=clone:stop_duration={remaining},trim=duration={remaining}"
                else:
                    picture_filter = "select=eq(n\\,0),setpts=PTS-STARTPTS,"
                    still_clone = f"tpad=stop_mode=clone:stop_duration={clip_duration},trim=duration={clip_duration}"
            else:
                # Input-side accurate seeking makes time zero the selected
                # source in-point. Keeping its relative PTS preserves A/V
                # stream offsets instead of resetting each stream separately.
                restored_ticks = (frame_selection[clip.id][2] if frame_selection is not None
                                  else (clip_seeks or {}).get(clip.id, (0, 0))[1])
                if (decoded_inputs or {}).get(clip.id):
                    # Decoded frames (frame_server) arrive timed from the In point already: their container may
                    # keep a finer time base, in which a tick count would mean a different time.
                    restored_ticks = 0
                picture_filter = (f"setpts=PTS+{restored_ticks}," if restored_ticks else "")
                picture_filter += f"trim=start=0:duration={source_duration},"
                if speed != 1.0:
                    # Constant speed: source time scaled onto the timeline BEFORE CFR, then the clip's picture
                    # engine for slow motion (time_stretch: frames / blend / motion; live playback keeps frames
                    # in place of motion). The paused frame, the live preview and the export share this chain.
                    picture_filter += time_stretch.picture_chain(clip, speed, fps,
                                                                 live=getattr(_FAST_EFFECTS, "enabled", False))
            effects = [] if bypass_effects else mask_steps(
                [effect for effect in getattr(clip, "effects", []) if effect.enabled])
            # Fixed composition format: an inactive RGB effect must not change
            # conversion/chroma negotiation for a different active plain clip.
            picture_format = "gbrap"
            pad_color = "black@0" if source.media_type == "Graphic" else "black"
            current_label = f"inputpicture{index}"
            frame_trim = ""
            if frame_selection is not None:
                sample_index = frame_selection[clip.id][0]
                # All currently supported effects are spatial/point-in-time.
                # Keep the original PTS, but process only the selected frame.
                # Future temporal effects need explicit handles here.
                frame_trim = f",trim=start_pts={sample_index}:end_pts={sample_index+1}"
            # A moving clip (the owner's IMG_7188 cuts, 18 Nov 2026: black frames at 4.53 s and 19.70 s):
            # - start_time=0: its first picture fills its frames from the In point on. An In point between two
            #   source frames made the accurate seek drop the frame showing there; the next one came up to a frame
            #   late and the clip's first output frame was black. Only for an In point inside the file (the seek):
            #   not from the file's start, nor with an original A/V offset or a render window's seek
            #   (restored_ticks) - there the picture really starts later.
            # - tpad (after any frame selection): its last picture is held two frames longer, so the frame-rate
            #   step's rounding at the clip's end cannot leave its last timeline frame black; the overlay's enable
            #   window still ends the clip at its own end. A paused frame (frame_trim) takes one frame: none.
            # A still is one picture cloned over its length: neither.
            moving = not still
            start_pad = ":start_time=0" if moving and not restored_ticks and clip.in_ms > 0 else ""
            hold = ",tpad=stop_mode=clone:stop=2" if moving and not frame_trim else ""
            fps_filters = f"fps={fps}{start_pad}{frame_trim}"
            # A render part late in a clip whose fast Transform counts frames (it cannot seek): its frames before
            # the part are only decoded, not fitted nor warped (_counted_skip; the warp's counter starts there).
            counted_skip = (_counted_skip(clip, source, local_window, project)
                            if (frame_selection is None and not still and not (decoded_inputs or {}).get(clip.id)
                                and not (clip_seeks or {}).get(clip.id, (0, 0))[0]) else 0)
            if counted_skip:
                picture_filter += f"{fps_filters},trim=start_frame={counted_skip}{hold},"
                fps_suffix = ""
            elif (frame_selection is not None or local_window is not None) and early_selection and _can_select_early(source):
                # CFR selects/duplicates, without interpolating pixels. For
                # verified 8-bit streams, static fit/conversion commutes with
                # selection. Avoid fitting every decoded preroll frame.
                if still_clone:  # Keep the clone before the selection here (the order this path was verified with).
                    picture_filter += still_clone + ","
                    still_clone = ""
                picture_filter += fps_filters + hold + ","
                fps_suffix = ""
            else:
                fps_suffix = "," + fps_filters + hold
            # A still is fitted (scale, colour conversion, pad) ONCE and then cloned: the same pixels as fitting every
            # cloned frame, without repeating the conversion on each (SPEED_REPORT.md fix 2).
            clone_suffix = f",{still_clone}" if still_clone else ""
            # A still whose effects are the same on every frame: fit the one picture, run the effects on it once,
            # THEN clone it (the clone repeats the finished picture; before, every cloned frame ran the effects
            # again). The same pixels by construction; compared frame by frame by tests/test_still_effects_once.
            # A paused frame keeps its own one-frame path; a spoken-word highlight, a reveal or a person mask
            # follow the clock and keep the clone first.
            # A sprite layer (below) does the same for the effects at the START of its list that give the same
            # picture on every frame (a Blur or Glow before a keyframed Transform): they run once on the whole
            # canvas, the box is cut and cloned, and only the effects after them run on every frame (once_count of
            # them run once). Other clips keep all-or-nothing, so their graphs are unchanged.
            typed = bool(source.media_type == "Graphic" and source.graphic is not None
                         and source.graphic.kind == "text" and getattr(source.graphic, "reveal_cps", 0))
            # A spoken-word caption (highlight_input) that moves or scales in is a sprite too (the proof run of
            # 20 Nov 2026: 16 karaoke cards that rise in held 2.7 GB, a full-canvas warp each): its box holds the
            # highlighted words, the box is cut before the clone (as a typed reveal's) and the words are overlaid
            # on the box. One that does not move keeps the whole canvas (the same graph as before).
            from fast_effects import GEOMETRY as _GEOMETRY
            moving_card = any(effect.kind == "transform" and any(effect.keyframes.get(name) for name in _GEOMETRY)
                              for effect in effects)
            sprite_ready = bool(still_clone and frame_selection is None and subject_values is None
                                and not object_effects and (highlight_input is None or moving_card))
            plain_still = sprite_ready and not typed and highlight_input is None
            once_count = 0
            while (STILL_EFFECTS_ONCE and plain_still and once_count < len(effects)
                   and _same_on_every_frame(effects[once_count:once_count + 1])):
                once_count += 1
            effects_once = bool(effects) and once_count == len(effects)
            # A still graphic raster that holds only its box (an export's, CROPPED_RASTERS) is padded back to the
            # canvas it was drawn on before it is fitted: the very picture the whole-canvas raster gives.
            canvas_box = None
            uncrop = ""
            if source.media_type == "Graphic" and not source.is_composition and still:
                from graphics_renderer import read_canvas_box
                canvas_box = read_canvas_box(path)
                if canvas_box is not None:
                    box_x, box_y, _box_w, _box_h, canvas_w, canvas_h = canvas_box
                    uncrop = f"format=rgba,pad={canvas_w}:{canvas_h}:{box_x}:{box_y}:color=black@0,"
            # A still graphic on the fast path is cut to the box it can reach and overlaid there (sprite_layers.py).
            sprite = None
            if (sprite_ready and getattr(_FAST_EFFECTS, "enabled", False) and source.media_type == "Graphic"
                    and not source.is_composition and still and not grouped and not mattes
                    and getattr(clip, "blend_mode", "normal") == "normal" and not getattr(clip, "parent_id", None)):
                import sprite_layers
                drawn = (sprite_layers.raster_box(path) if canvas_box is None else
                         (canvas_box[0], canvas_box[1], canvas_box[0] + canvas_box[2], canvas_box[1] + canvas_box[3],
                          canvas_box[4], canvas_box[5]))
                if highlight_input is not None:
                    drawn = _highlight_reach(source.graphic, drawn, project)
                pop = sprite_layers.pop_index(effects, once_count)
                sprite = sprite_layers.plan(effects, once_count, clip, project, width, height, drawn, pop=pop)
                if sprite is None:
                    pop = None
            else:
                pop = None
            if not sprite and not effects_once:
                once_count = 0
            still_tail = ""
            if sprite and (typed or highlight_input is not None):
                # The reveal / the spoken words run on the cloned frames before every effect: the box is cut before
                # the clone.
                clone_suffix = f",crop={sprite[2]}:{sprite[3]}:{sprite[0]}:{sprite[1]}{clone_suffix}"
            elif once_count or sprite:
                crop = f"crop={sprite[2]}:{sprite[3]}:{sprite[0]}:{sprite[1]}," if sprite else ""
                still_tail, clone_suffix, fps_suffix = f"{crop}{still_clone}{fps_suffix}", "", ""
            tone_map = source_colour_filters(source) if source.media_type != "Graphic" else ""
            graph.append(
                f"{video_input}{picture_filter}{uncrop}{tone_map}"
                f"scale=w={width}:h={height}:force_original_aspect_ratio=decrease:"
                "force_divisible_by=2:out_color_matrix=bt709:out_range=tv,"
                f"format={picture_format},"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={pad_color},"
                f"setsar=1{clone_suffix}{fps_suffix}[{current_label}]"
            )
            if highlight_input is not None:
                fit = (f"{picture_filter}scale=w={width}:h={height}:force_original_aspect_ratio=decrease:"
                       "force_divisible_by=2:out_color_matrix=bt709:out_range=tv,"
                       f"format={picture_format},pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={pad_color},"
                       f"setsar=1{clone_suffix}{fps_suffix}")
                current_label = _highlight_overlays(
                    graph, source, clip, highlight_input, fit, width / project.width, width, height, current_label,
                    f"hl{index}", fps=fps,
                    frame_time_ms=(frame_selection[clip.id][0] * 1000 / project.frame_rate
                                   if frame_selection is not None else None),
                    time_offset_ms=(clip_offsets or {}).get(clip.id, 0), region=sprite)
            if (source.media_type == "Graphic" and source.graphic is not None and source.graphic.kind == "text"
                    and getattr(source.graphic, "reveal_cps", 0)):
                next_label = f"reveal{index}"
                reveal = (_reveal_frames(source.graphic, clip, width / project.width, project, fps, local_window,
                                         sprite) if frame_selection is None and REVEAL_PER_FRAME else None)
                reveal = reveal or _reveal_filter(source.graphic, clip, width / project.width, sprite)
                graph.append(f"[{current_label}]{reveal}[{next_label}]")
                current_label = next_label
            mask_users = (subject_values is not None) + len(object_effects)
            if mask_users > 1:
                # One mask read, shared: Subject Isolation and the object effects each take a copy.
                mask_copies = [f"[omask{index}_{number}]" for number in range(mask_users)]
                graph.append(f"{subject_mask_input}{subject_mask_filter}fps={fps}{frame_trim},split={mask_users}"
                             + "".join(mask_copies))
                mask_sources = [(copy, "") for copy in mask_copies]
            elif mask_users:
                mask_sources = [(subject_mask_input, subject_mask_filter + f"fps={fps}{frame_trim},")]
            if subject_values is not None:
                # Person mask first: every other effect (Transform, Reframe, Crop...) then moves
                # the isolated subject and its background together.
                mask_input, mask_filter = mask_sources.pop(0)
                current_label = _subject_merge(graph, current_label, mask_input, mask_filter, subject_values,
                                               width / project.width, width, height, f"subject{index}",
                                               mask_size=(clip.subject_mask["width"], clip.subject_mask["height"]))
            for object_index, object_effect in enumerate(object_effects):
                # Blur Object / Recolour Object (object_mask.py): inside the mask only, before the other effects.
                mask_input, mask_filter = mask_sources.pop(0)
                current_label = _object_merge(graph, current_label, mask_input, mask_filter, object_effect,
                                              width / project.width, width, height, f"object{index}_{object_index}",
                                              mask_size=(clip.subject_mask["width"], clip.subject_mask["height"]))
            # One selected frame: its clip-local time (the trim leaves no frame count to derive it from).
            frame_time_ms = (frame_selection[clip.id][0] * 1000 / project.frame_rate
                             if frame_selection is not None else None)
            # Adjacent keyed Transforms on the whole canvas (a talk piece's punch-ins) as ONE warp on the fast path
            # (fast_effects.transform_runs): six punch-ins were twelve full-frame perspective filters per piece.
            merged_runs: dict[int, int] = {}
            if getattr(_FAST_EFFECTS, "enabled", False) and not sprite and frame_time_ms is None:
                from fast_effects import transform_runs
                merged_runs = transform_runs(effects)
            merged_inside = {number for first, end in merged_runs.items() for number in range(first + 1, end)}
            for effect_index, effect in enumerate(effects):
                if still_tail and effect_index == once_count:
                    # The effects before this one ran once on the one picture: cut it to the sprite box, clone it.
                    next_label = f"still{index}"
                    graph.append(f"[{current_label}]{still_tail}[{next_label}]")
                    current_label = next_label
                if effect_index in merged_inside:
                    continue  # Drawn by the run's one warp (its first Transform).
                stand_ins = getattr(_FAST_EFFECTS, "enabled", False)
                region = sprite if effect_index >= once_count else None
                draw_on_frames = None
                if (effect.kind == "draw_on" and DRAW_ON_PER_FRAME and frame_time_ms is None and _animated(effect)
                        and not (local_window is not None and not stand_ins
                                 and local_window[1] - local_window[0] + 1 <= PER_FRAME_LIMIT)):
                    draw_on_frames = _draw_on_frames(effect, clip, project, width, height,
                                                     f"fx{index}_{effect_index}", fps, local_window, region)
                if draw_on_frames is not None:
                    filters = draw_on_frames
                elif effect_index in merged_runs:
                    from fast_effects import merged_geometry_filters
                    filters = merged_geometry_filters(
                        effects[effect_index:merged_runs[effect_index]], clip, project, width, height,
                        f"fx{index}_{effect_index}", frame_base=still_frames_in or counted_skip,
                        frame_count=math.ceil(clip.duration_ms * float(project.frame_rate) / 1000) + 2)
                elif effect_index == pop:
                    # A Transform that only moves and scales: the box is resized, its overlay moves (decision 66).
                    from fast_effects import pop_filters
                    filters, pop_x, pop_y = pop_filters(
                        effect, {**EFFECT_SPECS["transform"]["defaults"], **effect.params}, clip, project, width,
                        height, sprite, f"fx{index}_{effect_index}")
                elif (local_window is not None and frame_time_ms is None and not stand_ins
                        and effect.kind in PER_FRAME_EFFECTS and _animated(effect)
                        and local_window[1] - local_window[0] + 1 <= PER_FRAME_LIMIT):
                    # A few frames of an animated effect (a paused frame of a project that holds a composition,
                    # or inside one): one filter per frame with that frame's keyframed values as constants, each
                    # enabled on its frame only. The same pixels as the animated expression at that frame, without
                    # its cubic solve per pixel.
                    filters = []
                    for frame_index in range(local_window[0], local_window[1] + 1):
                        items = _effect_filters(effect, clip, project, width, height,
                                                f"fx{index}_{effect_index}f{frame_index}",
                                                frame_time_ms=frame_index * 1000 / project.frame_rate, region=region)
                        gate = f"eq(floor(t*({fps})+0.5),{frame_index})"
                        filters += [item + f":enable='{gate}'" for item in items]
                else:
                    filters = _effect_filters(effect, clip, project, width, height, f"fx{index}_{effect_index}",
                                              frame_time_ms=frame_time_ms, region=region,
                                              frame_base=still_frames_in or counted_skip)
                    if (local_window is not None and effect.kind in GATED_EFFECTS and not stand_ins
                            and effect_index >= once_count
                            and not (effect.kind == "blur" and effect.keyframes.get("radius"))):  # Gated already.
                        # (The stand-ins are cheap, and several of their filters - format, scale - refuse 'enable'.)
                        # Keep timestamp/EOF carriers intact for framesync,
                        # including black before a late first picture. Skip only
                        # the expensive pointwise evaluation outside this window.
                        # One next-frame handle covers off-grid sample selection.
                        gate = (f"gte(t*({fps}),{local_window[0]}-0.5)*"
                                f"lt(t*({fps}),{local_window[1]+1}-0.5)")
                        filters = [item + f":enable='{gate}'" for item in filters]
                if filters:
                    next_label = f"effect{index}_{effect_index}"
                    graph.append(f"[{current_label}]{','.join(filters)}[{next_label}]")
                    current_label = next_label
            if still_tail and once_count == len(effects):
                next_label = f"still{index}"
                graph.append(f"[{current_label}]{still_tail}[{next_label}]")
                current_label = next_label
            if sprite:
                sprite_places[label] = (f"'{pop_x}'", f"'{pop_y}'") if pop is not None else sprite[:2]
            if frame_selection is not None:
                sample_index = frame_selection[clip.id][0]
                next_label = f"selected{index}"
                graph.append(f"[{current_label}]setpts=PTS-{sample_index}[{next_label}]")
                current_label = next_label
            # Preserve off-grid millisecond starts instead of truncating them
            # to the source's CFR tick before composition/audio alignment.
            graph.append(f"[{current_label}]settb=1/{clock},setpts=PTS+{clip.start_ms*clock//1000}[{label}]")
            pictures.append((track_order[track.id], clip.start_ms, label, clip.start_ms, clip.end_ms))
            blend_modes[label] = getattr(clip, "blend_mode", "normal")
            picture_clips[label] = clip

        if include_audio and source.has_audio and clip.sound and _audible(project, track):
            label = f"sound{index}"
            audio_filters = []
            if speed != 1.0:
                # The clip's sound engine (time_stretch): the pitch kept by chained atempo stages or Rubber Band,
                # or the pitch following the speed; padded and trimmed to the clip's timeline length (atempo
                # stages drop a tail).
                audio_filters.extend(time_stretch.sound_chain(clip, speed, clip_duration))
            processing = getattr(clip, "audio_processing", None)
            if processing:
                from audio_cleanup import filters as cleanup_filters
                audio_filters.extend(cleanup_filters(processing))
            gain = clip.audio_gain_db + getattr(track, "gain_db", 0.0)
            if gain:
                audio_filters.append(f"volume={gain:+.4f}dB")
            volume_keys = getattr(clip, "volume_keys", None)
            if volume_keys:
                audio_filters.append(_volume_key_filter(volume_keys, clip.effect_offset_ms))
            pan = getattr(track, "pan", 0.0)
            if pan:
                # Balance law: the opposite side is attenuated, the near side stays at unity.
                left, right = min(1.0, 1.0 - pan), min(1.0, 1.0 + pan)
                audio_filters.append(f"pan=stereo|c0={left:.4f}*c0|c1={right:.4f}*c1")
            if clip.audio_fade_in_ms:
                audio_filters.append(f"afade=t=in:st=0:d={min(clip.audio_fade_in_ms, clip.duration_ms) / 1000:.3f}")
            if clip.audio_fade_out_ms:
                fade = min(clip.audio_fade_out_ms, clip.duration_ms)
                start = max(0, clip.duration_ms - fade) / 1000
                audio_filters.append(f"afade=t=out:st={start:.3f}:d={fade / 1000:.3f}")
            audio_chain = "".join(f"{filt}," for filt in audio_filters)
            graph.append(
                f"{audio_input}{audio_head}"
                "aresample=48000:async=1:first_pts=0,"
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"{audio_chain}"
                f"adelay={clip.start_ms}|{clip.start_ms}[{label}]"
            )
            sounds.append(f"[{label}]")
            sound_tracks[f"[{label}]"] = track.id

    if motion_overlay is not None and include_video:
        # The motion overlays (motion_overlay.py): one rawvideo input per overlay track (standard input, then named
        # pipes), each at its own track's place (a list of hooks; one hook when there is one track).
        from motion_overlay import graph_picture
        for hook in motion_overlay if isinstance(motion_overlay, list) else [motion_overlay]:
            line, entry, stand_in = graph_picture(hook, input_index, track_order)
            arguments += list(hook["arguments"])
            input_index += 1
            graph.append(line)
            pictures.append(entry)
            picture_clips[entry[2]] = stand_in
    if include_video:
        pictures = _apply_track_mattes(project, pictures, picture_clips, blend_modes, graph,
                                       width, height, fps, clock, duration)
    if include_video and any(clip.is_group for clip in project.clips):
        from group_rendering import compose_groups
        previous = compose_groups(project, pictures, picture_clips, graph, width, height, clock,
                                  duration, bypass_effects, active_window)
    else:
        previous = "base"
        for index, (_order, _start, label, start, end) in enumerate(sorted(pictures)):
            current = f"layer{index}"
            window = f"enable='gte(t*{clock},{start*clock//1000}-0.5)*lt(t*{clock},{end*clock//1000}-0.5)'"
            mode = blend_modes.get(label, "normal")
            if label.startswith("adjust"):
                _adjustment_layer(graph, previous, current, picture_clips[label], project, width, height,
                                  window, bypass_effects)
            elif mode == "normal" and _xfade_layer(graph, previous, current, label, picture_clips[label], window,
                                                   project, clock, render_window, active_window, bypass_effects,
                                                   frame_selection, size=(width, height)):
                pass  # The clip comes in with an FFmpeg xfade transition (transitions.py).
            elif mode == "normal":
                place_x, place_y = sprite_places.get(label, (0, 0))
                graph.append(
                    f"[{previous}][{label}]overlay=x={place_x}:y={place_y}:format=auto:eof_action=pass:"
                    "repeatlast=0:shortest=0:"
                    f"{window}[{current}]"
                )
            else:
                # Blend the layer's colour with what is beneath, then keep the
                # layer's own alpha so transparent areas stay untouched.
                # Only the copy feeding the blend is converted; the stack below
                # stays untouched so areas outside the layer are bit-identical.
                graph.append(f"[{previous}]split[{current}_below][{current}_under_raw]")
                graph.append(f"[{current}_under_raw]format=gbrap[{current}_under]")
                graph.append(f"[{label}]split[{current}_src][{current}_alpha_src]")
                graph.append(f"[{current}_alpha_src]alphaextract[{current}_alpha]")
                graph.append(f"[{current}_under][{current}_src]blend=all_mode={mode}:eof_action=pass:repeatlast=0[{current}_mix]")
                graph.append(f"[{current}_mix][{current}_alpha]alphamerge[{current}_top]")
                graph.append(
                    f"[{current}_below][{current}_top]overlay=x=0:y=0:format=auto:eof_action=pass:"
                    "repeatlast=0:shortest=0:"
                    f"{window}[{current}]"
                )
            previous = current
    range_trim = (f"trim=start_pts={start_tick}:end_pts={stop_tick},setpts=PTS-{start_tick},"
                  if render_window is not None else "")
    graph.append(
        f"[{previous}]{range_trim}setparams=range=limited:color_primaries=bt709:"
        "color_trc=bt709:colorspace=bt709[video]"
    )
    if not include_video:
        graph = [line for line in graph if not line.endswith("[base]") and not line.endswith("[video]")]
    if include_audio:
        sounds = _apply_ducking(project, sounds, sound_tracks, graph)
        if stem_track is None:
            sounds = _apply_buses(project, sounds, sound_tracks, graph)
        if stem_track is not None:
            own = {f"[ducked_{stem_track}]", f"[duckkey_{stem_track}_out]"}
            keep = [label for label in sounds
                    if label == "[silence]" or sound_tracks.get(label) == stem_track or label in own]
            graph.extend(f"{label}anullsink" for label in sounds if label not in keep)
            sounds = keep
        # The sequence's master volume, after the buses and before the safety limiter: export, live playback,
        # prepared preview and stems all mix here, so they agree. At 0 dB the graph text is unchanged.
        master = float(getattr(project, "master_gain_db", 0.0) or 0.0)
        graph.append(
            "".join(sounds)
            + f"amix=inputs={len(sounds)}:duration=first:dropout_transition=0:normalize=0,"
            + (f"volume={master:+.4f}dB," if master else "")
            + "alimiter=limit=0.95:level=0:latency=1,"
            f"atrim=duration={duration}"
            + (f",atrim=start_sample={round(first*48000/project.frame_rate)}:"
               f"end_sample={round(stop*48000/project.frame_rate)},asetpts=PTS-STARTPTS"
               if render_window is not None else "") + "[audio]"
        )
    return arguments, ";\n".join(graph)


def _xfade_layer(graph, previous: str, current: str, label: str, clip, window: str, project, clock: int,
                 render_window, active_window, bypass_effects: bool, frame_selection=None, size=None) -> bool:
    """Composite ``label`` over ``previous`` with the clip's enabled "xfade" effect (plan v2 B4, transitions.py):
    from the clip's start, for the effect's length, FFmpeg's own xfade draws the transition from everything beneath
    (a) to the clip over it (b); after it the clip simply covers what is beneath. False (nothing added) when the
    clip has no such effect, effects are bypassed, or the rendered window misses the transition.

    xfade measures its progress from its first input frame, so both inputs are re-timed to start at 0 (the base of
    a render window starts one frame before it: WINDOW_BASE_SKIP) and the offset may be negative (a paused frame
    in the middle of the transition); b starts at the transition, as xfade takes b's frames from its first one.
    The transition starts at ``start_ms`` on the clip's effect clock (clip-local time + effect_offset_ms), so a
    clip cut for playback keeps its place in it; a paused frame (``frame_selection``: the clip's local frame index
    shown at time 0) moves the start back by that frame's local time."""
    effect = None if bypass_effects else next(
        (e for e in getattr(clip, "effects", []) if e.enabled and e.kind == "xfade"), None)
    if effect is None:
        return False
    from transitions import EASED, xfade_expression
    values = {**EFFECT_SPECS["xfade"]["defaults"], **effect.params}
    rate = Fraction(project.frame_rate)
    start = Fraction(clip.start_ms + int(values["start_ms"]) - int(getattr(clip, "effect_offset_ms", 0)), 1000)
    if frame_selection is not None and clip.id in frame_selection:
        start -= Fraction(frame_selection[clip.id][0]) / rate
    else:
        # The first frame at or after the start, as the clip's own first frame (overlay enable): its progress
        # then follows the clip's local frames, as the paused frame's does (the clip's local frame index).
        start = Fraction(math.ceil(start * rate)) / rate
    length = Fraction(int(values["duration_ms"]), 1000)
    if active_window is not None:
        first, stop = active_window
        if Fraction(stop) / rate <= start or Fraction(first) / rate >= start + length:
            return False  # The window shows only one side of the transition: the plain overlay is the same.
    first_frame = render_window[0] - 1 if (WINDOW_BASE_SKIP and render_window is not None
                                           and render_window[0] > 1) else 0
    zero = Fraction(first_frame) / rate
    zero_ticks = zero * clock
    if zero_ticks.denominator != 1:
        return False
    offset = start - zero
    transition = values["transition"]
    from transitions import BATCH_TRANSITIONS, batch_graph
    batch_lines, needs_next = None, False
    if transition in BATCH_TRANSITIONS and size is not None:  # Request 114: Cutroom's own drawn transitions.
        # A fast xfade base and native filters on the transition's own frames (transitions.batch_graph); live
        # playback swaps only a whip's eased slide for an even one.
        kind, batch_lines, needs_next = batch_graph(
            transition, float(f"{float(offset):.6f}"), float(f"{float(length):.6f}"), float(rate), size[0], size[1],
            current, fast=getattr(_FAST_EFFECTS, "enabled", False))
    elif transition in BATCH_TRANSITIONS:
        kind = "fade"
    elif values["easing"] != "linear" and transition in EASED:
        kind = f"custom:expr='{xfade_expression(transition, values['easing'])}'"
    else:
        kind = transition
    graph.append(f"[{previous}]split[{current}_xa0][{current}_xb0]")
    graph.append(f"[{current}_xb0][{label}]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0:shortest=0:"
                 f"{window}[{current}_xb1]")
    graph.append(f"[{current}_xa0]format=gbrap,setpts=PTS-{int(zero_ticks)}[{current}_xa]")
    graph.append(f"[{current}_xb1]trim=start_pts={math.floor(start * clock)},format=gbrap,"
                 f"setpts=PTS-{int(zero_ticks)}[{current}_xb]")
    if batch_lines is not None:
        if needs_next:  # The drawing needs the next clip from the transition on, beside the xfade.
            graph.append(f"[{current}_xb]split[{current}_xbx][{current}_bb]")
        graph.append(f"[{current}_xa][{current}_xb{'x' if needs_next else ''}]xfade=transition={kind}:"
                     f"duration={float(length):.6f}:offset={float(offset):.6f}[{current}_bx]")
        graph.extend(batch_lines)
        graph.append(f"[{current}_by]setpts=PTS+{int(zero_ticks)}[{current}]")
        return True
    graph.append(f"[{current}_xa][{current}_xb]xfade=transition={kind}:duration={float(length):.6f}:"
                 f"offset={float(offset):.6f},setpts=PTS+{int(zero_ticks)}[{current}]")
    return True


def _apply_track_mattes(project, pictures, picture_clips, blend_modes, graph, width, height, fps, clock, duration):
    """Track mattes: a video track with ``matte_mode`` takes the video track
    directly above as its matte. The matte track's pictures are composited on
    a transparent canvas (never shown); luma modes move luminance x alpha into
    alpha; inverted modes use 255 - alpha. Each target picture's alpha is then
    multiplied by the canvas (blend: colours from the picture, c3 multiply).
    Without any matte_mode the graph is unchanged."""
    videos = [track for track in project.tracks if track.kind == "Video"]
    plan = {}
    for index, track in enumerate(videos):
        if getattr(track, "matte_mode", "") and index + 1 < len(videos):
            plan[track.id] = (videos[index + 1].id, track.matte_mode)
    if not plan:
        return pictures
    def track_of(label):
        return picture_clips[label].track_id
    matte_tracks = {matte for matte, _mode in plan.values()}
    kept = [p for p in pictures if track_of(p[2]) not in matte_tracks]
    canvases = {}
    for number, matte in enumerate(sorted(matte_tracks)):
        label = f"mattebase{number}"
        graph.append(f"color=c=black@0:s={width}x{height}:r={fps}:d={duration},format=gbrap,settb=1/{clock}[{label}]")
        layers = sorted(p for p in pictures if track_of(p[2]) == matte and not p[2].startswith("adjust")
                        and not picture_clips[p[2]].parent_id)
        for unused in pictures:  # Grouped layers on a matte track are not part of the matte.
            if (track_of(unused[2]) == matte and not unused[2].startswith("adjust")
                    and picture_clips[unused[2]].parent_id):
                graph.append(f"[{unused[2]}]nullsink")
        for step, (_order, _start, picture, start, end) in enumerate(layers):
            window = f"enable='gte(t*{clock},{start*clock//1000}-0.5)*lt(t*{clock},{end*clock//1000}-0.5)'"
            following = f"mattecanvas{number}_{step}"
            graph.append(f"[{label}][{picture}]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0:"
                         f"shortest=0:{window},format=gbrap[{following}]")
            label = following
        canvases[matte] = label
    targets = {}
    for picture in kept:
        track = track_of(picture[2])
        if track in plan and not picture[2].startswith("adjust"):
            targets.setdefault(track, []).append(picture)
    renamed = {}
    for number, (track, items) in enumerate(sorted(targets.items())):
        matte, mode = plan[track]
        source = canvases[matte]
        luma = "(0.2126*r(X,Y)+0.7152*g(X,Y)+0.0722*b(X,Y))*alpha(X,Y)/255"
        alpha = {"alpha": None, "alpha_inverted": "255-alpha(X,Y)", "luma": luma,
                 "luma_inverted": f"255-{luma}"}[mode]
        shaped = f"matte{number}"
        graph.append(f"[{source}]" + (_geq(alpha=alpha) if alpha else "null") + f"[{shaped}]")
        copies = [f"matte{number}_{n}" for n in range(len(items))]
        graph.append(f"[{shaped}]split={len(items)}" + "".join(f"[{c}]" for c in copies) if len(items) > 1
                     else f"[{shaped}]null[{copies[0]}]")
        for copy_label, (_order, _start, picture, _s, _e) in zip(copies, items):
            matted = f"{picture}_matted"
            graph.append(f"[{picture}][{copy_label}]blend=" + ":".join(
                [f"c{plane}_mode=normal" for plane in range(3)] + ["c3_mode=multiply", "eof_action=pass",
                                                                    "repeatlast=0"]) + f"[{matted}]")
            renamed[picture] = matted
            picture_clips[matted] = picture_clips[picture]
            blend_modes[matted] = blend_modes.get(picture, "normal")
    # Canvases of matte tracks nobody ended up using (e.g. target track empty) must be consumed.
    used = {plan[t][0] for t in targets}
    for matte, label in canvases.items():
        if matte not in used:
            graph.append(f"[{label}]nullsink")
    return [(o, s, renamed.get(label, label), a, b) for o, s, label, a, b in kept]


def _adjustment_layer(graph, previous, current, clip, project, width, height, window, bypass_effects):
    """Apply an adjustment clip's effects to everything below it, only during
    the clip (overlay enable window). The copy is processed on the same
    straight-alpha gbrap canvas as clip effects; a Mask effect limits the
    adjustment to an area (the processed copy is overlaid by its alpha).
    The animation clock is clip-local, as for visual group effects."""
    from copy import copy
    proxy = copy(clip)
    proxy.effect_offset_ms = clip.effect_offset_ms - clip.start_ms
    effects = [] if bypass_effects else mask_steps([effect for effect in clip.effects if effect.enabled])
    chains = [_effect_filters(effect, proxy, project, width, height, f"{current}fx{number}")
              for number, effect in enumerate(effects)]
    chains = [filters for filters in chains if filters]
    if not chains:
        graph.append(f"[{previous}]null[{current}]")
        return
    graph.append(f"[{previous}]split[{current}_below][{current}_adjust0]")
    graph.append(f"[{current}_adjust0]format=gbrap[{current}_adjust1]")
    label = f"{current}_adjust1"
    for number, filters in enumerate(chains):
        graph.append(f"[{label}]{','.join(filters)}[{current}_adjusted{number}]")
        label = f"{current}_adjusted{number}"
    graph.append(f"[{current}_below][{label}]overlay=x=0:y=0:format=auto:eof_action=pass:"
                 f"repeatlast=0:shortest=0:{window}[{current}]")


VIDEO_CODECS = {"h264": "H.264", "hevc": "H.265 (HEVC)", "prores4444": "ProRes 4444 with transparency (.mov)",
                "prores422hq": "ProRes 422 HQ intermediate (.mov)"}


def _hevc_video_args(preset: dict) -> list[str]:
    return ["-c:v", "libx265", "-preset", preset["preset"], "-crf", str(preset["crf"]),
            "-x265-params", "log-level=error:pools=4", "-pix_fmt", "yuv420p", "-tag:v", "hvc1"]


def _hardware_video_args(encoder: str) -> list[str]:
    from hardware import ENCODER_ARGS
    if encoder not in ENCODER_ARGS:
        raise MediaError(f"Unsupported hardware encoder: {encoder}")
    return list(ENCODER_ARGS[encoder])


def _encoder_fits(encoder: str | None, video_codec: str, width: int | None = None, height: int | None = None) -> bool:
    """Whether the hardware ``encoder`` writes the export's ``video_codec`` (Phase E wave 1: Fast export). An H.264
    export takes any name that is not another codec's (an unknown one is then refused, as before); an H.265 export
    only an hevc_ encoder; ProRes and the intermediate never use one. A picture smaller than the encoder takes
    (hardware.fits: h264_nvenc needs 145 x 49) is encoded in software."""
    if not encoder:
        return False
    if width is not None and height is not None:
        import hardware
        if not hardware.fits(encoder, width, height):
            return False
    if video_codec == "h264":
        return not str(encoder).startswith(("hevc_", "av1_"))
    return video_codec == "hevc" and str(encoder).startswith("hevc_")


def _apply_ducking(project, sounds, sound_tracks, graph):
    """Sidechain-compress ducked tracks (music) by their key track (dialogue).

    Returns the final mix inputs. Without ducking the list is unchanged, so
    the graph text is identical to before this feature.
    """
    ducked = {t.id: t for t in project.tracks if getattr(t, "duck_ratio", 0) and getattr(t, "duck_under", "")}
    by_track = {}
    for label in sounds:
        if label in sound_tracks:
            by_track.setdefault(sound_tracks[label], []).append(label)
    plans = {tid: t for tid, t in ducked.items() if by_track.get(tid) and by_track.get(t.duck_under)}
    if not plans:
        return sounds
    keys = {}
    for tid, t in plans.items():
        keys.setdefault(t.duck_under, []).append(tid)
    final = [label for label in sounds
             if sound_tracks.get(label) not in plans and sound_tracks.get(label) not in keys]
    for key_id, targets in keys.items():
        key_sounds = by_track[key_id]
        outputs = [f"[duckkey_{key_id}_out]"] + [f"[duckkey_{key_id}_{n}]" for n in range(len(targets))]
        graph.append("".join(key_sounds) + f"amix=inputs={len(key_sounds)}:duration=longest:dropout_transition=0:normalize=0,"
                     f"asplit={len(outputs)}" + "".join(outputs))
        final.append(outputs[0])
        for n, tid in enumerate(targets):
            music = by_track[tid]
            # Half a second of padding: sidechaincompress can drop its final partial
            # block at EOF depending on scheduling (measured: the last ~37 ms of the
            # music vanished in some runs). The padding is cut by the final mix length.
            graph.append("".join(music) + f"amix=inputs={len(music)}:duration=longest:dropout_transition=0:normalize=0,"
                         f"apad=pad_dur=0.5[duckin_{tid}]")
            # The key is padded with silence: sidechaincompress stops when its key
            # ends, which silenced the music after the last line of dialogue.
            graph.append(f"[duckkey_{key_id}_{n}]apad[duckpad_{tid}]")
            graph.append(f"[duckin_{tid}][duckpad_{tid}]sidechaincompress=threshold=0.02:"
                         f"ratio={plans[tid].duck_ratio:g}:attack=20:release=400:makeup=1[ducked_{tid}]")
            final.append(f"[ducked_{tid}]")
    return final


def _volume_key_filter(keys, offset_ms: int) -> str:
    """Piecewise-linear gain in dB between clip volume keys (held before the
    first and after the last), evaluated per audio frame on clip-local time."""
    points = [((time_ms - offset_ms) / 1000, float(gain)) for time_ms, gain in keys]
    expression = _literal(points[-1][1])
    for (t0, g0), (t1, g1) in reversed(list(zip(points, points[1:]))):
        segment = f"{_literal(g0)}+({_literal(g1 - g0)})*(t-{_literal(t0)})/{_literal(t1 - t0)}"
        expression = f"if(lt(t,{_literal(t1)}),{segment},{expression})"
    expression = f"if(lt(t,{_literal(points[0][0])}),{_literal(points[0][1])},{expression})"
    return f"volume='pow(10,({expression})/20)':eval=frame"


def _sound_track_id(label: str, sound_tracks) -> str:
    """The track behind a mix input label, including the ducking outputs."""
    if label in sound_tracks:
        return sound_tracks[label]
    name = label.strip("[]")
    if name.startswith("ducked_"):
        return name[len("ducked_"):]
    if name.startswith("duckkey_") and name.endswith("_out"):
        return name[len("duckkey_"):-len("_out")]
    return ""


def _apply_buses(project, sounds, sound_tracks, graph):
    """Sum the tracks routed to each audio bus, apply the bus fader / pan / mute,
    and feed the master mix one input per bus. Without buses the list is
    unchanged, so the graph text is identical to before this feature."""
    buses = getattr(project, "audio_buses", None) or {}
    if not buses:
        return sounds
    members = {}
    for label in sounds:
        track_id = _sound_track_id(label, sound_tracks)
        bus = ""
        if track_id:
            try:
                bus = project.track(track_id).bus
            except ValueError:
                bus = ""
        if bus in buses:
            members.setdefault(bus, []).append(label)
    if not members:
        return sounds
    routed = {label for labels in members.values() for label in labels}
    final = [label for label in sounds if label not in routed]
    for number, (name, labels) in enumerate(item for item in buses.items() if item[0] in members):
        inputs = members[name]
        settings = {**{"gain_db": 0.0, "pan": 0.0, "muted": False}, **buses[name]}
        if settings["muted"]:
            graph.extend(f"{label}anullsink" for label in inputs)
            continue
        chain = []
        if settings["gain_db"]:
            chain.append(f"volume={float(settings['gain_db']):+.4f}dB")
        if settings["pan"]:
            pan = float(settings["pan"])
            left, right = min(1.0, 1.0 - pan), min(1.0, 1.0 + pan)
            chain.append(f"pan=stereo|c0={left:.4f}*c0|c1={right:.4f}*c1")
        graph.append("".join(inputs) + f"amix=inputs={len(inputs)}:duration=longest:dropout_transition=0:normalize=0,"
                     + ",".join(chain or ["anull"]) + f"[bus{number}]")
        final.append(f"[bus{number}]")
    return final


def _audible(project, track) -> bool:
    """Mute always silences; when any track is soloed only soloed tracks sound."""
    if track.muted:
        return False
    soloed = [t for t in project.tracks if getattr(t, "solo", False)]
    return not soloed or getattr(track, "solo", False)


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Render cancelled. No completed export was replaced.")


def _remove_temporary(path: Path) -> None:
    """Remove a temporary render file, or a temporary image-sequence folder."""
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


CRASH_CODES = (3221225477, -1073741819, 139, -11)  # An access violation (Windows) / a segmentation fault.


class FFmpegCrashed(MediaError):
    """FFmpeg itself crashed (an access violation), not a refusal of the media or the command."""


def _run_render(command, duration_ms, error_path, cancel_event, progress, *, interactive=False, held=False,
                feed=None):
    """_run_render_once, run again once when FFmpeg itself crashed (FFmpegCrashed): FFmpeg 9.0.2's arnndn (RNNoise,
    in the Talk / Recitation / Bayan voice chains) crashes now and then with an access violation - measured 20 Nov
    2026: 3 of 50 runs of the same chain on the owner's IMG_7232, never the same run twice - and one crash lost a
    whole export. A render fed through standard input (``feed``) cannot be sent again and is not repeated."""
    try:
        return _run_render_once(command, duration_ms, error_path, cancel_event, progress, interactive=interactive,
                                held=held, feed=feed)
    except FFmpegCrashed:
        if feed is not None:
            raise
        logging.getLogger("cutroom").warning("FFmpeg crashed during a render; it runs once more.")
        return _run_render_once(command, duration_ms, error_path, cancel_event, progress, interactive=interactive,
                                held=held, feed=feed)


def _run_render_once(command, duration_ms, error_path, cancel_event, progress, *, interactive=False, held=False,
                     feed=None):
    """Serialize heavy FFmpeg jobs (playback prep, ranges, export) off the UI.

    ``interactive`` single paused frames do NOT queue behind that lock: a
    paused frame waiting for a multi-second prep/export left the monitor stale
    for the whole job (measured: no update at all during preparation). The
    paused path already allows only one worker at a time (LivePreview), so at
    most one short extra FFmpeg process runs concurrently with a heavy job.
    ``held``: the caller holds the heavy-render lock already (export parts side by side).
    ``feed`` (motion_overlay.OverlayFeed): writes the motion overlays' frames into FFmpeg's standard input.
    """
    _check_cancel(cancel_event)
    extra = {"feed": feed} if feed is not None else {}
    background = not getattr(_FOREGROUND, "on", False)  # An export the owner waits for: normal priority.
    if held:
        return _run_render_locked(command, duration_ms, error_path, cancel_event, progress, background=background,
                                  **extra)
    if interactive:
        return _run_render_locked(command, duration_ms, error_path, cancel_event, progress, **extra)
    while not _HEAVY_RENDER_LOCK.acquire(timeout=.05):
        _check_cancel(cancel_event)
    try:
        _check_cancel(cancel_event)
        return _run_render_locked(command, duration_ms, error_path, cancel_event, progress, background=background,
                                  **extra)
    finally:
        _HEAVY_RENDER_LOCK.release()


def _run_render_locked(
    command: list[str],
    duration_ms: int,
    error_path: Path,
    cancel_event: threading.Event | None,
    progress: Callable[[int], None] | None,
    background: bool = False,
    feed=None,
) -> None:
    """Run one FFmpeg render with its progress and cancel. ``feed``: the motion overlays' frames go into its
    standard input (motion_overlay.OverlayFeed); a failed feed fails the render (FFmpeg would finish without
    the overlay), a cancel stops both."""
    options = _process_options()
    if background and BACKGROUND_LOW_PRIORITY and os.name == "nt":
        # Yield CPU to the UI and interactive paused frames under contention.
        options["creationflags"] |= subprocess.BELOW_NORMAL_PRIORITY_CLASS
    process: subprocess.Popen | None = None
    reader: threading.Thread | None = None
    messages: queue.Queue[str | None] = queue.Queue()
    last_progress = -1
    with error_path.open("wb") as error_file:
        try:
            process = proc_guard.popen(
                command,
                stdin=subprocess.PIPE if feed is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=error_file,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **options,
            )

            def collect_progress() -> None:
                try:
                    assert process is not None and process.stdout is not None
                    for line in process.stdout:
                        messages.put(line.strip())
                finally:
                    messages.put(None)

            reader = threading.Thread(target=collect_progress, name="cutroom-ffmpeg-progress", daemon=True)
            reader.start()
            if feed is not None:
                feed.start(process.stdin.buffer)  # The raw bytes under the text wrapper.
            finished_output = False
            while not finished_output:
                _check_cancel(cancel_event)
                if feed is not None and feed.error:
                    raise MediaError(feed.error)
                try:
                    line = messages.get(timeout=0.1)
                except queue.Empty:
                    continue
                if line is None:
                    finished_output = True
                elif line.startswith("out_time_us="):
                    elapsed_us = _number(line.partition("=")[2])
                    percentage = min(99, max(0, int(elapsed_us / (duration_ms * 10))))
                    if progress is not None and percentage != last_progress:
                        progress(percentage)
                        last_progress = percentage
            while True:
                # The output is closed; wait for the exit itself. (Polling the queue here used to add up to 100 ms
                # to every render, paused frames included, when FFmpeg exited a moment after closing its output.)
                try:
                    returncode = process.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    _check_cancel(cancel_event)
            _check_cancel(cancel_event)
            if feed is not None:
                feed.stop()
                if feed.error:  # Said before FFmpeg's own complaint about its closed input.
                    raise MediaError(feed.error)
            if returncode:
                error_file.flush()
                with error_path.open("rb") as log:
                    log.seek(max(0, error_path.stat().st_size - 4000))
                    detail = log.read().decode("utf-8", errors="replace").strip()
                error = FFmpegCrashed if returncode in CRASH_CODES else MediaError
                raise error(
                    "FFmpeg could not finish the render. Check that the media is "
                    "readable and the destination has free space, then retry.\n" + detail
                )
        except OSError as error:
            raise MediaError(f"Could not run the local render: {error}") from error
        finally:
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
                if feed is not None:
                    feed.stop()  # FFmpeg is gone: the drawing processes stop at their next frame.
                if reader is not None:
                    reader.join(timeout=3)
                if process.stdout is not None:
                    process.stdout.close()


def sequence_frame_stamp(project: Project, position_ms: int) -> Fraction:
    """Exact sample; UI display rounding must not decide layer boundaries."""
    if type(position_ms) is not int or position_ms < 0:
        raise MediaError("The preview position must be a nonnegative millisecond value.")
    rate = project.frame_rate
    last_frame = max(0, math.ceil(project.duration_ms * rate / 1000) - 1)
    index = min(last_frame, max(0, round(position_ms * rate / 1000)))
    return index * 1000 / rate


def sequence_frame_time(project: Project, position_ms: int) -> int:
    """Rounded display position; render/cache use sequence_frame_stamp instead."""
    return round(sequence_frame_stamp(project, position_ms))


def _child_window(source, clip, project, first: int, stop: int) -> tuple[int, int]:
    """The frames of a nested composition that the parent's frame window [first, stop) can show, on the child's
    own clock (in_ms + the parent time past the clip's start), one frame wider each side for the parent's
    frame-rate conversion."""
    from composition_data import checked_project
    child_rate = checked_project(source.graphic.composition).frame_rate
    period = 1000 / project.frame_rate
    start_ms = clip.in_ms + max(0, first * period - clip.start_ms)
    stop_ms = clip.in_ms + max(0, (stop - 1) * period - clip.start_ms)
    return max(0, math.floor(start_ms * child_rate / 1000) - 1), math.floor(stop_ms * child_rate / 1000) + 2


def visual_frame_snapshot(project: Project, position_ms: int, *, optimize_seek=False):
    """The paused renderer's sampling contract, also used by cache identity.

    Sampling uses sequence_frame_stamp(), never its rounded display value.
    Original clip-local CFR phase and effect clocks are retained; selection is
    after CFR/effects. Optional verified source-tick seeking restores the exact
    original input clock before that shared evaluation. Unknown metadata uses
    original-In decoding, not a guess about VFR frames.
    """
    position = sequence_frame_stamp(project, position_ms)
    frame_duration = 1000 / project.frame_rate
    if project.motion_blur_samples > 1 or any(c.is_group or c.parent_id or project.source(c.source_id).is_composition for c in project.clips):
        snapshot = deepcopy(project)
        snapshot.auto_edit_plan = None
        snapshot.clips = [c for c in snapshot.clips if snapshot.track(c.track_id).kind == "Video"]
        used = {c.source_id for c in snapshot.clips}
        snapshot.sources = [s for s in snapshot.sources if s.id in used]
        index = int(position/frame_duration)
        return snapshot, position, frame_duration, FrameSelection(
            global_window=(index, index+1), duration_ms=project.duration_ms)
    # Copy only active visual data, not the entire bin/audio/history/provenance.
    # The caller already owns an immutable editor snapshot during this call.
    snapshot = Project(id=project.id, name=project.name, width=project.width,
                       height=project.height, fps=project.fps, tracks=deepcopy(project.tracks))
    tracks = {track.id: track for track in project.tracks}
    sources = {source.id: source for source in project.sources}
    preroll = {}
    for original in project.clips:
        track = tracks[original.track_id]
        source = sources[original.source_id]
        if (track.kind != "Video" or track.hidden or not source.has_video or not getattr(original, "enabled", True)
                or not original.start_ms <= position < original.end_ms):
            continue
        selected = deepcopy(original)
        local_index = math.floor((position-original.start_ms)/frame_duration)
        delta = local_index * frame_duration
        if delta >= original.duration_ms:
            continue
        selected.start_ms = 0
        if source.media_type == "Graphic" and source.graphic is not None and source.graphic.kind == "adjustment":
            # An adjustment has no stream of its own: its effects run on the
            # composite, whose clock reads 0 at the selected frame here.
            selected.effect_offset_ms += round(delta)
        rate = getattr(original, "speed", 1.0)  # Timeline ms -> source ms for sped clips.
        if rate == 1.0:  # Keep the exact Fraction arithmetic of the verified path.
            seek_args = (delta, original.duration_ms-delta, frame_duration)
        else:
            seek_args = (delta*Fraction(rate).limit_denominator(10000), (original.duration_ms-delta)*Fraction(rate).limit_denominator(10000),
                         frame_duration*Fraction(rate).limit_denominator(10000))
        seek_ms, seek_ticks = (_safe_seek(source, *seek_args)
                               if optimize_seek else (0, 0))
        selected.in_ms += seek_ms
        preroll[selected.id] = (local_index, seek_ms, seek_ticks)
        snapshot.clips.append(selected)
    used_sources = {clip.source_id for clip in snapshot.clips}
    snapshot.sources = [deepcopy(source) for source in project.sources if source.id in used_sources]
    return snapshot, position, frame_duration, preroll


def render_frame(
    project: Project,
    position_ms: int,
    output_path: str | Path,
    *,
    height: int | None = None,
    bypass_effects: bool = False,
    cancel_event: threading.Event | None = None,
    overwrite: bool = False,
    transparent: bool = False,
) -> Path:
    """Render only the requested paused timeline frame to a PNG.

    ``transparent`` renders on a transparent base into an RGBA PNG (areas with
    no layer stay transparent); the default stays opaque RGB as before.

    Active picture layers retain the playback graph's CFR and effect clocks.
    Verified input-tick seeking is a transport optimization; unknown inputs
    decode from original In. The saved source map is retained, while
    audio and unrelated timeline ranges are excluded from this short request.
    It uses the same composition/effect graph as MP4 preview and export; it
    never prepares or decodes the complete playback sequence.
    """
    _check_cancel(cancel_event)
    ffmpeg, _ffprobe = discover_tools()
    try:
        project.validate()
    except (ValueError, TypeError, AttributeError) as error:
        raise MediaError(f"The timeline is not valid for preview: {error}") from error
    canonical, _position, frame_duration, _selection = visual_frame_snapshot(project, position_ms)
    from composition_data import iter_sources
    for source in iter_sources(canonical):
        if source.media_type != "Graphic" and not Path(source.path).is_file():
            raise MediaError(f"Media is missing or unavailable: {source.path}. Relink it, then retry.")
        _ensure_timebase(source, cancel_event)
    snapshot, _position, frame_duration, preroll = visual_frame_snapshot(project, position_ms, optimize_seek=True)
    try:
        destination = Path(output_path).resolve()
        if destination.suffix.lower() != ".png":
            raise MediaError("Choose a .png destination for a paused preview frame.")
        if not destination.parent.is_dir():
            raise MediaError("The preview cache folder does not exist.")
        if destination.exists() and not overwrite:
            raise MediaError("The preview frame destination already exists.")
        for source in iter_sources(project):
            if source.media_type != "Graphic" and _same_path(destination, Path(source.path)):
                raise MediaError("A preview cannot replace source media.")
        used_sources = {clip.source_id for clip in snapshot.clips}
        for source_id in used_sources:
            source = snapshot.source(source_id)
            if source.media_type != "Graphic" and not Path(source.path).is_file():
                raise MediaError(f"Media is missing or unavailable: {source.path}. Relink it, then retry.")
        render_width, render_height = _dimensions(snapshot, height)
        temporary_paths: list[Path] = []
        try:
            for suffix in (".png", ".filters", ".log"):
                descriptor, name = tempfile.mkstemp(
                    prefix=f".{destination.stem}.cutroom-frame-", suffix=suffix, dir=destination.parent,
                )
                os.close(descriptor)
                temporary_paths.append(Path(name))
            temporary_output, filter_path, error_path = temporary_paths
            generated_paths = {}
            if any(s.is_composition for s in snapshot.sources):
                from composition_rendering import rasterize
                generated_paths = rasterize(snapshot, destination.parent, temporary_paths, cancel_event)
            raster_jobs = []
            for source_id in used_sources:
                source = snapshot.source(source_id)
                if any(s.is_composition for s in snapshot.sources):
                    continue
                if source.media_type != "Graphic":
                    continue
                if source.graphic.kind in ("null", "adjustment"):
                    continue
                if isinstance(preroll, FrameSelection) and snapshot.motion_blur_samples == 1 and not any(
                        c.source_id == source_id and _visible_picture(snapshot, c,
                            (max(0, preroll.global_window[0]-1), preroll.global_window[1])
                            if snapshot.motion_blur_samples > 1 else preroll.global_window) for c in snapshot.clips):
                    continue
                from composition_rendering import raster_items
                # One paused frame of an animated graphic: just that picture, at the clip's own
                # time (In + the selected local frame). Several clips of it at different times,
                # or the whole-window selection (groups / motion blur), take the sequence.
                users = [c for c in snapshot.clips if c.source_id == source_id and not c.is_group]
                time_ms = None
                if not isinstance(preroll, FrameSelection) and len(users) == 1 and users[0].id in preroll:
                    time_ms = users[0].in_ms + preroll[users[0].id][0] * 1000 / snapshot.frame_rate
                raster_jobs.extend(raster_items(source.id, source, snapshot.width, snapshot.height,
                                                fps=snapshot.fps, time_ms=time_ms,
                                                draw=(render_width, render_height) if RASTERS_AT_RENDER_SIZE else None))
            if raster_jobs:
                from composition_rendering import render_rasters
                try:
                    generated_paths.update(render_rasters(raster_jobs, destination.parent, temporary_paths, cancel_event))
                except (ValueError, KeyError) as error:
                    raise MediaError(f"The editable graphic could not be rendered: {error}") from error
            # Step 8 (instant paused frames): seeked clips come from the persistent decoders (frame_server.py) and
            # the graph runs in this process (frame_graph.py); either falls back to FFmpeg's command line.
            decoded = {}
            window_seeks, window_offsets = {}, {}
            if not isinstance(preroll, FrameSelection):
                import frame_server
                decoded = frame_server.prepare(snapshot, preroll, cancel_event)
            elif WINDOW_SEEKS:
                # The window path (compositions, groups): the inputs seek to the frame and the stills are placed
                # at it, as a render part's do, instead of decoding from every clip's In point.
                window_seeks, window_offsets = _window_seeks(snapshot, preroll.global_window[0], cancel_event)
            placeholders = {clip_id: ["-f", "cutroom-decoded", "-i", f"decoded:{clip_id}"] for clip_id in decoded}
            input_arguments, graph = _build_graph(
                snapshot, render_width, render_height, source_paths=generated_paths,
                bypass_effects=bypass_effects, include_audio=False, duration_ms=frame_duration,
                frame_selection=preroll,
                early_selection=True, transparent_background=transparent, decoded_inputs=placeholders,
                clip_seeks=window_seeks, clip_offsets=window_offsets,
            )
            if not _paused_frame_in_process(input_arguments, graph, decoded, transparent, temporary_output,
                                            cancel_event):
                if decoded:  # FFmpeg's command line reads the decoded frames from small raw-video files.
                    import frame_server
                    try:
                        for clip_id, placeholder in placeholders.items():
                            at = next(i for i in range(len(input_arguments))
                                      if input_arguments[i:i + len(placeholder)] == placeholder)
                            input_arguments[at:at + len(placeholder)] = frame_server.cli_arguments(
                                decoded[clip_id], destination.parent, temporary_paths)
                    except frame_server.Ineligible:  # FFmpeg decodes the files itself, as before step 8.
                        input_arguments, graph = _build_graph(
                            snapshot, render_width, render_height, source_paths=generated_paths,
                            bypass_effects=bypass_effects, include_audio=False, duration_ms=frame_duration,
                            frame_selection=preroll, early_selection=True, transparent_background=transparent,
                            clip_seeks=window_seeks, clip_offsets=window_offsets)
                filter_path.write_text(graph, encoding="utf-8")
                command = [
                    ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-filter_complex_threads", str(RENDER_FILTER_THREADS), *input_arguments,
                    "-/filter_complex", str(filter_path), "-map", "[video]", "-an",
                    "-frames:v", "1", "-c:v", "png", "-threads", "1", "-pix_fmt", "rgba" if transparent else "rgb24",
                    "-progress", "pipe:1", "-stats_period", "0.1", "-nostats",
                    str(temporary_output),
                ]
                _run_render(command, frame_duration, error_path, cancel_event, None, interactive=True)
            _check_cancel(cancel_event)
            if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
                raise MediaError("No preview frame was produced. Check that the selected media can be read.")
            with temporary_output.open("r+b") as output_file:
                os.fsync(output_file.fileno())
            if overwrite:
                os.replace(temporary_output, destination)
            elif os.name == "nt":
                os.rename(temporary_output, destination)
            else:
                os.link(temporary_output, destination)
                temporary_output.unlink()
            return destination
        finally:
            for temporary_path in temporary_paths:
                _remove_temporary(temporary_path)
    except MediaError:
        raise
    except OSError as error:
        raise MediaError(f"Could not write the paused preview frame: {error}") from error


def _paused_frame_in_process(arguments: list[str], graph: str, decoded: dict, transparent: bool, destination: Path,
                             cancel_event) -> bool:
    """Run a paused frame's graph in this process (frame_graph.py) and write it to ``destination`` as a PNG.
    False when the graph or an input needs FFmpeg's command line (nothing is written then)."""
    import frame_graph
    if not frame_graph.ENABLED:
        return False
    try:
        import av  # noqa: F401 - PyAV runs the graph
    except ImportError:
        return False
    try:
        sources = {}
        for index, (_options, path) in enumerate(frame_graph.command_inputs(arguments)):
            if path.startswith("decoded:"):
                item = decoded[path.split(":", 1)[1]]
                sources[index] = frame_graph.Source(item.frames, item.time_base, item.frame_rate, item.aspect,
                                                    item.origin, item.lock)
        frame = frame_graph.run(arguments, graph, sources, pix_fmt="rgba" if transparent else "rgb24",
                                cancel_event=cancel_event)
    except frame_graph.Unsupported as reason:
        frame_graph.STATS["ffmpeg"] += 1
        logging.getLogger("cutroom.frame_graph").debug("Paused frame by FFmpeg's command line: %s", reason)
        return False
    import numpy
    from PySide6.QtGui import QImage
    pixels = numpy.ascontiguousarray(frame.to_ndarray())  # Rows of some widths are padded (not contiguous).
    height, width = pixels.shape[:2]
    image = QImage(pixels.data, width, height, pixels.strides[0],
                   QImage.Format.Format_RGBA8888 if transparent else QImage.Format.Format_RGB888)
    if not image.save(str(destination), "PNG", 80):
        raise MediaError("The paused preview frame could not be written.")
    frame_graph.STATS["in_process"] += 1
    return True


def _motion_overlays(project, picture: bool, frame_window, render_size):
    """Export's motion overlays (motion_overlay.py; docs/OVERLAY.md 6.2): (the ExportOverlay of this run or None,
    the piped clip ids, the project the graph builds from - those clips disabled, its length kept -, the project
    the composition rasters read - without them -, the media ids that need no raster)."""
    if not picture or not any(source.media_type == "Graphic" and source.graphic is not None
                              and source.graphic.kind == "motion_overlay" for source in project.sources):
        return None, set(), project, project, set()
    from copy import copy
    import motion_overlay
    window = frame_window if frame_window is not None else (
        0, math.ceil(project.duration_ms * project.frame_rate / 1000))
    try:
        motion, piped = motion_overlay.export_overlay(project, window, render_size)
    except (ValueError, OSError) as error:
        raise MediaError(f"The motion overlay could not be prepared: {error}") from error
    if not piped:
        return None, set(), project, project, set()
    graph_project = motion_overlay.without_piped(project, piped)
    raster_project = copy(project)
    raster_project.clips = [clip for clip in project.clips if clip.id not in piped]
    kept = {clip.source_id for clip in raster_project.clips}
    piped_sources = {clip.source_id for clip in project.clips if clip.id in piped} - kept
    return motion, piped, graph_project, raster_project, piped_sources


def _motion_parts(project, piped, render_size):
    """For export parts: window -> that part's ExportOverlay (or None), drawn by ``workers`` processes."""
    def for_window(window, workers=None):
        import motion_overlay
        clips = [clip for clip in project.clips if clip.id in piped and not project.track(clip.track_id).hidden]
        if not clips:
            return None
        overlay = motion_overlay.ExportOverlays(project, clips, window, render_size, workers=workers)
        return None if overlay.empty else overlay
    return for_window


def render_project(project: Project, output_path: str | Path, *, fast: bool = False, **options) -> Path:
    """Render a fixed project snapshot to a file (see _render_project for every option).

    ``fast`` builds the graph with the live-playback stand-ins (fast_effects.py) instead of the exact per-pixel
    formulas: measured 10.5 times faster for a 1080p talk with Basic Color (SPEED_REPORT.md), within the tolerances
    the stand-ins' tests hold. Export Media uses it by default; "Reference quality" and every engine caller that
    does not ask keep the exact path.

    Large H.264 / H.265 videos are decoded by the NVIDIA card when this PC's decode test passed (the same frames,
    _hardware_decodable); a render that fails with it is rendered once more with the processor's decoder.

    ``foreground``: an export the owner waits for (Export Media): its FFmpeg runs at normal priority, not below
    normal like previews and preparation (BACKGROUND_LOW_PRIORITY)."""
    foreground = bool(options.pop("foreground", False))

    def once(**extra):
        previous = getattr(_FOREGROUND, "on", False)
        _FOREGROUND.on = foreground or previous
        try:
            if fast:
                with fast_effects():
                    return _render_project(project, output_path, **options, **extra)
            return _render_project(project, output_path, **options, **extra)
        finally:
            _FOREGROUND.on = previous

    def run(**extra):
        # FFmpeg out of memory (other programs took the PC's memory meanwhile, or the estimate was short): once
        # more with one part at a time and parts of half the memory budget (_LOW_MEMORY).
        try:
            return once(**extra)
        except RenderCancelled:
            raise
        except MediaError as error:
            if "Cannot allocate memory" not in str(error) or getattr(_LOW_MEMORY, "on", False):
                raise
            import logging
            logging.getLogger("cutroom").warning("The render ran out of memory; once more, one part at a time: %s",
                                                 str(error)[-300:])
            _LOW_MEMORY.on = True
            try:
                return once(**extra)
            finally:
                _LOW_MEMORY.on = False
    if not HARDWARE_DECODE or not options.get("picture", True) or not _card_decode_wanted(
            project, options.get("cancel_event")):
        return run()
    used: list = []
    try:
        return run(hardware_decode=used)
    except RenderCancelled:
        raise
    except MediaError as error:
        if not used:
            raise
        import logging
        logging.getLogger("cutroom").warning("The render failed with the graphics card's decoder; once more with "
                                             "the processor's: %s", error)
        return run()


def _render_project(
    project: Project,
    output_path: str | Path,
    *,
    height: int | None = None,
    cancel_event: threading.Event | None = None,
    progress: Callable[[int], None] | None = None,
    overwrite: bool = False,
    bypass_effects: bool = False,
    quality: str = "High",
    width: int | None = None,
    frame_window: tuple[int, int] | None = None,
    intermediate: bool = False,
    video_encoder: str | None = None,
    video_codec: str = "h264",
    picture: bool = True,
    sound: bool = True,
    audio_codec: str | None = None,
    loudness_target: float | None = None,
    true_peak_db: float = LOUDNESS_TRUE_PEAK_DB,
    loudness_report: dict | None = None,
    video_args_override: list[str] | None = None,
    audio_args_override: list[str] | None = None,
    hardware_decode: list | None = None,
) -> Path:
    """Render a fixed project snapshot to H.264 (or H.265)/AAC MP4, offline.

    ``hardware_decode`` (a list, render_project): the picture graphs may decode large videos on the NVIDIA card;
    the list receives True when one did (render_project then retries a failed render without it).

    ``picture`` / ``sound`` select the streams written (range previews keep
    picture-only segments and render the range's sound once).
    ``audio_codec`` (a SOUND_EXPORTS key, with ``picture=False``) writes a
    sound-only file in that format (.mp3 / .m4a / .wav / .flac).
    ``loudness_target`` (LUFS; plan v2 section 6.3 row 6) brings the finished
    file's sound to that loudness in two loudnorm passes after the render, the
    peaks at most ``true_peak_db`` (export_loudness_pass; the picture is copied
    untouched); ``loudness_report`` (a dict) receives its before / after report.

    ``video_encoder`` (optional) names an operation-verified hardware encoder
    from hardware.ENCODER_ARGS; it is used only when it writes the export's
    codec (an h264_ one for H.264, an hevc_ one for H.265; _encoder_fits) and
    comes ahead of the software arguments; None keeps software exactly.
    ``video_codec="hevc"`` uses software libx265 at the preset's CRF number
    (equal or higher quality than x264 at the same CRF), tagged hvc1 for
    Windows/Apple players.
    ``video_args_override`` / ``audio_args_override`` (the Upload master,
    export_defaults.upload_master_args) replace the H.264 / H.265 video and
    the AAC audio arguments; the frame rate, Rec.709 tags, 48 kHz stereo and
    +faststart are added as for every MP4. Not used for ProRes, sound-only
    formats or the intermediate.

    Lower ``height`` is for disposable preview caches only. Final exports use
    project dimensions. All writes are temporary until FFmpeg succeeds. By
    default, even a destination created during encoding will not be overwritten.
    Cancellation/error removes temporary files and preserves existing outputs.
    """
    _check_cancel(cancel_event)
    if not isinstance(quality, str) or quality not in EXPORT_PRESETS:
        raise MediaError("Choose High, Standard, or Small File export quality.")
    if not picture and not sound:
        raise MediaError("A render needs its picture, its sound or both.")
    if audio_codec is not None:
        if audio_codec not in SOUND_EXPORTS:
            raise MediaError(f"Unsupported sound format: {audio_codec}")
        if picture or not sound or intermediate:
            raise MediaError("A sound format exports the sound only.")
    preset = EXPORT_PRESETS[quality]
    ffmpeg, _ffprobe = discover_tools()
    try:
        project.validate()
    except (ValueError, TypeError, AttributeError) as error:
        raise MediaError(f"The timeline is not valid for rendering: {error}") from error
    if not project.clips or project.duration_ms <= 0:
        raise MediaError("Add a clip to the timeline before previewing or exporting.")
    if video_codec not in VIDEO_CODECS:
        raise MediaError(f"Unsupported video codec: {video_codec}")
    render_duration = project.duration_ms
    if frame_window is not None:
        first, stop = frame_window
        if (type(first) is not int or type(stop) is not int or not 0 <= first < stop
                <= math.ceil(project.duration_ms*project.frame_rate/1000)):
            raise MediaError("Choose a nonempty range inside the timeline.")
        render_duration = (stop-first)*1000/project.frame_rate
    try:
        destination = Path(output_path).resolve()
        alpha = video_codec == "prores4444" and not intermediate
        quicktime = video_codec in ("prores4444", "prores422hq") and not intermediate
        output_suffix = (SOUND_EXPORTS[audio_codec]["suffix"] if audio_codec else
                         ".nut" if intermediate else ".mov" if quicktime else ".mp4")
        # FFmpeg reorders MP4 / MOV / M4A for instant playback; other containers have no such step.
        faststart = output_suffix in (".mp4", ".mov", ".m4a")
        if destination.suffix.lower() != output_suffix:
            if audio_codec:
                raise MediaError(f"Choose a {output_suffix} destination for this sound export.")
            raise MediaError(f"Choose an {'.mov' if quicktime else '.mp4'} destination for this export.")
        if not destination.parent.is_dir():
            raise MediaError("The export folder does not exist. Choose an existing folder.")
        if destination.exists() and not overwrite:
            raise MediaError("The destination already exists. Choose another name or confirm replacement.")
        from composition_data import iter_sources
        for source in iter_sources(project):
            if source.media_type != "Graphic" and _same_path(destination, Path(source.path)):
                raise MediaError("An export cannot replace source media. Choose a different destination.")
        used_sources = {clip.source_id for clip in project.clips}
        for source in iter_sources(project):
            if source.media_type != "Graphic" and not Path(source.path).is_file():
                raise MediaError(f"Media is missing or unavailable: {source.path}. Relink it, then retry.")
        for source_id in used_sources:
            source = project.source(source_id)
            if source.media_type != "Graphic" and not Path(source.path).is_file():
                raise MediaError(f"Media is missing or unavailable: {source.path}. Relink it, then retry.")
        if width is None:
            render_width, render_height = _dimensions(project, height)
        else:
            if type(width) is not int or width < 16 or width > 7680 or width % 2:
                raise MediaError("Output width must be an even number between 16 and 7680 pixels.")
            render_width = width
            render_height = height if height is not None else max(16, round(project.height * width / project.width / 2) * 2)
            if type(render_height) is not int or not 16 <= render_height <= 7680 or render_height % 2:
                raise MediaError("Output height must be an even number between 16 and 7680 pixels.")
        # One frame plus audio buffers needs headroom, while the estimate also
        # catches a nearly-full drive before allocating the temporary output.
        minimum_free = max(16 * 1024 * 1024, math.ceil(render_duration) * 128)
        if shutil.disk_usage(destination.parent).free < minimum_free:
            raise MediaError("The export drive is low on free space. Free space or choose another drive.")
        temporary_paths: list[Path] = []
        motion = None
        try:
            for suffix in (output_suffix, ".filters", ".log"):
                descriptor, name = tempfile.mkstemp(
                    prefix=f".{destination.stem}.cutroom-", suffix=suffix, dir=destination.parent
                )
                os.close(descriptor)
                temporary_paths.append(Path(name))
            temporary_output, filter_path, error_path = temporary_paths
            # Motion overlays (motion_overlay.py; docs/OVERLAY.md 6.2): ONE plan piped into this FFmpeg run at the
            # overlay track's place; those clips are neither rastered nor drawn by the graph's own inputs.
            motion, piped, graph_project, raster_project, piped_sources = _motion_overlays(
                project, picture, frame_window, (render_width, render_height))
            generated_paths = {}
            if picture and any(s.is_composition for s in project.sources):
                from composition_rendering import rasterize
                generated_paths = rasterize(raster_project, destination.parent, temporary_paths, cancel_event,
                                            crop=CROPPED_RASTERS)
            raster_jobs = []
            for source_id in used_sources if picture else ():
                source = project.source(source_id)
                if any(s.is_composition for s in project.sources):
                    continue
                if source_id in piped_sources:
                    continue
                if source.media_type != "Graphic":
                    continue
                if source.graphic.kind in ("null", "adjustment"):
                    continue
                if (frame_window is not None or any(c.is_group for c in project.clips)) and not any(
                        c.source_id == source_id and _visible_picture(project, c, frame_window) for c in project.clips):
                    continue
                from composition_rendering import raster_items
                raster_jobs.extend(raster_items(source.id, source, project.width, project.height, fps=project.fps,
                                                draw=(render_width, render_height) if RASTERS_AT_RENDER_SIZE else None))
            if raster_jobs:
                from composition_rendering import render_rasters
                try:
                    # Exports' still rasters keep only the box they draw in (padded back to the canvas in the graph:
                    # the same pixels), their sequences the faster writer (composition_rendering.render_rasters).
                    generated_paths.update(render_rasters(raster_jobs, destination.parent, temporary_paths,
                                                          cancel_event, crop=CROPPED_RASTERS))
                except (ValueError, KeyError) as error:
                    raise MediaError(f"The editable graphic could not be rendered: {error}") from error
            # A windowed render (range segment, In / Out export) seeks its inputs to the window
            # instead of decoding every clip from its In point (measured: a 2 s segment at
            # minute 5 of a talk took 21 s before, the decode of five minutes).
            seeks, offsets = (_window_seeks(project, frame_window[0], cancel_event)
                              if frame_window is not None and picture else ({}, {}))
            input_arguments, filter_graph = _build_graph(
                graph_project, render_width, render_height, source_paths=generated_paths,
                bypass_effects=bypass_effects,
                render_window=frame_window, include_video=picture, include_audio=sound,
                early_selection=False, transparent_background=alpha, clip_seeks=seeks, clip_offsets=offsets,
                **({"motion_overlay": motion.hook} if motion is not None else {}),
                hardware_decode=hardware_decode is not None and picture,
            )
            if hardware_decode is not None and "-hwaccel" in input_arguments:
                hardware_decode.append(True)
            mp4 = not intermediate and not quicktime and audio_codec is None  # H.264 / H.265 with AAC.
            video_args = (
                ["-c:v", "ffv1", "-level", "3", "-g", "1", "-threads", "2", "-pix_fmt", "yuv420p"] if intermediate else
                # Empty areas stay transparent (alpha) for titles/lower thirds used in other editors.
                ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-vendor", "apl0"] if alpha else
                # Visually lossless 10-bit 4:2:2 intermediate for grading / other editors.
                ["-c:v", "prores_ks", "-profile:v", "3", "-pix_fmt", "yuv422p10le", "-vendor", "apl0"] if quicktime else
                list(video_args_override) if video_args_override is not None else
                _hardware_video_args(video_encoder) if _encoder_fits(video_encoder, video_codec, render_width,
                                                                      render_height) else
                _hevc_video_args(preset) if video_codec == "hevc" else
                ["-c:v", "libx264", "-preset", preset["preset"], "-crf", str(preset["crf"]),
                 "-threads", str(encoder_threads(render_width, render_height)), "-pix_fmt", "yuv420p"])
            audio_args = (list(SOUND_EXPORTS[audio_codec]["args"]) if audio_codec else
                          ["-c:a", "pcm_f32le"] if intermediate else ["-c:a", "pcm_s16le"] if quicktime else
                          list(audio_args_override) if audio_args_override is not None and mp4 else
                          ["-c:a", "aac", "-b:a", preset["audio_bitrate"]])
            picture_args = [*video_args, "-r", str(project.fps), "-fps_mode", "cfr",
                            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
            sound_args = [*audio_args, "-ar", "48000", "-ac", "2"]
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-filter_complex_threads", str(BACKGROUND_FILTER_THREADS),
                *input_arguments,
                "-/filter_complex", str(filter_path),
                *(["-map", "[video]"] if picture else ["-vn"]),
                *(["-map", "[audio]"] if sound else ["-an"]),
                "-map_metadata", "-1",
                *(picture_args if picture else []),
                *(sound_args if sound else []),
                *(["-movflags", "+faststart"] if faststart else []),
                *([] if frame_window is not None else ["-t", _seconds(render_duration)]),
                "-progress", "pipe:1", "-stats_period", "0.25", "-nostats",
                str(temporary_output),
            ]
            if progress is not None:
                progress(0)
            whole_memory = sum(_input_memory(project, clip, project.source(clip.source_id), render_width, render_height)
                               for clip in project.clips if not clip.is_group
                               and _visible_picture(project, clip, frame_window)) if picture else 0
            # A longer picture export runs as parts side by side when this PC can (part_workers): one FFmpeg runs
            # its filters mostly on one thread. The same frames (parts join frame-exact); short ones stay one run.
            frames = (frame_window[1] - frame_window[0] if frame_window is not None
                      else math.ceil(project.duration_ms * project.frame_rate / 1000))
            side_by_side = (PARALLEL_EXPORTS and picture and not intermediate and not alpha and mp4
                            and frames >= PARALLEL_MIN_FRAMES and part_workers(frames) > 1)
            if command_length(command) > MAX_COMMAND_CHARS or whole_memory > _part_memory_budget() or side_by_side:
                _render_in_parts(
                    graph_project, render_width, render_height,
                    frame_window if frame_window is not None else (0, math.ceil(project.duration_ms*project.frame_rate/1000)),
                    ffmpeg=ffmpeg, destination=destination, temporary_output=temporary_output, filter_path=filter_path,
                    error_path=error_path, temporary_paths=temporary_paths, generated_paths=generated_paths,
                    bypass_effects=bypass_effects, alpha=alpha, intermediate=intermediate, video_args=video_args,
                    audio_args=audio_args, frame_window=frame_window, render_duration=render_duration,
                    cancel_event=cancel_event, progress=progress, picture=picture, sound=sound,
                    faststart=faststart, hardware_decode=hardware_decode,
                    **({"motion": _motion_parts(project, piped, (render_width, render_height))} if piped else {}))
            else:
                filter_path.write_text(filter_graph, encoding="utf-8")
                _run_render(command, render_duration, error_path, cancel_event, progress,
                            **({"feed": motion.feed(cancel_event)} if motion is not None else {}))
            _check_cancel(cancel_event)
            if not temporary_output.is_file() or temporary_output.stat().st_size == 0:
                raise MediaError("FFmpeg did not produce a usable export. Check the media and retry.")
            if loudness_target is not None and sound and not intermediate:
                export_loudness_pass(temporary_output, target=loudness_target, true_peak=true_peak_db,
                                     audio_args=audio_args, video_args=video_args, faststart=faststart,
                                     duration_ms=render_duration, error_path=error_path,
                                     temporary_paths=temporary_paths, cancel_event=cancel_event, progress=progress,
                                     report=loudness_report if loudness_report is not None else {})
            # Windows FlushFileBuffers (used by fsync) requires a write handle.
            with temporary_output.open("r+b") as output_file:
                os.fsync(output_file.fileno())
            if overwrite:
                os.replace(temporary_output, destination)
            elif os.name == "nt":
                # Windows rename refuses to replace an existing target and
                # also works on drives without hard-link support (exFAT).
                os.rename(temporary_output, destination)
            else:
                # An atomic no-clobber commit: a file created by another app
                # during rendering is protected as well as existing exports.
                os.link(temporary_output, destination)
                temporary_output.unlink()
            if progress is not None:
                progress(100)
            return destination
        finally:
            if motion is not None and hasattr(motion, "close"):
                motion.close()  # The overlay streams' named pipes of a run that did not use them (parts did).
            for temporary_path in temporary_paths:
                _remove_temporary(temporary_path)
    except MediaError:
        raise
    except OSError as error:
        raise MediaError(f"Could not write the export. Check the destination and retry: {error}") from error

PART_WORKERS = 3  # Export parts rendered side by side at most (each FFmpeg runs its filters mostly on one thread).
PART_SPLIT_MIN_FRAMES = 240  # From this length, parts are also cut shorter (about two per worker) to run together.
PARALLEL_EXPORTS = True  # MP4 exports of PARALLEL_MIN_FRAMES or more run in parts side by side even when one fits.
PARALLEL_MIN_FRAMES = 300
FREE_MEMORY_KEPT = 2 * 1024**3  # Memory left to the other programs when parts run side by side (part_workers).


def part_workers(count: int) -> int:
    """How many export parts run side by side: one FFmpeg's filter graph runs mostly on one thread (the motion
    title of 14 Nov 2026 kept 1.2 of 12 threads busy), so parts of a long export run together - one per 4
    logical CPUs and per 8 GB of memory, at most PART_WORKERS; one on a small PC. The same commands and files
    as one after another, so the same pictures. Only as many as the memory still free holds a part's budget
    (PART_MEMORY_BYTES) each: the proof run of 20 Nov 2026 failed with three parts of 2.5-3.7 GB side by side
    while other programs held most of the PC's memory. One in a render run again after running out of memory."""
    if count <= 1 or getattr(_LOW_MEMORY, "on", False):
        return 1
    by_cpu = (os.cpu_count() or 1) // 4
    by_memory = physical_memory_bytes() // (8 * 1024**3)
    free = available_memory_bytes()
    by_free = PART_WORKERS if free is None else (free - FREE_MEMORY_KEPT) // PART_MEMORY_BYTES
    return max(1, min(PART_WORKERS, count, by_cpu, by_memory, by_free))


BALANCED_PARTS = True  # Tests turn it off to cut parts by length only (as before).
PART_COSTS = {"composition": 4.0, "graphic": 0.5, "moving video": 1.0}  # Extra work of a frame, a plain frame = 1.


def _frame_costs(project, first: int, stop: int) -> list[float]:
    """A rough cost of each frame in [first, stop) for cutting export parts: 1 for a plain frame, more for each
    composition (a motion title card), graphic and video with a keyed Transform shown on it (PART_COSTS)."""
    costs = [1.0] * (stop - first)
    rate = float(project.frame_rate)
    for clip in project.clips:
        if clip.is_group or not getattr(clip, "enabled", True):
            continue
        source, track = project.source(clip.source_id), project.track(clip.track_id)
        if track.kind != "Video" or getattr(track, "hidden", False):
            continue
        if source.is_composition:
            extra = PART_COSTS["composition"]
        elif source.media_type == "Graphic":
            extra = PART_COSTS["graphic"]
        elif any(effect.enabled and effect.kind == "transform" and any(effect.keyframes.values())
                 for effect in clip.effects):
            extra = PART_COSTS["moving video"]
        else:
            continue
        for frame in range(max(first, math.floor(clip.start_ms * rate / 1000)),
                           min(stop, math.ceil(clip.end_ms * rate / 1000))):
            costs[frame - first] += extra
    return costs


def _balanced_windows(project, windows, grain: int, count: int) -> list[tuple[int, int]]:
    """``windows`` (each fits one command) cut into parts of about equal cost (_frame_costs), about ``count``
    parts in all; every cut on the window's grain, so parts join frame-exact as before."""
    first, stop = windows[0][0], windows[-1][1]
    costs = _frame_costs(project, first, stop)
    target = sum(costs) / max(1, count)
    result = []
    for a, b in windows:
        cut, spent = a, 0.0
        for start in range(a, b, grain):
            end = min(b, start + grain)
            spent += sum(costs[start - first:end - first])
            if spent >= target and end < b:
                result.append((cut, end))
                cut, spent = end, 0.0
        result.append((cut, b))
    return result


def _run_parts_side_by_side(jobs, workers: int, cancel_event, progress, total: int) -> None:
    """Run the parts' FFmpeg commands ``workers`` at a time under the one heavy-render lock. A failed part stops
    the others and its error is raised; a cancel stops them all."""
    from concurrent.futures import ThreadPoolExecutor
    stop = threading.Event()
    shares = [0] * len(jobs)
    guard = threading.Lock()

    def follow(number, frames):
        def update(value):
            with guard:
                shares[number] = frames * min(100, value)
                if progress is not None:
                    progress(sum(shares) // max(1, total))
        return update

    foreground = getattr(_FOREGROUND, "on", False)  # The pool's threads take the export's priority.

    def work(number, job):
        command, duration_ms, errors, frames = job[:4]
        feed = job[4] if len(job) > 4 else None  # A part's motion overlay frames (motion_overlay.OverlayFeed).
        if stop.is_set():
            raise RenderCancelled("Operation cancelled.")
        _FOREGROUND.on = foreground
        try:
            _run_render(command, duration_ms, errors, stop, follow(number, frames), held=True, feed=feed)
        finally:
            _FOREGROUND.on = False

    while not _HEAVY_RENDER_LOCK.acquire(timeout=.05):
        _check_cancel(cancel_event)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(work, number, job) for number, job in enumerate(jobs)]
            failure = None
            while not all(future.done() for future in futures):
                if cancel_event is not None and cancel_event.is_set():
                    stop.set()
                for future in futures:
                    if future.done() and future.exception() is not None and failure is None:
                        failure = future.exception()
                        stop.set()
                time.sleep(0.05)
            for future in futures:
                error = future.exception()
                if error is not None and not isinstance(error, RenderCancelled):
                    raise error
            if failure is not None:
                raise failure
    finally:
        _HEAVY_RENDER_LOCK.release()
    _check_cancel(cancel_event)


def _render_in_parts(project, render_width, render_height, window, *, ffmpeg, destination, temporary_output,
                     filter_path, error_path, temporary_paths, generated_paths, bypass_effects, alpha, intermediate,
                     video_args, audio_args, frame_window, render_duration, cancel_event, progress,
                     picture=True, sound=True, faststart=True, motion=None, hardware_decode=None) -> None:
    """Export a sequence whose single FFmpeg command would exceed MAX_COMMAND_CHARS.

    ``motion`` (_motion_parts): each picture part's motion overlays, piped into that part's FFmpeg.

    The sound is rendered once from the ordinary graph with merged inputs (one per
    media file), the picture in consecutive frame windows that each fit, with the
    final codec settings. The parts are then joined without re-encoding and the
    sound encoded once, into ``temporary_output`` exactly as the direct render
    would have written it. Window lengths are multiples of _window_grain, so
    every part lasts a whole number of microseconds and the concat clock never
    rounds: the joined picture is frame-exact.
    """
    first, stop = window
    fps = str(project.fps)
    suffix = temporary_output.suffix

    def part_file(kind: str, extension: str) -> Path:
        descriptor, name = tempfile.mkstemp(prefix=f".{destination.stem}.cutroom-{kind}-", suffix=extension,
                                            dir=destination.parent)
        os.close(descriptor)
        path = Path(name)
        temporary_paths.append(path)
        return path

    def report(base: int, span: int):
        if progress is None:
            return None
        return lambda value: progress(min(99, base + span * min(99, value) // 100))

    # Sound: the whole window in one pass (identical samples to the direct render). A
    # sound-only render is just this pass, written straight to the output with its codec.
    sound_path = None
    if sound:
        sound_path = temporary_output if not picture else part_file("sound", ".nut")
        inputs, graph = _build_graph(project, render_width, render_height, source_paths=generated_paths,
                                     bypass_effects=bypass_effects, include_video=False, render_window=frame_window,
                                     merged_audio=True)
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                   "-filter_complex_threads", str(BACKGROUND_FILTER_THREADS), *inputs,
                   "-/filter_complex", str(filter_path), "-map", "[audio]", "-vn", "-map_metadata", "-1",
                   *(["-c:a", "pcm_f32le"] if picture else audio_args), "-ar", "48000", "-ac", "2",
                   *(["-movflags", "+faststart"] if faststart and not picture else []),
                   *([] if frame_window is not None else ["-t", _seconds(render_duration)]),
                   "-progress", "pipe:1", "-stats_period", "0.25", "-nostats", str(sound_path)]
        if command_length(command) > MAX_COMMAND_CHARS:
            raise MediaError("This sequence plays sound from more different files than one render can open. "
                             "Export it in parts (Timeline In / Out) or nest some tracks in a composition.")
        filter_path.write_text(graph, encoding="utf-8")
        _run_render(command, render_duration, error_path, cancel_event, report(0, 5) if picture else progress)
        _check_cancel(cancel_event)
        if not picture:
            return

    def picture_graph(window, spans=None, seeks=None, offsets=None, overlay=None):
        built = _build_graph(project, render_width, render_height, source_paths=generated_paths,
                             bypass_effects=bypass_effects, include_audio=False, render_window=window,
                             early_selection=False, transparent_background=alpha, input_spans=spans,
                             clip_seeks=seeks, clip_offsets=offsets,
                             **({"motion_overlay": overlay.hook} if overlay is not None else {}),
                             hardware_decode=hardware_decode is not None)
        if hardware_decode is not None and "-hwaccel" in built[0]:
            hardware_decode.append(True)
        return built

    def video_command(inputs, part: Path, filters: Path = filter_path):
        return [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-filter_complex_threads", str(BACKGROUND_FILTER_THREADS), *inputs,
                "-/filter_complex", str(filters), "-map", "[video]", "-an", "-map_metadata", "-1",
                *video_args, "-r", fps, "-fps_mode", "cfr",
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
                "-progress", "pipe:1", "-stats_period", "0.25", "-nostats", str(part)]

    probe = destination.parent / f".{destination.stem}.cutroom-part-{'x' * 8}{suffix}"  # As long as a real part name.
    spans: dict = {}
    picture_graph(None, spans)
    if spans:
        fits = _window_fit(project, spans, command_length(video_command([], probe)), MAX_COMMAND_CHARS,
                           render_size=(render_width, render_height))
    else:  # No attribution (motion blur builds elsewhere): price every candidate with a real build.
        fits = lambda a, b: command_length(video_command(picture_graph((a, b))[0], probe)) <= MAX_COMMAND_CHARS
    windows = _fitted_windows(first, stop, _window_grain(project), fits, rate=project.frame_rate)
    total = stop - first
    done = 0
    manifest_lines = ["ffconcat version 1.0"]
    workers = part_workers(max(len(windows), stop - first))
    if workers > 1 and stop - first >= PART_SPLIT_MIN_FRAMES:
        # Side by side: about two parts per worker, so one busy stretch of the timeline does not keep one part
        # running long after the others (a shorter window always fits when the longer one did).
        grain = _window_grain(project)
        if BALANCED_PARTS:
            # Cut where the work is, not by length: title cards cost several times a plain frame (EXPORTFAST,
            # 15 Nov 2026: the last second of the family clip held two cards and ran alone long after the rest).
            windows = _balanced_windows(project, windows, grain, 2 * workers)
        else:
            length = max(grain, -(-math.ceil((stop - first) / (2 * workers)) // grain) * grain)
            windows = [(start, min(b, start + length)) for a, b in windows for start in range(a, b, length)]
        workers = part_workers(len(windows))
    jobs, parts = [], []
    for a, b in windows:
        _check_cancel(cancel_event)
        part = part_file("part", suffix)
        parts.append(part)
        seeks, offsets = _window_seeks(project, a, cancel_event)
        # This part's motion overlays (drawn by its share of the cores when parts run side by side).
        overlay = motion((a, b), workers=None if workers == 1 else max(1, (os.cpu_count() or 2) // 2 // workers)
                         ) if motion is not None else None
        inputs, graph = picture_graph((a, b), seeks=seeks, offsets=offsets, overlay=overlay)
        feed = {"feed": overlay.feed(cancel_event)} if overlay is not None else {}
        # Parts that run side by side each need their own graph file and report.
        filters, errors = ((filter_path, error_path) if workers == 1 else
                           (part_file("filters", ".filters"), part_file("log", ".log")))
        command = video_command(inputs, part, filters)
        # Priced before seeks were added (-noaccurate_seek lengthens a few inputs); the budget
        # keeps 2 767 characters below Windows' limit for exactly that.
        if command_length(command) > 32_000:
            raise MediaError("The export part command is longer than planned. Report this sequence; "
                             "export it in parts (Timeline In / Out) meanwhile.")
        if workers == 1:
            filters.write_text(graph, encoding="utf-8")
            _run_render(command, (b - a) * 1000 / project.frame_rate, errors, cancel_event,
                        report(5 + 90 * done // total, 90 * (b - a) // total), **feed)
            _check_cancel(cancel_event)
        else:
            filters.write_text(graph, encoding="utf-8")
            jobs.append((command, (b - a) * 1000 / project.frame_rate, errors, b - a, *feed.values()))
        done += b - a
    if jobs:
        if BALANCED_PARTS:
            # The costliest parts start first, so no costly part starts last and runs alone.
            costs = _frame_costs(project, first, stop)
            weight = {id(job): sum(costs[a - first:b - first]) for job, (a, b) in zip(jobs, windows)}
            jobs = sorted(jobs, key=lambda job: -weight[id(job)])
        _run_parts_side_by_side(jobs, workers, cancel_event, report(5, 90), total)
    for part_path, (a, b) in zip(parts, windows):
        if not part_path.is_file() or part_path.stat().st_size == 0:
            raise MediaError("FFmpeg did not produce a usable export part. Check the media and retry.")
        manifest_lines.append("file '" + part_path.resolve().as_posix().replace("'", "'\\''") + "'")
        if b < stop:
            micro = (b - a) * 1_000_000 * project.frame_rate.denominator // project.frame_rate.numerator
            manifest_lines.append(f"duration {micro // 1_000_000}.{micro % 1_000_000:06d}")
    manifest = part_file("parts", ".ffconcat")
    manifest.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               "-f", "concat", "-safe", "0", "-i", str(manifest), *(["-i", str(sound_path)] if sound else []),
               "-map", "0:v:0", *(["-map", "1:a:0"] if sound else ["-an"]), "-map_metadata", "-1", "-c:v", "copy",
               *(["-tag:v", "hvc1"] if "hvc1" in video_args else []),
               *([*audio_args, "-ar", "48000", "-ac", "2"] if sound else []),
               *(["-movflags", "+faststart"] if faststart else []),
               "-progress", "pipe:1", "-stats_period", "0.25", "-nostats", str(temporary_output)]
    _run_render(command, render_duration, error_path, cancel_event, report(95, 4))


# ----------------------------------------------------------------------------- loudness: measuring, the export pass
# Plan version 2, section 6.3 rows 6 and 8 (B3c). analyze_loudness reads FFmpeg's EBU R128 meter as a stream with
# progress and a cancel, so a two-hour mix measures (the old 120 s limit failed it); export_loudness_pass brings a
# finished export to a loudness target in two loudnorm passes with a before / after report.
LOUDNESS_STALL_S = 300.0          # A measurement that prints nothing for this long is stopped (no other time limit).
LOUDNESS_PEAK_MARGIN_DB = 0.5     # The export's peaks stay this far under the true-peak limit (AAC adds a little).
LOUDNESS_SILENT_LUFS = -70.0      # At or below this the export is silent: nothing to bring to a target.
LOUDNESS_MAX_GAIN_DB = 30.0       # The most the pass turns the sound up or down (as the export audit's repair).
LOUDNESS_TARGETS = (-36.0, -6.0)  # The targets Export Media takes (LUFS).


def _run_measurement(command: list[str], cancel_event, progress, duration_ms, *, stall_s: float = LOUDNESS_STALL_S):
    """Run a measuring FFmpeg command (``-progress pipe:1`` on stdout, the report on stderr) as a stream:
    ``progress(percent)`` follows out_time against ``duration_ms`` (when known), a cancel kills it at once, and the
    only time limit is a stall of ``stall_s`` seconds with nothing printed. Returns (return code, stderr text)."""
    _check_cancel(cancel_event)
    lines: queue.Queue = queue.Queue()
    process = proc_guard.popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace", bufsize=1, **_process_options())

    def drain(stream, tag):
        try:
            for line in stream:
                lines.put((tag, line.rstrip("\r\n")))
        finally:
            lines.put((tag, None))
    readers = [threading.Thread(target=drain, args=(process.stdout, "out"), daemon=True),
               threading.Thread(target=drain, args=(process.stderr, "err"), daemon=True)]
    for reader in readers:
        reader.start()
    report: list[str] = []
    open_streams, last_line, last_percent = 2, time.monotonic(), -1
    try:
        while open_streams:
            if cancel_event is not None and cancel_event.is_set():
                raise RenderCancelled("Operation cancelled.")
            if time.monotonic() - last_line > stall_s:
                raise MediaError("The loudness measurement stopped making progress and was stopped. Check that "
                                 "the file is readable, then try again.")
            try:
                tag, line = lines.get(timeout=0.1)
            except queue.Empty:
                continue
            last_line = time.monotonic()
            if line is None:
                open_streams -= 1
            elif tag == "err":
                report.append(line)
                if len(report) > 4000:
                    del report[:2000]
            elif line.startswith("out_time_us=") and progress is not None and duration_ms:
                percent = min(99, max(0, int(_number(line.partition("=")[2]) / (duration_ms * 10))))
                if percent != last_percent:
                    progress(percent)
                    last_percent = percent
        while True:
            try:
                returncode = process.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if cancel_event is not None and cancel_event.is_set():
                    raise RenderCancelled("Operation cancelled.") from None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)
        for reader in readers:
            reader.join(timeout=3)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
    return returncode, "\n".join(report)


def media_duration_ms(path: str | Path) -> int | None:
    """The container's length in ms through ffprobe (None when it cannot be read): the measurement's progress."""
    _ffmpeg, ffprobe = discover_tools()
    try:
        done = proc_guard.run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of",
                               "default=nw=1:nk=1", str(path)], capture_output=True, text=True, timeout=60,
                              **_process_options())
    except (OSError, subprocess.SubprocessError):
        return None
    seconds = _number(done.stdout.strip(), -1.0) if done.returncode == 0 else -1.0
    return int(round(seconds * 1000)) if seconds > 0 else None


def analyze_loudness(path: str | Path, cancel_event=None, progress=None, duration_ms: int | None = None
                     ) -> dict[str, float | str]:
    """Measure broadcast loudness (EBU R128) of an existing media file.

    Returns integrated LUFS, loudness range, threshold and the true peak (``peak_dbfs``, oversampled). The
    analysis uses the same FFmpeg install as rendering; a project render or an exported file can be analyzed, and
    sources therefore keep a single audio pipeline. The meter is read as a stream: ``progress(percent)`` follows
    it (the file's length from ffprobe when ``duration_ms`` is not given), a cancel stops it, and there is no fixed
    time limit - a two-hour mix measures; only a measurement that prints nothing for LOUDNESS_STALL_S seconds is
    stopped (plan v2 section 6.3 row 8).
    """
    if cancel_event is not None and cancel_event.is_set():
        raise RenderCancelled("Operation cancelled.")
    ffmpeg, _ffprobe = discover_tools()
    if progress is not None and duration_ms is None:
        duration_ms = media_duration_ms(path)
    # A WAV is named as one: FFmpeg 9 took an exact 5 kHz sine in a WAV for an MPEG-TS stream (found in step 16).
    wav = ["-f", "wav"] if str(path).lower().endswith(".wav") else []
    arguments = [
        ffmpeg, "-hide_banner", "-nostdin", "-nostats",
        *wav, "-i", str(path), "-map", "0:a:0",
        "-af", "ebur128=peak=true:framelog=quiet", "-f", "null",
        "-progress", "pipe:1", "-stats_period", "0.5", "-",
    ]
    returncode, text = _run_measurement(arguments, cancel_event, progress, duration_ms)
    if returncode:
        message = text.strip()
        if "does not contain any stream" in message or "matches no streams" in message:
            raise ValueError("This media has no audio stream to analyze.")
        raise MediaError(f"Loudness analysis failed: {message[-400:]}")
    summary = text[text.rfind("Summary:"):] if "Summary:" in text else ""
    if not summary:
        raise MediaError("FFmpeg did not report a loudness summary.")

    def captured(label: str, value: str) -> float:
        match = re.search(rf"{label}:\s*(-?\d+(?:\.\d+)?|-inf)\s*{value}", summary)
        if not match:
            raise MediaError(f"Loudness summary is missing '{label}'.")
        return -999.0 if match.group(1) == "-inf" else float(match.group(1))

    if progress is not None:
        progress(100)
    return {
        "integrated_lufs": captured("I", "LUFS"),
        "threshold_lufs": captured("Threshold", "LUFS"),
        "loudness_range_lu": captured("LRA", "LU"),
        "peak_dbfs": captured("Peak", "dBFS"),
        "unit": "EBU R128",
    }


def loudness_measure(path: str | Path, *, cancel_event=None, progress=None, duration_ms: int | None = None
                     ) -> dict[str, float]:
    """The measurement both loudness passes use (pass 1 and the check after pass 2): {"integrated_lufs",
    "true_peak_dbtp", "loudness_range_lu", "threshold_lufs"} from FFmpeg's EBU R128 meter (analyze_loudness, the
    meter the export audit and Analyze Audio Levels read). loudnorm's own first pass is not used: on a short file
    it read 2 LU low (-26.8 for a -24.8 LUFS file of 4 s, 13 November 2026), so the export missed its target."""
    measured = analyze_loudness(path, cancel_event, progress=progress, duration_ms=duration_ms)
    return {"integrated_lufs": float(measured["integrated_lufs"]), "true_peak_dbtp": float(measured["peak_dbfs"]),
            "loudness_range_lu": max(0.0, float(measured["loudness_range_lu"])),
            "threshold_lufs": float(measured["threshold_lufs"])}


def loudness_pass_filter(measured: dict, target: float, true_peak: float = LOUDNESS_TRUE_PEAK_DB
                         ) -> tuple[str, str, float]:
    """Pass 2 of the export's loudness pass, from pass 1's measurement (loudness_measure's dict): (the FFmpeg audio
    filter, the way, the gain in dB). The way is "linear" - loudnorm in linear mode with the measured values, which
    is one exact gain - when that gain keeps the true peak under the limit less LOUDNESS_PEAK_MARGIN_DB, the range
    is above nought and the threshold above -70 (loudnorm's own conditions for its linear mode) and the gain is
    within LOUDNESS_MAX_GAIN_DB; else "limited": the same gain (clamped) with a limiter on the peaks only when they
    would pass the limit. Never loudnorm's dynamic mode, which pumps on speech."""
    gain = target - float(measured["integrated_lufs"])
    ceiling = true_peak - LOUDNESS_PEAK_MARGIN_DB
    peak, lra = float(measured["true_peak_dbtp"]), float(measured.get("loudness_range_lu", 0.0))
    threshold = float(measured.get("threshold_lufs", -70.0))
    if (abs(gain) <= LOUDNESS_MAX_GAIN_DB and peak + gain <= ceiling and lra > 0 and threshold > -70.0):
        chain = (f"loudnorm=I={target:g}:TP={ceiling:g}:LRA={min(50.0, max(1.0, math.ceil(lra))):g}"
                 f":measured_I={measured['integrated_lufs']:.2f}:measured_TP={peak:.2f}:measured_LRA={lra:.2f}"
                 f":measured_thresh={threshold:.2f}:linear=true")
        return chain, "linear", gain
    gain = max(-LOUDNESS_MAX_GAIN_DB, min(LOUDNESS_MAX_GAIN_DB, gain))
    chain = f"volume={gain:.2f}dB"
    if peak + gain > ceiling:
        chain += f",alimiter=limit={max(0.0625, min(1.0, 10 ** (ceiling / 20))):.4f}:level=false:latency=true"
    return chain, "limited", gain


def _say(progress, text: str) -> None:
    """Words for the job's status line; a caller whose progress takes only a percentage is left alone."""
    if progress is None:
        return
    try:
        progress(text)
    except TypeError:
        pass


def export_loudness_pass(output: Path, *, target: float, true_peak: float = LOUDNESS_TRUE_PEAK_DB, audio_args,
                         video_args=(), faststart: bool = False, duration_ms: int, error_path: Path,
                         temporary_paths: list, cancel_event=None, progress=None, report: dict) -> dict:
    """The export's loudness target (plan v2 section 6.3 row 6) applied to the rendered file ``output`` in place,
    in two loudnorm passes: pass 1 measures the sound (loudness_measure), pass 2 brings it to ``target`` LUFS with
    the peaks at most ``true_peak`` dBTP (loudness_pass_filter: linear, or limited on the peaks), the picture copied
    untouched and the sound encoded again as the export encodes it (``audio_args``); then the result is measured
    again. ``report`` receives "target_lufs", "true_peak_dbtp", "way" ("linear" / "limited" / "silent"), "gain_db",
    "before" and "after" (each {"integrated_lufs", "loudness_range_lu", "true_peak_dbtp", "threshold_lufs"}). A
    silent export is left as it is. The export audit reads this report and finds nothing to repair."""
    if not isinstance(target, (int, float)) or isinstance(target, bool) or not math.isfinite(target) \
            or not LOUDNESS_TARGETS[0] <= target <= LOUDNESS_TARGETS[1]:
        raise MediaError(f"The loudness target is between {LOUDNESS_TARGETS[0]:g} and {LOUDNESS_TARGETS[1]:g} LUFS.")
    ffmpeg, _ffprobe = discover_tools()
    output = Path(output)
    report.update({"target_lufs": float(target), "true_peak_dbtp": float(true_peak), "way": "none", "gain_db": 0.0,
                   "before": None, "after": None})
    _say(progress, "Loudness pass 1 of 2: measuring the sound...")
    before = loudness_measure(output, cancel_event=cancel_event, duration_ms=duration_ms)
    report["before"] = before
    if before["integrated_lufs"] <= LOUDNESS_SILENT_LUFS:
        report.update(way="silent", after=dict(before))
        return report
    chain, way, gain = loudness_pass_filter(before, target, true_peak)
    _say(progress, "Loudness pass 2 of 2: bringing the sound to the target...")
    descriptor, name = tempfile.mkstemp(prefix=f".{output.stem}.cutroom-loudness-", suffix=output.suffix,
                                        dir=output.parent)
    os.close(descriptor)
    corrected = Path(name)
    temporary_paths.append(corrected)
    wav = ["-f", "wav"] if output.suffix.lower() == ".wav" else []
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *wav, "-i", str(output),
               "-map", "0:v?", "-map", "0:a:0", "-map_metadata", "-1", "-c:v", "copy",
               *(["-tag:v", "hvc1"] if "hvc1" in list(video_args) else []),
               "-af", chain, *audio_args, "-ar", "48000", "-ac", "2",
               *(["-movflags", "+faststart"] if faststart else []),
               "-progress", "pipe:1", "-stats_period", "0.25", "-nostats", str(corrected)]
    _run_render(command, duration_ms, error_path, cancel_event, None)
    _check_cancel(cancel_event)
    if not corrected.is_file() or corrected.stat().st_size == 0:
        raise MediaError("The loudness pass did not produce a usable file. Check the media and retry.")
    os.replace(corrected, output)
    _say(progress, "Loudness pass: measuring the result...")
    after = loudness_measure(output, cancel_event=cancel_event, duration_ms=duration_ms)
    report.update(way=way, gain_db=round(gain, 2), after=after)
    return report
