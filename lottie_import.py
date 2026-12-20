"""Lottie import (plan v2 Phase C): animated vector graphics (.json / .lottie) as transparent clips.

A Lottie file - the bodymovin JSON that After Effects, Figma, LottieFiles, Synfig and others write, or a
.lottie zip holding that JSON and its pictures - becomes a Graphic source of kind "lottie": project.Source
with the file as its path and ``graphic.lottie`` = the record of probe_lottie (the file's SHA-256, rate,
length, size, what is not drawn). Cutroom draws it itself with Qt (QPainterPath on a QImage, no new
dependency), frame by frame through graphics_renderer.render_graphic, so it is an animated graphic like
noise or particles: an image sequence (f%06d.png at the sequence rate) in the project's raster cache,
keyed by the file's hash, the raster size, the rate and the frame count (graphics_renderer.raster_digest),
so a second export or a re-import of the same file is instant; a paused frame draws just one frame.
Areas without a layer stay transparent. The animation is fitted (aspect kept, centred) into the graphic's
box, which the import sets to the whole sequence.

Drawn: shape layers (bezier paths, rectangles, ellipses, polystars, fills, strokes with dashes, linear
and radial gradients, trim paths, group transforms), solid, image (from the .lottie zip, a data: URL or
a file beside the JSON), null and precomp layers (with time remap), transforms with keyframes and
Lottie's bezier easing (anchor, position with motion paths, scale, rotation, skew, opacity), masks (add,
subtract, intersect, inverted) and track mattes (alpha and luma, both inverted too).
Listed and not drawn (the import still succeeds; ``report`` words it): text layers, layer effects,
layer styles, expressions, blend modes, repeaters, rounded corners, merge / offset / pucker / zig-zag /
twist modifiers, 3D, camera, audio, data and adjustment layers, polystar roundness, auto-orient.
"""

from __future__ import annotations

import base64
import json
import math
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient, QTransform)

LOTTIE_EXTENSIONS = frozenset({".json", ".lottie"})
LOTTIE_KEYS = ("v", "fr", "ip", "op", "layers")
MAX_BYTES = 64 * 1024 * 1024
MAX_DEPTH = 24  # Precomps inside precomps.
MAX_LAYERS = 4000
KAPPA = 0.5522847498307936  # A quarter circle as one cubic.
LINEAR = (0.0, 0.0, 1.0, 1.0)
_SAMPLES = 24  # Points per cubic when measuring its length (trim paths).

# Layer types (ty) Cutroom draws, and the plain words for the ones it lists instead.
_DRAWN_LAYERS = {0: "precomp", 1: "solid", 2: "image", 3: "null", 4: "shape"}
_LISTED_LAYERS = {5: "text layers", 6: "audio layers", 7: "video placeholder layers", 8: "image sequence layers",
                  9: "video layers", 10: "image placeholder layers", 11: "guide layers", 12: "adjustment layers",
                  13: "camera layers", 14: "light layers", 15: "data layers"}
_LISTED_SHAPES = {"rp": "repeaters", "rd": "rounded corners", "mm": "merge paths", "op": "offset paths",
                  "pb": "pucker and bloat", "zz": "zig zag", "tw": "twist"}
_MASK_MODES = {"a": "add", "s": "subtract", "i": "intersect", "n": "none"}


class LottieError(ValueError):
    """A file that is not a Lottie animation Cutroom can read (worded for the owner)."""


# ----- animated values -------------------------------------------------------------------------------------------


def _progress(u: float, ease: tuple) -> float:
    """Lottie's keyframe easing: the y of the cubic bezier (0,0) (ox,oy) (ix,iy) (1,1) at x = ``u``."""
    if ease == LINEAR or u <= 0.0 or u >= 1.0:
        return min(1.0, max(0.0, u))
    ox, oy, ix, iy = ease
    # Newton on x(t) = u, then bisection when it does not settle (the usual CSS cubic-bezier solver).
    t = u
    for _ in range(8):
        mt = 1.0 - t
        x = 3 * mt * mt * t * ox + 3 * mt * t * t * ix + t * t * t
        slope = 3 * mt * mt * ox + 6 * mt * t * (ix - ox) + 3 * t * t * (1 - ix)
        if abs(x - u) < 1e-6:
            break
        if abs(slope) < 1e-6:
            break
        t -= (x - u) / slope
    if not 0.0 <= t <= 1.0 or abs(3 * (1 - t) ** 2 * t * ox + 3 * (1 - t) * t * t * ix + t ** 3 - u) > 1e-4:
        low, high, t = 0.0, 1.0, u
        for _ in range(40):
            mt = 1.0 - t
            x = 3 * mt * mt * t * ox + 3 * mt * t * t * ix + t * t * t
            if abs(x - u) < 1e-6:
                break
            if x < u:
                low = t
            else:
                high = t
            t = (low + high) / 2
    mt = 1.0 - t
    return 3 * mt * mt * t * oy + 3 * mt * t * t * iy + t * t * t


def _bezier_point(a, c1, c2, b, t: float) -> tuple[float, float]:
    mt = 1.0 - t
    w0, w1, w2, w3 = mt * mt * mt, 3 * mt * mt * t, 3 * mt * t * t, t * t * t
    return (w0 * a[0] + w1 * c1[0] + w2 * c2[0] + w3 * b[0], w0 * a[1] + w1 * c1[1] + w2 * c2[1] + w3 * b[1])


def _blend(a, b, u: float, ease: list, to, ti):
    """``a`` -> ``b`` at ``u`` (0..1): numbers, lists (per-dimension easing; ``to`` / ``ti`` make a motion
    path for positions), bezier shapes (vertex by vertex) and gradient colour lists."""
    if isinstance(a, (int, float)):
        return a + (b - a) * _progress(u, ease[0])
    if isinstance(a, dict):
        f = _progress(u, ease[0])
        out = {"c": a.get("c", False)}
        for key in ("v", "i", "o"):
            left, right = a.get(key) or [], b.get(key) or []
            out[key] = [[x + (y - x) * f for x, y in zip(p, q)] for p, q in zip(left, right)]
        return out
    if to and ti and len(a) >= 2 and len(b) >= 2:
        f = _progress(u, ease[0])
        c1 = (a[0] + to[0], a[1] + to[1])
        c2 = (b[0] + ti[0], b[1] + ti[1])
        x, y = _bezier_point(a, c1, c2, b, f)
        return [x, y, *a[2:]]
    out = []
    for index, (x, y) in enumerate(zip(a, b)):
        out.append(x + (y - x) * _progress(u, ease[index] if index < len(ease) else ease[0]))
    return out


class Prop:
    """One animatable Lottie value: a number, a list of numbers, a bezier shape or a gradient's colours.
    ``keyframes`` = [(frame, start, end, easing per dimension, hold, to, ti)] in frame order."""

    __slots__ = ("value", "keyframes")

    def __init__(self, value=None, keyframes=None):
        self.value = value
        self.keyframes = keyframes or []

    @property
    def animated(self) -> bool:
        return bool(self.keyframes)

    def at(self, frame: float):
        keys = self.keyframes
        if not keys:
            return self.value
        if frame <= keys[0][0]:
            return keys[0][1]
        if frame >= keys[-1][0]:
            return keys[-1][1]
        for index in range(len(keys) - 1):
            t0, start, end, ease, hold, to, ti = keys[index]
            t1 = keys[index + 1][0]
            if frame < t1:
                if hold or t1 <= t0:
                    return start
                return _blend(start, end, (frame - t0) / (t1 - t0), ease, to, ti)
        return keys[-1][1]


