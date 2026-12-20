"""Sprite layers: a still graphic's effects run on the part of the canvas it can reach, not on the whole canvas.

A title, a word or a line is a small picture on a canvas-sized transparent raster. Before this, every exported
frame ran the layer's Transform, Fade and Draw On over the whole canvas (2160 x 4096 = 8.8 million pixels for a
vertical 4K video) and overlaid the whole canvas, even where nothing is drawn (the owner's 21-second motion title,
14 November 2026: about 25 seconds per frame).

Only on the fast export path (media_engine.fast_effects, Export Media's default): the layer's picture is cut to a
box that holds everything the layer can show during the clip - the raster's drawn pixels, grown by each blur and
mapped by each transform at every frame - plus a transparent margin, and it is overlaid at the box's place. Outside
the box the layer is fully transparent on every frame, so the overlay there changes nothing; inside it the same
filters run on the same pixels. Transform's warp gets the box's corners on the canvas, so it maps the same points
(the warp's sub-pixel rounding may differ by a level on single edge pixels; tests/test_sprite_layers.py).

Anything this does not understand (other effects, masks, track mattes, groups, blend modes, transitions, paused
frames) keeps the whole canvas: plan() answers None."""

from __future__ import annotations

import math
import os
import threading

from effects import EFFECT_SPECS, effect_value

ENABLED = True       # Tests turn it off to render the old graph.
MARGIN = 4           # Transparent pixels kept around everything the layer can show (resampling reach + rounding).
SAMPLE_LIMIT = 20000  # Frames of a transform sampled for its box; a longer animated clip keeps the whole canvas.
POINTWISE = {"color", "white_balance", "lut", "curves", "color_wheels", "hsl_secondary", "fade"}
GEOMETRY = ("x", "y", "scale", "rotation", "anchor_x", "anchor_y")
_BOXES: dict = {}
_BOXES_LOCK = threading.Lock()


def raster_box(path) -> tuple[int, int, int, int, int, int] | None:
    """(left, top, right, bottom, width, height) of the raster's pixels with any alpha (right / bottom exclusive)
    and the raster's size; (0, 0, 0, 0, w, h) when it is fully transparent; None when it cannot be read.
    Remembered per file version (path, size, modification time)."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(path)), stat.st_size, stat.st_mtime_ns)
    with _BOXES_LOCK:
        if key in _BOXES:
            return _BOXES[key]
    try:
        import numpy as np
        from PySide6.QtGui import QImage
        image = QImage(str(path))
        if image.isNull():
            return None
        image = image.convertToFormat(QImage.Format.Format_Alpha8)
        width, height, stride = image.width(), image.height(), image.bytesPerLine()
        alpha = np.frombuffer(image.constBits(), np.uint8, count=stride * height).reshape(height, stride)[:, :width]
        rows, columns = np.flatnonzero(alpha.any(axis=1)), np.flatnonzero(alpha.any(axis=0))
    except Exception:  # noqa: BLE001 - an unreadable raster only keeps the whole canvas.
        return None
    box = ((int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1, width, height)
           if len(rows) else (0, 0, 0, 0, width, height))
    with _BOXES_LOCK:
        if len(_BOXES) > 4096:
            _BOXES.clear()
        _BOXES[key] = box
    return box


def _union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _grow(box, amount: float):
    return None if box is None else (box[0] - amount, box[1] - amount, box[2] + amount, box[3] + amount)


def _mapped(box, x, y, scale, rotation, anchor_x, anchor_y, project, width, height):
    """The box after Transform's map: anchor + move + scale x R(angle) x (point - anchor), in canvas pixels."""
    angle = math.radians(rotation)
    cosine, sine = math.cos(angle), math.sin(angle)
    ax, ay = anchor_x * width, anchor_y * height
    mx, my = x * width / project.width, y * height / project.height
    xs, ys = [], []
    for px, py in ((box[0], box[1]), (box[2], box[1]), (box[0], box[3]), (box[2], box[3])):
        dx, dy = px - ax, py - ay
        xs.append(ax + mx + scale * (dx * cosine - dy * sine))
        ys.append(ay + my + scale * (dx * sine + dy * cosine))
    return (min(xs), min(ys), max(xs), max(ys))


def _transform_box(effect, box, clip, project, width, height):
    """Union of the transformed box over every frame of the clip (one frame when nothing moves); None when the
    clip is too long to sample."""
    values = {**EFFECT_SPECS["transform"]["defaults"], **effect.params}
    animated = [name for name in GEOMETRY if effect.keyframes.get(name)]
    if not animated:
        return _mapped(box, *(float(values[name]) for name in GEOMETRY), project, width, height)
    period = 1000 / float(project.frame_rate)
    frames = math.ceil(clip.duration_ms / period) + 1
    if frames > SAMPLE_LIMIT:
        return None
    offset = getattr(clip, "effect_offset_ms", 0)
    result = None
    for frame in range(frames):
        at = frame * period + offset
        sample = [float(effect_value(effect, name, at)) if name in animated else float(values[name])
                  for name in GEOMETRY]
        result = _union(result, _mapped(box, *sample, project, width, height))
    return result


