"""Counter and callout generators (plan v2 Phase C "Chart, counter, callout and kinetic-type generators"), built
on chart_generator's shared pieces: both make template instances (template format version 2) that Cutroom's own
engine draws.

A counter is an animated number from one value to another over the count time (three quarters of the length,
then the final value holds): the engine has no number tween, so the count is a row of short text layers on one
track, one per step (at most 40 steps, never more than one per frame), each showing the value at its time with
thousands separators, a prefix such as "$", a suffix such as "%", and Western, Eastern Arabic or Urdu digits;
the easing (linear, ease out, ease in / out) shapes the values, not the times. The colour, font, size and length
are its values; new numbers need the Counter dialog (the template's generator record keeps them).

A callout points at a place on the picture: a circle or a box around the point, or an arrow to it, with a label
beside it; everything fades in. The label, the colours, the font, the label size and the length are its values;
a new place or shape needs the Callout dialog.
"""

from __future__ import annotations

import math

from effects import Graphic
from template_format import MAX_DURATION_MS, aspect_of
from chart_generator import (DIGITS, PALETTE, TEXT_COLOR, Builder, canvas, color_param, digest_id, duration_param,
                             finish, font_param, format_number, insert_generated, number_param, text_param, FONT)

EASINGS = ("linear", "ease_out", "ease_in_out")
MAX_STEPS = 40
COUNT_SHARE = 0.75          # The count takes this share of the length; the final value holds for the rest.
DEFAULT_COUNTER_MS = 3000
CALLOUT_SHAPES = ("circle", "box", "arrow")
DEFAULT_CALLOUT_MS = 4000
MAX_ABS = 1e12


def ease(unit: float, easing: str = "ease_out") -> float:
    """The eased progress 0..1 of ``unit`` 0..1."""
    u = min(1.0, max(0.0, float(unit)))
    if easing == "linear":
        return u
    if easing == "ease_in_out":
        return 4 * u * u * u if u < 0.5 else 1 - ((-2 * u + 2) ** 3) / 2
    return 1 - (1 - u) ** 3


def steps(start: float, end: float, count_ms: int, *, decimals: int = 0, easing: str = "ease_out", fps: int = 30,
          max_steps: int = MAX_STEPS) -> list[tuple[int, float]]:
    """(time_ms, value) of each step of the count: evenly spaced in time (at most one per frame, at most
    ``max_steps``, never more than the distinct values), the values eased from ``start`` to ``end``."""
    if easing not in EASINGS:
        raise ValueError(f"The easing is one of {', '.join(EASINGS)}.")
    if start == end:
        return [(0, float(end))]
    frames = max(1, int(count_ms * fps / 1000))
    distinct = int(round(abs(end - start) * 10 ** max(0, int(decimals)))) + 1
    total = max(2, min(max_steps, frames, distinct))
    result = []
    for index in range(total):
        unit = index / (total - 1)
        value = round(start + (end - start) * ease(unit, easing), max(0, int(decimals)))
        result.append((round(count_ms * unit), float(value)))
    return result


def _check_number(value, label: str) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or abs(value) > MAX_ABS):
        raise ValueError(f"{label} is a number up to {MAX_ABS:.0f}.")
    return float(value)