class SplitProp:
    """A position given as separate X and Y values (``"s": true``)."""

    __slots__ = ("x", "y")

    def __init__(self, x: Prop, y: Prop):
        self.x, self.y = x, y

    @property
    def animated(self) -> bool:
        return self.x.animated or self.y.animated

    def at(self, frame: float):
        return [_number(self.x.at(frame)), _number(self.y.at(frame))]


def _number(value, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list) and value and isinstance(value[0], (int, float)):
        return float(value[0])
    return default


def _vector(value, default) -> list[float]:
    if isinstance(value, (int, float)):
        return [float(value)] * len(default)
    if isinstance(value, list) and value and all(isinstance(v, (int, float)) for v in value):
        out = [float(v) for v in value]
        return out + list(default[len(out):]) if len(out) < len(default) else out
    return list(default)


def _colour(value) -> list[float]:
    """[r, g, b, (a)] in 0..1 (old bodymovin files wrote 0..255)."""
    if isinstance(value, dict):  # Some exporters nest the array once more.
        value = value.get("k", value)
    if not isinstance(value, list) or len(value) < 3 or not all(isinstance(v, (int, float)) for v in value):
        return [0.0, 0.0, 0.0]
    out = [float(v) for v in value[:4]]
    if max(out[:3]) > 1.0:
        out = [v / 255.0 for v in out[:3]] + out[3:]
    return out


def _shape_value(value) -> dict:
    if isinstance(value, list) and value and isinstance(value[0], dict):
        value = value[0]
    if not isinstance(value, dict):
        return {"c": False, "v": [], "i": [], "o": []}
    vertices = [list(map(float, p[:2])) for p in value.get("v") or [] if isinstance(p, list) and len(p) >= 2]
    count = len(vertices)

    def tangents(key):
        raw = value.get(key) or []
        out = [list(map(float, p[:2])) if isinstance(p, list) and len(p) >= 2 else [0.0, 0.0] for p in raw]
        return (out + [[0.0, 0.0]] * count)[:count]
    return {"c": bool(value.get("c", False)), "v": vertices, "i": tangents("i"), "o": tangents("o")}


def _convert(value, kind: str, default):
    if kind == "scalar":
        return _number(value, _number(default))
    if kind == "vector":
        return _vector(value, default)
    if kind == "colour":
        return _colour(value)
    if kind == "shape":
        return _shape_value(value)
    if kind == "gradient":
        return [float(v) for v in value if isinstance(v, (int, float))] if isinstance(value, list) else list(default)
    return value


def _ease_of(key: dict, dims: int) -> list[tuple]:
    out_tangent, in_tangent = key.get("o"), key.get("i")

    def numbers(side, axis):
        if not isinstance(side, dict):
            return []
        raw = side.get(axis)
        if isinstance(raw, (int, float)):
            return [float(raw)]
        if isinstance(raw, list):
            return [float(v) for v in raw if isinstance(v, (int, float))]
        return []
    ox, oy = numbers(out_tangent, "x"), numbers(out_tangent, "y")
    ix, iy = numbers(in_tangent, "x"), numbers(in_tangent, "y")
    if not (ox and oy and ix and iy):
        return [LINEAR]
    eases = []
    for index in range(max(1, dims)):
        def pick(values):
            return values[index] if index < len(values) else values[0]
        ease = (min(1.0, max(0.0, pick(ox))), pick(oy), min(1.0, max(0.0, pick(ix))), pick(iy))
        eases.append(LINEAR if ease == LINEAR else ease)
    return eases


def _prop(data, kind: str, default, notes: "_Notes | None" = None, layer: str = "") -> Prop:
    """An animatable property of ``kind`` ("scalar", "vector", "colour", "shape", "gradient")."""
    if data is None:
        return Prop(_convert(default, kind, default))
    if not isinstance(data, dict):
        return Prop(_convert(data, kind, default))
    if notes is not None and isinstance(data.get("x"), str) and data["x"].strip():
        notes.add("expressions", layer)
    raw = data.get("k", default)
    keyed = isinstance(raw, list) and raw and isinstance(raw[0], dict) and "t" in raw[0]
    if not keyed:
        return Prop(_convert(raw, kind, default))
    dims = len(default) if kind == "vector" and isinstance(default, list) else 1
    keys = []
    for key in raw:
        if not isinstance(key, dict) or "t" not in key:
            continue
        if "s" in key:
            start = _convert(key["s"], kind, default)
        elif keys and keys[-1][2] is not None:
            start = keys[-1][2]  # Older exports end with {"t": frame} alone: it holds the previous key's end.
        else:
            continue
        end = _convert(key["e"], kind, default) if "e" in key else None
        to = key.get("to") if kind == "vector" else None
        ti = key.get("ti") if kind == "vector" else None
        spatial = (isinstance(to, list) and isinstance(ti, list) and len(to) >= 2 and len(ti) >= 2
                   and all(isinstance(v, (int, float)) for v in (*to[:2], *ti[:2])) and (any(to[:2]) or any(ti[:2])))
        if not spatial:
            to = ti = None
        keys.append([float(key.get("t", 0)), start, end, _ease_of(key, dims), key.get("h") == 1, to, ti])
    keys.sort(key=lambda item: item[0])
    for index, key in enumerate(keys):
        if key[2] is None:
            key[2] = keys[index + 1][1] if index + 1 < len(keys) else key[1]
    if not keys:
        return Prop(_convert(default, kind, default))
    return Prop(keys[0][1], [tuple(key) for key in keys])


def _position(data, notes, layer) -> Prop | SplitProp:
    if isinstance(data, dict) and data.get("s") and ("x" in data or "y" in data):
        return SplitProp(_prop(data.get("x"), "scalar", 0.0, notes, layer),
                         _prop(data.get("y"), "scalar", 0.0, notes, layer))
    return _prop(data, "vector", [0.0, 0.0], notes, layer)


# ----- the parsed animation ----------------------------------------------------------------------------------------


class _Notes:
    """What the file uses that Cutroom does not draw: feature -> the layers it appears in."""

    def __init__(self):
        self.items: dict[str, list[str]] = {}

    def add(self, feature: str, layer: str = "") -> None:
        names = self.items.setdefault(feature, [])
        if layer and layer not in names and len(names) < 20:
            names.append(layer)


@dataclass
class Transform:
    anchor: Prop
    position: Prop | SplitProp
    scale: Prop
    rotation: Prop
    opacity: Prop
    skew: Prop
    skew_axis: Prop

    def matrix(self, frame: float) -> QTransform:
        """Lottie's order (anchor, scale, skew, rotation, position) as a QTransform; later Qt calls act first."""
        a, p = self.anchor.at(frame), self.position.at(frame)
        s, r = self.scale.at(frame), self.rotation.at(frame)
        sk = self.skew.at(frame)
        matrix = QTransform()
        matrix.translate(p[0], p[1])
        if r:
            matrix.rotate(r)
        if sk:
            axis = self.skew_axis.at(frame)
            matrix.rotate(-axis)
            matrix.shear(math.tan(math.radians(-sk)), 0.0)
            matrix.rotate(axis)
        matrix.scale(s[0] / 100.0, s[1] / 100.0)
        matrix.translate(-a[0], -a[1])
        return matrix

    def alpha(self, frame: float) -> float:
        return min(1.0, max(0.0, _number(self.opacity.at(frame), 100.0) / 100.0))


