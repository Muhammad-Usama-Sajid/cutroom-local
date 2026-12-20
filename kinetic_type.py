"""Kinetic type generator (plan v2 Phase C "Chart, counter, callout and kinetic-type generators"): the words of a
text - or of the selected caption - appear one by one or line by line with a motion personality (pop, slide,
typewriter, drop), timed to the words' spoken times when a transcript gives them, else evenly over the length.
Built on chart_generator's shared pieces: a template instance (template format version 2) that Cutroom's own
engine draws.

Each word (or line) is its own text layer that starts at its time and stays to the end; its entrance is a Transform
with keyframes (pop: a scale bounce about the word's centre; slide: from the left; drop: from above) with a fade,
or the typewriter reveal of the text layer. The words are laid out in centred lines, measured with the font the
graphic really uses (graphics_renderer.text_font, Cutroom's own fonts included) when the application runs, else
estimated. Urdu, Arabic and other right-to-left text runs right to left: the first word stands at the right of
the first line and comes in first (a slide comes in from the right); Urdu takes Noto Nastaliq Urdu
(fonts.default_family) and a tall script font gets lines as tall as the font. Every word's text, the colour, the
font, the size and the length are its values, so a spelling can be fixed in Picture and Motion > Template; a new
size, font or word is measured again (template_format.instantiate calls ``relayout``); a new text or timing needs
the Kinetic Type dialog (the template's generator record keeps them).

kinetic.insert also works in an Editor without a template library (a script or a headless Editor): it gets a
library kept in memory (MemoryTemplateStore) for this run.
"""

from __future__ import annotations

from copy import deepcopy
import re

import fonts
from effects import Effect, Graphic, Keyframe
from template_format import MAX_DURATION_MS, MemoryTemplateStore, TemplateError, aspect_of, new_template_id, validate
from chart_generator import (FONT, TEXT_COLOR, Builder, canvas, color_param, digest_id, duration_param, finish,
                             font_param, insert_generated, number_param, text_param)

PERSONALITIES = ("pop", "slide", "typewriter", "drop")
MODES = ("word", "line")
MAX_WORDS = 36
MAX_LINES = 12
DEFAULT_KINETIC_MS = 4000
TAIL_MS = 800          # The last word stays at least this long (its entrance keys stay in its first half).
ENTRANCE_MS = {"pop": 300, "slide": 320, "drop": 380, "typewriter": 0}
# Hebrew, Arabic, Syriac, Thaana, N'Ko ... and the Arabic presentation forms: letters written right to left.
_RTL = re.compile("[֐-ࣿיִ-﷿ﹰ-ﻼ]")
_LATIN = re.compile(r"[A-Za-z]")
_UNIT = re.compile(r"(Word|Line) (\d+)")
TALL_FONT = 1.5        # A font whose line is taller than 1.5 x its size (Nastaliq) gets lines as tall as the font.


def is_rtl(text: str) -> bool:
    """Whether the text is written right to left: more Urdu / Arabic / Hebrew letters than Latin ones."""
    text = str(text or "")
    count = len(_RTL.findall(text))
    return count > 0 and count > len(_LATIN.findall(text))


def words_of(text: str) -> list[str]:
    """The words of the text (split at spaces and line breaks), at most MAX_WORDS."""
    if not isinstance(text, str):
        raise ValueError("The text is needed.")
    words = text.split()
    if not words:
        raise ValueError("Type or paste the words first.")
    if len(words) > MAX_WORDS:
        raise ValueError(f"Kinetic type takes at most {MAX_WORDS} words at a time ({len(words)} given); split the "
                         "text into two.")
    return words


def timings(count: int, duration_ms: int, word_times=None, *, tail_ms: int = TAIL_MS) -> list[tuple[int, int]]:
    """[start, end] in ms of each of ``count`` words: the given ``word_times`` ([[start, end], ...], graphic time)
    when there is one per word, else the words share the length before the tail evenly."""
    if count <= 0:
        return []
    if word_times and len(word_times) == count:
        result = []
        for pair in word_times:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("Word times are [start_ms, end_ms] pairs, one per word.")
            start, end = int(pair[0]), int(pair[1])
            if start < 0 or end < start:
                raise ValueError("Word times are [start_ms, end_ms] pairs in order, from 0.")
            result.append((start, end))
        return result
    span = max(count, duration_ms - tail_ms)
    step = span / count
    return [(round(index * step), round((index + 1) * step)) for index in range(count)]


