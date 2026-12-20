"""Chart generator (plan v2 Phase C "Chart, counter, callout and kinetic-type generators"): bar, line and pie
charts from pasted numbers or a CSV (labels and values, up to 12 items) as instances of template format version 2
(template_format.py), drawn by Cutroom's own engine - nothing is rendered by hand here.

How a chart is made: the data becomes a template whose composition holds the chart's layers (the title, a unit
line, the axis, one bar / dot / slice per item with its label and its value text) and whose parameters are what
the owner may change later in Picture and Motion > Template: the title, the unit, every label and value text, the
colours (with their Brand Kit roles), the font and the length. The geometry is worked out here once; the template's
id is a digest of the data, so the same numbers give the same template and the library holds one template per
chart. The animation: bars grow (a short animated path per bar, then the still bar), the line draws on (the path's
nodes travel along it), slices sweep (the arc opens) - all through path keyframes the engine renders - and the
words fade in with the fade effect. The template's "generator" record keeps the raw numbers, so the Chart dialog
can reload a placed chart and replace it with new numbers (one undo).

This module also holds what the three generators share (counter_generator.py and kinetic_type.py import it): the
canvas of an aspect, the layer builder, number formatting with thousands separators and Western / Eastern Arabic /
Urdu digits, the parameter helpers, the template skeleton and the one insert path (the template is saved to the
library when it is not there yet, then template.insert places the instance as one undo; a replaced instance is
removed and inserted inside one undo group).
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re

from effects import Effect, Graphic
from project import Clip, Project, Source, Track
from template_format import (FORMAT, MAX_DURATION_MS, MIN_DURATION_MS, SHAPES, VERSION, TemplateError, aspect_of,
                             validate)

KINDS = ("bar", "line", "pie")
MAX_ITEMS = 12
MAX_LABEL = 60
DIGITS = ("western", "eastern", "urdu")
DIGIT_SETS = {"eastern": "٠١٢٣٤٥٦٧٨٩",
              "urdu": "۰۱۲۳۴۵۶۷۸۹"}
# Twelve colours for slices and series; the first two take the Brand Kit's primary and accent when a kit is applied.
PALETTE = ("#2358a8", "#ffd400", "#e4572e", "#17bebb", "#76b041", "#9b5de5", "#f15bb5", "#00bbf9", "#ff9f1c",
           "#8d99ae", "#06d6a0", "#ef476f")
TEXT_COLOR = "#ffffff"
FONT = "Segoe UI"
DEFAULT_DURATION_MS = 5000
GROW_MS = 600        # One bar grows for this long.
STAGGER_MS = 150     # The next bar starts this much later.
DRAW_MS = 1500       # The line draws on over this long.
SWEEP_MS = 1500      # All slices sweep open within this long (each in proportion to its share).
SWEEP_STEPS = 6      # Path keyframes per slice sweep (the arc between two keys is a straight move of its nodes).
FPS = 30
_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")
_RECT_NODES = [[0, 0, 0, 0, 0, 0], [1, 0, 1, 0, 1, 0], [1, 1, 1, 1, 1, 1], [0, 1, 0, 1, 0, 1]]
_FLAT_NODES = [[0, 1, 0, 1, 0, 1], [1, 1, 1, 1, 1, 1], [1, 1, 1, 1, 1, 1], [0, 1, 0, 1, 0, 1]]


# ----------------------------------------------------------------------------- numbers and their words
def convert_digits(text: str, digits: str = "western") -> str:
    """The text with its 0-9 written in the chosen digits (Eastern Arabic for Arabic, Urdu for Urdu videos)."""
    table = DIGIT_SETS.get(digits)
    if not table:
        return text
    return "".join(table[ord(ch) - 48] if "0" <= ch <= "9" else ch for ch in text)


def format_number(value, *, unit: str = "", decimals: int | None = None, separators: bool = True,
                  digits: str = "western", prefix: str = "") -> str:
    """A number as the owner reads it: thousands separators, a fixed number of decimals (``None``: whole numbers
    plain, others with up to two), a prefix such as "$" and a suffix / unit such as "%" or " km"."""
    value = float(value)
    if decimals is None:
        text = f"{value:,.0f}" if value.is_integer() else f"{value:,.2f}".rstrip("0").rstrip(".")
    else:
        text = f"{value:,.{max(0, int(decimals))}f}"
    if not separators:
        text = text.replace(",", "")
    suffix = unit.strip()
    if suffix and suffix not in ("%", "٪"):
        suffix = " " + suffix
    return convert_digits(f"{prefix}{text}{suffix}", digits)


def parse_number(text) -> float | None:
    """The number in a cell of pasted data ("1,200", "12.5 km", "۱۲"), or None when there is none."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text) if math.isfinite(float(text)) else None
    if not isinstance(text, str):
        return None
    folded = text
    for table in DIGIT_SETS.values():
        folded = "".join(str(table.index(ch)) if ch in table else ch for ch in folded)
    folded = folded.replace("٫", ".").replace("٬", ",")
    folded = folded.replace(",", "").replace(" ", "").replace(" ", "")
    match = _NUMBER.search(folded)
    if match is None:
        return None
    try:
        value = float(match.group(0))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def parse_data(text: str) -> tuple[list[str], list[float]]:
    """Labels and values from pasted lines or a CSV: one item per line as "Label, 12", "Label;12", "Label<tab>12"
    or "Label 12"; a first line without a number is a header and is skipped. At most 12 items."""
    if not isinstance(text, str):
        raise ValueError("Paste the numbers as text: one line per item, the label then the value.")
    labels, values = [], []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        label, value = _split_line(line)
        if value is None:
            if index == 0 and len(lines) > 1:
                continue  # A header line such as "Month, Views".
            raise ValueError(f"Line {index + 1} (\"{line[:40]}\") has no number. Write the label, then the value.")
        if len(labels) >= MAX_ITEMS:
            raise ValueError(f"A chart shows at most {MAX_ITEMS} items; this data has more. Keep the {MAX_ITEMS} "
                             "that matter.")
        labels.append(label[:MAX_LABEL])
        values.append(value)
    if not labels:
        raise ValueError("No data yet: paste one line per item, the label then the value (\"March, 1200\").")
    return labels, values