def _transform(data, notes, layer) -> Transform:
    data = data if isinstance(data, dict) else {}
    rotation = data.get("r") if "r" in data else data.get("rz")
    return Transform(_prop(data.get("a"), "vector", [0.0, 0.0], notes, layer),
                     _position(data.get("p"), notes, layer),
                     _prop(data.get("s"), "vector", [100.0, 100.0], notes, layer),
                     _prop(rotation, "scalar", 0.0, notes, layer),
                     _prop(data.get("o"), "scalar", 100.0, notes, layer),
                     _prop(data.get("sk"), "scalar", 0.0, notes, layer),
                     _prop(data.get("sa"), "scalar", 0.0, notes, layer))


@dataclass
class Group:
    items: list
    transform: Transform


@dataclass
class PathShape:
    shape: Prop

    def path_at(self, frame: float):
        return _segments_of(self.shape.at(frame))


@dataclass
class RectShape:
    position: Prop
    size: Prop
    roundness: Prop

    def path_at(self, frame: float):
        p, s = self.position.at(frame), self.size.at(frame)
        w, h = max(0.0, s[0]), max(0.0, s[1])
        x0, y0 = p[0] - w / 2, p[1] - h / 2
        r = min(max(0.0, _number(self.roundness.at(frame))), w / 2, h / 2)
        if r <= 0:
            corners = [(x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)]
            return ([_line(corners[i], corners[(i + 1) % 4]) for i in range(4)], True)
        k = r * KAPPA
        segments = [
            _line((x0 + w, y0 + r), (x0 + w, y0 + h - r)),
            ((x0 + w, y0 + h - r), (x0 + w, y0 + h - r + k), (x0 + w - r + k, y0 + h), (x0 + w - r, y0 + h)),
            _line((x0 + w - r, y0 + h), (x0 + r, y0 + h)),
            ((x0 + r, y0 + h), (x0 + r - k, y0 + h), (x0, y0 + h - r + k), (x0, y0 + h - r)),
            _line((x0, y0 + h - r), (x0, y0 + r)),
            ((x0, y0 + r), (x0, y0 + r - k), (x0 + r - k, y0), (x0 + r, y0)),
            _line((x0 + r, y0), (x0 + w - r, y0)),
            ((x0 + w - r, y0), (x0 + w - r + k, y0), (x0 + w, y0 + r - k), (x0 + w, y0 + r)),
        ]
        return (segments, True)


@dataclass
class EllipseShape:
    position: Prop
    size: Prop

    def path_at(self, frame: float):
        p, s = self.position.at(frame), self.size.at(frame)
        cx, cy, rx, ry = p[0], p[1], max(0.0, s[0]) / 2, max(0.0, s[1]) / 2
        kx, ky = rx * KAPPA, ry * KAPPA
        top, right, bottom, left = (cx, cy - ry), (cx + rx, cy), (cx, cy + ry), (cx - rx, cy)
        return ([(top, (cx + kx, cy - ry), (cx + rx, cy - ky), right),
                 (right, (cx + rx, cy + ky), (cx + kx, cy + ry), bottom),
                 (bottom, (cx - kx, cy + ry), (cx - rx, cy + ky), left),
                 (left, (cx - rx, cy - ky), (cx - kx, cy - ry), top)], True)


@dataclass
class StarShape:
    position: Prop
    outer: Prop
    inner: Prop
    points: Prop
    rotation: Prop
    star: bool

    def path_at(self, frame: float):
        p = self.position.at(frame)
        count = max(3, int(round(_number(self.points.at(frame), 5))))
        outer, inner = _number(self.outer.at(frame)), _number(self.inner.at(frame))
        angle = math.radians(_number(self.rotation.at(frame)) - 90.0)
        step = 2 * math.pi / count
        vertices = []
        for index in range(count):
            turn = angle + index * step
            vertices.append((p[0] + outer * math.cos(turn), p[1] + outer * math.sin(turn)))
            if self.star:
                half = angle + (index + 0.5) * step
                vertices.append((p[0] + inner * math.cos(half), p[1] + inner * math.sin(half)))
        return ([_line(vertices[i], vertices[(i + 1) % len(vertices)]) for i in range(len(vertices))], True)


@dataclass
class Fill:
    colour: Prop
    opacity: Prop
    rule: int


@dataclass
class Stroke:
    colour: Prop
    opacity: Prop
    width: Prop
    cap: int
    join: int
    miter: float
    dashes: list


@dataclass
class GradientFill:
    kind: int
    start: Prop
    end: Prop
    colours: Prop
    count: int
    opacity: Prop
    rule: int


@dataclass
class GradientStroke:
    kind: int
    start: Prop
    end: Prop
    colours: Prop
    count: int
    opacity: Prop
    width: Prop
    cap: int
    join: int
    miter: float
    dashes: list


@dataclass
class Trim:
    start: Prop
    end: Prop
    offset: Prop
    mode: int


@dataclass
class Mask:
    path: Prop
    opacity: Prop
    mode: str
    inverted: bool


@dataclass
class Layer:
    kind: str
    name: str
    index: int | None
    parent: int | None
    in_frame: float
    out_frame: float
    start: float
    stretch: float
    transform: Transform
    masks: list = field(default_factory=list)
    matte: int = 0
    matte_parent: int | None = None
    is_matte: bool = False
    hidden: bool = False
    ref: str = ""
    width: float = 0.0
    height: float = 0.0
    colour: str = "#000000"
    shapes: list = field(default_factory=list)
    time_remap: Prop | None = None

    def shown(self, frame: float) -> bool:
        return self.in_frame <= frame < self.out_frame

    def local(self, frame: float) -> float:
        return (frame - self.start) / (self.stretch or 1.0)


@dataclass
class Animation:
    """A parsed Lottie: what probe_lottie records and draw_frame draws."""
    path: str
    sha256: str
    version: str
    frame_rate: float
    in_frame: float
    out_frame: float
    width: int
    height: int
    name: str
    layers: list
    precomps: dict
    images: dict
    unsupported: dict

    @property
    def duration_ms(self) -> int:
        return max(1, round((self.out_frame - self.in_frame) / self.frame_rate * 1000))

    @property
    def frames(self) -> int:
        return max(1, int(round(self.out_frame - self.in_frame)))


def _line(a, b):
    return (a, a, b, b)


def _segments_of(shape: dict):
    """A Lottie bezier {c, v, i, o} as [(a, c1, c2, b)] cubics (tangents are relative to their vertex)."""
    vertices = shape.get("v") or []
    count = len(vertices)
    if count < 2:
        return ([], False)
    closed = bool(shape.get("c"))
    ins, outs = shape.get("i") or [], shape.get("o") or []
    segments = []
    for k in range(count if closed else count - 1):
        a, b = vertices[k], vertices[(k + 1) % count]
        out_tangent = outs[k] if k < len(outs) else [0.0, 0.0]
        in_tangent = ins[(k + 1) % count] if (k + 1) % count < len(ins) else [0.0, 0.0]
        segments.append(((a[0], a[1]), (a[0] + out_tangent[0], a[1] + out_tangent[1]),
                         (b[0] + in_tangent[0], b[1] + in_tangent[1]), (b[0], b[1])))
    return (segments, closed)