def _metrics(font_family: str, size: float, bold: bool):
    """Qt's metrics of the font the renderer draws this text with (graphics_renderer.text_font: Cutroom's own fonts
    registered first), or None when no Qt application runs."""
    try:
        from PySide6.QtGui import QFontMetricsF, QGuiApplication
    except ImportError:
        return None
    if QGuiApplication.instance() is None:
        return None
    from graphics_renderer import text_font
    return QFontMetricsF(text_font(Graphic(kind="text", font_family=font_family, font_size=size, bold=bold)))


def measure(word: str, font_family: str, size: float, bold: bool = True) -> float:
    """The width of ``word`` in pixels at this font: Qt's metrics of the renderer's font when the application runs,
    else an estimate."""
    metrics = _metrics(font_family, size, bold)
    if metrics is not None:
        return float(metrics.horizontalAdvance(word))
    return 0.58 * size * len(word)


def line_height(font_family: str, size: float, bold: bool = True) -> float:
    """A line's height: 1.3 x the size, or the font's own line when it is a tall script font (Nastaliq), so the
    box never cuts the letters off."""
    metrics = _metrics(font_family, size, bold)
    tall = float(metrics.height()) if metrics is not None else 0.0
    return tall if tall > TALL_FONT * size else size * 1.3


def layout(words: list[str], width: int, height: int, *, size: float, font_family: str = FONT,
           bold: bool = True, max_width: float | None = None, rtl: bool = False,
           one_per_line: bool = False) -> list[dict]:
    """Boxes of the words: lines wrapped to ``max_width`` (84 % of the width), centred, the block centred on the
    canvas. ``rtl``: each line runs from the right (the first word at the right). ``one_per_line``: every entry
    is a line of its own (line by line). Each entry: {"text", "line", "x", "y", "w", "h"} in pixels."""
    max_width = max_width or 0.84 * width
    space = measure(" ", font_family, size, bold)
    line_h = line_height(font_family, size, bold)
    lines: list[list[tuple[str, float]]] = [[]]
    used = 0.0
    for word in words:
        w = measure(word, font_family, size, bold) + size * 0.3
        if lines[-1] and (one_per_line or used + space + w > max_width):
            lines.append([])
            used = 0.0
        lines[-1].append((word, w))
        used += w + (space if len(lines[-1]) > 1 else 0)
    block_h = line_h * len(lines)
    top = max(0.04 * height, (height - block_h) / 2)
    boxes = []
    for row, line in enumerate(lines):
        total = sum(w for _, w in line) + space * (len(line) - 1)
        x = (width - total) / 2
        if rtl:
            x += total  # The right edge of the line; each word goes to the left of the one before.
        for word, w in line:
            left = x - w if rtl else x
            boxes.append({"text": word, "line": row, "x": round(left, 1), "y": round(top + row * line_h, 1),
                          "w": round(w, 1), "h": round(line_h, 1)})
            x = left - space if rtl else x + (w + space)
    return boxes


def _entrance(personality: str, box: dict, width: int, height: int, start: int, end: int,
              rtl: bool = False) -> tuple[list, dict]:
    """(effects, graphic extras) of a word's entrance (a right-to-left slide comes in from the right)."""
    if personality == "typewriter":
        seconds = max(0.05, (end - start) / 1000)
        return [], {"reveal_cps": round(min(200.0, max(1.0, len(box["text"]) / seconds)), 2)}
    transform = Effect("", "transform", params={"x": 0.0, "y": 0.0, "scale": 1.0, "rotation": 0.0, "opacity": 1.0,
                                                 "anchor_x": 0.5, "anchor_y": 0.5})
    if personality == "pop":
        cx, cy = box["x"] + box["w"] / 2, box["y"] + box["h"] / 2
        transform.params["anchor_x"] = round(min(1.0, max(0.0, cx / width)), 4)
        transform.params["anchor_y"] = round(min(1.0, max(0.0, cy / height)), 4)
        transform.keyframes["scale"] = [Keyframe(0, 0.4, "ease_in_out"), Keyframe(160, 1.12, "ease_in_out"),
                                        Keyframe(300, 1.0, "linear")]
        fade = 120
    elif personality == "slide":
        offset = round((0.05 if rtl else -0.05) * width, 1)
        transform.keyframes["x"] = [Keyframe(0, offset, "ease_in_out"), Keyframe(320, 0.0, "linear")]
        fade = 260
    else:  # drop
        transform.keyframes["y"] = [Keyframe(0, round(-0.14 * height, 1), "ease_in_out"), Keyframe(380, 0.0, "linear")]
        fade = 160
    fade_effect = Effect("", "fade", params={"in_ms": fade, "out_ms": 0, "end_ms": 0})
    return [transform, fade_effect], {}