def _split_line(line: str) -> tuple[str, float | None]:
    """(label, value) of one pasted line: the value is what follows the first separator when that is a number
    ("Jan, 1,200"), else what follows the last one ("Cairo, Egypt, 12"), else the line's last word."""
    for separator in (",", ";", "\t"):
        if separator in line:
            head, _, rest = line.partition(separator)
            if _is_number(rest):
                return _clean(head), parse_number(rest)
            head, _, last = line.rpartition(separator)
            if _is_number(last):
                return _clean(head), parse_number(last)
            break
    parts = line.split()
    if len(parts) >= 2 and _is_number(parts[-1]):
        return _clean(" ".join(parts[:-1])), parse_number(parts[-1])
    if len(parts) == 1 and _is_number(parts[0]):
        return "", parse_number(parts[0])
    return line, None


def _clean(text: str) -> str:
    return text.strip().strip('"').strip(" ,;\t").strip('"').strip()


def _is_number(cell: str) -> bool:
    return bool(_NUMBER.fullmatch(_fold(cell)))


def _fold(cell: str) -> str:
    folded = cell.strip().strip('"').replace("٫", ".").replace("٬", ",")
    for table in DIGIT_SETS.values():
        folded = "".join(str(table.index(ch)) if ch in table else ch for ch in folded)
    return folded.replace(",", "").replace(" ", "").replace(" ", "").rstrip("%")


# ----------------------------------------------------------------------------- the shared builder
def canvas(aspect: str) -> tuple[int, int]:
    if aspect not in SHAPES:
        raise ValueError(f"Unknown aspect '{aspect}' (use {', '.join(SHAPES)}).")
    return SHAPES[aspect]


