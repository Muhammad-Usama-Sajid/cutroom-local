"""Fast motion overlays (the owner's requests 102-103, research R1 of 15 November 2026): glowing icons, shapes, titles
and light sprites drawn ON TOP of the real video, fast enough for a 1-2 minute video with heavy motion graphics.

The picture is drawn by ThorVG (MIT; a vector and Lottie engine in C++) through thorvg-python (LGPL-2.1, a ctypes
binding; its wheel carries thorvg-1.dll). R1 measured 41 frames a second for a typical 1080 x 1920 overlay with six
processes of one thread each, where Cutroom's own path took about 0.4 s a frame. docs/OVERLAY.md has the details.

An overlay PLAN is plain data (a dict that JSON can hold):

    {"width": 1080, "height": 1920, "fps": 30, "duration_ms": 90000, "layers": [layer, ...]}

Each layer has a ``kind`` and a time (``start_ms``, ``duration_ms``); layers later in the list are drawn on top.
  lottie   ``file`` (a Lottie .json), ``slots`` (the file's colour / number / text slots changed: {"slot": "#FFD23C"}),
           ``size`` [w, h] (default: the file's own), ``loop`` (default true), ``speed`` (default 1), ``offset_ms``,
           ``recolor`` {"#000000": "#FFFFFF"}: fill and stroke colours changed (a black line icon in any colour).
  shape    ``shape`` "rect" (``width``, ``height``, ``radius``), "ellipse" (``width``, ``height``) or "path"
           (``path``: [["M", x, y], ["L", x, y], ["C", x1, y1, x2, y2, x, y], ["Z"]]); ``fill``, ``stroke``.
  text     ``text`` in any script (Urdu and Arabic run right to left), ``font`` (a family or a font file),
           ``font_size`` (pixels), ``direction`` "auto" / "rtl" / "ltr", ``max_width``, ``align``, ``fill``,
           ``stroke``. Qt (HarfBuzz inside) shapes it ONCE into outlines, which ThorVG fills on every frame.
  sprite   ``file`` (a PNG or JPEG), ``size``; ``blend`` "screen" makes a light-on-black sprite add light;
           ``radius`` rounds its corners and ``cover`` crops it to fill ``size`` (a photo card; text has ``bold``).
  svg      ``file`` (an .svg icon, drawn as vectors by ThorVG), ``size``, ``color`` (replaces the icon's
           "currentColor", as the line icons of the motion asset library use it).
  movie    ``file`` (a short video: .webm / .mov with transparency, or .mp4 on black), ``size``, ``key`` "alpha"
           (its own transparency) or "black" (black becomes see-through, light adds like a screen blend),
           ``loop`` (default true), ``speed``, ``offset_ms``: falling paper, petals, light (section at the end).
Every layer may have:
  ``transform``  {"x", "y", "scale", "rotation", "opacity", "draw"}: a number, or keyframes [{"t": ms from the
                 layer's start, "v": value, "ease": "linear" | "hold" | "ease_in_out" | "cubic" | a preset of
                 easing.py such as "Enter", "Back Out"}]. x / y: where the layer's anchor goes on the canvas
                 (default: the anchor's own place). "draw" (0..1) draws a shape or text on along its outline.
  ``anchor``     [x, y] in the layer's own units (default: the middle of the layer).
  ``glow``       {"color": "#FFD23C", "radius": 12, "strength": 0.8}: a coloured shadow at zero distance.
  ``blend``      "normal", or "screen" (sprites only).
  ``blur``       a soft blur of the whole layer (sigma in pixels, 0-100).
  ``window``     [from_ms, to_ms]: the layer shows only inside this stretch of the PLAN's time (a timeline clip
                 that was trimmed cuts its layers off at its edges).
  ``skip_ms``    the layer's first milliseconds are cut off: at ``start_ms`` it is that far into its own time
                 (a clip trimmed at its start, placed early on the timeline).
Colours are "#RGB", "#RRGGBB" or "#RRGGBBAA"; a fill may also be a gradient:
  {"type": "linear", "x1", "y1", "x2", "y2", "stops": [[0, "#FFF"], [1, "#000"]]} or
  {"type": "radial", "cx", "cy", "r", "stops": [...]} (in the layer's own units).

Entry points:
  validate_plan(plan)        the plan checked and filled in (OverlayPlanError in plain words otherwise)
  compile_plan(plan)         + text shaped into outlines, sprites read: what the drawing processes get
  render_frame(plan, ms)     one RGBA frame (H x W x 4, straight alpha) for a paused preview, in this process
  stream_frames(plan, sink)  every frame in order to ``sink(index, memoryview)``, drawn by N processes
  render_over_video(plan, video, output)   the overlay put over a video by FFmpeg, encoded (NVENC when tested)

The drawing processes each draw frame ranges (``chunk`` frames, round robin) into their own ring of shared-memory
slots; this process takes the frames in order and hands them on, so memory stays bounded (``memory_mb``) whatever
the length. Cancel, a time limit and progress are checked while waiting.

Every ThorVG call goes through the small ``_Tvg`` class below: if the thorvg-python binding goes stale, only that
class needs rewriting over thorvg-1.dll's C API (tvg_*) with ctypes - not built now (docs/OVERLAY.md).
"""

from __future__ import annotations

import logging
import copy
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import traceback

import numpy as np

import easing

PLAN_VERSION = 1
KINDS = ("lottie", "shape", "text", "sprite", "svg", "movie")
SHAPES = ("rect", "ellipse", "path")
BLENDS = ("normal", "screen")
DIRECTIONS = ("auto", "rtl", "ltr")
ALIGNS = ("left", "center", "right")
CAPS = ("butt", "round", "square")
JOINS = ("miter", "round", "bevel")
INTERPOLATIONS = ("linear", "hold", "ease_in_out", "cubic")
PROPERTIES = {"x": None, "y": None, "scale": 1.0, "rotation": 0.0, "opacity": 1.0, "draw": 1.0}
LOTTIE_SUFFIXES = (".json",)
SPRITE_SUFFIXES = (".png", ".jpg", ".jpeg")
SVG_SUFFIXES = (".svg",)
MAX_SVG_BYTES = 4 * 1024 * 1024
MAX_SIDE = 8192
MAX_LAYERS = 1000
MAX_DURATION_MS = 6 * 3600 * 1000
MAX_KEYS = 10_000
MAX_TEXT = 2000
MAX_GLOW_RADIUS = 200.0
GLOW_QUALITY = 60           # ThorVG's blur quality (0-100): R1's glows used 60.
DEFAULT_CHUNK = 4           # Frames in one range a drawing process draws before the next process's range.
DEFAULT_MEMORY_MB = 320     # Shared-memory slots of all drawing processes together (1080 x 1920: 8.3 MB a frame).
DEFAULT_TIME_LIMIT_S = 1800.0
POLL_S = 0.2                # How often a wait looks at cancel, the time limit and the drawing processes.
SOFTWARE_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]


class OverlayPlanError(ValueError):
    """The overlay plan is wrong; the message says what and where, in plain words."""


class OverlayError(RuntimeError):
    """The overlay could not be drawn or encoded."""


class OverlayCancelled(OverlayError):
    """The overlay render was cancelled; no output was left behind."""