def _blur_reach(effect, values, ratio: float) -> float:
    """How far a Gaussian blur of this effect can spread a pixel (its tail stays under half a level beyond)."""
    keys = effect.keyframes.get("radius") or []
    radius = max([float(values.get("radius", 0) or 0), *(float(key.value) for key in keys)])
    sigma = radius * ratio
    return math.ceil(6 * sigma) + 4 if sigma > 0 else 0


def _transform_is_pointwise(effect, values) -> bool:
    """Opacity only: the fast path's Transform is then an alpha gain (no geometry filter). A moved anchor with no
    move, scale 1 and no turn maps every point to itself, so it is opacity only too (fast_effects.still_identity)."""
    from fast_effects import still_identity
    return not any(effect.keyframes.get(name) for name in GEOMETRY) and still_identity(values)


SCALE_POPS = True  # Decision 66: a keyed Transform that only moves and scales is a resize and a moving overlay.
POP_TAIL = POINTWISE  # Effects that may follow such a Transform (they take pictures of any size).


def pop_index(effects, prefix: int) -> int | None:
    """The index of the keyed Transform that can be drawn as a resize + a moving overlay (decision 66, 15 Nov
    2026: "use both"): it moves and scales only (no turning, a still anchor), it is the only keyed Transform after
    the effects run once, and only pointwise effects (Fade, colour) or opacity-only Transforms follow it. None when
    there is no such Transform; the whole-box warp is used then."""
    if not SCALE_POPS:
        return None
    found = None
    for number, effect in enumerate(effects):
        if number < prefix:
            continue
        values = {**EFFECT_SPECS.get(effect.kind, {}).get("defaults", {}), **getattr(effect, "params", {})}
        if effect.kind == "transform" and any(effect.keyframes.get(name) for name in GEOMETRY):
            if found is not None or effect.keyframes.get("rotation") or float(values["rotation"]) % 360 \
                    or effect.keyframes.get("anchor_x") or effect.keyframes.get("anchor_y"):
                return None
            found = number
        elif found is not None and not (effect.kind in POP_TAIL or (
                effect.kind == "transform" and _transform_is_pointwise(effect, values))):
            return None
    return found


def plan(effects, prefix: int, clip, project, width: int, height: int, raster,
         pop: int | None = None) -> tuple[int, int, int, int] | None:
    """The sprite box (x, y, w, h) on the render canvas for a still graphic's ``effects`` (the first ``prefix`` run
    once on the whole canvas before the still is cloned; the rest run on the box every frame), or None to keep the
    whole canvas. ``raster`` is raster_box() of its picture. With ``pop`` (pop_index) the box only holds the
    picture before that Transform: the Transform resizes the box and the overlay moves it."""
    if not ENABLED or raster is None:
        return None
    left, top, right, bottom, raster_w, raster_h = raster
    if right <= left or bottom <= top or raster_w <= 0 or raster_h <= 0:
        return None
    # The fit: scale to the canvas keeping the aspect (force_original_aspect_ratio=decrease), centred.
    factor = min(width / raster_w, height / raster_h)
    pad_x, pad_y = (width - raster_w * factor) / 2, (height - raster_h * factor) / 2
    reach = 3 + math.ceil(2 / factor)  # The fit's bicubic kernel, in canvas pixels.
    box = (pad_x + left * factor - reach, pad_y + top * factor - reach,
           pad_x + right * factor + reach, pad_y + bottom * factor + reach)
    ratio = width / project.width
    covered = box
    for number, effect in enumerate(effects):
        if number == pop:
            break
        values = {**EFFECT_SPECS.get(effect.kind, {}).get("defaults", {}), **getattr(effect, "params", {})}
        once = number < prefix
        if getattr(effect, "members", None):
            return None  # A mask run.
        if effect.kind in POINTWISE:
            pass
        elif effect.kind in ("blur", "glow"):
            box = _grow(box, _blur_reach(effect, values, ratio))
        elif effect.kind == "draw_on":
            pass  # The alpha times a factor: never more than the layer had.
        elif effect.kind == "transform":
            if not _transform_is_pointwise(effect, values):
                if not once and not any(effect.keyframes.get(name) for name in GEOMETRY):
                    return None  # A still geometry chain per frame is built for the whole canvas.
                box = _transform_box(effect, box, clip, project, width, height)
                if box is None:
                    return None
                box = _grow(box, 3)  # Bilinear resampling and the warp's sub-pixel rounding.
        else:
            return None
        covered = _union(covered, box)
    x0 = max(0, math.floor(covered[0]) - MARGIN)
    y0 = max(0, math.floor(covered[1]) - MARGIN)
    x1 = min(width, math.ceil(covered[2]) + MARGIN)
    y1 = min(height, math.ceil(covered[3]) + MARGIN)
    x0, y0 = x0 // 2 * 2, y0 // 2 * 2  # Even places and sizes: the overlay never shifts a subsampled format.
    x1, y1 = min(width, -(-x1 // 2) * 2), min(height, -(-y1 // 2) * 2)
    if x1 - x0 < 16 or y1 - y0 < 16:
        x1, y1 = min(width, max(x1, x0 + 16)), min(height, max(y1, y0 + 16))
        x0, y0 = max(0, x1 - max(16, x1 - x0)), max(0, y1 - max(16, y1 - y0))
    if pop is None and (x1 - x0) * (y1 - y0) > 0.8 * width * height:
        return None  # Nearly the whole canvas: nothing to gain.
    return x0, y0, x1 - x0, y1 - y0