class Builder:
    """The layers of a generated composition, in the order they are added: every layer is a Graphic source on a
    named track (layers that share a track name follow one another on it), from ``start_ms`` to ``end_ms`` (the
    end of the composition when not given), with a fade-in when asked. Ids are fixed per position, so the same
    data gives the same composition."""

    def __init__(self, name: str, aspect: str, duration_ms: int, fps: int = FPS):
        self.width, self.height = canvas(aspect)
        self.duration_ms = int(duration_ms)
        self.project = Project(id="generated", name=name, width=self.width, height=self.height, fps=fps, tracks=[])
        self._tracks: dict[str, str] = {}
        self._count = 0

    def layer(self, name: str, graphic: Graphic, *, start_ms: int = 0, end_ms: int | None = None,
              track: str | None = None, fade_in_ms: int = 0, effects=()) -> str:
        self._count += 1
        number = self._count
        end = self.duration_ms if end_ms is None else int(end_ms)
        start = int(start_ms)
        if not 0 <= start < end <= self.duration_ms:
            raise ValueError(f"The layer '{name}' would run from {start} to {end} ms, outside the composition.")
        key = track or f"layer-{number}"
        if key not in self._tracks:
            track_id = f"t-{len(self._tracks) + 1}"
            self._tracks[key] = track_id
            self.project.tracks.append(Track(track_id, name if track is None else track, "Video"))
        duration = max(end - start, self.duration_ms) if not graphic.path_keyframes else end - start
        self.project.sources.append(Source(f"g-{number}", "", name, "Graphic", duration, True, False, self.width,
                                           self.height, graphic=graphic))
        clip = Clip(f"c-{number}", f"g-{number}", self._tracks[key], start, 0, end - start, list(effects))
        if fade_in_ms:
            clip.effects.append(Effect(f"e-{number}", "fade", params={"in_ms": int(fade_in_ms), "out_ms": 0,
                                                                      "end_ms": 0}))
        self.project.clips.append(clip)
        return name

    def to_dict(self) -> dict:
        self.project.validate()
        return self.project.to_dict()


def text_param(key: str, label: str, default: str, targets, *, max_length: int = 200) -> dict:
    return {"key": key, "kind": "text", "label": label, "default": str(default)[:max_length], "max_length": max_length,
            "targets": [{"layer": layer, "property": prop} for layer, prop in targets]}


def color_param(key: str, label: str, default: str, targets, *, role: str | None = None) -> dict:
    parameter = {"key": key, "kind": "color", "label": label, "default": default.lower(),
                 "targets": [{"layer": layer, "property": prop} for layer, prop in targets]}
    if role:
        parameter["brand_role"] = role
    return parameter


def font_param(targets, *, key: str = "font", label: str = "Font") -> dict:
    return {"key": key, "kind": "font", "label": label, "default": FONT, "brand_role": "heading",
            "targets": [{"layer": layer, "property": "font_family"} for layer in targets]}


def number_param(key: str, label: str, default: int, low: int, high: int, targets, prop: str = "font_size") -> dict:
    return {"key": key, "kind": "number", "label": label, "default": int(default), "min": int(low), "max": int(high),
            "step": 1, "targets": [{"layer": layer, "property": prop} for layer in targets]}


def duration_param(default: int, low: int, high: int = 60000) -> dict:
    low = max(MIN_DURATION_MS, min(int(low), int(default)))
    return {"key": "length", "kind": "duration", "label": "Duration", "default": int(default), "min": low,
            "max": min(int(high), MAX_DURATION_MS)}


def digest_id(*parts) -> str:
    """A template id that depends only on the data: the same chart twice is one library entry."""
    payload = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return "tpl-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def finish(template_id: str, name: str, use_when: str, tags, aspect: str, builder: Builder, parameters: list,
           generator: dict) -> dict:
    """The validated template (TemplateError lists every problem) with its generator record."""
    template = {"format": FORMAT, "version": VERSION, "id": template_id, "name": name[:80], "use_when": use_when[:400],
                "tags": list(tags)[:12], "aspects": [aspect], "duration_ms": builder.duration_ms,
                "parameters": parameters, "composition": builder.to_dict(), "variants": {}, "assets": {}, "fonts": {},
                "preview": "preview.png", "author": "Cutroom generators", "source": "generated",
                "generator": deepcopy(generator)}
    return validate(template)