def counter_template(start: float, end: float, *, prefix: str = "", suffix: str = "", decimals: int = 0,
                     digits: str = "western", easing: str = "ease_out", duration_ms: int = DEFAULT_COUNTER_MS,
                     aspect: str = "16:9") -> dict:
    """A valid template of the count from ``start`` to ``end`` over ``duration_ms`` (colour, font, size and length
    as parameters; the numbers in its generator record)."""
    start, end = _check_number(start, "The start value"), _check_number(end, "The end value")
    if digits not in DIGITS:
        raise ValueError(f"digits is one of {', '.join(DIGITS)}.")
    if not isinstance(decimals, int) or isinstance(decimals, bool) or not 0 <= decimals <= 4:
        raise ValueError("Decimals is a whole number from 0 to 4.")
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or not 1000 <= duration_ms <= MAX_DURATION_MS:
        raise ValueError(f"The counter's length is whole milliseconds from 1000 to {MAX_DURATION_MS}.")
    prefix, suffix = str(prefix or "")[:12], str(suffix or "")[:12]
    width, height = canvas(aspect)
    builder = Builder("Counter", aspect, duration_ms)
    count_ms = round(duration_ms * COUNT_SHARE)
    plan = steps(start, end, count_ms, decimals=decimals, easing=easing)
    size = round(0.2 * height) if width > height else round(0.11 * height)
    names = []
    for index, (time_ms, value) in enumerate(plan, 1):
        following = plan[index][0] if index < len(plan) else None
        text = format_number(value, unit=suffix, decimals=decimals, digits=digits, prefix=prefix)
        graphic = Graphic(kind="text", text=text, x=round(0.05 * width, 1), y=round(0.3 * height, 1),
                          width=round(0.9 * width, 1), height=round(0.4 * height, 1), color=TEXT_COLOR,
                          font_family=FONT, font_size=size, bold=True, alignment="center")
        builder.layer(f"Count {index}", graphic, start_ms=time_ms, end_ms=following, track="Counter")
        names.append(f"Count {index}")
    parameters = [color_param("text_color", "Colour", TEXT_COLOR, [(name, "color") for name in names], role="text"),
                  font_param(names), number_param("size", "Size", size, 8, height, names),
                  duration_param(duration_ms, count_ms + 250)]
    first, last = plan[0][1], plan[-1][1]
    shown = (f"{format_number(first, unit=suffix, decimals=decimals, prefix=prefix)} to "
             f"{format_number(last, unit=suffix, decimals=decimals, prefix=prefix)}")
    generator = {"kind": "counter", "start": start, "end": end, "prefix": prefix, "suffix": suffix,
                 "decimals": decimals, "digits": digits, "easing": easing, "duration_ms": duration_ms,
                 "min_duration_ms": count_ms + 250}
    template_id = digest_id("counter", start, end, prefix, suffix, decimals, digits, easing, duration_ms, aspect)
    return finish(template_id, f"Counter {shown}"[:80],
                  f"An animated number counting {shown} made by the Counter generator (Picture and Motion > "
                  "Counter...); its colour, font, size and length are its values; new numbers need the Counter dialog.",
                  ["counter", "number", "generated", "data"], aspect, builder, parameters, generator)