def _shapes(items, notes: _Notes, layer: str) -> list:
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("hd"):
            continue
        kind = item.get("ty")
        if kind == "gr":
            inner = item.get("it") or []
            transform = next((i for i in inner if isinstance(i, dict) and i.get("ty") == "tr"), None)
            out.append(Group(_shapes([i for i in inner if i is not transform], notes, layer),
                             _transform(transform, notes, layer)))
        elif kind == "sh":
            out.append(PathShape(_prop(item.get("ks"), "shape", {"c": False, "v": [], "i": [], "o": []}, notes, layer)))
        elif kind == "rc":
            out.append(RectShape(_prop(item.get("p"), "vector", [0.0, 0.0], notes, layer),
                                 _prop(item.get("s"), "vector", [0.0, 0.0], notes, layer),
                                 _prop(item.get("r"), "scalar", 0.0, notes, layer)))
        elif kind == "el":
            out.append(EllipseShape(_prop(item.get("p"), "vector", [0.0, 0.0], notes, layer),
                                    _prop(item.get("s"), "vector", [0.0, 0.0], notes, layer)))
        elif kind == "sr":
            star = item.get("sy", 1) == 1
            outer_round = _number(_prop(item.get("os"), "scalar", 0.0).at(0))
            inner_round = _number(_prop(item.get("is"), "scalar", 0.0).at(0)) if star else 0.0
            if outer_round or inner_round:
                notes.add("polystar roundness", layer)
            out.append(StarShape(_prop(item.get("p"), "vector", [0.0, 0.0], notes, layer),
                                 _prop(item.get("or"), "scalar", 0.0, notes, layer),
                                 _prop(item.get("ir"), "scalar", 0.0, notes, layer),
                                 _prop(item.get("pt"), "scalar", 5.0, notes, layer),
                                 _prop(item.get("r"), "scalar", 0.0, notes, layer), star))
        elif kind == "fl":
            out.append(Fill(_prop(item.get("c"), "colour", [0.0, 0.0, 0.0], notes, layer),
                            _prop(item.get("o"), "scalar", 100.0, notes, layer), int(item.get("r", 1) or 1)))
        elif kind == "st":
            out.append(Stroke(_prop(item.get("c"), "colour", [0.0, 0.0, 0.0], notes, layer),
                              _prop(item.get("o"), "scalar", 100.0, notes, layer),
                              _prop(item.get("w"), "scalar", 1.0, notes, layer), int(item.get("lc", 2) or 2),
                              int(item.get("lj", 2) or 2), float(item.get("ml", 4) or 4), _dashes(item, notes, layer)))
        elif kind in ("gf", "gs"):
            gradient = item.get("g") if isinstance(item.get("g"), dict) else {}
            count = int(gradient.get("p", 0) or 0)
            colours = _prop(gradient.get("k"), "gradient", [], notes, layer)
            if not count:
                count = len(colours.at(0)) // 4
            common = (int(item.get("t", 1) or 1), _prop(item.get("s"), "vector", [0.0, 0.0], notes, layer),
                      _prop(item.get("e"), "vector", [0.0, 0.0], notes, layer), colours, count,
                      _prop(item.get("o"), "scalar", 100.0, notes, layer))
            if kind == "gf":
                out.append(GradientFill(*common, int(item.get("r", 1) or 1)))
            else:
                out.append(GradientStroke(*common, _prop(item.get("w"), "scalar", 1.0, notes, layer),
                                          int(item.get("lc", 2) or 2), int(item.get("lj", 2) or 2),
                                          float(item.get("ml", 4) or 4), _dashes(item, notes, layer)))
        elif kind == "tm":
            out.append(Trim(_prop(item.get("s"), "scalar", 0.0, notes, layer),
                            _prop(item.get("e"), "scalar", 100.0, notes, layer),
                            _prop(item.get("o"), "scalar", 0.0, notes, layer), int(item.get("m", 1) or 1)))
        elif kind == "tr":
            continue  # A group's transform is read by its group.
        elif kind in _LISTED_SHAPES:
            notes.add(_LISTED_SHAPES[kind], layer)
        elif isinstance(kind, str) and kind:
            notes.add(f"'{kind}' shapes", layer)
    return out


def _dashes(item, notes, layer) -> list:
    dashes = []
    for dash in item.get("d") or []:
        if isinstance(dash, dict) and dash.get("n") in ("d", "g", "o"):
            dashes.append((dash["n"], _prop(dash.get("v"), "scalar", 0.0, notes, layer)))
    return dashes


def _masks(data, notes, layer) -> list:
    masks = []
    for mask in data if isinstance(data, list) else []:
        if not isinstance(mask, dict):
            continue
        mode = str(mask.get("mode", "a") or "a").lower()
        if mode not in _MASK_MODES:
            notes.add("mask modes other than add, subtract and intersect", layer)
            mode = "a"
        masks.append(Mask(_prop(mask.get("pt"), "shape", {"c": True, "v": [], "i": [], "o": []}, notes, layer),
                          _prop(mask.get("o"), "scalar", 100.0, notes, layer), mode, bool(mask.get("inv"))))
    return masks


def _layer(data: dict, notes: _Notes, comp_in: float, comp_out: float) -> Layer | None:
    name = str(data.get("nm") or "")
    kind_code = data.get("ty")
    if kind_code in _LISTED_LAYERS:
        notes.add(_LISTED_LAYERS[kind_code], name)
        return None
    if kind_code not in _DRAWN_LAYERS:
        notes.add("layers of an unknown type", name)
        return None
    kind = _DRAWN_LAYERS[kind_code]
    for key, feature in (("ef", "layer effects"), ("sy", "layer styles")):
        if data.get(key):
            notes.add(feature, name)
    if data.get("bm"):
        notes.add("blend modes", name)
    if data.get("ddd"):
        notes.add("3D layers", name)
    if data.get("ao"):
        notes.add("auto-orient", name)
    layer = Layer(kind, name, data.get("ind") if isinstance(data.get("ind"), int) else None,
                  data.get("parent") if isinstance(data.get("parent"), int) else None,
                  float(data.get("ip", comp_in)), float(data.get("op", comp_out)), float(data.get("st", 0) or 0),
                  float(data.get("sr", 1) or 1), _transform(data.get("ks"), notes, name),
                  _masks(data.get("masksProperties"), notes, name), int(data.get("tt", 0) or 0),
                  data.get("tp") if isinstance(data.get("tp"), int) else None, bool(data.get("td")),
                  bool(data.get("hd")), str(data.get("refId") or ""), float(data.get("w", 0) or 0),
                  float(data.get("h", 0) or 0))
    if kind == "solid":
        layer.width, layer.height = float(data.get("sw", 0) or 0), float(data.get("sh", 0) or 0)
        colour = str(data.get("sc") or "#000000")
        layer.colour = colour if QColor(colour).isValid() else "#000000"
    elif kind == "shape":
        layer.shapes = _shapes(data.get("shapes"), notes, name)
    elif kind == "precomp" and isinstance(data.get("tm"), dict):
        layer.time_remap = _prop(data.get("tm"), "scalar", 0.0, notes, name)
    return layer


def _layers(items, notes: _Notes, comp_in: float, comp_out: float) -> list[Layer]:
    layers = []
    for data in (items if isinstance(items, list) else [])[:MAX_LAYERS]:
        if not isinstance(data, dict):
            continue
        try:
            layer = _layer(data, notes, comp_in, comp_out)
        except (TypeError, ValueError, KeyError, AttributeError):
            notes.add("layers that could not be read", str(data.get("nm") or ""))
            continue
        if layer is not None:
            layers.append(layer)
    return layers


def is_lottie_data(data) -> bool:
    """A JSON value that is a Lottie animation: it has v, fr, ip, op and layers."""
    return isinstance(data, dict) and all(key in data for key in LOTTIE_KEYS) and isinstance(data["layers"], list)