def ensure_in_library(store, template: dict) -> str:
    """The template's id, saved to the library first when it is not there yet (the library's own data: no undo)."""
    try:
        store.get(template["id"])
    except TemplateError:
        store.save(deepcopy(template))
    return template["id"]


def insert_generated(editor, template: dict, values: dict | None, start_ms: int | None, track_id: str | None,
                     replace_clip_id: str | None = None, look: str = "") -> str:
    """One undo: the instance at ``start_ms`` (or in place of ``replace_clip_id``: that clip goes, the new one takes
    its start and track inside one undo group). An Editor without a template library (a script or a headless Editor)
    gets one kept in memory, for every generator alike. ``look`` (a motion look, motion_look.LOOKS): the template
    in that look - its colour and font values from the look, with what the project's Brand Kit really chose
    (motion_look.resolve). Returns the clip id."""
    if getattr(editor, "template_store", None) is None:
        from template_format import MemoryTemplateStore
        editor.template_store = MemoryTemplateStore()
    store = editor._template_library()
    if look:
        import motion_look
        chosen = motion_look.resolve(look, editor._template_kit(store, editor.project))
        template = motion_look.styled_template(template, chosen)
        values = {**motion_look.template_values(template, chosen), **(values or {})}
    ensure_in_library(store, template)
    if replace_clip_id:
        import command_layer
        old = editor.project.clip(replace_clip_id)
        start, track = old.start_ms, old.track_id
        with command_layer.group(editor, f"Replace {template['name']}"):
            editor.remove_clips([replace_clip_id])
            return editor.insert_template(template["id"], values, start_ms=start, track_id=track)
    return editor.insert_template(template["id"], values, start_ms=start_ms, track_id=track_id)


def generator_of(editor, clip_id: str) -> dict | None:
    """The generator record of a placed instance ({"kind": ..., ...} with the instance's values under
    "instance_values" and its template id), or None when the clip is not a generated instance or its template
    left the library."""
    try:
        clip = editor.project.clip(clip_id)
        source = editor.project.source(clip.source_id)
    except (ValueError, KeyError):
        return None
    record = source.graphic.template if source.graphic is not None else None
    if not record:
        return None
    store = getattr(editor, "template_store", None)
    if store is None:
        return None
    try:
        template = store.get(record["id"])
    except (TemplateError, OSError):
        return None
    generator = template.get("generator")
    if not isinstance(generator, dict) or not generator.get("kind"):
        return None
    found = deepcopy(generator)
    found["instance_values"] = deepcopy(record.get("values", {}))
    found["template_id"] = record["id"]
    return found


# ----------------------------------------------------------------------------- the charts
def _check_data(kind: str, labels, values) -> tuple[list[str], list[float]]:
    if kind not in KINDS:
        raise ValueError(f"The chart kind is one of {', '.join(KINDS)}.")
    if not isinstance(labels, (list, tuple)) or not isinstance(values, (list, tuple)):
        raise ValueError("Labels and values are two lists of the same length.")
    if len(labels) != len(values) or not 1 <= len(values) <= MAX_ITEMS:
        raise ValueError(f"Give 1 to {MAX_ITEMS} labels with one value each ({len(labels)} labels, "
                         f"{len(values)} values given).")
    numbers = []
    for index, value in enumerate(values):
        number = parse_number(value)
        if number is None:
            raise ValueError(f"Value {index + 1} ({value!r}) is not a number.")
        numbers.append(number)
    words = [str(label).strip()[:MAX_LABEL] for label in labels]
    return words, numbers