def kinetic_template(text: str, *, personality: str = "pop", by: str = "word", duration_ms: int = DEFAULT_KINETIC_MS,
                     word_times=None, aspect: str = "16:9") -> dict:
    """A valid template of the words of ``text`` entering one by one (``by`` "word") or line by line ("line") with
    ``personality``, timed to ``word_times`` ([[start, end], ...] per word, graphic time) when given for every word,
    else evenly over ``duration_ms``."""
    if personality not in PERSONALITIES:
        raise ValueError(f"The personality is one of {', '.join(PERSONALITIES)}.")
    if by not in MODES:
        raise ValueError(f"by is one of {', '.join(MODES)}.")
    if not isinstance(duration_ms, int) or isinstance(duration_ms, bool) or not 1000 <= duration_ms <= MAX_DURATION_MS:
        raise ValueError(f"The length is whole milliseconds from 1000 to {MAX_DURATION_MS}.")
    words = words_of(text)
    times = timings(len(words), duration_ms, word_times)
    width, height = canvas(aspect)
    size = round(0.09 * height) if width > height else round(0.055 * height)
    rtl = is_rtl(text)
    family = fonts.default_family(FONT, text)  # Urdu: Noto Nastaliq Urdu; anything else keeps the stock font.
    boxes = layout(words, width, height, size=size, font_family=family, rtl=rtl)
    last_start = max(start for start, _ in times)
    length = max(duration_ms, last_start + TAIL_MS)
    builder = Builder("Kinetic type", aspect, length)
    units: list[tuple[str, dict, int, int]] = []  # (layer name, box, start, end)
    if by == "word":
        for index, (box, (start, end)) in enumerate(zip(boxes, times), 1):
            units.append((f"Word {index}", box, start, end))
    else:
        rows = sorted({box["line"] for box in boxes})
        if len(rows) > MAX_LINES:
            raise ValueError(f"At most {MAX_LINES} lines; shorten the text.")
        for row in rows:
            members = [(box, times[index]) for index, box in enumerate(boxes) if box["line"] == row]
            x = min(box["x"] for box, _ in members)
            right = max(box["x"] + box["w"] for box, _ in members)
            merged = {"text": " ".join(box["text"] for box, _ in members), "line": row, "x": x, "y": members[0][0]["y"],
                      "w": round(right - x, 1), "h": members[0][0]["h"]}
            units.append((f"Line {row + 1}", merged, members[0][1][0], max(end for _, (_, end) in members)))
    names = []
    for number, (name, box, start, end) in enumerate(units, 1):
        start = min(start, length - TAIL_MS)
        effects, extras = _entrance(personality, box, width, height, start, max(end, start + 50), rtl)
        for index, effect in enumerate(effects):
            effect.id = f"k-{number}-{index}"
        graphic = Graphic(kind="text", text=box["text"], x=box["x"], y=box["y"], width=box["w"], height=box["h"],
                          color=TEXT_COLOR, font_family=family, font_size=size, bold=True, alignment="center",
                          **extras)
        builder.layer(name, graphic, start_ms=start, effects=effects)
        names.append(name)
    parameters = [text_param(f"{'word' if by == 'word' else 'line'}_{index}", name, box["text"], [(name, "text")],
                             max_length=80 if by == "word" else 200)
                  for index, (name, box, _, _) in enumerate(units, 1)]
    font = font_param(names)
    font["default"] = family
    parameters += [color_param("text_color", "Colour", TEXT_COLOR, [(name, "color") for name in names], role="text"),
                   font, number_param("size", "Size", size, 8, height, names),
                   duration_param(length, min(length, last_start + TAIL_MS))]
    generator = {"kind": "kinetic", "text": " ".join(words), "personality": personality, "by": by,
                 "word_times": [list(pair) for pair in times], "duration_ms": length, "timed": bool(word_times),
                 "min_duration_ms": min(length, last_start + TAIL_MS)}
    parts = ["kinetic", words, personality, by, times, length, aspect]
    if rtl:
        # A new id for right-to-left text: a library entry made by the old left-to-right layout is not reused.
        generator["rtl"] = True
        parts.append("rtl")
    template_id = digest_id(*parts)
    short = " ".join(words)[:40] + ("..." if len(" ".join(words)) > 40 else "")
    return finish(template_id, f"Kinetic type ({personality}) - {short}"[:80],
                  f"The words \"{short}\" entering {by} by {by} with the {personality} motion, made by the Kinetic "
                  "Type generator (Picture and Motion > Kinetic Type...); every word, the colour, font, size and "
                  "length are its values; a new text or timing needs the dialog.",
                  ["kinetic", "words", personality, "generated"], aspect, builder, parameters, generator)