def _load_image(asset: dict, zip_files: dict | None, folder: Path | None) -> QImage | None:
    name, prefix = str(asset.get("p") or ""), str(asset.get("u") or "")
    if not name:
        return None
    image = QImage()
    if name.startswith("data:"):
        _head, _comma, payload = name.partition(",")
        try:
            image.loadFromData(base64.b64decode(payload, validate=False))
        except (ValueError, TypeError):
            return None
    elif zip_files is not None:
        for candidate in (prefix + name, name, Path(name).name):
            data = zip_files.get(candidate.replace("\\", "/").lstrip("./"))
            if data is None:
                data = zip_files.get(Path(candidate).name)
            if data is not None:
                image.loadFromData(data)
                break
    elif folder is not None:
        candidate = folder / prefix / name
        if candidate.is_file():
            image.load(str(candidate))
    return None if image.isNull() else image


def parse_animation(data: dict, *, path: str = "", sha256: str = "", zip_files: dict | None = None,
                    folder: Path | None = None) -> Animation:
    """The Lottie JSON ``data`` as an Animation; LottieError when it is not one."""
    if not is_lottie_data(data):
        raise LottieError("This JSON file is not a Lottie animation (no v / fr / ip / op / layers).")
    frame_rate = float(data.get("fr") or 0)
    if not 0 < frame_rate <= 240:
        raise LottieError("This Lottie animation has no usable frame rate.")
    in_frame, out_frame = float(data.get("ip") or 0), float(data.get("op") or 0)
    if out_frame <= in_frame:
        raise LottieError("This Lottie animation has no length (its out point is not after its in point).")
    width, height = int(data.get("w") or 0), int(data.get("h") or 0)
    if not (1 <= width <= 16384 and 1 <= height <= 16384):
        raise LottieError("This Lottie animation has no usable size (w and h).")
    notes = _Notes()
    if data.get("ddd"):
        notes.add("3D layers", "")
    precomps, images = {}, {}
    missing = []
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict) or not isinstance(asset.get("id"), str):
            continue
        if isinstance(asset.get("layers"), list):
            precomps[asset["id"]] = _layers(asset["layers"], notes, in_frame, out_frame)
        elif asset.get("p"):
            image = _load_image(asset, zip_files, folder)
            if image is None:
                missing.append(str(asset.get("p")))
            else:
                images[asset["id"]] = image
    if missing:
        notes.add("pictures that are missing", ", ".join(missing[:5]))
    layers = _layers(data.get("layers"), notes, in_frame, out_frame)
    return Animation(path, sha256, str(data.get("v") or ""), frame_rate, in_frame, out_frame, width, height,
                     str(data.get("nm") or ""), layers, precomps, images, notes.items)


def read_animation(path) -> Animation:
    """Read a .json or .lottie file as an Animation (LottieError when it is not a Lottie)."""
    from checksums import file_sha256
    file = Path(path)
    try:
        if not file.is_file():
            raise LottieError(f"{file.name} does not exist.")
        if file.stat().st_size > MAX_BYTES:
            raise LottieError(f"{file.name} is larger than 64 MB; Cutroom reads smaller Lottie files.")
        digest = file_sha256(file)
        if file.suffix.lower() == ".lottie" or zipfile.is_zipfile(file):
            return _read_dotlottie(file, digest)
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise LottieError(f"{file.name} could not be read: {error}") from error
    except (ValueError, UnicodeDecodeError) as error:
        if isinstance(error, LottieError):
            raise
        raise LottieError(f"{file.name} is not valid JSON, so it is not a Lottie animation.") from error
    return parse_animation(data, path=str(file), sha256=digest, folder=file.parent)


def _read_dotlottie(file: Path, digest: str) -> Animation:
    try:
        with zipfile.ZipFile(file) as archive:
            names = [n for n in archive.namelist() if not n.endswith("/")]
            files = {}
            for name in names:
                if archive.getinfo(name).file_size > MAX_BYTES:
                    continue
                files[name] = archive.read(name)
    except (zipfile.BadZipFile, OSError, RuntimeError) as error:
        raise LottieError(f"{file.name} is not a .lottie archive that can be opened: {error}") from error
    pictures = {}
    for name, data in files.items():
        pictures[name] = data
        pictures.setdefault(Path(name).name, data)
    ordered = []
    manifest = files.get("manifest.json")
    if manifest is not None:
        try:
            listed = json.loads(manifest.decode("utf-8-sig")).get("animations") or []
            for entry in listed:
                ident = entry.get("id") if isinstance(entry, dict) else None
                if isinstance(ident, str):
                    ordered += [n for n in files if Path(n).stem == ident and n.lower().endswith(".json")]
        except (ValueError, AttributeError, UnicodeDecodeError):
            pass
    ordered += [n for n in files if n.lower().endswith(".json") and n != "manifest.json" and n not in ordered]
    for name in ordered:
        try:
            data = json.loads(files[name].decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            continue
        if is_lottie_data(data):
            return parse_animation(data, path=str(file), sha256=digest, zip_files=pictures, folder=None)
    raise LottieError(f"{file.name} holds no Lottie animation (no JSON with v / fr / ip / op / layers).")


def report(unsupported: dict | list) -> str:
    """One plain sentence about what the file uses that Cutroom does not draw ("" when it draws everything)."""
    if isinstance(unsupported, dict):
        parts = []
        for feature, layers in unsupported.items():
            named = [name for name in layers if name]
            parts.append(f"{feature} ({', '.join(named[:4])}{', ...' if len(named) > 4 else ''})" if named else feature)
    else:
        parts = [str(item) for item in unsupported]
    if not parts:
        return ""
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"This file uses {listed}; Cutroom does not draw these yet. Everything else is drawn."


# ----- drawing -------------------------------------------------------------------------------------------------------


def _blank(size) -> QImage:
    image = QImage(max(1, int(size[0])), max(1, int(size[1])), QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise ValueError("Not enough memory to draw this Lottie layer. Use a smaller sequence.")
    image.fill(Qt.GlobalColor.transparent)
    return image


def _painter(image: QImage) -> QPainter:
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    return painter


def _qcolour(colour: list, alpha: float) -> QColor:
    r, g, b = (min(1.0, max(0.0, v)) for v in colour[:3])
    a = colour[3] if len(colour) > 3 else 1.0
    return QColor.fromRgbF(r, g, b, min(1.0, max(0.0, a * alpha)))


def _qpath(paths: list, rule: int) -> QPainterPath:
    out = QPainterPath()
    out.setFillRule(Qt.FillRule.OddEvenFill if rule == 2 else Qt.FillRule.WindingFill)
    for segments, closed in paths:
        if not segments:
            continue
        out.moveTo(QPointF(*segments[0][0]))
        for _a, c1, c2, b in segments:
            out.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*b))
        if closed:
            out.closeSubpath()
    return out


def _map_path(path, matrix: QTransform):
    m11, m12, m21, m22, dx, dy = matrix.m11(), matrix.m12(), matrix.m21(), matrix.m22(), matrix.dx(), matrix.dy()

    def point(p):
        return (m11 * p[0] + m21 * p[1] + dx, m12 * p[0] + m22 * p[1] + dy)
    segments, closed = path
    return ([tuple(point(p) for p in segment) for segment in segments], closed)


def _arc_table(segment) -> list[float]:
    """Cumulative length at _SAMPLES + 1 points along one cubic."""
    a, c1, c2, b = segment
    table, total, last = [0.0], 0.0, a
    for index in range(1, _SAMPLES + 1):
        point = _bezier_point(a, c1, c2, b, index / _SAMPLES)
        total += math.hypot(point[0] - last[0], point[1] - last[1])
        table.append(total)
        last = point
    return table