def chart_template(kind: str, labels, values, *, title: str = "", unit: str = "", aspect: str = "16:9",
                   digits: str = "western") -> dict:
    """A valid template of a bar, line or pie chart of the data, authored for ``aspect`` (title, unit, labels,
    value texts, colours, font and length as parameters; the raw numbers in its generator record)."""
    labels, numbers = _check_data(kind, labels, values)
    if digits not in DIGITS:
        raise ValueError(f"digits is one of {', '.join(DIGITS)}.")
    title, unit = str(title or "").strip(), str(unit or "").strip()
    width, height = canvas(aspect)
    builder = Builder(f"{kind.capitalize()} chart", aspect, DEFAULT_DURATION_MS)
    texts: list[str] = []   # Layers whose colour and font follow the text colour and font parameters.
    accent: list[tuple[str, str]] = []

    def text_layer(name, text, x, y, w, h, size, *, align="center", bold=False, start=0, end=None, fade=0):
        graphic = Graphic(kind="text", text=text, x=round(x, 1), y=round(y, 1), width=round(max(1, w), 1),
                          height=round(max(1, h), 1), color=TEXT_COLOR, font_family=FONT, font_size=round(size, 1),
                          bold=bold, alignment=align)
        builder.layer(name, graphic, start_ms=start, end_ms=end, fade_in_ms=fade)
        texts.append(name)
    landscape = width > height
    text_layer("Title", title, 0.08 * width, 0.05 * height, 0.84 * width, 0.11 * height, 0.06 * height,
               align="left", bold=True)
    if kind != "pie":
        text_layer("Unit", unit, 0.08 * width, 0.145 * height, 0.84 * width, 0.05 * height, 0.028 * height,
                   align="left", fade=300)
    count = len(numbers)
    parameters: list[dict] = [text_param("title", "Title", title, [("Title", "text")], max_length=120)]
    if kind != "pie":
        parameters.append(text_param("unit", "Unit", unit, [("Unit", "text")], max_length=24))
    intro_ms = 0
    x0, x1 = 0.08 * width, 0.92 * width
    top, base = (0.28 * height, 0.78 * height) if landscape else (0.26 * height, 0.70 * height)
    column = (x1 - x0) / count
    label_size, value_size = 0.028 * height, 0.03 * height
    if not landscape:
        label_size, value_size = 0.02 * height, 0.022 * height
    if kind == "bar":
        peak = max(numbers)
        for index, (label, value) in enumerate(zip(labels, numbers), 1):
            size = round((base - top) * value / peak) if peak > 0 and value > 0 else 0
            size = max(1, size)
            bar_x, bar_y = x0 + (index - 1) * column + column * 0.2, base - size
            start = (index - 1) * STAGGER_MS
            grow = Graphic(kind="path", text="", x=round(bar_x, 1), y=round(bar_y, 1), width=round(column * 0.6, 1),
                           height=size, color=PALETTE[0], stroke_width=0.0, path_points=deepcopy(_RECT_NODES),
                           path_closed=True,
                           path_keyframes=[[0, deepcopy(_FLAT_NODES)], [GROW_MS, deepcopy(_RECT_NODES)]])
            builder.layer(f"Bar {index} grow", grow, start_ms=start, end_ms=start + GROW_MS, track=f"Bar {index}")
            still = Graphic(kind="rectangle", text="", x=round(bar_x, 1), y=round(bar_y, 1),
                            width=round(column * 0.6, 1), height=size, color=PALETTE[0])
            builder.layer(f"Bar {index}", still, start_ms=start + GROW_MS, track=f"Bar {index}")
            accent += [(f"Bar {index} grow", "color"), (f"Bar {index}", "color")]
            text_layer(f"Value {index}", format_number(value, unit=unit, digits=digits), x0 + (index - 1) * column,
                       bar_y - 0.07 * height, column, 0.065 * height, value_size, start=start + GROW_MS, fade=200)
            text_layer(f"Label {index}", label, x0 + (index - 1) * column, base + 0.015 * height, column,
                       0.08 * height, label_size, fade=300)
            intro_ms = start + GROW_MS
    elif kind == "line":
        low, high = min(0.0, min(numbers)), max(0.0, max(numbers))
        if high == low:
            high = low + 1
        centres = [x0 + (index - 0.5) * column for index in range(1, count + 1)]
        tops = [base - (value - low) / (high - low) * (base - top) for value in numbers]
        segment = DRAW_MS / (count - 1) if count > 1 else 0
        radius = 0.012 * height
        if count > 1:
            box_x, box_y = centres[0], min(tops)
            box_w, box_h = max(1.0, centres[-1] - centres[0]), max(1.0, max(tops) - min(tops))
            nodes = []
            for cx, cy in zip(centres, tops):
                nx, ny = round((cx - box_x) / box_w, 4), round((cy - box_y) / box_h, 4)
                nodes.append([nx, ny, nx, ny, nx, ny])
            keys = [[round(k * segment), [deepcopy(nodes[min(j, k)]) for j in range(count)]] for k in range(count)]
            keys[-1][0] = DRAW_MS
            def line_graphic(keys=None):
                return Graphic(kind="path", text="", x=round(box_x, 1), y=round(box_y, 1), width=round(box_w, 1),
                               height=round(box_h, 1), color=PALETTE[0], stroke_color=PALETTE[0],
                               stroke_width=round(0.008 * height, 1), fill_enabled=False, path_closed=False,
                               path_points=deepcopy(nodes), path_keyframes=keys or [])
            builder.layer("Line draw", line_graphic(keys), start_ms=0, end_ms=DRAW_MS, track="Line")
            builder.layer("Line", line_graphic(), start_ms=DRAW_MS, track="Line")
            accent += [("Line draw", "stroke_color"), ("Line", "stroke_color")]
            intro_ms = DRAW_MS
        for index, (label, value) in enumerate(zip(labels, numbers), 1):
            cx, cy = centres[index - 1], tops[index - 1]
            start = round((index - 1) * segment)
            dot = Graphic(kind="ellipse", text="", x=round(cx - radius, 1), y=round(cy - radius, 1),
                          width=round(radius * 2, 1), height=round(radius * 2, 1), color=PALETTE[0])
            builder.layer(f"Dot {index}", dot, start_ms=start, fade_in_ms=150)
            accent.append((f"Dot {index}", "color"))
            value_y = cy - radius - 0.075 * height
            if value_y < 0.2 * height:
                value_y = cy + radius + 0.01 * height
            text_layer(f"Value {index}", format_number(value, unit=unit, digits=digits), cx - column / 2, value_y,
                       column, 0.065 * height, value_size, start=start, fade=200)
            text_layer(f"Label {index}", label, cx - column / 2, base + 0.015 * height, column, 0.08 * height,
                       label_size, fade=300)
    else:
        total = sum(value for value in numbers if value > 0)
        if total <= 0:
            raise ValueError("A pie chart needs at least one value above zero.")
        if landscape:
            cx, cy, radius = 0.30 * width, 0.56 * height, 0.30 * height
            legend_x, legend_y = 0.60 * width, 0.26 * height
            row = min(0.055 * height, 0.66 * height / count)
        else:
            cx, cy, radius = 0.5 * width, 0.40 * height, min(0.30 * width, 0.17 * height)
            legend_x, legend_y = 0.12 * width, cy + radius + 0.04 * height
            row = min(0.04 * height, (0.96 * height - legend_y) / count)
        swatch = row * 0.55
        legend_size = min(0.03 * height, row * 0.6)
        angle, clock = -90.0, 0
        for index, (label, value) in enumerate(zip(labels, numbers), 1):
            share = value / total if value > 0 else 0.0
            theta = 360.0 * share
            sweep = round(SWEEP_MS * share)
            start = clock
            if theta > 0:
                arcs = max(2, math.ceil(theta / 60.0) + 1)

                def slice_graphic(keys=None, index=index, arcs=arcs, angle=angle, theta=theta):
                    return Graphic(kind="path", text="", x=round(cx - radius, 1), y=round(cy - radius, 1),
                                   width=round(radius * 2, 1), height=round(radius * 2, 1),
                                   color=PALETTE[(index - 1) % len(PALETTE)], stroke_width=0.0, path_closed=True,
                                   path_points=_slice_nodes(angle, theta, arcs), path_keyframes=keys or [])
                if sweep >= SWEEP_STEPS * 2:
                    keys = [[round(sweep * step / SWEEP_STEPS), _slice_nodes(angle, theta * step / SWEEP_STEPS, arcs)]
                            for step in range(SWEEP_STEPS + 1)]
                    builder.layer(f"Slice {index} sweep", slice_graphic(keys), start_ms=start, end_ms=start + sweep,
                                  track=f"Slice {index}")
                    accent.append((f"Slice {index} sweep", "color"))
                else:
                    sweep = 0
                builder.layer(f"Slice {index}", slice_graphic(), start_ms=start + sweep, track=f"Slice {index}")
                accent.append((f"Slice {index}", "color"))
                angle += theta
                clock = start + sweep
                intro_ms = clock
            ly = legend_y + (index - 1) * row
            swatch_box = Graphic(kind="rectangle", text="", x=round(legend_x, 1), y=round(ly + (row - swatch) / 2, 1),
                                 width=round(swatch, 1), height=round(swatch, 1),
                                 color=PALETTE[(index - 1) % len(PALETTE)])
            builder.layer(f"Swatch {index}", swatch_box, start_ms=start, fade_in_ms=200)
            legend_w = (0.34 * width) if landscape else (0.76 * width)
            text_layer(f"Legend {index}", label, legend_x + swatch * 1.5, ly, legend_w, row, legend_size,
                       align="left", start=start, fade=200)
            shown = (format_number(value, unit=unit, digits=digits) if unit
                     else convert_digits(f"{round(share * 100)} %", digits))
            text_layer(f"Value {index}", shown, legend_x + swatch * 1.5, ly, legend_w, row, legend_size,
                       align="right", start=start, fade=200)
            slice_targets = ([(f"Swatch {index}", "color")]
                             + [t for t in accent if t[0] in (f"Slice {index}", f"Slice {index} sweep")])
            parameters.append(color_param(f"color_{index}", f"Colour {index}", PALETTE[(index - 1) % len(PALETTE)],
                                          slice_targets, role=("primary", "accent")[index - 1] if index <= 2 else None))
    axis_y = base
    if kind != "pie":
        builder.layer("Axis", Graphic(kind="rectangle", text="", x=round(x0, 1), y=round(axis_y - 0.002 * height, 1),
                                      width=round(x1 - x0, 1), height=round(max(2, 0.004 * height), 1),
                                      color=TEXT_COLOR))
    for index, (label, value) in enumerate(zip(labels, numbers), 1):
        layer = f"Legend {index}" if kind == "pie" else f"Label {index}"
        parameters.append(text_param(f"label_{index}", f"Label {index}", label, [(layer, "text")],
                                     max_length=MAX_LABEL))
        shown = next(s.graphic.text for s in builder.project.sources if s.name == f"Value {index}")
        parameters.append(text_param(f"value_{index}", f"Value {index}", shown, [(f"Value {index}", "text")],
                                     max_length=40))
    if kind != "pie":
        parameters.append(color_param("accent", "Chart colour", PALETTE[0], accent, role="accent"))
    colour_targets = [(name, "color") for name in texts] + ([("Axis", "color")] if kind != "pie" else [])
    parameters.append(color_param("text_color", "Text colour", TEXT_COLOR, colour_targets, role="text"))
    parameters.append(font_param(texts))
    parameters.append(duration_param(DEFAULT_DURATION_MS, intro_ms + 500))
    name = f"{kind.capitalize()} chart" + (f" - {title}" if title else f" ({count} items)")
    use_when = (f"A {kind} chart of these {count} numbers made by the Chart generator (Picture and Motion > "
                f"Chart...). Its title, unit, labels, value texts, colours, font and length are its values; "
                "new numbers need the Chart dialog.")
    generator = {"kind": "chart", "chart": kind, "labels": labels, "values": numbers, "unit": unit, "title": title,
                 "digits": digits, "min_duration_ms": intro_ms + 500}
    template_id = digest_id("chart", kind, labels, numbers, unit, aspect, digits)
    return finish(template_id, name, use_when, ["chart", kind, "generated", "data"], aspect, builder, parameters,
                  generator)