def relayout(child, fit: tuple = (1.0, 0.0, 0.0)) -> bool:
    """Measure a kinetic instance's words again (``child``: the instance's inner Project, its values applied; ``fit``:
    (scale, dx, dy) of template_format._fit_project) and place their boxes as kinetic_template would, with the
    words' own text, font, size and boldness: a bigger size or a longer word is never cut off. Words that wrap
    move to the next line; line by line, each line stays a line. A pop's anchor follows its word. Returns whether
    there were word or line layers."""
    scale, dx, dy = fit
    units = []
    for source in child.sources:
        graphic = source.graphic
        found = _UNIT.fullmatch(source.name or "")
        if found and graphic is not None and graphic.kind == "text":
            units.append((found.group(1), int(found.group(2)), source))
    if not units:
        return False
    units.sort(key=lambda unit: (unit[0], unit[1]))
    sources = [source for _, _, source in units]
    first = sources[0].graphic
    texts = [source.graphic.text for source in sources]
    area_w, area_h = child.width - 2 * dx, child.height - 2 * dy
    boxes = layout(texts, area_w, area_h, size=first.font_size, font_family=first.font_family, bold=first.bold,
                   rtl=is_rtl(" ".join(texts)), one_per_line=units[0][0] == "Line")
    by_source = {}
    for source, box in zip(sources, boxes):
        graphic = source.graphic
        graphic.x, graphic.y = box["x"] + dx, box["y"] + dy
        graphic.width, graphic.height = max(1.0, box["w"]), max(1.0, box["h"])
        by_source[source.id] = graphic
    for clip in child.clips:
        graphic = by_source.get(clip.source_id)
        transform = next((e for e in clip.effects if e.kind == "transform"), None) if graphic else None
        if transform is None or "scale" not in transform.keyframes:
            continue
        cx, cy = graphic.x + graphic.width / 2, graphic.y + graphic.height / 2
        transform.params["anchor_x"] = round(min(1.0, max(0.0, cx / child.width)), 4)
        transform.params["anchor_y"] = round(min(1.0, max(0.0, cy / child.height)), 4)
    return True


def insert_kinetic_type(self, text: str, personality: str = "pop", by: str = "word",
                        duration_ms: int = DEFAULT_KINETIC_MS, word_times: list | None = None,
                        start_ms: int | None = None, track_id: str | None = None,
                        replace_clip_id: str | None = None, look: str = "") -> str:
    """The words of ``text`` (at most 36) appearing one by one (``by`` "word") or line by line ("line") with the
    ``personality`` pop, slide, typewriter or drop, timed to ``word_times`` ([[start_ms, end_ms], ...] from the
    clip's start, one per word, as a caption's word times) when given, else evenly over ``duration_ms``; a template
    instance on a new track (or ``track_id``) at ``start_ms``. ``replace_clip_id``: that one goes and this takes
    its place. ``look``: a motion look ("Clean Cards": its headline font, Urdu in its Nastaliq, its colours). One
    undo. An Editor without a template library gets one kept in memory. Returns the clip id."""
    aspect = aspect_of(self.project.width, self.project.height)
    template = kinetic_template(text, personality=personality, by=by, duration_ms=duration_ms, word_times=word_times,
                                aspect=aspect)
    return insert_generated(self, template, {"length": template["duration_ms"]}, start_ms, track_id, replace_clip_id,
                            look)


METHODS = {"insert_kinetic_type": insert_kinetic_type}


def attach(editor_class) -> None:
    """Give the Editor the kinetic.insert command method (command_catalog registers it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["MAX_WORDS", "MODES", "PERSONALITIES", "MemoryTemplateStore", "attach", "insert_kinetic_type", "is_rtl",
           "kinetic_template", "layout", "line_height", "measure", "relayout", "timings", "words_of"]