def _param_at(table: list[float], target: float) -> float:
    if target <= 0:
        return 0.0
    if target >= table[-1]:
        return 1.0
    for index in range(1, len(table)):
        if table[index] >= target:
            before, after = table[index - 1], table[index]
            inner = (target - before) / (after - before) if after > before else 0.0
            return (index - 1 + inner) / _SAMPLES
    return 1.0


def _split(segment, t: float):
    a, c1, c2, b = segment
    ab = (a[0] + (c1[0] - a[0]) * t, a[1] + (c1[1] - a[1]) * t)
    bc = (c1[0] + (c2[0] - c1[0]) * t, c1[1] + (c2[1] - c1[1]) * t)
    cd = (c2[0] + (b[0] - c2[0]) * t, c2[1] + (b[1] - c2[1]) * t)
    abc = (ab[0] + (bc[0] - ab[0]) * t, ab[1] + (bc[1] - ab[1]) * t)
    bcd = (bc[0] + (cd[0] - bc[0]) * t, bc[1] + (cd[1] - bc[1]) * t)
    mid = (abc[0] + (bcd[0] - abc[0]) * t, abc[1] + (bcd[1] - abc[1]) * t)
    return (a, ab, abc, mid), (mid, bcd, cd, b)


def _sub_segment(segment, t0: float, t1: float):
    if t0 > 0:
        segment = _split(segment, t0)[1]
        t1 = (t1 - t0) / (1 - t0) if t0 < 1 else 1.0
    if t1 < 1:
        segment = _split(segment, t1)[0]
    return segment


def _trim_one(path, tables: list, total: float, a: float, b: float):
    """The piece of ``path`` between length fractions ``a`` and ``b`` (an open path), None when empty."""
    segments, _closed = path
    if total <= 0 or b <= a:
        return None
    la, lb = a * total, b * total
    out, walked = [], 0.0
    for segment, table in zip(segments, tables):
        length = table[-1]
        seg_start, seg_end = walked, walked + length
        walked = seg_end
        if length <= 0 or seg_end <= la or seg_start >= lb:
            continue
        t0 = 0.0 if la <= seg_start else _param_at(table, la - seg_start)
        t1 = 1.0 if lb >= seg_end else _param_at(table, lb - seg_start)
        if t1 > t0:
            out.append(_sub_segment(segment, t0, t1))
    return (out, False) if out else None


def _ranges(start: float, end: float, offset: float) -> list[tuple[float, float]]:
    """Kept length fractions of a trim: [] = nothing, [(0, 1)] = all, two pieces when the range wraps."""
    low, high = min(start, end), max(start, end)
    if high - low >= 1.0:
        return [(0.0, 1.0)]
    if high - low <= 0.0:
        return []
    low, high = low + offset, high + offset
    shift = math.floor(low)
    low, high = low - shift, high - shift
    if high <= 1.0:
        return [(low, high)]
    return [(low, 1.0), (0.0, high - 1.0)]


def _trim_paths(paths: list, trim: Trim, frame: float) -> list:
    ranges = _ranges(_number(trim.start.at(frame)) / 100.0, _number(trim.end.at(frame)) / 100.0,
                     _number(trim.offset.at(frame)) / 360.0)
    if ranges == [(0.0, 1.0)]:
        return paths
    if not ranges:
        return []
    measured = [([_arc_table(s) for s in segments], segments) for segments, _c in paths]
    totals = [sum(table[-1] for table in tables) for tables, _s in measured]
    out = []
    if trim.mode == 2 and len(paths) > 1:
        # "Individually": the paths one after another as one long path.
        grand = sum(totals)
        walked = 0.0
        for path, (tables, _s), total in zip(paths, measured, totals):
            pieces = []
            for low, high in ranges:
                a = (low * grand - walked) / total if total else 0.0
                b = (high * grand - walked) / total if total else 0.0
                piece = _trim_one(path, tables, total, max(0.0, a), min(1.0, b))
                if piece is not None:
                    pieces.append(piece)
            walked += total
            out.extend(_join_wrapped(path, pieces))
        return out
    for path, (tables, _s), total in zip(paths, measured, totals):
        pieces = [p for p in (_trim_one(path, tables, total, low, high) for low, high in ranges) if p is not None]
        out.extend(_join_wrapped(path, pieces))
    return out


def _join_wrapped(path, pieces: list) -> list:
    """A closed path cut by a range that wraps past its start continues through that point: one open path."""
    if len(pieces) == 2 and path[1]:
        return [(pieces[0][0] + pieces[1][0], False)]
    return pieces