def _slice_nodes(start_angle: float, theta: float, arcs: int) -> list:
    """Path nodes of a pie slice from ``start_angle`` (degrees, clockwise from the right; -90 = the top) spanning
    ``theta`` degrees, normalised to the pie's square box: the centre, then ``arcs`` arc nodes with the bezier
    handles of a circular arc (the full slice uses segments of at most 60 degrees). ``theta`` 0 puts every arc
    node on the start point, so a sweep's keyframes keep the node count."""
    arcs = max(2, int(arcs))
    piece = math.radians(theta) / (arcs - 1)
    handle = (4.0 / 3.0) * math.tan(piece / 4.0) * 0.5
    nodes = [[0.5, 0.5, 0.5, 0.5, 0.5, 0.5]]
    for index in range(arcs):
        a = math.radians(start_angle) + piece * index
        px, py = 0.5 + 0.5 * math.cos(a), 0.5 + 0.5 * math.sin(a)
        tx, ty = -math.sin(a), math.cos(a)
        in_x, in_y = (px - handle * tx, py - handle * ty) if index > 0 else (px, py)
        out_x, out_y = (px + handle * tx, py + handle * ty) if index < arcs - 1 else (px, py)
        nodes.append([round(v, 5) for v in (px, py, in_x, in_y, out_x, out_y)])
    return nodes