# ----------------------------------------------------------------------------------------------- the plan
def physical_cores() -> int:
    """The processor's cores (Windows reports threads; the i7-9750H has 6 cores, 12 threads)."""
    return max(1, (os.cpu_count() or 2) // 2)


def parse_color(value, where: str) -> tuple[int, int, int, int]:
    """(r, g, b, a) 0-255 from "#RGB", "#RRGGBB" or "#RRGGBBAA"."""
    text = value.strip() if isinstance(value, str) else ""
    digits = text[1:] if text.startswith("#") else ""
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    if len(digits) not in (6, 8) or any(ch not in "0123456789abcdefABCDEF" for ch in digits):
        raise OverlayPlanError(f"{where}: a colour is written #RRGGBB or #RRGGBBAA (got {value!r}).")
    parts = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
    return (parts[0], parts[1], parts[2], parts[3] if len(parts) == 4 else 255)


def _number(value, where: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise OverlayPlanError(f"{where} must be a number from {low:g} to {high:g} (got {value!r}).")
    return float(value)


def _whole(value, where: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise OverlayPlanError(f"{where} must be a whole number from {low} to {high} (got {value!r}).")
    return value


def _fps(value) -> tuple[int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        num, den = _whole(value[0], "fps", 1, 240_000), _whole(value[1], "fps", 1, 100_000)
    elif type(value) is int:
        num, den = _whole(value, "fps", 1, 240), 1
    elif type(value) is float and math.isfinite(value) and 1 <= value <= 240:
        num, den = round(value * 1000), 1000
    else:
        raise OverlayPlanError(f"fps must be a number of frames a second, or [30000, 1001] (got {value!r}).")
    if not 1 <= num / den <= 240:
        raise OverlayPlanError("fps must be from 1 to 240 frames a second.")
    return num, den


def _keys(value, where: str):
    """A property: a number, or keyframes -> [(t_ms, value, interpolation, curve), ...] sorted by time."""
    if type(value) in (int, float):
        return [(0, _number(value, where, -1e6, 1e6), "hold", None)]
    if not isinstance(value, list) or not value or len(value) > MAX_KEYS:
        raise OverlayPlanError(f"{where} must be a number or a list of keyframes [{{\"t\": ms, \"v\": value}}].")
    keys = []
    for n, key in enumerate(value):
        place = f"{where} keyframe {n + 1}"
        if isinstance(key, (list, tuple)) and len(key) in (2, 3, 4):   # easing.preset_keys' (t, v, mode, curve)
            key = {"t": key[0], "v": key[1], "ease": key[2] if len(key) > 2 else "linear",
                   **({"curve": key[3]} if len(key) > 3 and key[3] is not None else {})}
        if not isinstance(key, dict):
            raise OverlayPlanError(f"{place} must be {{\"t\": ms, \"v\": value, \"ease\": ...}}.")
        t = _whole(key.get("t"), f"{place} time (t, milliseconds from the layer's start)", 0, MAX_DURATION_MS)
        v = _number(key.get("v"), f"{place} value (v)", -1e6, 1e6)
        ease = key.get("ease", "linear")
        curve = key.get("curve")
        if not isinstance(ease, str):
            raise OverlayPlanError(f"{place} ease must be a name such as linear, hold, cubic or Enter.")
        if ease not in INTERPOLATIONS:
            try:
                curve = easing.preset_curve(ease)
            except ValueError as error:
                raise OverlayPlanError(f"{place}: {error}") from None
            ease = "cubic"
        if ease == "cubic":
            if curve is None:
                raise OverlayPlanError(f"{place}: a cubic key needs a curve [x1, y1, x2, y2] or a preset name.")
            try:
                easing.validate_curve(list(curve) if isinstance(curve, (list, tuple)) else curve)
            except ValueError as error:
                raise OverlayPlanError(f"{place}: {error}") from None
            curve = [float(c) for c in curve]
        else:
            curve = None
        keys.append((t, v, ease, curve))
    keys.sort(key=lambda item: item[0])
    if len({k[0] for k in keys}) != len(keys):
        raise OverlayPlanError(f"{where}: two keyframes have the same time.")
    return keys


def sample(keys, t_ms: float) -> float:
    """A property's value at ``t_ms`` from the layer's start (the same rules as effects.effect_value)."""
    if t_ms <= keys[0][0]:
        return keys[0][1]
    for left, right in zip(keys, keys[1:]):
        if t_ms < right[0]:
            if left[2] == "hold":
                return left[1]
            fraction = (t_ms - left[0]) / (right[0] - left[0])
            if left[2] == "ease_in_out":
                fraction = fraction * fraction * (3 - 2 * fraction)
            elif left[2] == "cubic":
                fraction = easing.progress(fraction, left[3])
            return left[1] + (right[1] - left[1]) * fraction
    return keys[-1][1]


def _paint_spec(value, where: str, *, stroke: bool):
    """A fill (colour or gradient) or a stroke {"color" | "gradient", "width", "cap", "join"}; None = none."""
    if value is None:
        return None
    if stroke:
        if not isinstance(value, dict):
            raise OverlayPlanError(f"{where} must be {{\"color\": \"#RRGGBB\", \"width\": 4}}.")
        spec = {"width": _number(value.get("width", 2), f"{where} width", 0.1, 500),
                "cap": value.get("cap", "round"), "join": value.get("join", "round")}
        if spec["cap"] not in CAPS or spec["join"] not in JOINS:
            raise OverlayPlanError(f"{where}: cap is one of {', '.join(CAPS)}; join one of {', '.join(JOINS)}.")
        paint = value.get("gradient", value.get("color", "#FFFFFF"))
        spec["paint"] = _paint_spec(paint, where, stroke=False)
        return spec
    if isinstance(value, str):
        return {"color": parse_color(value, where)}
    if isinstance(value, dict) and value.get("type") in ("linear", "radial"):
        stops = value.get("stops")
        if not isinstance(stops, list) or len(stops) < 2:
            raise OverlayPlanError(f"{where}: a gradient needs two or more stops [[offset, \"#RRGGBB\"], ...].")
        clean = []
        for stop in stops:
            if not isinstance(stop, (list, tuple)) or len(stop) != 2:
                raise OverlayPlanError(f"{where}: a gradient stop is [offset 0..1, \"#RRGGBB\"].")
            clean.append((_number(stop[0], f"{where} stop offset", 0, 1), parse_color(stop[1], where)))
        clean.sort(key=lambda item: item[0])
        names = ("x1", "y1", "x2", "y2") if value["type"] == "linear" else ("cx", "cy", "r")
        coords = [_number(value.get(name), f"{where} gradient {name}", -1e5, 1e5) for name in names]
        return {"gradient": value["type"], "coords": coords, "stops": clean}
    raise OverlayPlanError(f"{where} must be a colour \"#RRGGBB\" or a gradient {{\"type\": \"linear\", ...}}.")


def _size(value, where: str):
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise OverlayPlanError(f"{where} must be [width, height] in pixels.")
    return [_number(value[0], f"{where} width", 1, MAX_SIDE * 4), _number(value[1], f"{where} height", 1,
                                                                            MAX_SIDE * 4)]


def _path_commands(value, where: str):
    """[["M", x, y], ["L", x, y], ["C", x1, y1, x2, y2, x, y], ["Z"]] -> (commands, flat points)."""
    if not isinstance(value, list) or not value:
        raise OverlayPlanError(f"{where} must be a list like [[\"M\", 0, 0], [\"L\", 100, 0], [\"Z\"]].")
    counts = {"M": 2, "L": 2, "C": 6, "Z": 0}
    codes = {"M": 1, "L": 2, "C": 3, "Z": 0}
    cmds, pts = [], []
    for n, item in enumerate(value):
        if not isinstance(item, (list, tuple)) or not item or item[0] not in counts or len(item) != 1 + counts[
                item[0]]:
            raise OverlayPlanError(f"{where} item {n + 1}: use [\"M\", x, y], [\"L\", x, y], "
                                   f"[\"C\", x1, y1, x2, y2, x, y] or [\"Z\"].")
        if n == 0 and item[0] != "M":
            raise OverlayPlanError(f"{where} must start with [\"M\", x, y].")
        cmds.append(codes[item[0]])
        pts.extend(_number(v, f"{where} item {n + 1}", -1e5, 1e5) for v in item[1:])
    return cmds, pts


def _box_of(pts) -> list[float]:
    xs, ys = pts[0::2], pts[1::2]
    return [min(xs), min(ys), max(max(xs) - min(xs), 1.0), max(max(ys) - min(ys), 1.0)]


def _lottie_info(path: Path, where: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OverlayPlanError(f"{where}: the Lottie file could not be read ({error}).") from None
    if not isinstance(data, dict) or not all(key in data for key in ("v", "fr", "ip", "op", "layers")):
        raise OverlayPlanError(f"{where}: {path.name} is not a Lottie animation.")
    return {"w": float(data.get("w") or 512), "h": float(data.get("h") or 512),
            "slots": data.get("slots") if isinstance(data.get("slots"), dict) else {}}


def lottie_slot_json(overrides: dict, file_slots: dict, where: str) -> str:
    """ThorVG's slot JSON for {slot id: "#RRGGBB" | number | {"text": "..."} | a raw slot dict}. A slot the file
    does not have is an error (a typing mistake would otherwise change nothing silently)."""
    out = {}
    for sid, value in overrides.items():
        if sid not in file_slots:
            have = ", ".join(sorted(file_slots)) or "none"
            raise OverlayPlanError(f"{where}: the Lottie file has no slot {sid!r} (its slots: {have}).")
        if isinstance(value, str):
            r, g, b, a = parse_color(value, f"{where} slot {sid}")
            out[sid] = {"p": {"a": 0, "k": [r / 255, g / 255, b / 255, a / 255]}}
        elif type(value) in (int, float) and math.isfinite(value):
            out[sid] = {"p": {"a": 0, "k": float(value)}}
        elif isinstance(value, dict) and set(value) == {"text"} and isinstance(value["text"], str):
            # The file's own text document keeps its font and size; only the words change.
            slot = copy.deepcopy(file_slots[sid])
            frames = (slot.get("p") or {}).get("k") if isinstance(slot, dict) else None
            if not isinstance(frames, list) or not all(isinstance(f, dict) and isinstance(f.get("s"), dict)
                                                       for f in frames):
                raise OverlayPlanError(f"{where}: slot {sid!r} is not a text slot.")
            for frame in frames:
                frame["s"]["t"] = value["text"]
            out[sid] = slot
        elif isinstance(value, dict) and "p" in value:
            out[sid] = value
        else:
            raise OverlayPlanError(f"{where} slot {sid}: give a colour, a number or {{\"text\": \"...\"}}.")
    return json.dumps(out, ensure_ascii=False)


def validate_plan(plan, *, check_files: bool = True) -> dict:
    """The plan checked and filled in (a new dict). OverlayPlanError names the first problem in plain words.
    ``check_files`` False checks only the plan's own data, not that its Lottie, picture and icon files exist and
    open (a saved project with a moved asset still loads; the render names the missing file)."""
    if not isinstance(plan, dict):
        raise OverlayPlanError("An overlay plan is a dict with width, height, fps, duration_ms and layers.")
    width = _whole(plan.get("width"), "width", 16, MAX_SIDE)
    height = _whole(plan.get("height"), "height", 16, MAX_SIDE)
    if width % 2 or height % 2:
        raise OverlayPlanError("width and height must be even numbers (video encoders need it).")
    fps = _fps(plan.get("fps", 30))
    duration = _whole(plan.get("duration_ms"), "duration_ms", 1, MAX_DURATION_MS)
    layers = plan.get("layers")
    if not isinstance(layers, list) or len(layers) > MAX_LAYERS:
        raise OverlayPlanError(f"layers must be a list of at most {MAX_LAYERS} layers.")
    out = {"version": PLAN_VERSION, "width": width, "height": height, "fps": list(fps), "duration_ms": duration,
           "layers": []}
    seen = set()
    for n, layer in enumerate(layers):
        out["layers"].append(_validate_layer(layer, n, seen, check_files))
    return out


def _asset_path(layer: dict, where: str, suffixes, words: str, check_files: bool) -> Path:
    path = Path(str(layer.get("file", "")))
    if path.suffix.lower() not in suffixes or (check_files and not path.is_file()):
        raise OverlayPlanError(f"{where}: file must be {words} that exists ({path}).")
    return path


def _validate_layer(layer, n: int, seen: set, check_files: bool = True) -> dict:
    if not isinstance(layer, dict):
        raise OverlayPlanError(f"Layer {n + 1} must be a dict with a kind.")
    ident = layer.get("id", f"layer-{n + 1}")
    where = f"Layer {ident!r}"
    if not isinstance(ident, str) or not ident or ident in seen:
        raise OverlayPlanError(f"Layer {n + 1}: its id must be a text no other layer has.")
    seen.add(ident)
    kind = layer.get("kind")
    if kind not in KINDS:
        raise OverlayPlanError(f"{where}: kind must be one of {', '.join(KINDS)} (got {kind!r}).")
    out = {"id": ident, "kind": kind,
           "start_ms": _whole(layer.get("start_ms", 0), f"{where} start_ms", 0, MAX_DURATION_MS),
           "duration_ms": _whole(layer.get("duration_ms"), f"{where} duration_ms", 1, MAX_DURATION_MS)}
    transform = layer.get("transform") or {}
    if not isinstance(transform, dict) or set(transform) - set(PROPERTIES):
        raise OverlayPlanError(f"{where}: transform may hold {', '.join(PROPERTIES)}.")
    out["transform"] = {name: _keys(value, f"{where} {name}") for name, value in transform.items()}
    blend = layer.get("blend", "normal")
    if blend not in BLENDS:
        raise OverlayPlanError(f"{where}: blend is normal or screen.")
    if blend == "screen" and kind != "sprite":
        raise OverlayPlanError(f"{where}: screen blending is for light sprites (kind sprite) only.")
    out["blend"] = blend
    glow = layer.get("glow")
    if glow is not None:
        if not isinstance(glow, dict):
            raise OverlayPlanError(f"{where}: glow is {{\"color\": \"#RRGGBB\", \"radius\": 12, \"strength\": 1}}.")
        out["glow"] = {"color": parse_color(glow.get("color", "#FFFFFF"), f"{where} glow"),
                       "radius": _number(glow.get("radius", 12), f"{where} glow radius", 0.5, MAX_GLOW_RADIUS),
                       "strength": _number(glow.get("strength", 1.0), f"{where} glow strength", 0, 1)}
    anchor = layer.get("anchor")
    if anchor is not None:
        if not isinstance(anchor, (list, tuple)) or len(anchor) != 2:
            raise OverlayPlanError(f"{where}: anchor is [x, y] in the layer's own units.")
        anchor = [_number(anchor[0], f"{where} anchor x", -1e5, 1e5), _number(anchor[1], f"{where} anchor y",
                                                                              -1e5, 1e5)]
    out["anchor"] = anchor
    window = layer.get("window")
    if window is not None:
        if not isinstance(window, (list, tuple)) or len(window) != 2:
            raise OverlayPlanError(f"{where}: window is [from_ms, to_ms] of the plan's time.")
        low = _whole(window[0], f"{where} window start", 0, MAX_DURATION_MS)
        high = _whole(window[1], f"{where} window end", 0, MAX_DURATION_MS)
        if high <= low:
            raise OverlayPlanError(f"{where}: the window must end after it starts.")
        window = [low, high]
    out["window"] = window
    out["skip_ms"] = _whole(layer.get("skip_ms", 0), f"{where} skip_ms", 0, out["duration_ms"] - 1)
    _blur_option(layer, out, where)
    if kind == "movie":
        _movie_layer(layer, out, where, check_files)
    elif kind == "lottie":
        path = _asset_path(layer, where, LOTTIE_SUFFIXES, "a Lottie .json file", check_files)
        slots = layer.get("slots") or {}
        if not isinstance(slots, dict):
            raise OverlayPlanError(f"{where}: slots is {{slot id: \"#RRGGBB\" | number | {{\"text\": ...}}}}.")
        size = _size(layer.get("size"), f"{where} size")
        if check_files:
            info = _lottie_info(path, where)
            slot_json = lottie_slot_json(slots, info["slots"], where) if slots else ""
            size = size or [info["w"], info["h"]]
        else:
            slot_json, size = "", size or [512.0, 512.0]
        recolor = layer.get("recolor") or {}
        if not isinstance(recolor, dict) or len(recolor) > 32:
            raise OverlayPlanError(f"{where}: recolor is {{\"#000000\": \"#FFFFFF\", ...}} (old colour: new colour).")
        recolor = {"#%02X%02X%02X" % parse_color(old, f"{where} recolor")[:3]:
                   "#%02X%02X%02X" % parse_color(new, f"{where} recolor")[:3] for old, new in recolor.items()}
        out.update(file=str(path.resolve()), size=size, slot_json=slot_json, recolor=recolor,
                   loop=bool(layer.get("loop", True)),
                   speed=_number(layer.get("speed", 1.0), f"{where} speed", 0.01, 100),
                   offset_ms=_whole(layer.get("offset_ms", 0), f"{where} offset_ms", 0, MAX_DURATION_MS))
        out["box"] = [0.0, 0.0, *out["size"]]
    elif kind == "sprite":
        path = _asset_path(layer, where, SPRITE_SUFFIXES, "a PNG or JPEG picture", check_files)
        out.update(file=str(path.resolve()), size=_size(layer.get("size"), f"{where} size"))
        _sprite_card_options(layer, out, where)
    elif kind == "svg":
        path = _asset_path(layer, where, SVG_SUFFIXES, "an .svg icon", check_files)
        color = layer.get("color")
        if color is not None:
            r, g, b, _a = parse_color(color, f"{where} color")
            color = f"#{r:02X}{g:02X}{b:02X}"
        out.update(file=str(path.resolve()), size=_size(layer.get("size"), f"{where} size"), color=color)
    elif kind == "shape":
        shape = layer.get("shape")
        if shape not in SHAPES:
            raise OverlayPlanError(f"{where}: shape is rect, ellipse or path.")
        out["shape"] = shape
        if shape == "path":
            out["cmds"], out["pts"] = _path_commands(layer.get("path"), f"{where} path")
            out["box"] = _box_of(out["pts"])
        else:
            w = _number(layer.get("width"), f"{where} width", 0.5, MAX_SIDE * 4)
            h = _number(layer.get("height"), f"{where} height", 0.5, MAX_SIDE * 4)
            out["radius"] = _number(layer.get("radius", 0), f"{where} radius", 0, MAX_SIDE * 2)
            out["box"] = [0.0, 0.0, w, h]
        out["fill"] = _paint_spec(layer.get("fill", "#FFFFFF"), f"{where} fill", stroke=False)
        out["stroke"] = _paint_spec(layer.get("stroke"), f"{where} stroke", stroke=True)
    else:  # text
        text = layer.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            raise OverlayPlanError(f"{where}: text must be words (at most {MAX_TEXT} letters).")
        font = layer.get("font", "Noto Sans")
        if not isinstance(font, str) or not font.strip():
            raise OverlayPlanError(f"{where}: font is a font family name or a font file.")
        direction, align = layer.get("direction", "auto"), layer.get("align", "center")
        if direction not in DIRECTIONS or align not in ALIGNS:
            raise OverlayPlanError(f"{where}: direction is auto, rtl or ltr; align is left, center or right.")
        max_width = layer.get("max_width")
        out.update(text=text, font=font, direction=direction, align=align,
                   font_size=_number(layer.get("font_size", 72), f"{where} font_size", 4, 2000),
                   max_width=None if max_width is None else _number(max_width, f"{where} max_width", 8, MAX_SIDE * 4),
                   line_spacing=_number(layer.get("line_spacing", 1.0), f"{where} line_spacing", 0.5, 4),
                   bold=_bold_option(layer, where),
                   fill=_paint_spec(layer.get("fill", "#FFFFFF"), f"{where} fill", stroke=False),
                   stroke=_paint_spec(layer.get("stroke"), f"{where} stroke", stroke=True))
    return out


# ----------------------------------------------------------------------------------- compile (this process)
_FONT_FILES: dict[str, str] = {}
_FONT_LOCK = threading.Lock()


def _qt():
    """Qt's text classes; a QGuiApplication is made when none exists (the command line, MCP, a benchmark)."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        # A QApplication, not only a QGuiApplication: Qt allows one application object per process, and a window
        # made later in the same process (a test, MCP opening the app) needs the widget kind - a QWidget on a
        # QGuiApplication stops the whole process (17 Nov 2026: test_history_patch crashed with 0xC0000409).
        from PySide6.QtWidgets import QApplication
        _qt.app = QApplication([])  # Kept for the process.
    return QGuiApplication.instance()


def _font_family(font: str, where: str) -> str:
    from PySide6.QtGui import QFontDatabase
    if font.lower().endswith((".ttf", ".otf")):
        with _FONT_LOCK:
            if font not in _FONT_FILES:
                ident = QFontDatabase.addApplicationFont(font) if os.path.isfile(font) else -1
                families = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
                if not families:
                    raise OverlayPlanError(f"{where}: the font file could not be read ({font}).")
                _FONT_FILES[font] = families[0]
            return _FONT_FILES[font]
    import fonts
    fonts.ensure(font)
    return font


def shape_text(layer: dict) -> dict:
    """Lay out a text layer with Qt (HarfBuzz shapes Urdu, Arabic and every other script) and return its outline
    as ThorVG path data in the layer's own units (the box starts at 0, 0), with each word's x range: the words of a
    right-to-left text run from the right edge leftwards."""
    _qt()
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QFont, QPainterPath, QTextLayout, QTextOption
    where = f"Layer {layer['id']!r}"
    font = QFont(_font_family(layer["font"], where))
    font.setPixelSize(max(1, round(layer["font_size"])))
    if layer.get("bold"):
        font.setBold(True)
    text_layout = QTextLayout(layer["text"], font)
    option = QTextOption()
    option.setTextDirection({"rtl": Qt.LayoutDirection.RightToLeft, "ltr": Qt.LayoutDirection.LeftToRight,
                             "auto": Qt.LayoutDirection.LayoutDirectionAuto}[layer["direction"]])
    option.setAlignment({"left": Qt.AlignmentFlag.AlignLeft, "center": Qt.AlignmentFlag.AlignHCenter,
                         "right": Qt.AlignmentFlag.AlignRight}[layer["align"]] | Qt.AlignmentFlag.AlignAbsolute)
    option.setWrapMode(QTextOption.WrapMode.WordWrap if layer["max_width"] else QTextOption.WrapMode.NoWrap)
    text_layout.setTextOption(option)

    def lay_out(width: float) -> list:
        text_layout.clearLayout()
        text_layout.beginLayout()
        lines, y = [], 0.0
        while True:
            line = text_layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            line.setPosition(QPointF(0, y))
            y += line.height() * layer["line_spacing"]
            lines.append(line)
        text_layout.endLayout()
        return lines

    lines = lay_out(layer["max_width"] or 1e6)
    natural = max(line.naturalTextWidth() for line in lines)
    lines = lay_out(layer["max_width"] or math.ceil(natural) + 1)
    path = QPainterPath()
    for run in text_layout.glyphRuns():
        raw = run.rawFont()
        for glyph, place in zip(run.glyphIndexes(), run.positions()):
            path.addPath(raw.pathForGlyph(glyph).translated(place))
    bounds = path.boundingRect()
    if bounds.isEmpty():
        raise OverlayPlanError(f"{where}: the font draws nothing for this text.")
    dx, dy = -bounds.x(), -bounds.y()
    cmds, pts = [], []
    count = path.elementCount()
    i = 0
    while i < count:
        element = path.elementAt(i)
        kind = element.type
        if kind == QPainterPath.ElementType.MoveToElement:
            if cmds:
                cmds.append(0)
            cmds.append(1)
            pts += [element.x + dx, element.y + dy]
            i += 1
        elif kind == QPainterPath.ElementType.LineToElement:
            cmds.append(2)
            pts += [element.x + dx, element.y + dy]
            i += 1
        else:  # CurveTo and its two CurveToData points
            c1, c2 = path.elementAt(i + 1), path.elementAt(i + 2)
            cmds.append(3)
            pts += [element.x + dx, element.y + dy, c1.x + dx, c1.y + dy, c2.x + dx, c2.y + dy]
            i += 3
    if cmds:
        cmds.append(0)
    words, position = [], 0
    text = layer["text"]
    for word in text.split():
        start = text.index(word, position)
        end = position = start + len(word)
        line = text_layout.lineForTextPosition(start)
        a, b = line.cursorToX(start)[0], line.cursorToX(end)[0]
        words.append({"word": word, "x0": min(a, b) + dx, "x1": max(a, b) + dx, "line": line.lineNumber()})
    first = lines[0]
    rtl = first.cursorToX(first.textStart())[0] > first.cursorToX(first.textStart() + first.textLength())[0]
    return {"cmds": cmds, "pts": pts, "box": [0.0, 0.0, bounds.width(), bounds.height()], "words": words,
            "rtl": rtl}


def _read_sprite(layer: dict) -> dict:
    """The picture's straight RGBA pixels. "screen": a light-on-black sprite becomes light with its own alpha (alpha =
    the brightest channel, colour divided by it), so a plain alpha overlay adds light where it is bright and leaves
    the video untouched where it is black - the screen blend's look in one stream (exact for grey and white light)."""
    _qt()
    from PySide6.QtGui import QImage
    image = QImage(layer["file"])
    if image.isNull():
        raise OverlayPlanError(f"Layer {layer['id']!r}: the picture could not be read ({layer['file']}).")
    if layer.get("radius") or layer.get("cover"):
        image = _card_picture(image, layer)  # A photo card / phone screen (the presets' card options above).
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = image.width(), image.height()
    pixels = np.frombuffer(image.constBits(), np.uint8, count=image.bytesPerLine() * h)
    pixels = pixels.reshape(h, image.bytesPerLine())[:, :w * 4].reshape(h, w, 4).astype(np.float32)
    if layer["blend"] == "screen":
        light = pixels[..., :3] * (pixels[..., 3:4] / 255.0)
        alpha = light.max(axis=2, keepdims=True)
        colour = np.where(alpha > 0, light * 255.0 / np.maximum(alpha, 1e-6), 0)
        pixels = np.concatenate([colour, alpha], axis=2)
    data = np.clip(np.rint(pixels), 0, 255).astype(np.uint8)
    return {"pixels": data.tobytes(), "pixel_size": [w, h], "size": layer["size"] or [float(w), float(h)],
            "box": [0.0, 0.0, *(layer["size"] or [float(w), float(h)])]}


_SVG_ROOT = re.compile(r"<svg\b[^>]*>", re.IGNORECASE | re.DOTALL)
_SVG_NUMBER = r"\s*=\s*[\"']\s*([0-9.]+)\s*(?:px)?\s*[\"']"


def svg_size(text: str) -> list[float]:
    """An SVG's own size from its root tag (width / height, else the viewBox), 100 x 100 when it gives none."""
    root = _SVG_ROOT.search(text)
    tag = root.group(0) if root else ""
    found = [re.search(r"\b" + name + _SVG_NUMBER, tag) for name in ("width", "height")]
    if all(found):
        values = [float(item.group(1)) for item in found]
        if all(value > 0 for value in values):
            return values
    box = re.search(r"\bviewBox\s*=\s*[\"']\s*([-0-9.eE]+)[\s,]+([-0-9.eE]+)[\s,]+([0-9.eE]+)[\s,]+([0-9.eE]+)", tag)
    if box and float(box.group(3)) > 0 and float(box.group(4)) > 0:
        return [float(box.group(3)), float(box.group(4))]
    return [100.0, 100.0]


def _read_svg(layer: dict) -> dict:
    """The icon's SVG text ("currentColor" made the layer's colour) and its size; ThorVG draws it as vectors."""
    where = f"Layer {layer['id']!r}"
    try:
        data = Path(layer["file"]).read_bytes()
    except OSError as error:
        raise OverlayPlanError(f"{where}: the icon could not be read ({error}).") from None
    if len(data) > MAX_SVG_BYTES:
        raise OverlayPlanError(f"{where}: the icon file is too large for an icon.")
    text = data.decode("utf-8", errors="replace")
    if "<svg" not in text.lower():
        raise OverlayPlanError(f"{where}: {Path(layer['file']).name} is not an SVG picture.")
    if layer.get("color"):
        text = text.replace("currentColor", layer["color"])
    size = layer["size"] or svg_size(text)
    return {"svg_text": text, "size": size, "box": [0.0, 0.0, *size]}


def recolored_lottie(path: str, recolor: dict) -> str:
    """The Lottie file's JSON with its fill and stroke colours changed ({"#000000": "#FFFFFF"}): a line icon drawn
    in black (useAnimations' "currentColor" line) is shown in the look's colour. The file itself is not changed."""
    wanted = {tuple(int(old[i:i + 2], 16) for i in (1, 3, 5)): [int(new[i:i + 2], 16) / 255 for i in (1, 3, 5)]
              for old, new in recolor.items()}

    def swap(value):
        if (isinstance(value, list) and len(value) in (3, 4) and all(type(v) in (int, float) for v in value)):
            key = tuple(round(float(v) * 255) for v in value[:3])
            if key in wanted:
                return wanted[key] + list(value[3:])
        return value

    def walk(node):
        if isinstance(node, dict):
            if node.get("ty") in ("fl", "st") and isinstance(node.get("c"), dict):
                frames = node["c"].get("k")
                if isinstance(frames, list) and frames and isinstance(frames[0], dict):
                    for frame in frames:
                        for name in ("s", "e"):
                            if name in frame:
                                frame[name] = swap(frame[name])
                else:
                    node["c"]["k"] = swap(frames)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    walk(data)
    return json.dumps(data, separators=(",", ":"))


# ------------------------------------------------- card options of the ready presets (motion_presets.py, 16 Nov 2026)
# A text layer may be ``bold``; a sprite may have rounded corners (``radius``, in the layer's own units) and be
# cropped to fill its size (``cover``: the picture keeps its shape, its middle fills the box) - a photo card or a
# phone screen. Both are done ONCE when the plan is compiled, so every frame costs what a plain sprite costs.
def _bold_option(layer: dict, where: str) -> bool:
    value = layer.get("bold", False)
    if not isinstance(value, bool):
        raise OverlayPlanError(f"{where}: bold is true or false.")
    return value


def _sprite_card_options(layer: dict, out: dict, where: str) -> None:
    cover = layer.get("cover", False)
    if not isinstance(cover, bool):
        raise OverlayPlanError(f"{where}: cover is true or false.")
    if cover and out["size"] is None:
        raise OverlayPlanError(f"{where}: cover needs the size [width, height] the picture fills.")
    out["radius"] = _number(layer.get("radius", 0), f"{where} radius", 0, MAX_SIDE * 2)
    out["cover"] = cover


def _card_picture(image, layer: dict):
    """The picture cropped to fill the layer's size (``cover``), scaled down to the drawn size when it is larger,
    and with its corners rounded (``radius``): an RGBA8888 QImage."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QBrush, QImage, QPainter, QPainterPath
    size = layer["size"] or [float(image.width()), float(image.height())]
    if layer.get("cover"):
        want = size[0] / size[1]
        w, h = image.width(), image.height()
        if w / h > want:
            crop = max(1, round(h * want))
            image = image.copy((w - crop) // 2, 0, crop, h)
        else:
            crop = max(1, round(w / want))
            image = image.copy(0, (h - crop) // 2, w, crop)
    target_w = max(1, min(image.width(), math.ceil(size[0])))
    target_h = max(1, min(image.height(), math.ceil(size[1])))
    if (target_w, target_h) != (image.width(), image.height()):
        image = image.scaled(target_w, target_h, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    if not layer.get("radius"):
        return image.convertToFormat(QImage.Format.Format_RGBA8888)
    radius = layer["radius"] * image.width() / max(size[0], 1e-6)
    rounded = QImage(image.width(), image.height(), QImage.Format.Format_ARGB32_Premultiplied)
    rounded.fill(0)
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    outline = QPainterPath()
    outline.addRoundedRect(QRectF(0, 0, image.width(), image.height()), radius, radius)
    painter.fillPath(outline, QBrush(image))
    painter.end()
    return rounded.convertToFormat(QImage.Format.Format_RGBA8888)


# ------------------------------------------- movie layers and a soft blur (OWNER_REQUESTS 114, 16 Nov 2026)
# Falling paper, petals and light come as short looping videos: with their own transparency (.webm VP9 / .mov) or
# on black (.mp4: black becomes see-through and light adds, the look of a screen blend, as a light sprite's).
# Each drawing process reads the file itself with PyAV (frames in order, a seek for a jump), keeps only the part
# of each frame with something drawn and hands ThorVG that part at the file's own size; ThorVG scales it.
# ``blur`` (any layer): ThorVG's gaussian blur on the layer's scene - soft falling petals, echo copies.
MOVIE_SUFFIXES = (".webm", ".mov", ".mp4", ".mkv", ".m4v")
MOVIE_KEYS = ("alpha", "black")
MAX_BLUR = 100.0
MOVIE_BLACK_FLOOR = 8        # Levels at or below this count as black (the noise of a compressed black).
_MOVIE_JUMP = 45             # Frames ahead that are decoded through instead of a seek.
_MOVIE_TILES = (8, 4)        # Rows and columns of tiles a movie frame is cut into (empty tiles are not drawn).


def _blur_option(layer: dict, out: dict, where: str) -> None:
    blur = layer.get("blur")
    if blur is not None:
        out["blur"] = _number(blur, f"{where} blur", 0, MAX_BLUR)


def movie_info(path) -> dict:
    """{"width", "height", "fps", "frames", "alpha"} of a short video file (OverlayPlanError when unreadable)."""
    import av
    try:
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            rate = stream.average_rate or stream.guessed_rate or 30
            fps = float(rate)
            seconds = (float(stream.duration * stream.time_base) if stream.duration else
                       float(container.duration or 0) / 1_000_000)
            frames = int(stream.frames or round(seconds * fps))
            meta = {key.lower(): str(value) for key, value in (stream.metadata or {}).items()}
            alpha = meta.get("alpha_mode") == "1" or stream.codec_context.pix_fmt in (
                "yuva420p", "yuva444p", "rgba", "argb", "bgra", "yuva444p10le", "yuva444p12le")
            return {"width": int(stream.codec_context.width), "height": int(stream.codec_context.height),
                    "fps": fps, "frames": max(1, frames), "alpha": bool(alpha),
                    "codec": stream.codec_context.name}
    except (av.error.FFmpegError, IndexError, OSError, ZeroDivisionError) as error:
        raise OverlayPlanError(f"The video {Path(path).name} could not be read ({error}).") from None


def _movie_layer(layer: dict, out: dict, where: str, check_files: bool) -> None:
    path = _asset_path(layer, where, MOVIE_SUFFIXES, "a short video (.webm, .mov or .mp4)", check_files)
    key = layer.get("key", "alpha")
    if key not in MOVIE_KEYS:
        raise OverlayPlanError(f"{where}: key is alpha (the video's own transparency) or black.")
    size = _size(layer.get("size"), f"{where} size")
    if check_files:
        info = movie_info(path)
    else:
        info = {"width": 720, "height": 1280, "fps": 30.0, "frames": 120, "alpha": key == "alpha", "codec": ""}
    if key == "alpha" and check_files and not info["alpha"]:
        raise OverlayPlanError(f"{where}: {path.name} has no transparency; use key black for a video on black.")
    size = size or [float(info["width"]), float(info["height"])]
    out.update(file=str(path.resolve()), size=size, key=key, loop=bool(layer.get("loop", True)),
               speed=_number(layer.get("speed", 1.0), f"{where} speed", 0.01, 100),
               offset_ms=_whole(layer.get("offset_ms", 0), f"{where} offset_ms", 0, MAX_DURATION_MS),
               movie_size=[int(info["width"]), int(info["height"])], movie_fps=float(info["fps"]),
               movie_frames=int(info["frames"]), movie_codec=info["codec"], box=[0.0, 0.0, *size])


def movie_frame_index(layer: dict, local_ms: float) -> int:
    """The video frame a movie layer shows ``local_ms`` into its own time (looped or held at its end)."""
    seconds = (local_ms + layer["offset_ms"]) * layer["speed"] / 1000.0
    index = int(math.floor(seconds * layer["movie_fps"] + 1e-6))
    frames = layer["movie_frames"]
    return index % frames if layer["loop"] else min(index, frames - 1)


def keyed_black(rgb: np.ndarray) -> np.ndarray:
    """Straight RGBA from a light-on-black picture: alpha the brightest channel (black and its noise see-through),
    the colour divided by it - over the footage it adds light like a screen blend."""
    import cv2
    red, green, blue = cv2.split(rgb)
    bright = cv2.max(cv2.max(red, green), blue)
    alpha = cv2.subtract(bright, MOVIE_BLACK_FLOOR)
    alpha = cv2.multiply(alpha, 255.0 / (255 - MOVIE_BLACK_FLOOR))
    safe = np.maximum(bright, 1)
    colour = cv2.divide(rgb, cv2.merge([safe, safe, safe]), scale=255)
    return cv2.merge([*cv2.split(colour), alpha])


class _MovieReader:
    """One drawing process's reader of a movie layer's file: frames by index, in order (a seek for a jump back or
    far ahead). frame(index) -> (RGBA pixels of the part with something drawn, (left, top)) or None (nothing)."""

    def __init__(self, layer: dict):
        self.layer = layer
        self.container = None
        self.frames = None
        self.index = -1
        self.current = None

    def close(self) -> None:
        if self.container is not None:
            self.container.close()
        self.container, self.frames, self.index, self.current = None, None, -1, None

    def _open(self, target: int) -> None:
        import av
        self.close()
        self.container = av.open(self.layer["file"])
        stream = self.container.streams.video[0]
        stream.thread_type = "AUTO"
        fps = self.layer["movie_fps"]
        if target > 0 and stream.time_base:
            self.container.seek(int(target / fps / stream.time_base), stream=stream, backward=True)
        decoder = None
        if self.layer["key"] == "alpha" and stream.codec_context.name in ("vp8", "vp9"):
            decoder = av.CodecContext.create("libvpx-vp9" if stream.codec_context.name == "vp9" else "libvpx", "r")
        base = float(stream.start_time * stream.time_base) if stream.start_time else 0.0

        def frames():
            for packet in self.container.demux(stream):
                if decoder is None:
                    decoded = packet.decode()
                else:
                    decoded = decoder.decode(packet) if packet.size else decoder.decode(None)
                for frame in decoded:
                    pts = frame.pts if frame.pts is not None else packet.pts
                    at = float(pts * stream.time_base) - base if pts is not None else 0.0
                    yield int(round(at * fps)), frame
        self.frames = frames()
        self.index = -1

    def frame(self, index: int):
        if self.current is None or index != self.index:
            if self.frames is None or index < self.index or index > self.index + _MOVIE_JUMP:
                self._open(index)
            for number, frame in self.frames:
                self.index, self.current = number, frame
                if number >= index:
                    break
            else:
                self.frames = None  # The end of the file: the last frame stays.
            if self.current is None:
                return None
            self.pixels = self._pixels(self.current)
        return self.pixels

    def _pixels(self, frame) -> list:
        """[(RGBA part, (left, top))]: the frame cut into a grid of tiles, each tile cropped to what is drawn in
        it and left out when empty (falling pieces and light dots cover a small part of the frame)."""
        import cv2
        if self.layer["key"] == "alpha":
            picture = frame.to_ndarray(format="rgba")
            mask = picture[:, :, 3] > 0
        else:
            picture = frame.to_ndarray(format="rgb24")
            red, green, blue = cv2.split(picture)
            mask = cv2.max(cv2.max(red, green), blue) > MOVIE_BLACK_FLOOR
        height, width = mask.shape
        parts = []
        step_y, step_x = max(16, -(-height // _MOVIE_TILES[0])), max(16, -(-width // _MOVIE_TILES[1]))
        for y0 in range(0, height, step_y):
            band = mask[y0:y0 + step_y]
            if not band.any():
                continue
            for x0 in range(0, width, step_x):
                tile = band[:, x0:x0 + step_x]
                rows = np.flatnonzero(tile.any(axis=1))
                if not len(rows):
                    continue
                cols = np.flatnonzero(tile.any(axis=0))
                top, bottom = y0 + int(rows[0]), y0 + int(rows[-1]) + 1
                left, right = x0 + int(cols[0]), x0 + int(cols[-1]) + 1
                if self.layer["key"] == "alpha":
                    part = np.ascontiguousarray(picture[top:bottom, left:right])
                else:
                    part = keyed_black(np.ascontiguousarray(picture[top:bottom, left:right]))
                parts.append((part, (left, top)))
        return parts


def compile_plan(plan) -> dict:
    """The validated plan with every text shaped and every sprite read: plain data the drawing processes take."""
    if plan.get("_compiled"):
        return plan
    compiled = validate_plan(plan)
    for layer in compiled["layers"]:
        if layer["kind"] == "lottie" and layer.get("recolor"):
            layer["lottie_data"] = recolored_lottie(layer["file"], layer["recolor"])
        if layer["kind"] == "text":
            layer.update(shape_text(layer))
        elif layer["kind"] == "sprite":
            layer.update(_read_sprite(layer))
        elif layer["kind"] == "svg":
            layer.update(_read_svg(layer))
        box = layer["box"]
        layer["anchor"] = layer["anchor"] or [box[0] + box[2] / 2, box[1] + box[3] / 2]
    compiled["_compiled"] = True
    return compiled


def frame_count(plan: dict) -> int:
    num, den = plan["fps"]
    return max(1, math.ceil(plan["duration_ms"] * num / (1000 * den) - 1e-9))


def frame_time_ms(plan: dict, index: int) -> float:
    num, den = plan["fps"]
    return index * 1000.0 * den / num


# ------------------------------------------------------------------------ yuva420p (what FFmpeg is sent)
PIXEL_FORMATS = ("rgba", "yuva420p")


def frame_bytes(width: int, height: int, pixel_format: str) -> int:
    return width * height * 4 if pixel_format == "rgba" else width * height * 5 // 2


def rgba_to_yuva420p(rgba: np.ndarray, out: np.ndarray) -> None:
    """Straight-alpha RGBA (H x W x 4) -> planar yuva420p bytes in ``out`` (Y, U, V, A; BT.709 limited range for
    Y / U / V like HD video, alpha full range as FFmpeg's overlay reads it). Only the rows and columns with drawn
    pixels are converted; the rest is the constant "nothing" (alpha 0). Sending this instead of RGBA takes FFmpeg's
    own RGBA conversion (about 18 ms of processor time a 1080 x 1920 frame) and 37 % of the pipe's bytes away, but
    the drawing processes pay 15-60 ms for it; on the loaded PC of 15 Nov 2026 it was not faster end to end, so RGBA
    stays the default (docs/OVERLAY.md). Chroma is the alpha-weighted mean of each 2 x 2 block. OpenCV does the
    arithmetic (numpy took 340 ms for a 1080 x 1350 drawn area); within 1 level of FFmpeg's own BT.709 conversion."""
    import cv2
    h, w = rgba.shape[:2]
    size = w * h
    y = out[:size].reshape(h, w)
    u = out[size:size + size // 4].reshape(h // 2, w // 2)
    v = out[size + size // 4:size + size // 2].reshape(h // 2, w // 2)
    a = out[size + size // 2:size * 5 // 2].reshape(h, w)
    alpha = rgba[:, :, 3]
    rows = np.flatnonzero(alpha.any(axis=1))
    y.fill(16)
    u.fill(128)
    v.fill(128)
    a.fill(0)
    if not len(rows):
        return
    r0, r1 = int(rows[0]) & ~1, min(h, (int(rows[-1]) + 2) & ~1)
    cols = np.flatnonzero(alpha[r0:r1].any(axis=0))
    c0, c1 = int(cols[0]) & ~1, min(w, (int(cols[-1]) + 2) & ~1)
    region = np.ascontiguousarray(rgba[r0:r1, c0:c1])
    y[r0:r1, c0:c1] = cv2.transform(region, _LUMA).reshape(r1 - r0, c1 - c0)
    alpha_region = np.ascontiguousarray(region[:, :, 3])
    a[r0:r1, c0:c1] = alpha_region
    # Chroma: premultiply, average each 2 x 2 block (an exact halving with INTER_AREA), divide by the mean alpha.
    premultiplied = cv2.multiply(region, cv2.cvtColor(alpha_region, cv2.COLOR_GRAY2RGBA), scale=1 / 255.0)
    half = cv2.resize(premultiplied, ((c1 - c0) // 2, (r1 - r0) // 2), interpolation=cv2.INTER_AREA)
    straight = cv2.divide(half, cv2.cvtColor(np.ascontiguousarray(half[:, :, 3]), cv2.COLOR_GRAY2RGBA), scale=255)
    chroma = cv2.transform(straight, _CHROMA)
    u[r0 // 2:r1 // 2, c0 // 2:c1 // 2] = chroma[:, :, 0]
    v[r0 // 2:r1 // 2, c0 // 2:c1 // 2] = chroma[:, :, 1]


# BT.709 limited range (16-235 / 16-240): Y' = 16 + 219 (Kr R + Kg G + Kb B) / 255, Kr 0.2126, Kb 0.0722.
_LUMA = np.array([[0.18259, 0.61423, 0.06201, 0.0, 16.0]], np.float32)
_CHROMA = np.array([[-0.10064, -0.33857, 0.43922, 0.0, 128.0],
                    [0.43922, -0.39894, -0.04027, 0.0, 128.0]], np.float32)


# -------------------------------------------------------------------------- the ThorVG wrapper (one place)
class _Tvg:
    """Every ThorVG call Cutroom makes. thorvg-python 1.1.3 (ThorVG 1.0.4) today; a ctypes layer over thorvg-1.dll
    could replace this class alone if the binding stops being updated (docs/OVERLAY.md)."""

    def __init__(self, threads: int):
        import thorvg_python as tvg
        self.tvg = tvg
        self.engine = tvg.Engine(threads=max(0, int(threads)))

    def canvas(self, width: int, height: int):
        canvas = self.tvg.SwCanvas(self.engine)
        canvas.set_target(width, height, cs=self.tvg.Colorspace.ABGR8888S)  # straight alpha, bytes R G B A
        return canvas

    def pixels(self, canvas, width: int, height: int) -> np.ndarray:
        return np.frombuffer(canvas.buffer_arr, dtype=np.uint8).reshape(height, width, 4)

    def draw(self, canvas) -> None:
        canvas.update()
        canvas.draw(True)
        canvas.sync()

    def scene(self):
        return self.tvg.Scene(self.engine)

    def glow(self, scene, color, radius: float, strength: float) -> None:
        r, g, b, a = color
        scene.add_effect_drop_shadow(r, g, b, round(a * strength), 0.0, 0.0, float(radius), GLOW_QUALITY)

    def lottie(self, file: str, size, slot_json: str, data: str = ""):
        animation = self.tvg.LottieAnimation(self.engine)
        picture = animation.get_picture()
        loaded = (picture.load_data(data.encode("utf-8"), "lottie", None, True) if data else picture.load(file))
        if loaded != self.tvg.Result.SUCCESS:
            raise OverlayError(f"ThorVG could not open the Lottie file {file}.")
        if slot_json:
            slot = animation.gen_slot(slot_json)
            if not slot or animation.apply_slot(slot) != self.tvg.Result.SUCCESS:
                raise OverlayError(f"ThorVG could not apply the slot changes to {file}.")
        picture.set_size(float(size[0]), float(size[1]))
        _, total = animation.get_total_frame()
        _, seconds = animation.get_duration()
        return animation, picture, float(total), float(seconds)

    def raw_picture(self, pixels: bytes, pixel_size, size):
        picture = self.tvg.Picture(self.engine)
        if picture.load_raw(pixels, int(pixel_size[0]), int(pixel_size[1]), self.tvg.Colorspace.ABGR8888S,
                            True) != self.tvg.Result.SUCCESS:
            raise OverlayError("ThorVG could not take the sprite's pixels.")
        picture.set_size(float(size[0]), float(size[1]))
        return picture

    def svg(self, text: str, size):
        picture = self.tvg.Picture(self.engine)
        if picture.load_data(text.encode("utf-8"), "svg", None, True) != self.tvg.Result.SUCCESS:
            raise OverlayError("ThorVG could not read the SVG icon.")
        picture.set_size(float(size[0]), float(size[1]))
        return picture

    def shape(self, layer: dict):
        tvg = self.tvg
        shape = tvg.Shape(self.engine)
        if layer.get("cmds") is not None:
            cmds = [tvg.PathCommand(c) for c in layer["cmds"]]
            p = layer["pts"]
            shape.append_path(cmds, [tvg.PointStruct(p[i], p[i + 1]) for i in range(0, len(p), 2)])
        elif layer["shape"] == "rect":
            _, _, w, h = layer["box"]
            radius = min(layer["radius"], w / 2, h / 2)
            shape.append_rect(0.0, 0.0, w, h, radius, radius, True)
        else:
            _, _, w, h = layer["box"]
            shape.append_circle(w / 2, h / 2, w / 2, h / 2, True)
        fill = layer.get("fill")
        if fill is not None:
            if "color" in fill:
                shape.set_fill_color(*fill["color"])
            else:
                shape.set_gradient(self._gradient(fill))
        stroke = layer.get("stroke")
        if stroke is not None:
            shape.set_stroke_width(stroke["width"])
            if "color" in stroke["paint"]:
                shape.set_stroke_color(*stroke["paint"]["color"])
            else:
                shape.set_stroke_gradient(self._gradient(stroke["paint"]))
            shape.set_stroke_cap(getattr(tvg.StrokeCap, stroke["cap"].upper()))
            shape.set_stroke_join(getattr(tvg.StrokeJoin, stroke["join"].upper()))
        return shape

    def _gradient(self, spec: dict):
        tvg = self.tvg
        grad = (tvg.LinearGradient if spec["gradient"] == "linear" else tvg.RadialGradient)(self.engine)
        if spec["gradient"] == "linear":
            grad.set(*spec["coords"])
        else:
            cx, cy, r = spec["coords"]
            grad.set(cx, cy, r, cx, cy, 0.0)
        grad.set_color_stops([tvg.ColorStop(offset, *rgba) for offset, rgba in spec["stops"]])
        return grad

    def matrix(self, values):
        return self.tvg.Matrix(*values)


class OverlayDrawer:
    """Draws frames of a compiled plan into RGBA arrays: the paint objects are made once, and every frame only
    changes what moved (transform, opacity, draw-on, the Lottie frame) and hides what is not on screen."""

    def __init__(self, compiled: dict, *, threads: int = 0):
        self.plan = compiled
        self.width, self.height = compiled["width"], compiled["height"]
        self.tvg = _Tvg(threads)
        self.canvas = self.tvg.canvas(self.width, self.height)
        self.buffer = self.tvg.pixels(self.canvas, self.width, self.height)
        self.layers = []
        self.animations = []
        self.movies = []
        for layer in compiled["layers"]:
            item = {"layer": layer, "visible": False, "last": {}}
            if layer["kind"] == "lottie":
                animation, paint, total, seconds = self.tvg.lottie(layer["file"], layer["size"], layer["slot_json"],
                                                                   layer.get("lottie_data", ""))
                self.animations.append(animation)
                item.update(animation=animation, total=total, seconds=seconds)
            elif layer["kind"] == "sprite":
                paint = self.tvg.raw_picture(layer["pixels"], layer["pixel_size"], layer["size"])
            elif layer["kind"] == "svg":
                paint = self.tvg.svg(layer["svg_text"], layer["size"])
            elif layer["kind"] == "movie":
                paint = self.tvg.scene()  # Each frame's picture goes into this scene (_movie_frame).
                item["movie"] = _MovieReader(layer)
                self.movies.append(item["movie"])
            else:
                paint = self.tvg.shape(layer)
            item["inner"] = paint
            if "glow" in layer or layer.get("blur"):
                outer = self.tvg.scene()
                outer.add(paint)
                if "glow" in layer:
                    self.tvg.glow(outer, layer["glow"]["color"], layer["glow"]["radius"], layer["glow"]["strength"])
                if layer.get("blur"):
                    outer.add_effect_gaussian_blur(float(layer["blur"]), 0, 0, GLOW_QUALITY)
                paint = outer
            item["paint"] = paint
            paint.set_visible(False)
            self.canvas.add(paint)
            self.layers.append(item)

    def close(self) -> None:
        if self.canvas is not None:
            self.canvas.destroy()
            self.canvas = None
            for animation in self.animations:
                animation._del()
            self.animations = []
            self.layers = []
        for movie in getattr(self, "movies", []):
            movie.close()
        self.movies = []

    def _set(self, item: dict, key: str, value, call) -> None:
        if item["last"].get(key) != value:
            item["last"][key] = value
            call(value)

    def draw(self, index: int, out: np.ndarray | None = None, pixel_format: str = "rgba") -> np.ndarray:
        """Frame ``index`` as straight-alpha RGBA (H x W x 4, uint8), written into ``out`` when given; with
        ``pixel_format`` "yuva420p", ``out`` is a flat uint8 array of frame_bytes() and gets planar yuva420p."""
        t = frame_time_ms(self.plan, index)
        drawn = False
        for item in self.layers:
            layer = item["layer"]
            skip = layer.get("skip_ms", 0)
            local = t - layer["start_ms"] + skip
            props = layer["transform"]
            show = skip <= local < layer["duration_ms"]
            window = layer.get("window")
            if show and window is not None:
                show = window[0] - 1e-6 <= t < window[1] - 1e-6
            opacity = 0.0
            if show:
                opacity = min(1.0, max(0.0, sample(props["opacity"], local))) if "opacity" in props else 1.0
                show = opacity > 0.0
            if show != item["visible"]:
                item["visible"] = show
                item["paint"].set_visible(show)
            if not show:
                continue
            drawn = True
            paint = item["paint"]
            ax, ay = layer["anchor"]
            x = sample(props["x"], local) if "x" in props else ax
            y = sample(props["y"], local) if "y" in props else ay
            s = sample(props["scale"], local) if "scale" in props else 1.0
            r = math.radians(sample(props["rotation"], local)) if "rotation" in props else 0.0
            c, n = s * math.cos(r), s * math.sin(r)
            matrix = (c, -n, x - (c * ax - n * ay), n, c, y - (n * ax + c * ay), 0.0, 0.0, 1.0)
            self._set(item, "matrix", matrix, lambda m: paint.set_transform(self.tvg.matrix(m)))
            self._set(item, "opacity", round(opacity * 255), paint.set_opacity)
            if "draw" in props and layer["kind"] in ("shape", "text"):
                amount = min(1.0, max(0.0, sample(props["draw"], local)))
                self._set(item, "draw", amount, lambda v: item["inner"].set_trimpath(0.0, max(v, 1e-4), True))
            if "animation" in item:
                frame = self._lottie_frame(item, local)
                self._set(item, "frame", frame, item["animation"].set_frame)
            if "movie" in item:
                self._movie_frame(item, local)
        if pixel_format == "yuva420p":
            target = out if out is not None else np.empty(frame_bytes(self.width, self.height, pixel_format),
                                                          np.uint8)
            if drawn:
                self.tvg.draw(self.canvas)
            rgba_to_yuva420p(self.buffer if drawn else self._empty(), target)
            return target
        target = out if out is not None else np.empty((self.height, self.width, 4), np.uint8)
        if not drawn:
            target.fill(0)
            return target
        self.tvg.draw(self.canvas)
        np.copyto(target, self.buffer)
        return target

    def _empty(self) -> np.ndarray:
        if getattr(self, "_blank", None) is None:
            self._blank = np.zeros((self.height, self.width, 4), np.uint8)
        return self._blank

    @staticmethod
    def _lottie_frame(item: dict, local_ms: float) -> float:
        layer, total, seconds = item["layer"], item["total"], item["seconds"]
        if total <= 1 or seconds <= 0:
            return 0.0
        position = (local_ms + layer["offset_ms"]) * layer["speed"] / 1000.0 / seconds
        position = position % 1.0 if layer["loop"] else min(position, 1.0)
        return round(min(position * total, total - 1), 3)

    def _movie_frame(self, item: dict, local_ms: float) -> None:
        """Put the movie's frame for ``local_ms`` into its scene: only the part with something drawn (cropped at the
        file's own size), scaled to the layer's size by ThorVG."""
        layer = item["layer"]
        index = movie_frame_index(layer, local_ms)
        if item["last"].get("movie") == index:
            return
        item["last"]["movie"] = index
        scene = item["inner"]
        for old in item.pop("movie_pictures", []):
            scene.remove(old)
        sx = layer["size"][0] / layer["movie_size"][0]
        sy = layer["size"][1] / layer["movie_size"][1]
        pictures = []
        for pixels, (left, top) in item["movie"].frame(index) or []:
            h, w = pixels.shape[:2]
            picture = self.tvg.raw_picture(pixels.tobytes(), [w, h], [w * sx, h * sy])
            picture.translate(float(left * sx), float(top * sy))
            scene.add(picture)
            pictures.append(picture)
        item["movie_pictures"] = pictures


# ---------------------------------------------------------------------------------- one frame (paused)
_FRAME_CACHE: dict = {}       # plan digest -> its drawer, the most recently used last.
_FRAME_LOCK = threading.Lock()
FRAME_CACHE_DRAWERS = 4       # Paused frames over several overlay clips switch plans; each keeps its drawer.


def _digest(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, default=str).encode()).hexdigest()


def render_frame(plan: dict, time_ms: float) -> np.ndarray:
    """One frame at ``time_ms`` (straight-alpha RGBA, H x W x 4) drawn in this process, for a paused preview. The
    last FRAME_CACHE_DRAWERS plans' drawers are kept, so scrubbing through overlays does not load their files
    again."""
    key = _digest(plan)
    with _FRAME_LOCK:
        cached = _FRAME_CACHE.pop(key, None)
        if cached is None:
            compiled = compile_plan(copy.deepcopy(plan))
            cached = OverlayDrawer(compiled, threads=0)
        _FRAME_CACHE[key] = cached
        while len(_FRAME_CACHE) > FRAME_CACHE_DRAWERS:
            _FRAME_CACHE.pop(next(iter(_FRAME_CACHE))).close()
        num, den = cached.plan["fps"]
        index = int(math.floor(float(time_ms) * num / (1000.0 * den) + 1e-6))
        return cached.draw(max(0, index))


def clear_frame_cache() -> None:
    """Close the paused-frame drawers (tests; a closed project)."""
    with _FRAME_LOCK:
        for drawer in _FRAME_CACHE.values():
            drawer.close()
        _FRAME_CACHE.clear()


# ------------------------------------------------------------------------------- the drawing processes
def _worker_main(compiled, index, workers, chunk, total, shm_name, slots, free, filled, stop, errors, threads,
                 pixel_format, indices=None):
    """One drawing process: its frame ranges (chunk frames, every ``workers``-th range) into its slot ring.
    ``indices``: position n of the stream draws the plan's frame indices[n] (stream_frames' ``indices``)."""
    from multiprocessing import shared_memory
    shm = drawer = frames = None
    try:
        if pixel_format == "yuva420p":
            import cv2
            cv2.setNumThreads(1)  # One thread per drawing process: the processes already fill the cores.
        shm = shared_memory.SharedMemory(name=shm_name)
        shape = ((compiled["height"], compiled["width"], 4) if pixel_format == "rgba" else
                 (frame_bytes(compiled["width"], compiled["height"], pixel_format),))
        frames = np.ndarray((slots, *shape), np.uint8, buffer=shm.buf)
        drawer = OverlayDrawer(compiled, threads=threads)
        count = 0
        for start in range(index * chunk, total, workers * chunk):
            for frame in range(start, min(start + chunk, total)):
                while not free.acquire(timeout=POLL_S):
                    if stop.is_set():
                        return
                if stop.is_set():
                    return
                drawer.draw(frame if indices is None else indices[frame], frames[count % slots], pixel_format)
                count += 1
                filled.release()
    except BaseException:  # noqa: BLE001 - every failure goes back to the caller in words.
        errors.put((index, traceback.format_exc(limit=6)))
    finally:
        del frames
        if drawer is not None:
            drawer.close()
        if shm is not None:
            shm.close()


def stream_frames(plan: dict, sink, *, workers: int | None = None, chunk: int = DEFAULT_CHUNK,
                  memory_mb: int = DEFAULT_MEMORY_MB, threads: int = 1, cancel=None, progress=None,
                  time_limit_s: float | None = DEFAULT_TIME_LIMIT_S, frames: int | None = None,
                  pixel_format: str = "rgba", indices=None) -> dict:
    """Draw every frame of ``plan`` and call ``sink(index, memoryview)`` in frame order (the view is only valid
    during the call: H x W x 4 straight-alpha RGBA bytes, or planar yuva420p with ``pixel_format``). ``workers``
    drawing processes (default: the physical cores; 0 = draw in this process), each drawing ``chunk``-frame ranges.
    ``cancel``: anything with is_set(); ``progress(done, total)``; ``time_limit_s``: OverlayError when it takes
    longer. ``frames``: draw only the first so many. ``indices``: draw only these frame indices of the plan, in
    this order (an export draws only the frames inside its overlay clips; ``sink`` gets each one's plan index).
    A sink that returns False stops the stream there (FFmpeg ended first). Returns {"frames" (handed on),
    "seconds", "workers"}."""
    if pixel_format not in PIXEL_FORMATS:
        raise OverlayError(f"pixel_format is one of {', '.join(PIXEL_FORMATS)}.")
    compiled = compile_plan(plan)
    if indices is not None:
        indices = [int(item) for item in indices]
        if any(not 0 <= item < MAX_DURATION_MS for item in indices):
            raise OverlayError("A frame index to draw is outside the plan.")
        total = len(indices)
    else:
        total = frame_count(compiled) if frames is None else max(0, min(int(frames), frame_count(compiled)))
    if total == 0:
        return {"frames": 0, "seconds": 0.0, "workers": 0}

    def plan_index(position: int) -> int:
        return position if indices is None else indices[position]

    workers = physical_cores() if workers is None else max(0, int(workers))
    workers = min(workers, max(1, math.ceil(total / max(1, chunk)))) if workers else 0
    chunk = max(1, int(chunk))
    started = time.monotonic()
    deadline = None if time_limit_s is None else started + float(time_limit_s)
    last_report = [0.0]

    def check():
        if cancel is not None and cancel.is_set():
            raise OverlayCancelled("The overlay render was cancelled.")
        if deadline is not None and time.monotonic() > deadline:
            raise OverlayError(f"The overlay took longer than its limit of {time_limit_s:g} seconds; it was stopped.")

    def report(done):
        now = time.monotonic()
        if progress is not None and (done == total or now - last_report[0] >= 0.25):
            last_report[0] = now
            progress(done, total)

    if workers == 0:
        drawer = OverlayDrawer(compiled, threads=threads)
        try:
            out = (np.empty((compiled["height"], compiled["width"], 4), np.uint8) if pixel_format == "rgba" else
                   np.empty(frame_bytes(compiled["width"], compiled["height"], pixel_format), np.uint8))
            done = 0
            for frame in range(total):
                check()
                drawer.draw(plan_index(frame), out, pixel_format)
                if sink(plan_index(frame), memoryview(out).cast("B")) is False:
                    break
                done = frame + 1
                report(done)
        finally:
            drawer.close()
        return {"frames": done, "seconds": time.monotonic() - started, "workers": 0}

    from multiprocessing import shared_memory
    size = frame_bytes(compiled["width"], compiled["height"], pixel_format)
    slots = max(2, min(2 * chunk, (memory_mb * 1024 * 1024) // (workers * size)))
    context = multiprocessing.get_context("spawn")
    stop = context.Event()
    errors = context.Queue()
    rings, processes, views = [], [], []
    try:
        for index in range(workers):
            shm = shared_memory.SharedMemory(create=True, size=slots * size)
            rings.append({"shm": shm, "free": context.Semaphore(slots), "filled": context.Semaphore(0), "count": 0})
        for index, ring in enumerate(rings):
            process = context.Process(target=_worker_main, name=f"cutroom-overlay-{index}", daemon=True,
                                      args=(compiled, index, workers, chunk, total, ring["shm"].name, slots,
                                            ring["free"], ring["filled"], stop, errors, threads, pixel_format,
                                            indices))
            process.start()
            _guard(process)
            processes.append(process)
        views = [memoryview(ring["shm"].buf) for ring in rings]
        done = 0
        for frame in range(total):
            index = (frame // chunk) % workers
            ring = rings[index]
            while not ring["filled"].acquire(timeout=POLL_S):
                check()
                _raise_worker_error(errors, processes)
            check()
            slot = ring["count"] % slots
            ring["count"] += 1
            if sink(plan_index(frame), views[index][slot * size:(slot + 1) * size]) is False:
                break
            ring["free"].release()
            done = frame + 1
            report(done)
        return {"frames": done, "seconds": time.monotonic() - started, "workers": workers}
    finally:
        stop.set()
        for ring in rings:
            ring["free"].release()  # A process waiting for a free slot sees the stop at once.
        for process in processes:
            process.join(timeout=5)
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        for view in views:
            view.release()
        for ring in rings:
            ring["shm"].close()
            ring["shm"].unlink()
        errors.cancel_join_thread()
        errors.close()


def _guard(process) -> None:
    """A drawing process ends with Cutroom (proc_guard's job object) even if Cutroom is killed."""
    try:
        import proc_guard
        proc_guard.guard_pid(process.pid)
    except Exception as quiet_error:  # noqa: BLE001 - guarding is a safety net; the render goes on without it.
        logging.getLogger("cutroom").warning(
            'A drawing process could not be guarded (it may outlive Cutroom): %s', quiet_error)
        pass


def _raise_worker_error(errors, processes) -> None:
    try:
        index, text = errors.get_nowait()
    except queue.Empty:
        for number, process in enumerate(processes):
            if not process.is_alive() and process.exitcode not in (0, None):
                raise OverlayError(f"Overlay drawing process {number + 1} stopped (exit code {process.exitcode}).")
        return
    last = text.strip().splitlines()[-1] if text.strip() else "unknown error"
    raise OverlayError(f"Overlay drawing process {index + 1} failed: {last}")


# ------------------------------------------------------------------------------------- over a video
def choose_encoder(width: int, height: int, encoder: str = "auto") -> str:
    """"auto": the hardware H.264 encoder this PC's operation test confirmed (hardware.py; h264_nvenc on the
    RTX 2060), else libx264. A named encoder is used as given."""
    if encoder != "auto":
        return encoder
    try:
        import hardware
        record = hardware.cached_probe() or hardware.probe(codecs=("h264",))
        name = hardware.confirmed_encoder(record, "h264")
        if name and hardware.fits(name, width, height):
            return name
    except Exception:  # noqa: BLE001 - no tested hardware encoder: software.
        pass
    return "libx264"


def encoder_args(encoder: str) -> list[str]:
    if encoder == "libx264":
        return list(SOFTWARE_ARGS)
    import hardware
    if encoder not in hardware.ENCODER_ARGS:
        raise OverlayError(f"Unknown video encoder {encoder!r}.")
    return list(hardware.ENCODER_ARGS[encoder])


def overlay_command(ffmpeg: str, video: str, output: str, compiled: dict, video_args: list[str],
                    pixel_format: str = "rgba") -> list[str]:
    """FFmpeg reads the video and the overlay's raw frames from its standard input (RGBA; or yuva420p made by the
    drawing processes), fits the video to the overlay's size (cover, centred), puts the overlay on top and
    encodes; the sound is copied."""
    w, h = compiled["width"], compiled["height"]
    num, den = compiled["fps"]
    if pixel_format == "yuva420p":   # already in the video's planes: no conversion inside FFmpeg
        over = "[base]format=yuv420p[main];[main][1:v]overlay=format=yuv420:eof_action=pass:shortest=0[v]"
    else:
        over = "[base][1:v]overlay=format=auto:eof_action=pass:shortest=0[v]"
    graph = (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={num}/{den}[base];"
             + over)
    return [ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-i", str(video),
            "-thread_queue_size", "64", "-f", "rawvideo", "-pix_fmt", pixel_format, "-s", f"{w}x{h}",
            "-framerate", f"{num}/{den}", "-i", "pipe:0", "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
            *video_args, "-c:a", "copy", "-movflags", "+faststart", str(output)]


def render_over_video(plan: dict, video, output, *, encoder: str = "auto", video_args: list[str] | None = None,
                      workers: int | None = None, chunk: int = DEFAULT_CHUNK, memory_mb: int = DEFAULT_MEMORY_MB,
                      cancel=None, progress=None, time_limit_s: float | None = DEFAULT_TIME_LIMIT_S,
                      ffmpeg: str | None = None, pixel_format: str = "rgba") -> dict:
    """Put the overlay over ``video`` and encode ``output`` (an .mp4). The file appears only when complete
    (written to a part file, then renamed); a cancel or an error leaves nothing. Returns the timing report.
    ``pixel_format``: what the drawing processes send FFmpeg. "rgba" (the default: FFmpeg converts it with its
    own SIMD code) or "yuva420p" (converted in the drawing processes: 37 % fewer bytes through the pipe, but it
    was not faster end to end on the loaded PC of 15 Nov 2026 - docs/OVERLAY.md section 4; measure again on a
    quiet PC)."""
    compiled = compile_plan(copy.deepcopy(plan))
    output = Path(output)
    if ffmpeg is None:
        import media_engine
        ffmpeg = media_engine.discover_tools()[0]
    chosen = choose_encoder(compiled["width"], compiled["height"], encoder) if video_args is None else "custom"
    args = video_args if video_args is not None else encoder_args(chosen)
    part = output.with_name(output.stem + ".part" + output.suffix)
    command = overlay_command(ffmpeg, str(video), str(part), compiled, args, pixel_format)
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        import proc_guard
        start = proc_guard.popen
    except ImportError:
        start = subprocess.Popen
    started = time.monotonic()
    process = start(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    bufsize=0, **options)
    tail = []
    reader = threading.Thread(target=lambda: tail.extend(process.stderr.read().decode("utf-8", "replace")
                                                         .splitlines()[-20:]), daemon=True)
    reader.start()
    ended_early = [False]

    def sink(_index, view):
        try:
            while len(view):  # An unbuffered pipe may take part of a frame at a time.
                view = view[process.stdin.write(view) or 0:]
        except (BrokenPipeError, OSError):
            ended_early[0] = True  # FFmpeg stopped reading: the video ended first, or FFmpeg failed (seen below).
            return False
        return True

    ok = False
    try:
        report = stream_frames(compiled, sink, workers=workers, chunk=chunk, memory_mb=memory_mb, cancel=cancel,
                               progress=progress, time_limit_s=time_limit_s, pixel_format=pixel_format)
        try:
            process.stdin.close()
        except OSError:
            pass
        remaining = None if time_limit_s is None else max(1.0, time_limit_s - (time.monotonic() - started))
        code = process.wait(timeout=remaining)
        reader.join(timeout=5)
        if code != 0:
            raise OverlayError("FFmpeg could not put the overlay on the video: " + (" ".join(tail[-3:]) or
                                                                                   f"exit code {code}"))
        os.replace(part, output)
        ok = True
        report.update(output=str(output), encoder=chosen, total_seconds=time.monotonic() - started,
                      video_ended_first=ended_early[0])
        return report
    except subprocess.TimeoutExpired:
        raise OverlayError(f"FFmpeg took longer than the limit of {time_limit_s:g} seconds; it was stopped.") from None
    finally:
        if not ok:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=10)
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
        reader.join(timeout=5)
        for pipe in (process.stdin, process.stderr):
            try:
                pipe.close()
            except OSError:
                pass