def _gradient_brush(item, frame: float, alpha: float) -> QBrush:
    start, end = item.start.at(frame), item.end.at(frame)
    values = item.colours.at(frame) or []
    count = min(item.count, len(values) // 4)
    alphas = [(values[i], values[i + 1]) for i in range(count * 4, len(values) - 1, 2)]

    def alpha_at(offset):
        if not alphas:
            return 1.0
        if offset <= alphas[0][0]:
            return alphas[0][1]
        for (o1, a1), (o2, a2) in zip(alphas, alphas[1:]):
            if offset <= o2:
                return a1 + (a2 - a1) * ((offset - o1) / (o2 - o1) if o2 > o1 else 0.0)
        return alphas[-1][1]
    if item.kind == 2:
        gradient = QRadialGradient(QPointF(start[0], start[1]), math.hypot(end[0] - start[0], end[1] - start[1]))
    else:
        gradient = QLinearGradient(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
    for index in range(count):
        offset = min(1.0, max(0.0, values[index * 4]))
        colour = _qcolour(values[index * 4 + 1:index * 4 + 4], alpha * alpha_at(offset))
        gradient.setColorAt(offset, colour)
    if count == 0:
        gradient.setColorAt(0.0, QColor.fromRgbF(0, 0, 0, alpha))
    return QBrush(gradient)


def _pen(item, frame: float, brush: QBrush) -> QPen | None:
    width = _number(item.width.at(frame))
    if width <= 0:
        return None
    caps = {1: Qt.PenCapStyle.FlatCap, 2: Qt.PenCapStyle.RoundCap, 3: Qt.PenCapStyle.SquareCap}
    joins = {1: Qt.PenJoinStyle.MiterJoin, 2: Qt.PenJoinStyle.RoundJoin, 3: Qt.PenJoinStyle.BevelJoin}
    pen = QPen(brush, width, Qt.PenStyle.SolidLine, caps.get(item.cap, Qt.PenCapStyle.RoundCap),
               joins.get(item.join, Qt.PenJoinStyle.RoundJoin))
    pen.setMiterLimit(max(1.0, float(item.miter)))
    pattern, offset = [], 0.0
    for name, prop in item.dashes:
        value = max(0.0, _number(prop.at(frame)))
        if name == "o":
            offset = value
        else:
            pattern.append(value / width)
    if pattern:
        if len(pattern) % 2:
            pattern = pattern * 2
        if sum(pattern) > 0:
            pen.setDashPattern([max(0.0, v) for v in pattern])
            pen.setDashOffset(offset / width)
    return pen


def _draw_shapes(painter: QPainter, items: list, frame: float, matrix: QTransform, alpha: float) -> list:
    """Draw a group's items (``matrix``: its local space -> the picture) and return its paths in local space,
    so the styles of an enclosing group draw them too, as After Effects does."""
    paths, styles = [], []
    for item in items:
        if isinstance(item, Group):
            local = item.transform.matrix(frame)
            child_paths = _draw_shapes(painter, item.items, frame, local * matrix, alpha * item.transform.alpha(frame))
            paths.extend(_map_path(path, local) for path in child_paths)
        elif isinstance(item, (PathShape, RectShape, EllipseShape, StarShape)):
            paths.append(item.path_at(frame))
        elif isinstance(item, Trim):
            paths = _trim_paths(paths, item, frame)
        elif isinstance(item, (Fill, Stroke, GradientFill, GradientStroke)):
            styles.append((len(paths), item))
    if styles and paths:
        painter.save()
        painter.setTransform(matrix)
        for count, style in reversed(styles):  # The first listed style is drawn on top.
            opacity = alpha * min(1.0, max(0.0, _number(style.opacity.at(frame), 100.0) / 100.0))
            if opacity <= 0 or count == 0:
                continue
            if isinstance(style, (Fill, GradientFill)):
                brush = (_gradient_brush(style, frame, opacity) if isinstance(style, GradientFill)
                         else QBrush(_qcolour(style.colour.at(frame), opacity)))
                painter.fillPath(_qpath(paths[:count], style.rule), brush)
            else:
                brush = (_gradient_brush(style, frame, opacity) if isinstance(style, GradientStroke)
                         else QBrush(_qcolour(style.colour.at(frame), opacity)))
                pen = _pen(style, frame, brush)
                if pen is not None:
                    painter.strokePath(_qpath(paths[:count], 1), pen)
        painter.restore()
    return paths


class _Scene:
    """One frame's drawing of an Animation into a picture of ``size`` pixels, ``base`` mapping the
    composition's pixels onto it."""

    def __init__(self, animation: Animation, size: tuple[int, int]):
        self.animation = animation
        self.size = size

    def draw(self, painter: QPainter, layers: list, frame: float, base: QTransform, depth: int) -> None:
        by_index = {layer.index: layer for layer in layers if layer.index is not None}
        for position in range(len(layers) - 1, -1, -1):  # The first listed layer is on top.
            layer = layers[position]
            if layer.hidden or layer.is_matte or not layer.shown(frame):
                continue
            matte = None
            if layer.matte:
                if layer.matte_parent is not None:
                    matte = by_index.get(layer.matte_parent)
                elif position > 0:
                    matte = layers[position - 1]
            self.draw_layer(painter, layer, frame, base, depth, by_index, matte)

    def matrix(self, layer: Layer, frame: float, base: QTransform, by_index: dict, hops: int = 0) -> QTransform:
        own = layer.transform.matrix(layer.local(frame))
        parent = by_index.get(layer.parent) if layer.parent is not None and hops < 64 else None
        if parent is not None and parent is not layer:
            return own * self.matrix(parent, frame, base, by_index, hops + 1)
        return own * base

    def draw_layer(self, painter: QPainter, layer: Layer, frame: float, base: QTransform, depth: int,
                   by_index: dict, matte: Layer | None) -> None:
        local = layer.local(frame)
        matrix = self.matrix(layer, frame, base, by_index)
        alpha = layer.transform.alpha(local)
        if alpha <= 0:
            return
        if alpha >= 1 and not layer.masks and matte is None:
            self.draw_content(painter, layer, local, matrix, depth, frame)
            return
        image = _blank(self.size)
        inner = _painter(image)
        try:
            self.draw_content(inner, layer, local, matrix, depth, frame)
        finally:
            inner.end()
        if layer.masks:
            self.apply_masks(image, layer, local, matrix)
        if matte is not None:
            self.apply_matte(image, layer.matte, matte, frame, base, depth, by_index)
        painter.save()
        painter.resetTransform()
        painter.setOpacity(painter.opacity() * alpha)
        painter.drawImage(0, 0, image)
        painter.restore()

    def draw_content(self, painter: QPainter, layer: Layer, local: float, matrix: QTransform, depth: int,
                     frame: float) -> None:
        if layer.kind == "shape":
            _draw_shapes(painter, layer.shapes, local, matrix, 1.0)
        elif layer.kind == "solid":
            painter.save()
            painter.setTransform(matrix)
            painter.fillRect(QRectF(0, 0, layer.width, layer.height), QColor(layer.colour))
            painter.restore()
        elif layer.kind == "image":
            image = self.animation.images.get(layer.ref)
            if image is not None:
                painter.save()
                painter.setTransform(matrix)
                width = layer.width or image.width()
                height = layer.height or image.height()
                painter.drawImage(QRectF(0, 0, width, height), image)
                painter.restore()
        elif layer.kind == "precomp":
            layers = self.animation.precomps.get(layer.ref)
            if not layers or depth >= MAX_DEPTH:
                return
            inner = local
            if layer.time_remap is not None:
                inner = _number(layer.time_remap.at(local)) * self.animation.frame_rate
            painter.save()
            painter.resetTransform()
            if layer.width > 0 and layer.height > 0:
                clip = QPainterPath()
                clip.addRect(QRectF(0, 0, layer.width, layer.height))
                painter.setClipPath(matrix.map(clip), Qt.ClipOperation.IntersectClip)
            self.draw(painter, layers, inner, matrix, depth + 1)
            painter.restore()

    def apply_masks(self, image: QImage, layer: Layer, local: float, matrix: QTransform) -> None:
        mask = _blank(self.size)
        painter = _painter(mask)
        started = False
        try:
            for item in layer.masks:
                if item.mode == "n":
                    continue
                coverage = _blank(self.size)
                cover = _painter(coverage)
                cover.setTransform(matrix)
                cover.fillPath(_qpath([_segments_of(item.path.at(local))], 1), QColor(255, 255, 255))
                cover.end()
                if item.inverted:
                    inverted = _blank(self.size)
                    inverted.fill(QColor(255, 255, 255))
                    flip = QPainter(inverted)
                    flip.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
                    flip.drawImage(0, 0, coverage)
                    flip.end()
                    coverage = inverted
                if not started:
                    if item.mode in ("s", "i"):
                        mask.fill(QColor(255, 255, 255))
                    started = True
                modes = {"a": QPainter.CompositionMode.CompositionMode_SourceOver,
                         "s": QPainter.CompositionMode.CompositionMode_DestinationOut,
                         "i": QPainter.CompositionMode.CompositionMode_DestinationIn}
                painter.setCompositionMode(modes[item.mode])
                painter.setOpacity(min(1.0, max(0.0, _number(item.opacity.at(local), 100.0) / 100.0)))
                painter.drawImage(0, 0, coverage)
        finally:
            painter.end()
        if started:
            cut = QPainter(image)
            cut.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            cut.drawImage(0, 0, mask)
            cut.end()

    def apply_matte(self, image: QImage, mode: int, matte: Layer, frame: float, base: QTransform, depth: int,
                    by_index: dict) -> None:
        picture = _blank(self.size)
        painter = _painter(picture)
        try:
            if matte.shown(frame) and not matte.hidden:
                self.draw_layer(painter, matte, frame, base, depth, by_index, None)
        finally:
            painter.end()
        if mode in (3, 4):
            picture = _luma_alpha(picture, inverted=mode == 4)
        cut = QPainter(image)
        cut.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut if mode == 2
                               else QPainter.CompositionMode.CompositionMode_DestinationIn)
        cut.drawImage(0, 0, picture)
        cut.end()


def _luma_alpha(picture: QImage, *, inverted: bool) -> QImage:
    """A white picture whose alpha is the picture's brightness (times its alpha), or the opposite."""
    import numpy as np
    width, height = picture.width(), picture.height()
    stride = picture.bytesPerLine()
    raw = np.frombuffer(bytes(picture.constBits()), dtype=np.uint8).reshape(height, stride)[:, :width * 4]
    pixels = raw.reshape(height, width, 4).astype(np.float32)  # B, G, R, A (premultiplied, little-endian).
    luma = 0.0722 * pixels[:, :, 0] + 0.7152 * pixels[:, :, 1] + 0.2126 * pixels[:, :, 2]
    if inverted:
        luma = 255.0 - luma
    values = np.clip(luma, 0, 255).astype(np.uint8)
    out = np.empty((height, width, 4), dtype=np.uint8)
    out[:, :, 0] = out[:, :, 1] = out[:, :, 2] = out[:, :, 3] = values
    return QImage(out.data, width, height, width * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def draw_frame(painter: QPainter, animation: Animation, frame: float, box: QRectF, size: tuple[int, int]) -> None:
    """Draw ``frame`` of the animation fitted into ``box`` (aspect kept, centred) of a picture ``size`` pixels wide
    and high; ``painter`` paints that picture."""
    frame = min(max(frame, animation.in_frame), animation.out_frame - 1e-6)
    scale = min(box.width() / animation.width, box.height() / animation.height)
    if scale <= 0:
        return
    base = QTransform()
    base.translate(box.x() + (box.width() - animation.width * scale) / 2,
                   box.y() + (box.height() - animation.height * scale) / 2)
    base.scale(scale, scale)
    painter.save()
    painter.resetTransform()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.setClipRect(box, Qt.ClipOperation.IntersectClip)
    try:
        _Scene(animation, size).draw(painter, animation.layers, frame, base, 0)
    finally:
        painter.restore()


# ----- Cutroom's side: the parse cache, the graphic and the source ---------------------------------------------------

_CACHE: dict[tuple[str, str], Animation] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_LIMIT = 8


def animation_for(graphic) -> Animation:
    """The parsed animation of a kind "lottie" graphic, parsed once per file and hash (render workers share it)."""
    record = graphic.lottie or {}
    key = (str(record.get("path", "")), str(record.get("sha256", "")))
    with _CACHE_LOCK:
        cached = _CACHE.get(key)
        if cached is not None:
            return cached
    animation = read_animation(key[0])
    with _CACHE_LOCK:
        while len(_CACHE) >= _CACHE_LIMIT:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = animation
    return animation


def draw_graphic(painter: QPainter, graphic, time_ms: float) -> None:
    """graphics_renderer.render_graphic's branch for kind "lottie": the frame at ``time_ms`` of the graphic's own
    clock, fitted into its box, on the painter's picture (areas without a layer stay transparent)."""
    animation = animation_for(graphic)
    device = painter.device()
    size = (device.width(), device.height())
    frame = animation.in_frame + float(time_ms) / 1000.0 * animation.frame_rate
    draw_frame(painter, animation, frame, QRectF(graphic.x, graphic.y, graphic.width, graphic.height), size)


def lottie_record(animation: Animation) -> dict:
    """What a kind "lottie" graphic keeps (Graphic.lottie): enough to key the raster cache and to word the bin."""
    return {"path": animation.path, "sha256": animation.sha256, "frame_rate": float(animation.frame_rate),
            "duration_ms": int(animation.duration_ms), "in_frame": float(animation.in_frame),
            "out_frame": float(animation.out_frame), "width": int(animation.width), "height": int(animation.height),
            "name": animation.name[:120], "unsupported": sorted(animation.unsupported)}


def fitted_box(width: int, height: int, canvas: tuple[int, int] | None) -> tuple[float, float, float, float]:
    """(x, y, w, h) of the animation fitted into the canvas (the sequence), centred; its own size without one."""
    if not canvas or canvas[0] <= 0 or canvas[1] <= 0:
        return (0.0, 0.0, float(width), float(height))
    scale = min(canvas[0] / width, canvas[1] / height)
    w, h = width * scale, height * scale
    return (round((canvas[0] - w) / 2, 2), round((canvas[1] - h) / 2, 2), round(w, 2), round(h, 2))


def probe_lottie(path, *, canvas: tuple[int, int] | None = None, cancel_event=None):
    """A Lottie file as a Graphic source of kind "lottie" (the import's probe): its length and rate, a transparent
    picture, the file as the source path, the record on the graphic and the report of what is not drawn as the
    source's warning. LottieError when the file is not a Lottie animation."""
    from effects import Graphic
    from project import Source, new_id
    if cancel_event is not None and cancel_event.is_set():
        raise LottieError("Import cancelled.")
    animation = read_animation(path)
    resolved = str(Path(path).resolve(strict=False))
    animation.path = resolved
    x, y, w, h = fitted_box(animation.width, animation.height, canvas)
    graphic = Graphic(kind="lottie", text="", x=x, y=y, width=w, height=h, lottie=lottie_record(animation))
    with _CACHE_LOCK:
        _CACHE[(resolved, animation.sha256)] = animation
    return Source(id=new_id(), path=resolved, name=Path(path).name, media_type="Graphic",
                  duration_ms=animation.duration_ms, has_video=True, has_audio=False, width=animation.width,
                  height=animation.height, fps=float(animation.frame_rate), warning=report(animation.unsupported),
                  graphic=graphic)


def is_lottie_source(source) -> bool:
    return (getattr(source, "media_type", "") == "Graphic" and getattr(source, "graphic", None) is not None
            and source.graphic.kind == "lottie")


def validate_record(record) -> None:
    """effects.validate_graphic's check of Graphic.lottie (ValueError in plain words)."""
    if not isinstance(record, dict):
        raise ValueError("A Lottie graphic needs its record (the file, its hash, rate and length).")
    path = record.get("path")
    if not isinstance(path, str) or not path.strip() or len(path) > 1024 or "\0" in path:
        raise ValueError("A Lottie graphic needs the animation file's path.")
    digest = record.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("A Lottie graphic needs the file's SHA-256.")
    rate = record.get("frame_rate")
    if type(rate) not in (int, float) or not 0 < rate <= 240:
        raise ValueError("A Lottie graphic's frame rate is a number up to 240.")
    if type(record.get("duration_ms")) is not int or record["duration_ms"] < 1:
        raise ValueError("A Lottie graphic's length is a whole number of milliseconds.")
    for key in ("width", "height"):
        if type(record.get(key)) is not int or not 1 <= record[key] <= 16384:
            raise ValueError("A Lottie graphic's size is whole pixels up to 16384.")
    for key in ("in_frame", "out_frame"):
        if type(record.get(key)) not in (int, float) or not math.isfinite(record[key]):
            raise ValueError("A Lottie graphic's in and out frames are numbers.")
    if record["out_frame"] <= record["in_frame"]:
        raise ValueError("A Lottie graphic's out frame comes after its in frame.")
    unsupported = record.get("unsupported", [])
    if not isinstance(unsupported, list) or any(not isinstance(item, str) for item in unsupported):
        raise ValueError("A Lottie graphic's list of what is not drawn holds text only.")
    if not isinstance(record.get("name", ""), str):
        raise ValueError("A Lottie graphic's name is text.")


__all__ = ["Animation", "LOTTIE_EXTENSIONS", "LottieError", "animation_for", "draw_frame", "draw_graphic",
           "fitted_box", "is_lottie_data", "is_lottie_source", "lottie_record", "parse_animation", "probe_lottie",
           "read_animation", "report", "validate_record"]