def chart_data(generator: dict) -> dict:
    """What the Chart dialog shows for a placed chart: kind, labels (the instance's edited labels when it has them),
    numbers, title, unit, digits."""
    values = generator.get("instance_values", {})
    labels = list(generator.get("labels", []))
    for index in range(len(labels)):
        edited = values.get(f"label_{index + 1}")
        if isinstance(edited, str) and edited.strip():
            labels[index] = edited
    return {"kind": generator.get("chart", "bar"), "labels": labels, "values": list(generator.get("values", [])),
            "title": values.get("title", generator.get("title", "")),
            "unit": values.get("unit", generator.get("unit", "")),
            "digits": generator.get("digits", "western"), "length": values.get("length", DEFAULT_DURATION_MS)}


# ----------------------------------------------------------------------------- the command
def insert_chart(self, kind: str, labels: list, values: list, title: str = "", unit: str = "",
                 duration_ms: int = DEFAULT_DURATION_MS, digits: str = "western", start_ms: int | None = None,
                 track_id: str | None = None, replace_clip_id: str | None = None, look: str = "") -> str:
    """A bar, line or pie chart of ``labels`` and ``values`` (up to 12) as a template instance on a new track (or
    ``track_id``) at ``start_ms`` (the window passes the playhead), ``duration_ms`` long, made for the sequence's
    shape: the bars grow, the line draws on, the slices sweep; the Brand Kit's colours and font when the project
    has a kit, or a motion ``look`` ("Clean Cards"). ``replace_clip_id``: that chart goes and this one takes its
    place and track. One undo. Returns the clip id; the chart's words are editable in Picture and Motion >
    Template."""
    aspect = aspect_of(self.project.width, self.project.height)
    template = chart_template(kind, labels, values, title=title, unit=unit, aspect=aspect, digits=digits)
    least = template["generator"]["min_duration_ms"]
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or not least <= duration_ms <= MAX_DURATION_MS:
        raise ValueError(f"The chart needs at least {least} ms for its animation (whole milliseconds, up to "
                         f"{MAX_DURATION_MS}).")
    return insert_generated(self, template, {"title": str(title or "").strip(), "length": duration_ms}, start_ms,
                            track_id, replace_clip_id, look)


METHODS = {"insert_chart": insert_chart}


def attach(editor_class) -> None:
    """Give the Editor the chart.insert command method (command_catalog registers it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["Builder", "DIGITS", "KINDS", "MAX_ITEMS", "PALETTE", "attach", "canvas", "chart_data", "chart_template",
           "color_param", "convert_digits", "digest_id", "duration_param", "ensure_in_library", "finish", "font_param",
           "format_number", "generator_of", "insert_chart", "insert_generated", "number_param", "parse_data",
           "parse_number", "text_param"]