# ----------------------------------------------------------------------------- callouts
def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def callout_template(label: str, x: float, y: float, size: float = 160, *, shape: str = "circle",
                     aspect: str = "16:9", duration_ms: int = DEFAULT_CALLOUT_MS) -> dict:
    """A valid template of a callout at the canvas point (``x``, ``y``) in pixels: a circle or box of ``size``
    around it or an arrow to it, with ``label`` beside it; everything fades in."""
    if shape not in CALLOUT_SHAPES:
        raise ValueError(f"The callout shape is one of {', '.join(CALLOUT_SHAPES)}.")
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or not 500 <= duration_ms <= MAX_DURATION_MS:
        raise ValueError(f"The callout's length is whole milliseconds from 500 to {MAX_DURATION_MS}.")
    width, height = canvas(aspect)
    x, y = _clamp(_check_number(x, "x"), 0, width), _clamp(_check_number(y, "y"), 0, height)
    size = _clamp(_check_number(size, "The size"), 16, min(width, height))
    label = str(label or "").strip()[:120]
    builder = Builder("Callout", aspect, duration_ms)
    stroke = max(3.0, round(0.006 * height, 1))
    accent_targets = []
    label_w, label_h = (0.34 * width, 0.1 * height) if width > height else (0.6 * width, 0.07 * height)
    font_size = round(0.045 * height) if width > height else round(0.03 * height)
    if shape in ("circle", "box"):
        ring = Graphic(kind="ellipse" if shape == "circle" else "rectangle", text="", x=round(x - size / 2, 1),
                       y=round(y - size / 2, 1), width=round(size, 1), height=round(size, 1), color=PALETTE[1],
                       stroke_color=PALETTE[1], stroke_width=stroke, fill_enabled=False)
        builder.layer("Ring", ring, fade_in_ms=300)
        accent_targets.append(("Ring", "stroke_color"))
        label_y = _clamp(y - label_h / 2, 0.02 * height, height - label_h - 0.02 * height)
        if x < width / 2:
            label_x, align = x + size / 2 + 0.015 * width, "left"
            label_w = min(label_w, width - 0.02 * width - label_x)
        else:
            align = "right"
            label_x = x - size / 2 - 0.015 * width - label_w
            if label_x < 0.02 * width:
                label_x = 0.02 * width
                label_w = x - size / 2 - 0.015 * width - label_x
    else:
        above = y > height / 2
        label_x = _clamp(x - label_w / 2, 0.02 * width, width - label_w - 0.02 * width)
        label_y = y - 0.14 * height - label_h if above else y + 0.14 * height
        label_y = _clamp(label_y, 0.02 * height, height - label_h - 0.02 * height)
        align = "center"
        anchor = (label_x + label_w / 2, label_y + label_h if above else label_y)
        dx, dy = x - anchor[0], y - anchor[1]
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length
        head = 0.035 * height
        tip = (x, y)
        tail = (x - ux * head, y - uy * head)
        box_x, box_y = min(anchor[0], tail[0]), min(anchor[1], tail[1])
        box_w, box_h = max(1.0, abs(tail[0] - anchor[0])), max(1.0, abs(tail[1] - anchor[1]))
        nodes = []
        for px, py in (anchor, tail):
            nx, ny = round((px - box_x) / box_w, 4), round((py - box_y) / box_h, 4)
            nodes.append([nx, ny, nx, ny, nx, ny])
        line = Graphic(kind="path", text="", x=round(box_x, 1), y=round(box_y, 1), width=round(box_w, 1),
                       height=round(box_h, 1), color=PALETTE[1], stroke_color=PALETTE[1], stroke_width=stroke,
                       fill_enabled=False, path_closed=False, path_points=nodes)
        builder.layer("Arrow line", line, fade_in_ms=300)
        half = 0.018 * height
        points = [tip, (tip[0] - ux * head + uy * half, tip[1] - uy * head - ux * half),
                  (tip[0] - ux * head - uy * half, tip[1] - uy * head + ux * half)]
        box_x, box_y = min(p[0] for p in points), min(p[1] for p in points)
        box_w = max(1.0, max(p[0] for p in points) - box_x)
        box_h = max(1.0, max(p[1] for p in points) - box_y)
        triangle = []
        for px, py in points:
            nx, ny = round((px - box_x) / box_w, 4), round((py - box_y) / box_h, 4)
            triangle.append([nx, ny, nx, ny, nx, ny])
        builder.layer("Arrow head", Graphic(kind="path", text="", x=round(box_x, 1), y=round(box_y, 1),
                                            width=round(box_w, 1), height=round(box_h, 1), color=PALETTE[1],
                                            stroke_width=0.0, path_closed=True, path_points=triangle), fade_in_ms=300)
        accent_targets += [("Arrow line", "stroke_color"), ("Arrow head", "color")]
    text = Graphic(kind="text", text=label, x=round(label_x, 1), y=round(label_y, 1), width=round(max(1, label_w), 1),
                   height=round(label_h, 1), color=TEXT_COLOR, font_family=FONT, font_size=font_size, bold=True,
                   alignment=align)
    builder.layer("Label", text, start_ms=150, fade_in_ms=300)
    parameters = [text_param("label", "Label", label, [("Label", "text")], max_length=120),
                  color_param("accent", "Colour", PALETTE[1], accent_targets, role="accent"),
                  color_param("text_color", "Label colour", TEXT_COLOR, [("Label", "color")], role="text"),
                  font_param(["Label"]), number_param("size", "Label size", font_size, 8, height, ["Label"]),
                  duration_param(duration_ms, 500)]
    generator = {"kind": "callout", "shape": shape, "x": x, "y": y, "size": size, "label": label,
                 "duration_ms": duration_ms}
    template_id = digest_id("callout", shape, round(x, 1), round(y, 1), round(size, 1), aspect, duration_ms)
    return finish(template_id, f"Callout ({shape}) - {label}"[:80] if label else f"Callout ({shape})",
                  f"A {shape} callout pointing at a place on the picture with a label, made by the Callout generator "
                  "(Picture and Motion > Callout...); its label, colours, font, size and length are its values.",
                  ["callout", shape, "generated"], aspect, builder, parameters, generator)


# ----------------------------------------------------------------------------- the commands
def insert_counter(self, start: float, end: float, prefix: str = "", suffix: str = "", decimals: int = 0,
                   digits: str = "western", easing: str = "ease_out", duration_ms: int = DEFAULT_COUNTER_MS,
                   start_ms: int | None = None, track_id: str | None = None, replace_clip_id: str | None = None,
                   look: str = "") -> str:
    """An animated number from ``start`` to ``end`` over three quarters of ``duration_ms`` (then it holds), with
    thousands separators, a ``prefix`` ("$"), a ``suffix`` ("%", " km"), ``decimals``, Western / Eastern Arabic /
    Urdu ``digits`` and an ``easing``, as a template instance on a new track (or ``track_id``) at ``start_ms``.
    ``replace_clip_id``: that counter goes and this one takes its place. ``look``: a motion look ("Clean Cards").
    One undo. Returns the clip id."""
    aspect = aspect_of(self.project.width, self.project.height)
    template = counter_template(start, end, prefix=prefix, suffix=suffix, decimals=decimals, digits=digits,
                                easing=easing, duration_ms=duration_ms, aspect=aspect)
    return insert_generated(self, template, {"length": duration_ms}, start_ms, track_id, replace_clip_id, look)


def insert_callout(self, label: str, x: float, y: float, size: float = 160, shape: str = "circle",
                   duration_ms: int = DEFAULT_CALLOUT_MS, start_ms: int | None = None, track_id: str | None = None,
                   replace_clip_id: str | None = None, look: str = "") -> str:
    """A callout at the sequence point (``x``, ``y``) in pixels: a ``shape`` (circle, box or arrow) of ``size``
    around or to it and ``label`` beside it, fading in, as a template instance on a new track (or ``track_id``)
    at ``start_ms`` for ``duration_ms``. ``replace_clip_id``: that callout goes and this one takes its place.
    ``look``: a motion look ("Clean Cards"). One undo. Returns the clip id."""
    project = self.project
    aspect = aspect_of(project.width, project.height)
    authored_w, authored_h = canvas(aspect)
    scale = authored_w / max(1, project.width)  # The point in the sequence's pixels, authored on the aspect canvas.
    template = callout_template(label, _check_number(x, "x") * scale, _check_number(y, "y") * scale,
                                _check_number(size, "The size") * scale, shape=shape, aspect=aspect,
                                duration_ms=duration_ms)
    return insert_generated(self, template, {"label": str(label or "").strip()[:120], "length": duration_ms},
                            start_ms, track_id, replace_clip_id, look)


METHODS = {"insert_counter": insert_counter, "insert_callout": insert_callout}


def attach(editor_class) -> None:
    """Give the Editor the counter.insert and callout.insert command methods (command_catalog registers them)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["CALLOUT_SHAPES", "EASINGS", "MAX_STEPS", "attach", "callout_template", "counter_template", "ease",
           "insert_callout", "insert_counter", "steps"]
