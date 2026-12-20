"""The animation library (OWNER_REQUESTS 117, 16 November 2026): "you can build as many animations as you think of,
mostly usable" - and then: "only HIGH-END like the training videos I gave". So a smaller set of the motion graphics
creators of every kind use most, each built to the level of the owner's training batch (docs/research/
training-batch1/README.md): dark translucent glass cards with a thin light border and a soft shadow, small grey
labels, a bold clean sans for numbers and names, the cream italic serif for a key word, ONE accent colour, smooth
easing (ease-out or a gentle spring, never linear), parts built 60-120 ms apart, numbers that roll, lines that draw
on, a soft float. Nothing clip-art like.

They are ready presets of graphic.insert_motion_overlay (drawn by the fast ThorVG engine, overlay_renderer.py;
plain plans): motion_overlay registers them in one block of its own. The edit brain NAMES a preset and fills its
words (motion.anim_presets lists them with their knowledge cards, knowledge/cards/animation_library.json); it never
designs one. Colours and fonts come from the motion look (motion_look.py); Urdu is shaped right to left in the
look's Nastaliq and every layout turns round for it. In 200-400 ms, out 150-300 ms. The command refuses a protected
part (recitation, quotations); an Arabic quotation never goes into a card; the Islamic presets (hadith_card,
prayer_times, geometric_frame) are for Islamic videos only and show ONLY words the owner gives.
"""

from __future__ import annotations

from fractions import Fraction
import json
import math
from pathlib import Path
import re

from motion_presets import (MAX_ITEM_TEXT, MAX_TITLE, PresetError, _alpha, _check_words, _clean_items,
                            _count_texts, _cubic_circle, _ellipse, _fade, _keys, _measure, _mix, _number_parts, _part,
                            _rect, _round_points, _timed, _urdu, _words)

PRESETS = {
    "serif_keyword": "A key line with ONE word in the cream italic serif (text: 'and the *Reason* why I say' - the "
                     "word between stars is the big serif word, the others small sans words that rise one by one); "
                     "mode focus: the serif word comes into focus, rise: it rises.",
    "lower_third": "A person's name (text) and role (title) on a glass bar with an accent line that draws on; mode "
                   "line: no bar, a thin accent line draws under the name.",
    "quote_card": "A quote (text) in the cream serif on a glass card with a large accent quote mark; title: who said "
                  "it, items: one line under the name (a book, a role).",
    "stat_card": "A big number that rolls up (text: 155, $12,400, 2.4M) with a small grey label (title) on a glass "
                 "card; items: a change such as +24% or -8% in a chip with an arrow; mode spark: a small line chart "
                 "draws on beside it.",
    "compare_bars": "1-4 rows 'Label: 154%' (items): thin bars fill one after another while their numbers roll, on a "
                    "glass card (title: a small header); over 100 % a dotted mark shows where 100 % is.",
    "bar_chart": "2-6 bars 'Label: 40' (items) grow one after another from the base line with their numbers; the "
                 "biggest in the accent colour; title: the header.",
    "line_chart": "A line that draws on through 3-8 points 'Label: 10' (items), with a soft area under it and a "
                  "glowing end point (text: a chip at the end, such as +320%); no items: a growth curve; title: "
                  "the header.",
    "rating_stars": "Five stars that fill one after another to value (0-5, halves too) with the score rolling "
                    "(text, else the value) and a grey line (title, such as 2,140 reviews).",
    "price_tag": "The new price (text) rises in big type, the old price (items: one) is struck through and a "
                 "discount chip pops in (worked out from the two prices); title: the product's name.",
    "specs_card": "2-4 facts side by side 'Label: value' (items: Beds: 3, Baths: 2, Size: 1,450 sq ft; Protein: "
                  "32 g) on a glass card with thin dividers that draw on; title: a header.",
    "callout_pointer": "A pulsing dot at x / y (the thing to point at), a thin line that draws out to a glass label "
                       "(text; title: a small grey line above it).",
    "spotlight": "Everything but a soft circle at x / y goes dark (size: the circle's width), a thin ring draws "
                 "round it; text: an optional word under it.",
    "location_pin": "A pin that drops onto x / y with a soft bounce and a ripple, and a glass label with the "
                    "place's name (text) and a grey line (title, such as the country).",
    "quiz_card": "A question (text) with 2-4 options (items) on a glass card; a thin timer line runs down, then "
                 "the right option (value: its number 1-4) lights up with a tick and the others dim; mode "
                 "true_false: the options are True / False (Urdu: درست / غلط) unless items say otherwise.",
    "pros_cons": "Two glass columns: good points ('+ Fast', items) with ticks and bad points ('- Costly') with "
                 "crosses, built row by row; title: the two headers 'Pros | Cons'.",
    "news_banner": "A news headline (text) on a slim glass banner low in the frame, with an accent tag (title, "
                   "default BREAKING); mode live: a pulsing dot and LIVE in the tag.",
    "podcast_speaker": "A speaker's name (text) and role (title) on a glass pill with a round initial badge and a "
                       "small sound wave that moves while they talk.",
    "follow_card": "The ending follow card: a round initial badge, the channel's handle (text), a grey line "
                   "(title) and a button (items: its word, then the word after the press) that is pressed and "
                   "turns to the accent with a tick. No platform logo or colour.",
    "hadith_card": "ISLAMIC VIDEOS ONLY. The translation the owner gives (text, Urdu or English; never Arabic, "
                   "never generated) on a glass card with a thin gold border and a geometric star that draws on; "
                   "title: the reference (such as Sahih Bukhari 6018); mode dua: the header says Dua.",
    "prayer_times": "ISLAMIC VIDEOS ONLY. 2-6 prayer times 'Fajr: 05:12' (items, the owner's own) on a glass card; "
                    "value: the row that lights (the next prayer); title: the place and day.",
    "geometric_frame": "ISLAMIC VIDEOS ONLY. A thin gold double border with eight-point star corners draws on "
                       "round the frame; text: an optional heading at the top inside it.",
}
MODES = {"serif_keyword": ("focus", "rise"), "lower_third": ("glass", "line"), "quote_card": ("card",),
         "stat_card": ("card", "spark"), "compare_bars": ("card",), "bar_chart": ("card",), "line_chart": ("card",),
         "rating_stars": ("card",), "price_tag": ("card",), "specs_card": ("card",), "callout_pointer": ("label",),
         "spotlight": ("circle",), "location_pin": ("pin",), "quiz_card": ("options", "true_false"),
         "pros_cons": ("columns",), "news_banner": ("banner", "live"), "podcast_speaker": ("wave",),
         "follow_card": ("card",), "hadith_card": ("hadith", "dua"), "prayer_times": ("card",),
         "geometric_frame": ("frame",)}
ASSET_FORMATS: dict = {}            # None of them takes an asset: every shape is drawn here.
ISLAMIC_ONLY = ("hadith_card", "prayer_times", "geometric_frame")
NEEDS_TEXT = ("serif_keyword", "lower_third", "quote_card", "stat_card", "price_tag", "quiz_card", "news_banner",
              "podcast_speaker", "follow_card", "hadith_card")
ITEM_LIMITS = {"quote_card": (0, 1), "stat_card": (0, 1), "compare_bars": (1, 4), "bar_chart": (2, 6),
               "line_chart": (0, 8), "price_tag": (0, 1), "specs_card": (2, 4), "quiz_card": (0, 4),
               "pros_cons": (2, 8), "follow_card": (0, 2), "prayer_times": (2, 6)}
VALUES = {"rating_stars": (0.0, 5.0), "quiz_card": (1.0, 4.0), "prayer_times": (1.0, 6.0)}
ENTER_MS = 320          # In: 200-400 ms.
EXIT_MS = 220           # Out: 150-300 ms.
STEP_MS = 90            # Parts of one card: 60-120 ms apart.
ROLL_MS = 900           # A number rolls up in this long.
HAIR = " "         # Letter spacing for small capital labels (the engine has no tracking of its own).
CARDS_FILE = Path(__file__).resolve().parent / "knowledge" / "cards" / "animation_library.json"


# ----------------------------------------------------------------------------- the shared parts
def _context(preset, width, height, duration, look, *, x, y, size, color, mode, value) -> dict:
    return {"width": float(width), "height": float(height), "unit": float(min(width, height)),
            "duration": int(duration), "look": look, "accent": color or look.palette["accent"], "x": x, "y": y,
            "size": size, "mode": mode or MODES[preset][0], "value": float(value)}


def _place(c, default_x: float, default_y: float) -> tuple[float, float]:
    return (c["width"] * (c["x"] if c["x"] >= 0 else default_x), c["height"] * (c["y"] if c["y"] >= 0 else default_y))


def _glass_colours(look) -> tuple[str, str]:
    navy = look.palette["navy"]
    return _mix(navy, "#1d222b", 0.72), _mix(navy, "#07090c", 0.72)


def _glass(c, ident: str, w: float, h: float, *, radius: float | None = None, border: str = "") -> list[dict]:
    """A glass card centred on the group's origin: a soft blurred shadow below it, the dark translucent body with a
    gentle top-to-bottom shade and a thin light border."""
    unit, look = c["unit"], c["look"]
    r = min(h / 2, w / 2, 0.034 * unit if radius is None else radius)
    top, bottom = _glass_colours(look)
    shade = {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": round(h, 1),
             "stops": [[0, _alpha(top, 0.8)], [1, _alpha(bottom, 0.88)]]}
    shadow = _rect(0.94 * w, 0.9 * h, r, _alpha(look.palette["shadow"], 0.6), blur=round(max(1.0, 0.022 * unit), 1))
    edge = border or _alpha("#ffffff", 0.17)
    body = _rect(w, h, r, shade, stroke={"color": edge, "width": round(max(1.0, 0.0017 * unit), 1)})
    return [_part(shadow, f"{ident}-shadow", -0.47 * w, -0.45 * h + 0.02 * unit), _part(body, f"{ident}-body",
                                                                                      -w / 2, -h / 2)]


def _card_motion(c, cx: float, cy: float, life: int, *, rise: float = 0.03, low: float = 0.94) -> dict:
    """The card's own move: it rises with the look's spring and settles, then pulls back a little as it leaves."""
    unit = c["unit"]
    leave = max(ENTER_MS + 2, life - EXIT_MS)
    return {"x": round(cx, 2),
            "y": _keys([(0, cy + rise * unit, "Enter"), (ENTER_MS, cy, "hold"), (leave, cy, "Exit"),
                        (life, cy + 0.008 * unit, "linear")]),
            "scale": _keys([(0, low, "Enter"), (ENTER_MS, 1.0, "linear"), (leave, 1.012, "Exit"),
                            (life, 0.97, "linear")]),
            "opacity": _fade(180, leave, life)}


def _part_motion(c, cx: float, cy: float, life: int, *, rise: float = 0.012, enter: int = 280,
                 dx: float = 0.0) -> dict:
    """A part that comes in after the card: a short rise (or slide) with an ease-out and a fade."""
    unit = c["unit"]
    leave = max(enter + 2, life - EXIT_MS)
    motion = {"x": round(cx, 2) if not dx else _keys([(0, cx + dx * unit, "Ease Out"), (enter, cx, "hold")]),
              "y": _keys([(0, cy + rise * unit, "Ease Out"), (enter, cy, "hold")]) if rise else round(cy, 2),
              "opacity": _fade(min(200, enter), leave, life)}
    return motion


def _late(c, motion: dict, start: int, fade: int = 200) -> dict:
    """A group's move for a part shown from the group's start (start 0) that fades in only at ``start``: it moves
    with the group and leaves with it."""
    duration = c["duration"]
    leave = max(start + fade + 1, duration - EXIT_MS)
    opening = [(0, 0.0, "Ease Out"), (fade, 1.0, "hold")] if start <= 0 else [
        (0, 0.0, "hold"), (start, 0.0, "Ease Out"), (start + fade, 1.0, "hold")]
    return {**motion, "opacity": _keys(opening + [(leave, 1.0, "Exit"), (duration, 0.0, "linear")])}


def _put(layers: list, layer: dict, ident: str, left: float, top: float, start: int, c, transform: dict) -> None:
    life = c["duration"] - start
    if life > EXIT_MS + 20:
        layers.append(_timed(_part(layer, ident, left, top), start, life, transform))


def _grey(c, share: float = 0.58) -> str:
    return _alpha(c["look"].palette["text"], share)


def _label(c, text: str, px: float, fill: str = "", *, fit: float | None = None, align: str = "left"):
    """A small grey label: Latin words in spaced capitals, Urdu as it is (Nastaliq)."""
    if _urdu(text):  # Nastaliq reads smaller than Latin capitals of the same size: a little larger and brighter.
        return _words(c["look"], "body", text, 1.3 * px, fill or _grey(c, 0.75), fit=fit, align=align)
    return _words(c["look"], "body", HAIR.join(text.upper()), px, fill or _grey(c), fit=fit, align=align)


def _bold(c, text: str, px: float, fill: str = "", *, fit: float | None = None, align: str = "left",
          wrap: float | None = None):
    return _words(c["look"], "body", text, px, fill or c["look"].palette["text"], bold=True, fit=fit, align=align,
                  max_width=wrap)


def _serif(c, text: str, px: float, fill: str = "", *, fit: float | None = None, wrap: float | None = None,
           align: str = "center"):
    """The cream italic serif for key words (Latin only); Urdu words in the look's Nastaliq instead."""
    import fonts
    fill = fill or c["look"].palette["cream"]
    if _urdu(text):
        return _words(c["look"], "urdu", text, 0.82 * px, fill, fit=fit, max_width=wrap, align=align)
    layer = {"kind": "text", "text": text, "font": fonts.SERIF_ACCENT_FONT, "font_size": round(px, 1), "fill": fill,
             "align": align}
    if wrap:
        layer["max_width"] = round(wrap, 1)
    w, h = _measure(layer)
    if fit and w > fit:
        layer["font_size"] = round(max(4.0, px * fit / w * 0.98), 1)
        w, h = _measure(layer)
    return layer, w, h


def _shadowed(layer: dict, c, strength: float = 0.75) -> dict:
    """Words straight on the footage get a soft dark glow so they read on any picture."""
    return {**layer, "glow": {"color": c["look"].palette["shadow"], "radius": round(max(1.0, 0.016 * c["unit"]), 1),
                              "strength": strength}}


def _roll(layers: list, c, text: str, px: float, x: float, y: float, *, at: int, begin: int, end: int, ident: str,
          align: str = "center", fill: str = "", roll: bool = True) -> float:
    """``text`` rolling up from 0 to its number (each shown value a layer of its own) from ``begin`` to ``end``;
    shown from ``at``. The last value stays to the end. Returns the widest value's width."""
    counts = _count_texts(text, 14) if roll and _number_parts(text) else [text]
    count, duration = len(counts), c["duration"]
    times = [at] + [begin + round((end - begin) * index / max(1, count - 1)) for index in range(1, count)]
    widest = 0.0
    for index, value in enumerate(counts):
        start = times[index]
        stop = times[index + 1] if index + 1 < count else duration
        if stop <= start:
            continue
        words, w, h = _bold(c, value, px, fill)
        widest = max(widest, w)
        anchor = {"left": [0, h / 2], "right": [w, h / 2], "center": [w / 2, h / 2]}[align]
        life, last = stop - start, index + 1 == count
        if index == 0 and last:
            opacity = _fade(160, life - EXIT_MS, life)
        elif index == 0:
            opacity = _keys([(0, 0.0, "Ease Out"), (min(160, life), 1.0, "hold")])
        elif last:
            opacity = _keys([(0, 1.0, "hold"), (max(1, life - EXIT_MS), 1.0, "Exit"), (life, 0.0, "linear")])
        else:
            opacity = 1.0
        layers.append({**words, "id": f"{ident}{index + 1}", "anchor": [round(anchor[0], 2), round(anchor[1], 2)],
                       "start_ms": start, "duration_ms": life,
                       "transform": {"x": round(x, 2), "y": round(y, 2), "opacity": opacity}})
    return widest


def _line(points, colour: str, width: float, *, cap: str = "round") -> dict:
    path = [["M", *points[0]]] + [["L", *point] for point in points[1:]]
    return {"kind": "shape", "shape": "path", "path": _round_points(path), "fill": None,
            "stroke": {"color": colour, "width": round(max(1.0, width), 1), "cap": cap, "join": "round"}}


def _draw(c, cx: float, cy: float, life: int, begin: int, end: int, *, ease: str = "Ease Out") -> dict:
    leave = max(end + 1, life - EXIT_MS)
    # Nothing shows before the line starts (a round cap would leave a dot), then it is fully there.
    opening = [(0, 0.0, "hold"), (begin, 1.0, "hold")] if begin > 0 else [(0, 0.0, "Ease Out"), (60, 1.0, "hold")]
    return {"x": round(cx, 2), "y": round(cy, 2),
            "draw": _keys([(0, 0.0, "hold"), (begin, 0.0, ease), (end, 1.0, "hold")]),
            "opacity": _keys(opening + [(leave, 1.0, "Exit"), (life, 0.0, "linear")])}


def _pair(item: str) -> tuple[str, str]:
    """'Label: value' -> (label, value); '05:12' style times stay whole ('Fajr: 05:12', 'Fajr 05:12')."""
    text = item.strip()
    found = re.match(r"^(.*?)\s*(?::\s|=\s*|\s-\s|：\s*)(.+)$", text)
    if found and found.group(1).strip():
        return found.group(1).strip(), found.group(2).strip()
    found = re.match(r"^(.*\S)\s+([-+$€£₹]?\d[\d.,:%]*\s*\S{0,6})$", text)
    if found:
        return found.group(1).strip(), found.group(2).strip()
    if ":" in text:
        label, _sep, value = text.partition(":")
        return label.strip(), value.strip()
    return text, ""


def _number(text: str) -> float | None:
    parts = _number_parts(text)
    return None if parts is None else parts[1]


def _star(r: float, inner: float = 0.42) -> list[tuple[float, float]]:
    """A five-point star's ten corners round (0, 0), the top point first."""
    points = []
    for index in range(10):
        angle = -math.pi / 2 + index * math.pi / 5
        radius = r if index % 2 == 0 else r * inner
        points.append((radius * math.cos(angle), radius * math.sin(angle)))
    return points


def _left_of(points, limit: float) -> list[tuple[float, float]]:
    """The part of a closed polygon left of x = ``limit`` (one clipping edge)."""
    out = []
    for index, current in enumerate(points):
        previous = points[index - 1]
        inside_now, inside_before = current[0] <= limit, previous[0] <= limit
        if inside_now != inside_before:
            share = (limit - previous[0]) / (current[0] - previous[0])
            out.append((limit, previous[1] + share * (current[1] - previous[1])))
        if inside_now:
            out.append(current)
    return out


def _polygon(points, fill, **extra) -> dict:
    path = [["M", *points[0]]] + [["L", *point] for point in points[1:]] + [["Z"]]
    return {"kind": "shape", "shape": "path", "path": _round_points(path), "fill": fill, **extra}


def _rosette(r: float) -> list:
    """An eight-point star (two squares turned 45 degrees apart) as one outline path round (0, 0)."""
    points = []
    for index in range(16):
        angle = -math.pi / 2 + index * math.pi / 8
        radius = r if index % 2 == 0 else r * 0.76
        points.append((radius * math.cos(angle), radius * math.sin(angle)))
    return _round_points([["M", *points[0]]] + [["L", *point] for point in points[1:]] + [["Z"]])


def _smooth(points) -> list:
    """A smooth path through ``points`` (Catmull-Rom as cubic curves)."""
    path = [["M", *points[0]]]
    for index in range(len(points) - 1):
        p0 = points[max(0, index - 1)]
        p1, p2 = points[index], points[index + 1]
        p3 = points[min(len(points) - 1, index + 2)]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        path.append(["C", *c1, *c2, *p2])
    return _round_points(path)


def _tick(s: float) -> list:
    return [(-0.36 * s, 0.02 * s), (-0.1 * s, 0.28 * s), (0.4 * s, -0.3 * s)]


def _cross(s: float) -> tuple[list, list]:
    return [(-0.3 * s, -0.3 * s), (0.3 * s, 0.3 * s)], [(0.3 * s, -0.3 * s), (-0.3 * s, 0.3 * s)]


# ----------------------------------------------------------------------------- titles and text
def _serif_keyword(c, *, text, items, title) -> list[dict]:
    unit, palette = c["unit"], c["look"].palette
    found = re.match(r"^(.*?)\*(.+?)\*(.*)$", text)
    before, key, after = (found.group(1).strip(), found.group(2).strip(), found.group(3).strip()) if found else (
        title, text.replace("*", "").strip(), "")
    rtl = _urdu(" ".join([before, key, after]))
    px = (c["size"] or 0.15) * unit
    cx, cy = _place(c, 0.5, 0.66)  # The captions zone, below the face (never the middle).
    key_layer, kw, kh = _serif(c, key, px, fit=0.9 * c["width"])
    key_layer = _shadowed(key_layer, c, 0.6)
    if not _urdu(key):  # A soft chrome shade, light at the top: the training batch's serif key word.
        cream = palette["cream"]
        key_layer["fill"] = {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": round(kh, 1),
                             "stops": [[0, "#ffffff"], [0.5, cream], [1, _mix(cream, "#8f8a82", 0.55)]]}
    layers: list[dict] = []
    # Three lines stacked by their INK boxes (the engine's text box is the drawn outline's box): the small line
    # just above the key word, the key word, the small line just below - a clear gap between them, never touching
    # (the training frame b1v03). The gap is 8 % of the key word's ink height, so the key word's small grow (at
    # most 4 % each side) never reaches a small line.
    gap = 0.08 * kh
    top_line = _bold(c, before, 0.3 * px, palette["text"]) if before else None
    bottom_line = ((_serif(c, after, 0.42 * px) if rtl else _words(c["look"], "script", after, 0.4 * px,
                                                                   palette["cream"])) if after else None)
    key_left, key_right = cx - kw / 2, cx + kw / 2
    indent = 0.04 * kw
    key_at = 160 if before else 80
    life = c["duration"] - key_at
    leave = max(ENTER_MS + 2, life - EXIT_MS)
    if top_line:
        layer, tw, th = top_line
        tx = (key_right - indent - tw) if rtl else (key_left + indent)
        _put(layers, _shadowed(layer, c), "before", 0, 0, 0, c,
             _part_motion(c, tx, cy - kh / 2 - gap - th, c["duration"], rise=-0.012, enter=300))
    if c["mode"] == "focus":
        soft = {**key_layer, "blur": round(max(1.0, 0.014 * unit), 1)}
        soft.pop("glow", None)
        _put(layers, soft, "key-soft", -kw / 2, -kh / 2, key_at, c, {
            "x": round(cx, 2), "y": round(cy, 2),
            "scale": _keys([(0, 1.08, "Ease Out"), (420, 1.0, "hold")]),
            "opacity": _keys([(0, 0.0, "Ease Out"), (140, 0.7, "Ease In"), (420, 0.0, "hold")])})
        sharp = {"x": round(cx, 2), "y": round(cy, 2),
                 "scale": _keys([(0, 1.06, "Ease Out"), (420, 1.0, "linear"), (leave, 1.02, "Exit"),
                                 (life, 0.98, "linear")]),
                 "opacity": _keys([(0, 0.0, "hold"), (120, 0.0, "Ease Out"), (400, 1.0, "hold"),
                                   (leave, 1.0, "Exit"), (life, 0.0, "linear")])}
    else:
        sharp = {"x": round(cx, 2), "y": _keys([(0, cy + 0.03 * unit, "Enter"), (ENTER_MS + 80, cy, "hold")]),
                 "scale": _keys([(0, 1.0, "linear"), (leave, 1.02, "Exit"), (life, 0.98, "linear")]),
                 "opacity": _fade(220, leave, life)}
    _put(layers, key_layer, "key", -kw / 2, -kh / 2, key_at, c, sharp)
    if bottom_line:
        layer, aw, ah = bottom_line
        ax = (key_left + indent) if rtl else (key_right - indent - aw)
        at = key_at + 300
        _put(layers, _shadowed(layer, c), "after", 0, 0, at, c,
             _part_motion(c, ax, cy + kh / 2 + gap, c["duration"] - at, rise=0.012, enter=320))
    return layers


def _lower_third(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(" ".join([text, title]))
    px = (c["size"] or 0.05) * unit
    name, nw, nh = _bold(c, text, px, fit=0.8 * c["width"])
    role = _label(c, title, 0.46 * px, fit=0.8 * c["width"]) if title else None
    rw, rh = (role[1], role[2]) if role else (0.0, 0.0)
    pad, bar = 0.62 * px, 0.08 * px
    inner = max(nw, rw)
    layers: list[dict] = []
    if c["mode"] == "line":
        w = inner + 0.3 * px
        left_default = 0.07 + w / 2 / c["width"]
        cx, cy = _place(c, 1 - left_default if rtl else left_default, 0.8)
        left = cx - w / 2
        line_y = cy + 0.08 * px
        start_x, end_x = (left + w, left) if rtl else (left, left + w)
        stroke = _line([(start_x - cx, 0), (end_x - cx, 0)], accent, 0.07 * px)
        _put(layers, {**stroke, "glow": {"color": accent, "radius": round(0.25 * px, 1), "strength": 0.5}}, "line",
             0, 0, 0, c, _draw(c, cx, line_y, c["duration"], 0, 420, ease="Move"))
        nx = (left + w - nw) if rtl else left
        _put(layers, _shadowed(name, c), "name", 0, 0, 120, c,
             _part_motion(c, nx, line_y - 0.25 * px - nh, c["duration"] - 120, rise=0.02))
        if role:
            rx = (left + w - rw) if rtl else left
            _put(layers, _shadowed(role[0], c), "role", 0, 0, 240, c,
                 _part_motion(c, rx, line_y + 0.3 * px, c["duration"] - 240, rise=-0.012))
        return layers
    gap = 0.18 * px if role else 0
    h = pad * 1.5 + nh + gap + rh
    w = pad * 2 + bar + 0.5 * px + inner
    left_default = 0.06 + w / 2 / c["width"]
    cx, cy = _place(c, 1 - left_default if rtl else left_default, 0.8)
    motion = _card_motion(c, cx, cy, c["duration"], rise=0.0)
    motion["x"] = _keys([(0, cx + (0.04 if rtl else -0.04) * unit, "Enter"), (ENTER_MS + 60, cx, "hold")])
    for part in _glass(c, "bar", w, h, radius=0.22 * h):
        layers.append(_timed(part, 0, c["duration"], motion))
    bar_x = (w / 2 - pad - bar / 2) if rtl else (-w / 2 + pad + bar / 2)
    top = -h / 2 + 0.75 * pad
    stroke = _line([(bar_x, top + nh + gap + rh), (bar_x, top)], accent, bar, cap="round")
    stroke["glow"] = {"color": accent, "radius": round(0.3 * px, 1), "strength": 0.55}
    layers.append(_timed({**stroke, "id": "accent", "anchor": [0, 0]}, 0, c["duration"],
                         {**motion, "draw": _keys([(0, 0.0, "hold"), (160, 0.0, "Ease Out"), (460, 1.0, "hold")])}))
    text_left = (w / 2 - pad - bar - 0.5 * px - nw) if rtl else (-w / 2 + pad + bar + 0.5 * px)
    _put(layers, name, "name", 0, 0, 140, c, _part_motion(c, cx + text_left, cy + top, c["duration"] - 140,
                                                          dx=(0.02 if rtl else -0.02), rise=0))
    if role:
        role_left = (w / 2 - pad - bar - 0.5 * px - rw) if rtl else (-w / 2 + pad + bar + 0.5 * px)
        _put(layers, role[0], "role", 0, 0, 230, c, _part_motion(c, cx + role_left, cy + top + nh + gap,
                                                                 c["duration"] - 230, dx=(0.02 if rtl else -0.02),
                                                                 rise=0))
    return layers


def _quote_card(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(" ".join([text, title, *items]))
    cw = min((c["size"] or 0.84) * unit, 0.94 * c["width"])
    pad = 0.08 * cw
    inner = cw - 2 * pad
    align = "right" if rtl else "left"
    quote, qw, qh = _serif(c, text, (0.095 if _urdu(text) else 0.075) * cw, wrap=inner, align=align)
    author = _bold(c, title, 0.04 * cw, align=align, fit=inner) if title else None
    source = _label(c, items[0], 0.027 * cw, fit=inner, align=align) if items else None
    rule_gap = 0.06 * cw
    h = 1.25 * pad + qh + (rule_gap + 0.004 * cw + 0.04 * cw if author or source else 0)
    h += (author[2] if author else 0) + (0.012 * cw + source[2] if source else 0) + pad
    cx, cy = _place(c, 0.5, 0.42)
    duration = c["duration"]
    motion = _card_motion(c, cx, cy, duration)
    layers = [_timed(part, 0, duration, motion) for part in _glass(c, "card", cw, h)]
    mark, mw, mh = _serif(c, "”" if rtl else "“", 0.3 * cw, accent)
    mark = {**mark, "glow": {"color": accent, "radius": round(0.02 * cw, 1), "strength": 0.35}}
    mx = (cx + cw / 2 - pad - mw * 0.8) if rtl else (cx - cw / 2 + pad * 0.6)
    _put(layers, mark, "mark", -mw / 2, -mh / 2, 120, c, {
        "x": round(mx + mw / 2, 2), "y": round(cy - h / 2 + 0.02 * cw + mh * 0.18, 2),
        "scale": _keys([(0, 0.6, "Back Out"), (360, 1.0, "hold")]), "opacity": _fade(200, duration - 120 - EXIT_MS,
                                                                                    duration - 120)})
    y = cy - h / 2 + 1.25 * pad
    qx = (cx + cw / 2 - pad - qw) if rtl else (cx - cw / 2 + pad)
    _put(layers, quote, "quote", 0, 0, 200, c, _part_motion(c, qx, y, duration - 200, rise=0.016, enter=360))
    y += qh + rule_gap
    if author or source:
        rule_w = 0.12 * cw
        rx = (cx + cw / 2 - pad) if rtl else (cx - cw / 2 + pad)
        rule = _line([(0, 0), ((-rule_w if rtl else rule_w), 0)], accent, 0.004 * cw)
        _put(layers, {**rule, "anchor": [0, 0]}, "rule", 0, 0, 380, c, _draw(c, rx, y, duration - 380, 0, 300))
        y += 0.04 * cw
        for at, block, ident in ((460, author, "author"), (540, source, "source")):
            if not block:
                continue
            layer, bw, bh = block
            bx = (cx + cw / 2 - pad - bw) if rtl else (cx - cw / 2 + pad)
            _put(layers, layer, ident, 0, 0, at, c, _part_motion(c, bx, y, duration - at))
            y += bh + 0.012 * cw
    return layers


# ----------------------------------------------------------------------------- numbers and charts
def _stat_card(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(title)
    spark = c["mode"] == "spark"
    cw = min((c["size"] or 0.66) * unit, 0.94 * c["width"])
    pad = 0.07 * cw
    big = 0.2 * cw
    _probe, nw, nh = _bold(c, text, big)
    if nw > (0.55 if spark else 0.8) * cw:
        big *= (0.55 if spark else 0.8) * cw / nw
        _probe, nw, nh = _bold(c, text, big)
    label = _label(c, title, 0.042 * cw, fit=cw - 2 * pad) if title else None
    h = pad * 1.6 + nh + (0.02 * cw + label[2] if label else 0)
    cx, cy = _place(c, 0.5, 0.6)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    left, right = cx - cw / 2 + pad, cx + cw / 2 - pad
    number_y = cy - h / 2 + 0.8 * pad + nh / 2
    _roll(layers, c, text, big, right if rtl else left, number_y, at=140, begin=260, end=260 + ROLL_MS,
          ident="number", align="right" if rtl else "left")
    if label:
        lx = (right - label[1]) if rtl else left
        _put(layers, label[0], "label", 0, 0, 260, c, _part_motion(c, lx, number_y + nh / 2 + 0.02 * cw,
                                                                   duration - 260))
    if items:
        change = items[0]
        down = change.strip().startswith(("-", "−", "↓")) or "down" in change.lower()
        words, tw, th = _bold(c, change, 0.045 * cw, accent)
        chip_h, arrow = 1.9 * th, 0.6 * th
        chip_w = tw + arrow + 1.4 * th
        chip_x = (left + chip_w / 2) if rtl else (right - chip_w / 2)
        chip_y = cy - h / 2 + 0.7 * pad + chip_h / 2
        pop = {"x": round(chip_x, 2), "y": round(chip_y, 2),
               "scale": _keys([(0, 0.6, "Back Out"), (300, 1.0, "hold")]),
               "opacity": _fade(160, duration - 700 - EXIT_MS, duration - 700)}
        _put(layers, _rect(chip_w, chip_h, chip_h / 2, _alpha(accent, 0.2), stroke={
            "color": _alpha(accent, 0.55), "width": round(max(1.0, 0.0016 * unit), 1)}), "chip", -chip_w / 2,
            -chip_h / 2, 700, c, pop)
        tip = -0.5 * arrow if not down else 0.5 * arrow
        tri = [(0, tip), (0.5 * arrow, -tip), (-0.5 * arrow, -tip)]
        ax = -chip_w / 2 + 0.7 * th + arrow / 2
        _put(layers, _polygon([(px_ + ax, py_) for px_, py_ in tri], accent), "arrow", 0, 0, 700, c, pop)
        _put(layers, words, "change", -chip_w / 2 + 0.7 * th + arrow + 0.3 * th, -th / 2, 700, c, pop)
    if spark:
        sw, sh = 0.32 * cw, 0.42 * h
        sx = (left + 0.0 * cw) if rtl else (right - sw)
        base_y = cy + h / 2 - 0.9 * pad
        shape = [0.25, 0.32, 0.28, 0.45, 0.4, 0.62, 0.7, 0.95]
        if items and items[0].strip().startswith(("-", "−")):
            shape = list(reversed(shape))
        points = [(sx + sw * index / (len(shape) - 1), base_y - sh * value) for index, value in enumerate(shape)]
        if rtl:
            points = [(2 * sx + sw - px_, py_) for px_, py_ in points][::-1]
        stroke = {"kind": "shape", "shape": "path", "path": _smooth(points), "fill": None,
                  "stroke": {"color": accent, "width": round(max(2.0, 0.006 * cw), 1), "cap": "round"},
                  "glow": {"color": accent, "radius": round(0.012 * cw, 1), "strength": 0.5}}
        _put(layers, {**stroke, "anchor": [0, 0]}, "spark", 0, 0, 300, c, _draw(c, 0, 0, duration - 300, 0, 1000,
                                                                                 ease="ease_in_out"))
        end = points[-1]
        dot = 0.024 * cw
        _put(layers, _ellipse(dot, dot, palette["text"], glow={"color": accent, "radius": round(dot, 1),
                                                                "strength": 0.9}), "spark-dot", -dot / 2, -dot / 2,
             1250, c, {"x": round(end[0], 2), "y": round(end[1], 2),
                       "scale": _keys([(0, 0.2, "Back Out"), (260, 1.0, "hold")]),
                       "opacity": _fade(120, duration - 1250 - EXIT_MS, duration - 1250)})
    return layers


def _bars_data(items) -> list[tuple[str, str, float]]:
    rows = []
    for item in items:
        label, value = _pair(item)
        number = _number(value)
        if number is None:
            raise PresetError(f"Each row is 'Label: number' (such as 'Result: 154%'); {item!r} has no number.")
        rows.append((label, value, number))
    return rows


def _compare_bars(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rows = _bars_data(items)
    rtl = _urdu(" ".join([title, *(row[0] for row in rows)]))
    cw = min((c["size"] or 0.74) * unit, 0.94 * c["width"])
    pad, row_h = 0.055 * cw, 0.11 * cw
    px = 0.042 * cw
    labels = [_words(c["look"], "body", row[0], px, _alpha(palette["text"], 0.8)) for row in rows]
    label_w = max(item[1] for item in labels) + 0.04 * cw
    value_w = max(_bold(c, row[1], px)[1] for row in rows) + 0.03 * cw
    head = _label(c, title, 0.03 * cw, fit=cw - 2 * pad) if title else None
    head_h = (head[2] + 0.04 * cw) if head else 0
    h = 2 * pad + head_h + len(rows) * row_h
    cx, cy = _place(c, 0.5, 0.66)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    left, right = cx - cw / 2 + pad, cx + cw / 2 - pad
    y = cy - h / 2 + pad
    if head:
        _put(layers, head[0], "header", 0, 0, 120, c, _part_motion(c, (right - head[1]) if rtl else left, y,
                                                                   duration - 120))
        y += head_h
    track_from = (right - label_w) if rtl else (left + label_w)
    track_to = (left + value_w) if rtl else (right - value_w)
    scale_top = max(100.0, max(row[2] for row in rows)) if any("%" in row[1] for row in rows) else max(
        row[2] for row in rows) or 1.0
    thick = 0.022 * cw
    for index, (label, value, number) in enumerate(rows):
        mid = y + row_h * index + row_h / 2
        at = 220 + index * STEP_MS
        words, lw, lh = labels[index]
        _put(layers, words, f"row{index + 1}-label", 0, 0, at, c,
             _part_motion(c, (right - lw) if rtl else left, mid - lh / 2, duration - at))
        track = _line([(track_from, mid), (track_to, mid)], _alpha(palette["line"], 0.12), thick)
        _put(layers, {**track, "anchor": [0, 0]}, f"row{index + 1}-track", 0, 0, at, c,
             {"x": 0, "y": 0, "opacity": _fade(200, duration - at - EXIT_MS, duration - at)})
        share = max(0.02, min(1.0, number / scale_top))
        end_x = track_from + (track_to - track_from) * share
        colour = accent if index == 0 else _alpha(palette["text"], 0.88)
        fill = _line([(track_from, mid), (end_x, mid)], colour, thick)
        if index == 0:
            fill["glow"] = {"color": accent, "radius": round(0.018 * cw, 1), "strength": 0.45}
        _put(layers, {**fill, "anchor": [0, 0]}, f"row{index + 1}-fill", 0, 0, at, c,
             _draw(c, 0, 0, duration - at, 120, 120 + ROLL_MS, ease="Ease Out"))
        _roll(layers, c, value, px, (left if rtl else right), mid, at=at, begin=at + 120, end=at + 120 + ROLL_MS,
              ident=f"row{index + 1}-value", align="left" if rtl else "right")
    if scale_top > 100.0 and any("%" in row[1] for row in rows):
        mark_x = track_from + (track_to - track_from) * 100.0 / scale_top
        top, bottom = y - 0.01 * cw, y + len(rows) * row_h + 0.005 * cw
        path, step = [], 0.016 * cw
        t = top
        while t < bottom:
            path += [["M", mark_x, t], ["L", mark_x, min(bottom, t + 0.55 * step)]]
            t += step
        dots = {"kind": "shape", "shape": "path", "path": _round_points(path), "fill": None,
                "stroke": {"color": _alpha(palette["line"], 0.55), "width": round(max(1.0, 0.0025 * cw), 1)}}
        _put(layers, {**dots, "anchor": [0, 0]}, "hundred", 0, 0, 500, c,
             {"x": 0, "y": 0, "opacity": _fade(300, duration - 500 - EXIT_MS, duration - 500)})
    return layers


def _bar_chart(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rows = _bars_data(items)
    rtl = _urdu(" ".join([title, *(row[0] for row in rows)]))
    if rtl:
        rows = list(reversed(rows))
    cw = min((c["size"] or 0.86) * unit, 0.94 * c["width"])
    pad = 0.07 * cw
    ch = 0.78 * cw
    head = _label(c, title, 0.032 * cw, fit=cw - 2 * pad) if title else None
    cx, cy = _place(c, 0.5, 0.5)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, ch)]
    left, right = cx - cw / 2 + pad, cx + cw / 2 - pad
    top = cy - ch / 2 + pad
    if head:
        _put(layers, head[0], "header", 0, 0, 120, c, _part_motion(c, (right - head[1]) if rtl else left, top,
                                                                   duration - 120))
        top += head[2] + 0.05 * cw
    label_px = 0.034 * cw
    base = cy + ch / 2 - pad - 1.6 * label_px
    value_px = 0.04 * cw
    plot_top = top + 1.8 * value_px
    height = base - plot_top
    for share in (0.0, 0.5, 1.0):
        gy = base - height * share
        grid = _line([(left, gy), (right, gy)], _alpha(palette["line"], 0.18 if share == 0 else 0.07),
                     max(1.0, 0.0018 * cw), cap="butt")
        _put(layers, {**grid, "anchor": [0, 0]}, f"grid{int(share * 2)}", 0, 0, 160, c,
             _draw(c, 0, 0, duration - 160, 0, 420, ease="Move") if share == 0 else
             {"x": 0, "y": 0, "opacity": _fade(300, duration - 160 - EXIT_MS, duration - 160)})
    count = len(rows)
    slot = (right - left) / count
    bw = min(0.42 * slot, 0.1 * cw)
    top_value = max(row[2] for row in rows) or 1.0
    best = max(range(count), key=lambda index: rows[index][2])
    for index, (label, value, number) in enumerate(rows):
        mid_x = left + slot * (index + 0.5)
        at = 260 + index * STEP_MS
        bar_h = max(bw, height * max(0.0, number) / top_value)
        colour = accent if index == best else _alpha(palette["text"], 0.32)
        bar = _line([(mid_x, base - bw / 2), (mid_x, base - bar_h + bw / 2)], colour, bw)
        if index == best:
            bar["glow"] = {"color": accent, "radius": round(0.03 * cw, 1), "strength": 0.4}
        _put(layers, {**bar, "anchor": [0, 0]}, f"bar{index + 1}", 0, 0, at, c,
             _draw(c, 0, 0, duration - at, 0, 700, ease="Ease Out"))
        _roll(layers, c, value, value_px, mid_x, base - bar_h - 0.9 * value_px, at=at + 200, begin=at + 200,
              end=at + 700, ident=f"value{index + 1}", fill=palette["text"] if index == best else _grey(c, 0.85))
        words, lw, lh = _words(c["look"], "body", label, label_px, _grey(c, 0.7), fit=0.96 * slot)
        _put(layers, words, f"label{index + 1}", 0, 0, at, c,
             _part_motion(c, mid_x - lw / 2, base + 0.45 * label_px, duration - at, rise=0.006))
    return layers


def _line_chart(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    if items and len(items) < 3:
        raise PresetError("The line_chart overlay needs 3-8 points (items 'Label: number'), or none for a growth "
                          "curve.")
    rows = _bars_data(items) if items else [("", "", value) for value in (8, 9, 8.5, 10, 11, 13, 18, 30, 52)]
    rtl = _urdu(" ".join([title, text, *(row[0] for row in rows)]))
    cw = min((c["size"] or 0.86) * unit, 0.94 * c["width"])
    pad = 0.07 * cw
    ch = 0.7 * cw
    cx, cy = _place(c, 0.5, 0.5)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, ch)]
    left, right = cx - cw / 2 + pad, cx + cw / 2 - pad
    top = cy - ch / 2 + pad
    head = _label(c, title, 0.032 * cw, fit=cw - 2 * pad) if title else None
    if head:
        _put(layers, head[0], "header", 0, 0, 120, c, _part_motion(c, (right - head[1]) if rtl else left, top,
                                                                   duration - 120))
        top += head[2] + 0.05 * cw
    named = any(row[0] for row in rows)
    label_px = 0.03 * cw
    base = cy + ch / 2 - pad - (1.6 * label_px if named else 0)
    plot_top = top + 0.06 * cw
    for index in range(4):
        gy = plot_top + (base - plot_top) * index / 3
        grid = _line([(left, gy), (right, gy)], _alpha(palette["line"], 0.16 if index == 3 else 0.06),
                     max(1.0, 0.0018 * cw), cap="butt")
        _put(layers, {**grid, "anchor": [0, 0]}, f"grid{index}", 0, 0, 160, c,
             {"x": 0, "y": 0, "opacity": _fade(300, duration - 160 - EXIT_MS, duration - 160)})
    low, high = min(row[2] for row in rows), max(row[2] for row in rows)
    span = (high - low) or 1.0
    floor = low - 0.12 * span
    count = len(rows)
    xs = [left + (right - left) * index / (count - 1) for index in range(count)]
    if rtl:
        xs = list(reversed(xs))
    points = [(xs[index], base - (base - plot_top) * (row[2] - floor) / (high - floor)) for index, row in
              enumerate(rows)]
    curve = _smooth(points)
    draw_from, draw_to = 320, 320 + 1300
    area = curve + [["L", points[-1][0], base], ["L", points[0][0], base], ["Z"]]
    shade = {"kind": "shape", "shape": "path", "path": area,
             "fill": {"type": "linear", "x1": 0, "y1": round(plot_top, 1), "x2": 0, "y2": round(base, 1),
                      "stops": [[0, _alpha(accent, 0.32)], [1, _alpha(accent, 0.0)]]}}
    _put(layers, {**shade, "anchor": [0, 0]}, "area", 0, 0, draw_to - 300, c,
         {"x": 0, "y": 0, "opacity": _fade(500, duration - draw_to + 300 - EXIT_MS, duration - draw_to + 300)})
    stroke = {"kind": "shape", "shape": "path", "path": curve, "fill": None,
              "stroke": {"color": accent, "width": round(max(2.0, 0.008 * cw), 1), "cap": "round", "join": "round"},
              "glow": {"color": accent, "radius": round(0.016 * cw, 1), "strength": 0.6}}
    _put(layers, {**stroke, "anchor": [0, 0]}, "line", 0, 0, 0, c, _draw(c, 0, 0, duration, draw_from, draw_to,
                                                                        ease="ease_in_out"))
    end = points[-1]
    dot = 0.03 * cw
    after = draw_to - 40
    for ripple in range(2):
        at = after + ripple * 500
        life = duration - at
        _put(layers, _ellipse(dot, dot, None, stroke={"color": accent, "width": round(max(1.0, 0.003 * cw), 1)}),
             f"ripple{ripple + 1}", -dot / 2, -dot / 2, at, c,
             {"x": round(end[0], 2), "y": round(end[1], 2), "scale": _keys([(0, 1.0, "Ease Out"), (900, 3.2, "hold")]),
              "opacity": _keys([(0, 0.8, "Ease Out"), (900, 0.0, "hold"), (life, 0.0, "hold")])})
    _put(layers, _ellipse(dot, dot, palette["text"], glow={"color": accent, "radius": round(dot, 1), "strength": 1.0}),
         "end-dot", -dot / 2, -dot / 2, after, c,
         {"x": round(end[0], 2), "y": round(end[1], 2), "scale": _keys([(0, 0.2, "Back Out"), (280, 1.0, "hold")]),
          "opacity": _fade(100, duration - after - EXIT_MS, duration - after)})
    if text:
        words, tw, th = _bold(c, text, 0.045 * cw, accent)
        chip_w, chip_h = tw + 1.2 * th, 1.8 * th
        chip_x = end[0] + (chip_w / 2 + 0.03 * cw) * (1 if rtl else -1)
        chip_y = max(top + chip_h / 2, end[1] - 0.06 * cw)
        pop = {"x": round(chip_x, 2), "y": round(chip_y, 2), "scale": _keys([(0, 0.6, "Back Out"), (300, 1.0, "hold")]),
               "opacity": _fade(160, duration - after - 120 - EXIT_MS, duration - after - 120)}
        _put(layers, _rect(chip_w, chip_h, chip_h / 2, _alpha(_glass_colours(c["look"])[1], 0.92), stroke={
            "color": _alpha(accent, 0.6), "width": round(max(1.0, 0.0018 * unit), 1)}), "chip", -chip_w / 2,
            -chip_h / 2, after + 120, c, pop)
        _put(layers, words, "chip-words", -tw / 2, -th / 2, after + 120, c, pop)
    if named:
        for index, row in enumerate(rows):
            if not row[0] or (count > 5 and index % 2 and index != count - 1):
                continue
            words, lw, lh = _words(c["look"], "body", row[0], label_px, _grey(c, 0.65))
            at = draw_from + round((draw_to - draw_from) * index / max(1, count - 1))
            _put(layers, words, f"x{index + 1}", 0, 0, at, c,
                 _part_motion(c, xs[index] - lw / 2, base + 0.5 * label_px, duration - at, rise=0.006))
    return layers


def _rating_stars(c, *, text, items, title) -> list[dict]:
    unit, palette = c["unit"], c["look"].palette
    gold = c["accent"] if c["accent"] != c["look"].palette["accent"] else palette["ring"]
    score = c["value"] if c["value"] >= 0 else 5.0
    rtl = _urdu(title)
    cw = min((c["size"] or 0.72) * unit, 0.94 * c["width"])
    star_r = 0.052 * cw
    gap = 0.025 * cw
    words = text or f"{score:.1f}"
    big = 0.12 * cw
    _probe, nw, nh = _bold(c, words, big)
    line = _label(c, title, 0.032 * cw, fit=0.6 * cw) if title else None
    pad = 0.06 * cw
    stars_w = 5 * 2 * star_r + 4 * gap
    h = 2 * pad + max(nh, 2 * star_r + (0.03 * cw + line[2] if line else 0))
    cx, cy = _place(c, 0.5, 0.6)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    total = nw + 0.06 * cw + stars_w
    start_x = cx - total / 2
    number_x = (start_x + total - nw) if rtl else start_x
    stars_left = start_x if rtl else start_x + nw + 0.06 * cw
    stars_y = cy - (0.5 * (0.03 * cw + line[2]) if line else 0)
    _roll(layers, c, words, big, number_x + nw / 2, cy, at=160, begin=320, end=320 + ROLL_MS, ident="score")
    for index in range(5):
        position = (4 - index) if rtl else index
        sx = stars_left + star_r + position * (2 * star_r + gap)
        at = 260 + index * STEP_MS
        life = duration - at
        outline = _polygon(_star(star_r), None, stroke={"color": _alpha(palette["line"], 0.28),
                                                        "width": round(max(1.0, 0.004 * cw), 1), "join": "round"})
        _put(layers, {**outline, "anchor": [0, 0]}, f"star{index + 1}-ring", 0, 0, at, c,
             {"x": round(sx, 2), "y": round(stars_y, 2), "opacity": _fade(180, life - EXIT_MS, life)})
        filled = max(0.0, min(1.0, score - index))
        if filled < 0.25:
            continue
        shape = _star(star_r) if filled >= 0.75 else _left_of(_star(star_r), 0.0)
        if rtl and filled < 0.75:
            shape = [(-px_, py_) for px_, py_ in shape]
        fill_at = at + 160
        star = _polygon(shape, gold, glow={"color": gold, "radius": round(0.5 * star_r, 1), "strength": 0.45})
        flife = duration - fill_at
        _put(layers, {**star, "anchor": [0, 0]}, f"star{index + 1}", 0, 0, fill_at, c,
             {"x": round(sx, 2), "y": round(stars_y, 2),
              "scale": _keys([(0, 0.3, "Back Out"), (340, 1.0, "hold")]),
              "rotation": _keys([(0, -24.0, "Back Out"), (340, 0.0, "hold")]),
              "opacity": _fade(120, flife - EXIT_MS, flife)})
    if line:
        lx = (stars_left + stars_w - line[1]) if rtl else stars_left
        _put(layers, line[0], "line", 0, 0, 420, c,
             _part_motion(c, lx, stars_y + star_r + 0.03 * cw, duration - 420))
    return layers


def _price_tag(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(title)
    cw = min((c["size"] or 0.62) * unit, 0.94 * c["width"])
    pad = 0.08 * cw
    name = _label(c, title, 0.042 * cw, fit=cw - 2 * pad) if title else None
    old = _words(c["look"], "body", items[0], 0.075 * cw, _grey(c, 0.62)) if items else None
    new, nw, nh = _bold(c, text, 0.19 * cw, fit=cw - 2 * pad)
    old_gap = 0.035 * cw
    h = 2 * pad + (name[2] + 0.03 * cw if name else 0) + (old[2] + old_gap if old else 0) + nh
    cx, cy = _place(c, 0.5, 0.6)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    left, right = cx - cw / 2 + pad, cx + cw / 2 - pad
    y = cy - h / 2 + pad
    if name:
        _put(layers, name[0], "name", 0, 0, 120, c, _part_motion(c, (right - name[1]) if rtl else left, y,
                                                                 duration - 120))
        y += name[2] + 0.03 * cw
    if old:
        layer, ow, oh = old
        ox = (right - ow) if rtl else left
        _put(layers, layer, "old", 0, 0, 200, c, _part_motion(c, ox, y, duration - 200))
        strike = _line([(ox - 0.01 * cw, y + 0.55 * oh), (ox + ow + 0.01 * cw, y + 0.45 * oh)][::(-1 if rtl else 1)],
                       accent, 0.012 * cw)
        _put(layers, {**strike, "anchor": [0, 0]}, "strike", 0, 0, 420, c, _draw(c, 0, 0, duration - 420, 0, 260,
                                                                                  ease="Move"))
        y += oh + old_gap
    nx = (right - nw) if rtl else left
    _put(layers, new, "new", -nw / 2, -nh / 2, 560, c, {
        "x": round(nx + nw / 2, 2), "y": _keys([(0, y + nh / 2 + 0.03 * unit, "Enter"), (360, y + nh / 2, "hold")]),
        "scale": _keys([(0, 0.85, "Enter"), (360, 1.0, "hold")]),
        "opacity": _fade(160, duration - 560 - EXIT_MS, duration - 560)})
    was, now = (_number(items[0]) if items else None), _number(text)
    if was and now is not None and 0 < now < was:
        off = f"-{round((was - now) / was * 100)}%"
        words, tw, th = _bold(c, off, 0.06 * cw, _readable_on(c, accent))
        chip_w, chip_h = tw + 1.1 * th, 1.75 * th
        chip_x = (left + chip_w / 2) if rtl else (right - chip_w / 2 + 0.03 * cw)
        chip_y = cy - h / 2 + 0.2 * chip_h
        pop = {"x": round(chip_x, 2), "y": round(chip_y, 2),
               "scale": _keys([(0, 1.6, "Back Out"), (300, 1.0, "hold")]),
               "rotation": _keys([(0, -20.0, "Back Out"), (300, -7.0, "hold")]),
               "opacity": _fade(100, duration - 820 - EXIT_MS, duration - 820)}
        _put(layers, _rect(chip_w, chip_h, 0.25 * chip_h, accent, glow={"color": accent, "radius": round(
            0.4 * chip_h, 1), "strength": 0.45}), "chip", -chip_w / 2, -chip_h / 2, 820, c, pop)
        _put(layers, words, "chip-words", -tw / 2, -th / 2, 820, c, pop)
    return layers


def _readable_on(c, colour: str) -> str:
    import motion_look
    return motion_look.on(c["look"], colour)


def _specs_card(c, *, text, items, title) -> list[dict]:
    unit, palette = c["unit"], c["look"].palette
    rows = [_pair(item) for item in items]
    rtl = _urdu(" ".join([title, *(row[0] for row in rows)]))
    if rtl:
        rows = list(reversed(rows))
    cw = min((c["size"] or 0.9) * unit, 0.96 * c["width"])
    pad = 0.05 * cw
    count = len(rows)
    cell = (cw - 2 * pad) / count
    head = _label(c, title, 0.028 * cw, fit=cw - 2 * pad) if title else None
    values = [_bold(c, value or label, 0.075 * cw, fit=0.86 * cell) for label, value in rows]
    labels = [_label(c, label, 0.026 * cw, fit=0.9 * cell) if value else None for label, value in rows]
    vh = max(item[2] for item in values)
    lh = max([item[2] for item in labels if item] + [0])
    h = 2 * pad + (head[2] + 0.04 * cw if head else 0) + vh + 0.02 * cw + lh
    cx, cy = _place(c, 0.5, 0.66)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    left = cx - cw / 2 + pad
    y = cy - h / 2 + pad
    if head:
        _put(layers, head[0], "header", 0, 0, 120, c,
             _part_motion(c, (cx + cw / 2 - pad - head[1]) if rtl else left, y, duration - 120))
        y += head[2] + 0.04 * cw
    for index in range(count):
        mid_x = left + cell * (index + 0.5)
        at = 220 + index * STEP_MS
        layer, vw, this_h = values[index]
        value_text = rows[index][1] or rows[index][0]
        if _number_parts(value_text) and len(value_text) < 14:
            _roll(layers, c, value_text, layer["font_size"], mid_x, y + vh / 2, at=at, begin=at + 80,
                  end=at + 80 + ROLL_MS, ident=f"value{index + 1}")
        else:
            _put(layers, layer, f"value{index + 1}", 0, 0, at, c,
                 _part_motion(c, mid_x - vw / 2, y + (vh - this_h) / 2, duration - at))
        if labels[index]:
            words, lw, _lh = labels[index]
            _put(layers, words, f"label{index + 1}", 0, 0, at + 60, c,
                 _part_motion(c, mid_x - lw / 2, y + vh + 0.02 * cw, duration - at - 60))
        if index:
            sx = left + cell * index
            divider = _line([(sx, y - 0.005 * cw), (sx, y + vh + 0.02 * cw + lh)], _alpha(palette["line"], 0.16),
                            max(1.0, 0.0022 * cw), cap="butt")
            _put(layers, {**divider, "anchor": [0, 0]}, f"divider{index}", 0, 0, 300, c,
                 _draw(c, 0, 0, duration - 300, 0, 380, ease="Move"))
    return layers


# ----------------------------------------------------------------------------- pointing at things
def _callout_pointer(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    px_, py_ = _place(c, 0.62, 0.42)
    rtl = _urdu(" ".join([text, title]))
    toward = -1 if px_ > c["width"] / 2 else 1
    duration = c["duration"]
    dot = 0.026 * unit
    layers: list[dict] = []
    for ripple in range(3):
        at = 120 + ripple * 650
        life = duration - at
        if life < 800:
            break
        _put(layers, _ellipse(dot, dot, None, stroke={"color": accent, "width": round(max(1.0, 0.003 * unit), 1)}),
             f"pulse{ripple + 1}", -dot / 2, -dot / 2, at, c,
             {"x": round(px_, 2), "y": round(py_, 2), "scale": _keys([(0, 1.0, "Ease Out"), (900, 3.4, "hold")]),
              "opacity": _keys([(0, 0.85, "Ease Out"), (900, 0.0, "hold"), (life, 0.0, "hold")])})
    _put(layers, _ellipse(dot, dot, accent, stroke={"color": palette["text"], "width": round(0.18 * dot, 1)},
                          glow={"color": accent, "radius": round(dot, 1), "strength": 0.8}),
         "dot", -dot / 2, -dot / 2, 0, c,
         {"x": round(px_, 2), "y": round(py_, 2), "scale": _keys([(0, 0.2, "Back Out"), (300, 1.0, "hold")]),
          "opacity": _fade(100, duration - EXIT_MS, duration)})
    rise = -0.11 * unit if py_ > 0.25 * c["height"] else 0.11 * unit
    knee = (px_ + toward * 0.09 * unit, py_ + rise)
    end = (knee[0] + toward * 0.1 * unit, knee[1])
    line = _line([(px_, py_), knee, end], _alpha(palette["line"], 0.85), 0.0035 * unit)
    _put(layers, {**line, "anchor": [0, 0]}, "line", 0, 0, 160, c, _draw(c, 0, 0, duration - 160, 0, 360,
                                                                           ease="Move"))
    tag = _tag(c, text, title, title_first=True)
    lw = tag["w"]
    lx = end[0] + toward * lw / 2
    lx = min(max(lx, lw / 2 + 0.02 * c["width"]), c["width"] - lw / 2 - 0.02 * c["width"])
    at = 440
    life = duration - at
    group = {"x": round(lx, 2), "y": round(end[1], 2), "scale": _keys([(0, 0.85, "Enter"), (ENTER_MS, 1.0, "hold")]),
             "opacity": _fade(160, life - EXIT_MS, life)}
    _tag_place(c, layers, tag, at, group, rtl)
    return layers


def _tag(c, text: str, title: str, *, title_first: bool) -> dict:
    """A small glass label: bold words and a grey line, with room round them (sizes measured, not guessed)."""
    unit = c["unit"]
    rtl = _urdu(" ".join([text, title]))
    words = _bold(c, text, 0.044 * unit, fit=0.6 * c["width"], align="right" if rtl else "left")
    small = _label(c, title, 0.022 * unit, fit=0.6 * c["width"]) if title else None
    pad_x, pad_y, gap = 0.03 * unit, 0.02 * unit, 0.006 * unit
    rows = [small, words] if title_first else [words, small]
    rows = [row for row in rows if row]
    width = max(row[1] for row in rows) + 2 * pad_x
    height = sum(row[2] for row in rows) + gap * (len(rows) - 1) + 2 * pad_y
    return {"rows": rows, "w": width, "h": height, "pad_x": pad_x, "pad_y": pad_y, "gap": gap}


def _tag_place(c, layers: list, tag: dict, at: int, group: dict, rtl: bool) -> None:
    w, h = tag["w"], tag["h"]
    for part in _glass(c, "label", w, h, radius=min(0.3 * h, 0.03 * c["unit"])):
        _put(layers, part, part["id"], -part["anchor"][0], -part["anchor"][1], at, c, group)
    y = -h / 2 + tag["pad_y"]
    for number, (layer, rw, rh) in enumerate(tag["rows"]):
        _put(layers, layer, f"label-row{number + 1}", (w / 2 - tag["pad_x"] - rw) if rtl else (-w / 2 + tag["pad_x"]),
             y, at, c, group)
        y += rh + tag["gap"]


def _spotlight(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    width, height, duration = c["width"], c["height"], c["duration"]
    cx, cy = _place(c, 0.5, 0.4)
    d = (c["size"] or 0.42) * unit
    reach = math.hypot(max(cx, width - cx), max(cy, height - cy))
    inner, soft = d / 2 / reach, min(0.999, (d / 2 + 0.08 * unit) / reach)
    shade = _alpha(_mix(palette["shadow"], "#000000", 0.5), 0.0)
    dark = _mix(palette["shadow"], "#000000", 0.5)
    veil = _rect(width, height, 0, {"type": "radial", "cx": round(cx, 1), "cy": round(cy, 1), "r": round(reach, 1),
                                    "stops": [[0, shade], [round(inner, 4), shade],
                                              [round(soft, 4), _alpha(dark, 0.7)], [1, _alpha(dark, 0.78)]]})
    layers = [_timed({**veil, "id": "veil", "anchor": [0, 0]}, 0, duration,
                     {"x": 0, "y": 0, "opacity": _fade(380, duration - 300, duration, ease_in="Ease Out")})]
    ring = {"kind": "shape", "shape": "path", "path": _round_points(_cubic_circle(0, 0, d / 2)), "fill": None,
            "stroke": {"color": _alpha(palette["line"], 0.9), "width": round(max(1.5, 0.0035 * unit), 1),
                       "cap": "round"},
            "glow": {"color": accent, "radius": round(0.02 * unit, 1), "strength": 0.6}}
    _put(layers, {**ring, "anchor": [0, 0]}, "ring", 0, 0, 220, c,
         {**_draw(c, cx, cy, duration - 220, 0, 520, ease="ease_in_out"), "rotation": -90.0})
    if text:
        words, tw, th = _bold(c, text, 0.05 * unit, fit=0.86 * width)
        ty = cy + d / 2 + 0.05 * unit
        if ty + th > height * 0.92:
            ty = cy - d / 2 - 0.05 * unit - th
        _put(layers, _shadowed(words, c), "words", 0, 0, 520, c, _part_motion(c, cx - tw / 2, ty, duration - 520))
    return layers


def _location_pin(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    tip_x, tip_y = _place(c, 0.5, 0.45)
    rtl = _urdu(" ".join([text, title]))
    duration = c["duration"]
    r = (c["size"] or 0.06) * unit
    layers: list[dict] = []
    for ripple in range(2):
        at = 380 + ripple * 420
        life = duration - at
        _put(layers, _ellipse(1.4 * r, 0.5 * r, None, stroke={"color": accent, "width": round(max(1.0, 0.06 * r), 1)}),
             f"ripple{ripple + 1}", -0.7 * r, -0.25 * r, at, c,
             {"x": round(tip_x, 2), "y": round(tip_y, 2), "scale": _keys([(0, 0.5, "Ease Out"), (1000, 2.6, "hold")]),
              "opacity": _keys([(0, 0.9, "Ease Out"), (1000, 0.0, "hold"), (max(1001, life), 0.0, "hold")])})
    _put(layers, _ellipse(0.9 * r, 0.26 * r, _alpha(palette["shadow"], 0.55), blur=round(0.12 * r, 1)), "shadow",
         -0.45 * r, -0.13 * r, 0, c,
         {"x": round(tip_x, 2), "y": round(tip_y, 2), "scale": _keys([(0, 0.3, "Ease Out"), (380, 1.0, "hold")]),
          "opacity": _fade(300, duration - EXIT_MS, duration)})
    k = 0.5523 * r
    head_y = -1.75 * r   # The pin's round head above its tip (the group's origin is the tip).
    body = [["M", 0, 0], ["C", -0.25 * r, -0.55 * r, -r, head_y + 0.55 * r, -r, head_y],
            ["C", -r, head_y - k, -k, head_y - r, 0, head_y - r], ["C", k, head_y - r, r, head_y - k, r, head_y],
            ["C", r, head_y + 0.55 * r, 0.25 * r, -0.55 * r, 0, 0], ["Z"]]
    pin = {"kind": "shape", "shape": "path", "path": _round_points(body),
           "fill": {"type": "linear", "x1": 0, "y1": round(head_y - r, 1), "x2": 0, "y2": 0,
                    "stops": [[0, _mix(accent, "#ffffff", 0.18)], [1, _mix(accent, "#000000", 0.25)]]},
           "stroke": {"color": _alpha("#ffffff", 0.35), "width": round(max(1.0, 0.05 * r), 1)},
           "glow": {"color": accent, "radius": round(0.4 * r, 1), "strength": 0.4}}
    drop = {"x": round(tip_x, 2), "y": _keys([(0, tip_y - 0.12 * unit, "Back Out"), (420, tip_y, "hold")]),
            "scale": _keys([(0, 0.7, "Back Out"), (420, 1.0, "hold"), (duration - EXIT_MS, 1.0, "Exit"),
                            (duration, 0.8, "linear")]),
            "opacity": _fade(140, duration - EXIT_MS, duration)}
    layers.append(_timed({**pin, "id": "pin", "anchor": [0, 0]}, 0, duration, drop))
    hole = 0.36 * r
    layers.append(_timed({**_ellipse(2 * hole, 2 * hole, _glass_colours(c["look"])[1]), "id": "pin-hole",
                          "anchor": [hole, hole - head_y]}, 0, duration, drop))
    tag = _tag(c, text, title, title_first=False)
    lw = tag["w"]
    side = -1 if (rtl or tip_x > 0.62 * c["width"]) else 1
    lx = tip_x + side * (r + 0.03 * unit + lw / 2)
    lx = min(max(lx, lw / 2 + 0.02 * c["width"]), c["width"] - lw / 2 - 0.02 * c["width"])
    ly = tip_y + head_y
    at = 460
    group = {"x": _keys([(0, lx - side * 0.03 * unit, "Enter"), (ENTER_MS, lx, "hold")]), "y": round(ly, 2),
             "opacity": _fade(160, duration - at - EXIT_MS, duration - at)}
    _tag_place(c, layers, tag, at, group, rtl)
    return layers


# ----------------------------------------------------------------------------- learning, social, news
def _quiz_card(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(" ".join([text, *items]))
    options = items or ((["درست", "غلط"] if rtl else ["True", "False"]) if c["mode"] == "true_false" else [])
    if not 2 <= len(options) <= 4:
        raise PresetError("The quiz_card overlay needs 2-4 options (items), or mode true_false.")
    right = int(c["value"]) if c["value"] >= 1 else 0
    if not 1 <= right <= len(options):
        raise PresetError(f"The quiz_card overlay needs the right option's number (value 1-{len(options)}).")
    cw = min((c["size"] or 0.86) * unit, 0.94 * c["width"])
    pad = 0.06 * cw
    inner = cw - 2 * pad
    align = "right" if rtl else "left"
    question, qw, qh = _bold(c, text, 0.058 * cw, wrap=inner, align=align)
    row_h, row_gap = 0.13 * cw, 0.025 * cw
    h = 2 * pad + qh + 0.07 * cw + len(options) * row_h + (len(options) - 1) * row_gap
    cx, cy = _place(c, 0.5, 0.55)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    left, edge = cx - cw / 2 + pad, cx + cw / 2 - pad
    y = cy - h / 2 + pad
    _put(layers, question, "question", 0, 0, 140, c, _part_motion(c, (edge - qw) if rtl else left, y, duration - 140))
    y += qh + 0.035 * cw
    built = 300 + len(options) * STEP_MS
    reveal = max(built + 1100, min(int(duration * 0.6), duration - 1300))
    timer = _line([(left, y), (edge, y)] if rtl else [(edge, y), (left, y)], accent, 0.006 * cw)
    timer_life = reveal - 200
    _put(layers, {**timer, "anchor": [0, 0]}, "timer", 0, 0, 200, c, {
        "x": 0, "y": 0, "draw": _keys([(0, 1.0, "linear"), (max(2, timer_life - 200), 0.0, "hold")]),
        "opacity": _keys([(0, 0.0, "Ease Out"), (160, 1.0, "hold"), (max(161, timer_life - 200), 1.0, "linear"),
                          (max(162, timer_life - 1), 0.0, "hold"), (duration - 200, 0.0, "hold")])})
    y += 0.035 * cw
    for index, option in enumerate(options):
        top = y + index * (row_h + row_gap)
        mid = top + row_h / 2
        at = 300 + index * STEP_MS
        row = {"x": round(cx, 2), "y": _keys([(0, mid + 0.012 * unit, "Ease Out"), (280, mid, "hold")]),
               "opacity": _fade(200, duration - at - EXIT_MS, duration - at)}
        _put(layers, _rect(inner, row_h, 0.3 * row_h, _alpha("#ffffff", 0.06), stroke={
            "color": _alpha("#ffffff", 0.13), "width": round(max(1.0, 0.0016 * unit), 1)}),
            f"option{index + 1}", -inner / 2, -row_h / 2, at, c, row)
        badge = 0.62 * row_h
        bx = (inner / 2 - 0.2 * row_h - badge) if rtl else (-inner / 2 + 0.2 * row_h)
        winner = index + 1 == right
        if winner:
            glow_at = reveal - at
            lit = {**row, "opacity": _keys([(0, 0.0, "hold"), (glow_at, 0.0, "Ease Out"), (glow_at + 250, 1.0, "hold"),
                                            (duration - at - EXIT_MS, 1.0, "Exit"), (duration - at, 0.0, "linear")])}
            _put(layers, _rect(inner, row_h, 0.3 * row_h, _alpha(accent, 0.9), glow={
                "color": accent, "radius": round(0.25 * row_h, 1), "strength": 0.5}), f"option{index + 1}-lit",
                -inner / 2, -row_h / 2, at, c, lit)
        _put(layers, _ellipse(badge, badge, _alpha("#ffffff", 0.1), stroke={
            "color": _alpha("#ffffff", 0.3), "width": round(max(1.0, 0.0016 * unit), 1)}), f"option{index + 1}-badge",
            bx, -badge / 2, at, c, row)
        letter, lw, lh = _bold(c, "ABCD"[index] if not rtl else "ابجد"[index], 0.42 * badge)
        letter_motion = row if not winner else {**row, "opacity": _keys([
            (0, 0.0, "Ease Out"), (200, 1.0, "hold"), (reveal - at, 1.0, "Ease In"), (reveal - at + 120, 0.0, "hold")])}
        _put(layers, letter, f"option{index + 1}-letter", bx + badge / 2 - lw / 2, -lh / 2, at, c, letter_motion)
        words, tw, th = _words(c["look"], "body", option, 0.36 * row_h, palette["text"],
                               fit=inner - badge - 0.7 * row_h)
        tx = (bx - 0.25 * row_h - tw) if rtl else (bx + badge + 0.25 * row_h)
        _put(layers, words, f"option{index + 1}-words", tx, -th / 2, at, c, row)
        if winner:
            tick = _line(_tick(0.5 * badge), _readable_on(c, accent), 0.07 * badge)
            _put(layers, {**tick, "anchor": [0, 0]}, f"option{index + 1}-tick", 0, 0, reveal, c,
                 _draw(c, cx + bx + badge / 2, mid, duration - reveal, 120, 380))
        else:
            dim_at = reveal + 100
            if duration - dim_at > EXIT_MS + 20:
                _put(layers, _rect(inner, row_h, 0.3 * row_h, _alpha(_glass_colours(c["look"])[1], 0.62)),
                     f"option{index + 1}-dim", -inner / 2, -row_h / 2, dim_at, c,
                     {"x": round(cx, 2), "y": round(mid, 2), "opacity": _fade(260, duration - dim_at - EXIT_MS,
                                                                              duration - dim_at)})
    return layers


def _pros_cons(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    good = [item.lstrip("+✓ ").strip() for item in items if item.strip().startswith(("+", "✓"))]
    bad = [item.lstrip("-−✗× ").strip() for item in items if item.strip().startswith(("-", "−", "✗", "×"))]
    if not good or not bad or len(good) + len(bad) != len(items):
        raise PresetError("The pros_cons overlay needs good points starting with + and bad points starting with - "
                          "(items such as '+ Fast' and '- Costly'), at least one of each.")
    rtl = _urdu(" ".join(items))
    heads = [part.strip() for part in title.split("|")] if "|" in title else (
        ["فائدے", "نقصانات"] if rtl else ["Pros", "Cons"])
    total = min((c["size"] or 0.92) * unit, 0.96 * c["width"])
    gap = 0.03 * total
    cw = (total - gap) / 2
    pad = 0.07 * cw
    px = 0.075 * cw
    tallest = max(_words(c["look"], "body", point, px, "#ffffff", fit=cw - 2 * pad - 0.8 * px)[2]
                  for point in good + bad)
    row_h = max(1.9 * px, tallest + 0.5 * px)   # Nastaliq rows are taller than Latin ones.
    rows = max(len(good), len(bad))
    head_px = 0.085 * cw
    h = 2 * pad + 1.6 * head_px + 0.06 * cw + rows * row_h
    cx, cy = _place(c, 0.5, 0.6)
    duration = c["duration"]
    layers: list[dict] = []
    columns = [(heads[0], good, True), (heads[1], bad, False)]
    for column, (head, points, positive) in enumerate(columns):
        place = column if not rtl else 1 - column
        mx = cx - total / 2 + cw / 2 + place * (cw + gap)
        start = column * 120
        border = _alpha(accent, 0.45) if positive else ""
        motion = _card_motion(c, mx, cy, duration - start)
        for part in _glass(c, f"col{column + 1}", cw, h, border=border):
            layers.append(_timed(part, start, duration - start, motion))
        left, right = mx - cw / 2 + pad, mx + cw / 2 - pad
        y = cy - h / 2 + pad
        mark = 1.25 * head_px
        mark_x = (right - mark) if rtl else left
        colour = accent if positive else _alpha(palette["text"], 0.18)
        _put(layers, _ellipse(mark, mark, colour), f"col{column + 1}-badge", -mark / 2, -mark / 2, start + 160, c,
             {"x": round(mark_x + mark / 2, 2), "y": round(y + mark / 2, 2),
              "scale": _keys([(0, 0.4, "Back Out"), (320, 1.0, "hold")]),
              "opacity": _fade(120, duration - start - 160 - EXIT_MS, duration - start - 160)})
        ink = _readable_on(c, accent) if positive else palette["text"]
        glyph = _line(_tick(0.6 * mark), ink, 0.09 * mark) if positive else None
        strokes = [glyph] if positive else [_line(stroke, ink, 0.09 * mark) for stroke in _cross(0.55 * mark)]
        for number, stroke in enumerate(strokes):
            _put(layers, {**stroke, "anchor": [0, 0]}, f"col{column + 1}-glyph{number + 1}", 0, 0, start + 300, c,
                 _draw(c, mark_x + mark / 2, y + mark / 2, duration - start - 300, number * 90, 220 + number * 90))
        heading, hw, hh = _bold(c, head, head_px, fit=cw - 2 * pad - 1.4 * mark)
        hx = (mark_x - 0.3 * mark - hw) if rtl else (mark_x + 1.3 * mark)
        _put(layers, heading, f"col{column + 1}-head", 0, 0, start + 200, c,
             _part_motion(c, hx, y + mark / 2 - hh / 2, duration - start - 200))
        y += 1.6 * head_px + 0.06 * cw
        for index, point in enumerate(points):
            at = 420 + (index * 2 + column) * STEP_MS
            mid = y + row_h * index + row_h / 2
            small = 0.5 * px
            sx = (right - small) if rtl else left
            sign = _line(_tick(small * 1.4), accent, 0.0045 * unit) if positive else None
            signs = [sign] if positive else [_line(stroke, _grey(c, 0.7), 0.0045 * unit) for stroke in _cross(small)]
            for number, stroke in enumerate(signs):
                _put(layers, {**stroke, "anchor": [0, 0]}, f"col{column + 1}-row{index + 1}-mark{number + 1}", 0, 0,
                     at, c, _draw(c, sx + small / 2, mid, duration - at, 0, 200))
            words, tw, th = _words(c["look"], "body", point, px, palette["text"], fit=cw - 2 * pad - 1.6 * small,
                                   align="right" if rtl else "left")
            tx = (sx - 0.6 * small - tw) if rtl else (sx + 1.6 * small)
            _put(layers, words, f"col{column + 1}-row{index + 1}", 0, 0, at, c,
                 _part_motion(c, tx, mid - th / 2, duration - at, dx=(0.012 if rtl else -0.012), rise=0))
    return layers


def _news_banner(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(" ".join([text, title]))
    live = c["mode"] == "live"
    tag_words = title or (("لائیو" if rtl else "LIVE") if live else ("تازہ ترین" if rtl else "BREAKING"))
    bw = min((c["size"] or 0.92) * c["width"], 0.98 * c["width"])
    bh = 0.105 * unit
    cx, cy = _place(c, 0.5, 0.78)
    duration = c["duration"]
    tag, tw, th = _words(c["look"], "kicker", tag_words if _urdu(tag_words) else HAIR.join(tag_words.upper()),
                         0.034 * unit, _readable_on(c, accent), bold=True)
    dot = 0.4 * th if live else 0.0
    tag_w = tw + 1.2 * th + (dot + 0.4 * th if live else 0)
    tag_h = 0.66 * bh
    layers: list[dict] = []
    motion = _card_motion(c, cx, cy, duration, rise=0.0)
    motion["x"] = _keys([(0, cx + (0.05 if rtl else -0.05) * unit, "Enter"), (ENTER_MS + 60, cx, "hold")])
    for part in _glass(c, "banner", bw, bh, radius=0.18 * bh):
        layers.append(_timed(part, 0, duration, motion))
    top_line = _line([(-bw / 2 + 0.18 * bh, -bh / 2), (bw / 2 - 0.18 * bh, -bh / 2)][::(-1 if rtl else 1)], accent,
                     0.035 * bh)
    top_line["glow"] = {"color": accent, "radius": round(0.12 * bh, 1), "strength": 0.6}
    layers.append(_timed({**top_line, "id": "edge", "anchor": [0, 0]}, 0, duration,
                         {**motion, "draw": _keys([(0, 0.0, "hold"), (200, 0.0, "Move"), (700, 1.0, "hold")])}))
    pad = (bh - tag_h) / 2
    tag_x = (bw / 2 - pad - tag_w) if rtl else (-bw / 2 + pad)
    tag_motion = {**motion, "scale": _keys([(0, 0.6, "Back Out"), (ENTER_MS, 1.0, "hold")])}
    _put(layers, _rect(tag_w, tag_h, 0.2 * tag_h, accent, glow={"color": accent, "radius": round(0.2 * bh, 1),
                                                                 "strength": 0.35}),
         "tag", tag_x, -tag_h / 2, 0, c, _late(c, tag_motion, 120))
    inner_x = tag_x + 0.6 * th
    if live:
        ring_x = (tag_x + tag_w - 0.6 * th - dot) if rtl else inner_x
        blink = [(0, 0.0, "hold"), (200, 0.0, "Ease Out"), (360, 1.0, "ease_in_out")]
        t, bright = 360, False
        while t + 500 < duration - EXIT_MS:
            t += 500
            blink.append((t, 1.0 if bright else 0.3, "ease_in_out"))
            bright = not bright
        blink += [(duration - EXIT_MS, 1.0, "Exit"), (duration, 0.0, "linear")]
        _put(layers, _ellipse(dot, dot, _readable_on(c, accent)), "live-dot", ring_x, -dot / 2, 0, c,
             {**motion, "opacity": _keys(blink)})
        if not rtl:
            inner_x += dot + 0.4 * th
    _put(layers, tag, "tag-words", (tag_x + tag_w - 0.6 * th - tw - (dot + 0.4 * th if live else 0)) if rtl else
         inner_x, -th / 2, 0, c, _late(c, motion, 160))
    room = bw - tag_w - 3 * pad
    words, ww, wh = _bold(c, text, 0.044 * unit, fit=room)
    text_x = (tag_x - pad - ww) if rtl else (tag_x + tag_w + pad)
    _put(layers, words, "headline", 0, 0, 300, c,
         _part_motion(c, cx + text_x, cy - wh / 2, duration - 300, dx=(0.02 if rtl else -0.02), rise=0))
    return layers


def _initial_badge(c, layers, ident: str, name: str, d: float, start: int, motion: dict, left: float,
                   top: float) -> None:
    accent = c["accent"]
    fill = {"type": "linear", "x1": 0, "y1": 0, "x2": round(d, 1), "y2": round(d, 1),
            "stops": [[0, _mix(accent, "#ffffff", 0.2)], [1, _mix(accent, "#000000", 0.35)]]}
    _put(layers, _ellipse(d, d, fill, stroke={"color": _alpha("#ffffff", 0.4), "width": round(max(1.0, 0.04 * d), 1)}),
         f"{ident}-badge", left, top, start, c, motion)
    letter = (name.strip().lstrip("@#") or "?")[:1]
    words, lw, lh = _bold(c, letter.upper(), 0.48 * d, _readable_on(c, accent))
    _put(layers, words, f"{ident}-letter", left + d / 2 - lw / 2, top + d / 2 - lh / 2, start, c, motion)


def _podcast_speaker(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(" ".join([text, title]))
    px = (c["size"] or 0.046) * unit
    name, nw, nh = _bold(c, text, px, fit=0.6 * c["width"])
    role = _label(c, title, 0.46 * px, fit=0.6 * c["width"]) if title else None
    badge = 1.9 * px
    pad = 0.45 * px
    bars, bar_w, bar_gap = 5, 0.16 * px, 0.16 * px
    wave_w = bars * bar_w + (bars - 1) * bar_gap
    inner = max(nw, role[1] if role else 0)
    w = pad + badge + 0.45 * px + inner + 0.7 * px + wave_w + 1.6 * pad
    h = badge + 2 * pad
    left_default = 0.06 + w / 2 / c["width"]
    cx, cy = _place(c, 1 - left_default if rtl else left_default, 0.8)
    duration = c["duration"]
    motion = _card_motion(c, cx, cy, duration, rise=0.02)
    layers = [_timed(part, 0, duration, motion) for part in _glass(c, "pill", w, h, radius=h / 2)]
    def at_x(offset: float, width: float) -> float:  # From the pill's start edge (left; right for Urdu).
        return (w / 2 - offset - width) if rtl else (-w / 2 + offset)
    _initial_badge(c, layers, "speaker", text, badge, 0, _late(c, motion, 80), at_x(pad, badge), -badge / 2)
    text_off = pad + badge + 0.45 * px
    y0 = -(nh + (0.1 * px + role[2] if role else 0)) / 2
    _put(layers, name, "name", at_x(text_off, nw), y0, 0, c, _late(c, motion, 160))
    if role:
        _put(layers, role[0], "role", at_x(text_off, role[1]), y0 + nh + 0.1 * px, 0, c, _late(c, motion, 220))
    wave_off = text_off + inner + 0.7 * px
    peak = 0.75 * badge
    import random
    rng = random.Random(f"wave-{text}")
    for index in range(bars):
        bx = at_x(wave_off + index * (bar_w + bar_gap), bar_w) + bar_w / 2
        half = 0.5 * peak
        period = 300 + rng.randint(0, 220)
        for side, sign in (("up", -1), ("down", 1)):
            stroke = _line([(bx, 0), (bx, sign * half)], accent if index % 2 == 0 else _alpha(palette["text"], 0.85),
                           bar_w)
            points, t, high = [(0, 0.15, "ease_in_out")], 260 + index * 40, True
            while t < duration - EXIT_MS:
                points.append((t, rng.uniform(0.55, 1.0) if high else rng.uniform(0.12, 0.35), "ease_in_out"))
                high = not high
                t += period
            points.append((duration, 0.15, "linear"))
            layers.append(_timed({**stroke, "id": f"wave{index + 1}-{side}", "anchor": [0, 0]}, 0, duration,
                                 {**motion, "draw": _keys(points)}))
    return layers


def _follow_card(c, *, text, items, title) -> list[dict]:
    unit, palette, accent = c["unit"], c["look"].palette, c["accent"]
    rtl = _urdu(" ".join([text, title, *items]))
    before = items[0] if items else ("فالو کریں" if rtl else "Follow")
    after = items[1] if len(items) > 1 else ("فالو ہو گیا" if rtl else "Following")
    cw = min((c["size"] or 0.84) * unit, 0.94 * c["width"])
    h = 0.24 * cw
    pad = 0.06 * cw
    badge = h - 2 * pad
    cx, cy = _place(c, 0.5, 0.7)
    duration = c["duration"]
    motion = _card_motion(c, cx, cy, duration)
    layers = [_timed(part, 0, duration, motion) for part in _glass(c, "card", cw, h, radius=0.3 * h)]

    def at_x(offset: float, width: float) -> float:
        return (cw / 2 - offset - width) if rtl else (-cw / 2 + offset)
    _initial_badge(c, layers, "channel", text, badge, 0, _late(c, motion, 80), at_x(pad, badge), -badge / 2)
    button_words = [_bold(c, word, 0.05 * cw, fit=0.3 * cw) for word in (before, after)]
    bw = max(item[1] for item in button_words) + 0.11 * cw
    bh = 0.42 * h
    text_room = cw - 3 * pad - badge - bw - 0.03 * cw
    handle, hw, hh = _bold(c, text, 0.062 * cw, fit=text_room)
    line = _label(c, title, 0.028 * cw, fit=text_room) if title else None
    block = hh + (0.02 * cw + line[2] if line else 0)
    tx_off = pad + badge + 0.035 * cw
    _put(layers, handle, "handle", at_x(tx_off, hw), -block / 2, 0, c, _late(c, motion, 160))
    if line:
        _put(layers, line[0], "line", at_x(tx_off, line[1]), -block / 2 + hh + 0.02 * cw, 0, c,
             _late(c, motion, 220))
    bx = (-cw / 2 + pad + bw / 2) if rtl else (cw / 2 - pad - bw / 2)
    press = max(900, min(1500, duration // 2))
    group = {"x": round(cx + bx, 2), "y": round(cy, 2),
             "scale": _keys([(0, 0.6, "Back Out"), (ENTER_MS, 1.0, "hold"), (press - 260, 1.0, "Ease Out"),
                             (press - 100, 0.9, "Back Out"), (press + 200, 1.0, "hold")]),
             "opacity": _fade(160, duration - 260 - EXIT_MS, duration - 260)}
    _put(layers, _rect(bw, bh, bh / 2, None, stroke={"color": accent, "width": round(max(1.5, 0.004 * cw), 1)}),
         "button", -bw / 2, -bh / 2, 260, c, group)
    swap = press - 260
    lit = {**group, "opacity": _keys([(0, 0.0, "hold"), (swap - 20, 0.0, "Ease Out"), (swap + 120, 1.0, "hold"),
                                      (duration - 260 - EXIT_MS, 1.0, "Exit"), (duration - 260, 0.0, "linear")])}
    _put(layers, _rect(bw, bh, bh / 2, accent, glow={"color": accent, "radius": round(0.4 * bh, 1),
                                                     "strength": 0.5}), "button-lit", -bw / 2, -bh / 2, 260, c, lit)
    first, fw, fh = button_words[0]
    first = {**first, "fill": accent}
    _put(layers, first, "button-word", -fw / 2, -fh / 2, 260, c,
         {**group, "opacity": _keys([(0, 0.0, "Ease Out"), (160, 1.0, "hold"), (swap - 20, 1.0, "Ease In"),
                                     (swap + 60, 0.0, "hold")])})
    second, sw, sh = button_words[1]
    second = {**second, "fill": _readable_on(c, accent)}
    tick_s = 0.6 * sh
    span = sw + tick_s + 0.012 * cw
    sx = -span / 2 + (0 if rtl else tick_s + 0.012 * cw)
    _put(layers, second, "button-done", sx, -sh / 2, 260, c, lit)
    tick = _line(_tick(tick_s), _readable_on(c, accent), 0.12 * tick_s)
    tick_x = (span / 2 - tick_s / 2) if rtl else (-span / 2 + tick_s / 2)
    _put(layers, tick, "button-tick", tick_x, 0, 260, c,
         {**lit, "draw": _keys([(0, 0.0, "hold"), (swap + 60, 0.0, "Ease Out"), (swap + 320, 1.0, "hold")])})
    return layers


# ----------------------------------------------------------------------------- Islamic videos (owner's words only)
def _gold(c) -> str:
    return c["accent"] if c["accent"] != c["look"].palette["accent"] else c["look"].palette["ring"]


def _hadith_card(c, *, text, items, title) -> list[dict]:
    unit, palette = c["unit"], c["look"].palette
    gold = _gold(c)
    rtl = _urdu(text)
    cw = min((c["size"] or 0.86) * unit, 0.94 * c["width"])
    pad = 0.09 * cw
    inner = cw - 2 * pad
    words, ww, wh = _serif(c, text, 0.072 * cw, wrap=inner)
    dua = c["mode"] == "dua"
    head_text = ("دعا" if rtl else "Dua") if dua else ("حدیث" if rtl else "Hadith")
    head = _label(c, head_text, 0.03 * cw, gold)
    reference = _label(c, title, 0.026 * cw, fit=inner) if title else None
    star = 0.11 * cw
    h = pad + star + 0.03 * cw + head[2] + 0.05 * cw + wh + (0.06 * cw + reference[2] if reference else 0) + pad
    cx, cy = _place(c, 0.5, 0.45)
    duration = c["duration"]
    motion = _card_motion(c, cx, cy, duration)
    layers = [_timed(part, 0, duration, motion) for part in _glass(c, "card", cw, h)]
    inset = 0.025 * cw
    border = _rect(cw - 2 * inset, h - 2 * inset, 0.02 * cw, None, stroke={"color": _alpha(gold, 0.55), "width": round(
        max(1.0, 0.0025 * cw), 1)})
    layers.append(_timed(_part(border, "gold-border", -(cw / 2 - inset), -(h / 2 - inset)), 0, duration,
                         {**motion, "draw": _keys([(0, 0.0, "hold"), (200, 0.0, "ease_in_out"), (1100, 1.0, "hold")])}))
    y = cy - h / 2 + pad
    rosette = {"kind": "shape", "shape": "path", "path": _rosette(star / 2), "fill": None,
               "stroke": {"color": gold, "width": round(max(1.0, 0.004 * cw), 1), "join": "round"},
               "glow": {"color": gold, "radius": round(0.02 * cw, 1), "strength": 0.45}}
    _put(layers, {**rosette, "anchor": [0, 0]}, "star", 0, 0, 160, c,
         {**_draw(c, cx, y + star / 2, duration - 160, 0, 800, ease="ease_in_out"),
          "rotation": _keys([(0, -22.5, "Ease Out"), (900, 0.0, "hold")])})
    inner_star = {**{key: value for key, value in rosette.items() if key != "glow"}, "path": _rosette(star / 4)}
    _put(layers, {**inner_star, "anchor": [0, 0]}, "star-inner", 0, 0, 500, c,
         _draw(c, cx, y + star / 2, duration - 500, 0, 600, ease="ease_in_out"))
    y += star + 0.03 * cw
    _put(layers, head[0], "header", 0, 0, 300, c, _part_motion(c, cx - head[1] / 2, y, duration - 300))
    y += head[2] + 0.05 * cw
    _put(layers, words, "words", 0, 0, 420, c, _part_motion(c, cx - ww / 2, y, duration - 420, enter=420))
    y += wh + 0.06 * cw
    if reference:
        _put(layers, reference[0], "reference", 0, 0, 640, c, _part_motion(c, cx - reference[1] / 2, y,
                                                                         duration - 640))
    return layers


def _prayer_times(c, *, text, items, title) -> list[dict]:
    unit, palette = c["unit"], c["look"].palette
    gold = _gold(c)
    rows = [_pair(item) for item in items]
    rtl = _urdu(" ".join([title, *(row[0] for row in rows)]))
    cw = min((c["size"] or 0.74) * unit, 0.94 * c["width"])
    pad = 0.07 * cw
    row_h = 0.12 * cw
    head = _label(c, title, 0.032 * cw, fit=cw - 2 * pad) if title else None
    h = 2 * pad + (head[2] + 0.05 * cw if head else 0) + len(rows) * row_h
    cx, cy = _place(c, 0.5, 0.55)
    duration = c["duration"]
    layers = [_timed(part, 0, duration, _card_motion(c, cx, cy, duration)) for part in _glass(c, "card", cw, h)]
    left, right = cx - cw / 2 + pad, cx + cw / 2 - pad
    y = cy - h / 2 + pad
    if head:
        _put(layers, head[0], "header", 0, 0, 120, c, _part_motion(c, (right - head[1]) if rtl else left, y,
                                                                   duration - 120))
        y += head[2] + 0.05 * cw
    chosen = int(c["value"]) if c["value"] >= 1 else 0
    if chosen > len(rows):
        raise PresetError(f"The prayer_times overlay's value is a row from 1 to {len(rows)}.")
    if chosen:
        light_at = 300 + len(rows) * STEP_MS
        first_mid, mid = y + row_h / 2, y + row_h * (chosen - 1) + row_h / 2
        hw = cw - 2 * pad + 0.04 * cw
        move = {"x": round(cx, 2), "y": _keys([(0, first_mid, "hold"), (1, first_mid, "Move"), (450, mid, "hold")]),
                "opacity": _fade(200, duration - light_at - EXIT_MS, duration - light_at)}
        _put(layers, _rect(hw, 0.82 * row_h, 0.25 * row_h, _alpha(gold, 0.16), stroke={
            "color": _alpha(gold, 0.6), "width": round(max(1.0, 0.0025 * cw), 1)}), "now", -hw / 2,
            -0.41 * row_h, light_at, c, move)
    for index, (name, time) in enumerate(rows):
        mid = y + row_h * index + row_h / 2
        at = 220 + index * STEP_MS
        lit = index + 1 == chosen
        label, lw, lh = _words(c["look"], "body", name, 0.045 * cw, palette["text"] if lit else _grey(c, 0.8),
                               bold=lit)
        value, vw, vh = _bold(c, time or "", 0.05 * cw, gold if lit else palette["text"]) if time else (None, 0, 0)
        _put(layers, label, f"row{index + 1}-name", 0, 0, at, c,
             _part_motion(c, (right - lw) if rtl else left, mid - lh / 2, duration - at))
        if value:
            _put(layers, value, f"row{index + 1}-time", 0, 0, at, c,
                 _part_motion(c, left if rtl else right - vw, mid - vh / 2, duration - at))
        if index:
            divider = _line([(left, y + row_h * index), (right, y + row_h * index)], _alpha(palette["line"], 0.08),
                            max(1.0, 0.0018 * cw), cap="butt")
            _put(layers, {**divider, "anchor": [0, 0]}, f"divider{index}", 0, 0, at, c,
                 _draw(c, 0, 0, duration - at, 0, 300, ease="Move"))
    return layers


def _geometric_frame(c, *, text, items, title) -> list[dict]:
    unit, width, height, duration = c["unit"], c["width"], c["height"], c["duration"]
    gold = _gold(c)
    inset = (c["size"] or 0.05) * unit
    layers: list[dict] = []
    thin = round(max(1.0, 0.0022 * unit), 1)
    for ring, offset in (("outer", 0.0), ("inner", 0.018 * unit)):
        x0, y0, x1, y1 = inset + offset, inset + offset, width - inset - offset, height - inset - offset
        half_left = [(width / 2, y0), (x0, y0), (x0, y1), (width / 2, y1)]
        half_right = [(width / 2, y0), (x1, y0), (x1, y1), (width / 2, y1)]
        for side, points in (("left", half_left), ("right", half_right)):
            line = _line(points, _alpha(gold, 0.85 if ring == "outer" else 0.45), thin, cap="butt")
            start = 0 if ring == "outer" else 160
            _put(layers, {**line, "anchor": [0, 0]}, f"{ring}-{side}", 0, 0, start, c,
                 _draw(c, 0, 0, duration - start, 0, 1100, ease="ease_in_out"))
    corner = 0.075 * unit
    spots = [(inset, inset), (width - inset, inset), (inset, height - inset), (width - inset, height - inset)]
    for index, (sx, sy) in enumerate(spots):
        at = 120 + index * 70
        life = duration - at
        fill = _mix(_glass_colours(c["look"])[1], gold, 0.15)
        star = {"kind": "shape", "shape": "path", "path": _rosette(corner / 2), "fill": _alpha(fill, 0.92),
                "stroke": {"color": gold, "width": thin, "join": "round"},
                "glow": {"color": gold, "radius": round(0.012 * unit, 1), "strength": 0.5}}
        spin = 1 if index % 2 == 0 else -1
        _put(layers, {**star, "anchor": [0, 0]}, f"corner{index + 1}", 0, 0, at, c,
             {"x": round(sx, 2), "y": round(sy, 2),
              "scale": _keys([(0, 0.2, "Back Out"), (380, 1.0, "hold")]),
              "rotation": _keys([(0, -45.0 * spin, "Back Out"), (380, 0.0, "linear"), (life, 11.25 * spin, "linear")]),
              "opacity": _fade(140, life - EXIT_MS, life)})
        dot = 0.22 * corner
        _put(layers, _ellipse(dot, dot, gold), f"corner{index + 1}-dot", -dot / 2, -dot / 2, at + 120, c,
             {"x": round(sx, 2), "y": round(sy, 2), "scale": _keys([(0, 0.2, "Back Out"), (300, 1.0, "hold")]),
              "opacity": _fade(140, life - 120 - EXIT_MS, life - 120)})
    if text:
        words, tw, th = _serif(c, text, 0.07 * unit, fit=width - 2 * inset - 2 * corner)
        _put(layers, _shadowed(words, c), "heading", 0, 0, 260, c,
             _part_motion(c, width / 2 - tw / 2, inset + 0.06 * unit, duration - 260, enter=400))
    return layers


BUILDERS = {"serif_keyword": _serif_keyword, "lower_third": _lower_third, "quote_card": _quote_card,
            "stat_card": _stat_card, "compare_bars": _compare_bars, "bar_chart": _bar_chart,
            "line_chart": _line_chart, "rating_stars": _rating_stars, "price_tag": _price_tag,
            "specs_card": _specs_card, "callout_pointer": _callout_pointer, "spotlight": _spotlight,
            "location_pin": _location_pin, "quiz_card": _quiz_card, "pros_cons": _pros_cons,
            "news_banner": _news_banner, "podcast_speaker": _podcast_speaker, "follow_card": _follow_card,
            "hadith_card": _hadith_card, "prayer_times": _prayer_times, "geometric_frame": _geometric_frame}


# ----------------------------------------------------------------------------- the plan and the command's checks
def build_layers(preset: str, width: int, height: int, duration: int, look, *, text: str = "", items=None,
                 title: str = "", x: float = -1.0, y: float = -1.0, size: float = 0.0, color: str = "",
                 mode: str = "", value: float = -1.0) -> list[dict]:
    """The layers of a preset for a ``width`` x ``height`` frame, ``duration`` ms long (PresetError says why it
    cannot be made)."""
    context = _context(preset, width, height, duration, look, x=x, y=y, size=size, color=color, mode=mode,
                       value=value)
    return BUILDERS[preset](context, text=str(text or ""), items=list(items or []), title=str(title or ""))


def plan(preset: str, width: int, height: int, fps, duration_ms: int, *, look=None, text: str = "", items=None,
         title: str = "", x: float = -1.0, y: float = -1.0, size: float = 0.0, color: str = "", mode: str = "",
         value: float = -1.0, **_unused) -> dict:
    """The overlay plan (overlay_renderer's plain data) of an animation library preset; motion_overlay.build_plan
    hands its presets here."""
    import motion_look
    chosen = motion_look.look(look or motion_look.DEFAULT_LOOK)
    rate = Fraction(fps).limit_denominator(1001)
    layers = build_layers(preset, width, height, int(duration_ms), chosen, text=text, items=items, title=title, x=x,
                          y=y, size=size, color=color, mode=mode, value=value)
    _out_by_last_frame(layers, rate)
    return {"width": int(width), "height": int(height), "fps": [rate.numerator, rate.denominator],
            "duration_ms": int(duration_ms), "layers": layers}


def _out_by_last_frame(layers: list, rate: Fraction) -> None:
    """Every fade-out ends one frame before its layer ends, so the last frame shown is already empty (a fade that
    ended on the layer's very end left the last frame at about half strength: a visible cut)."""
    frame = math.ceil(1000 / float(rate)) + 1
    for layer in layers:
        keys = (layer.get("transform") or {}).get("opacity")
        life = layer["duration_ms"]
        if not isinstance(keys, list) or len(keys) < 2 or keys[-1]["v"] != 0.0 or keys[-1]["t"] < life - 1:
            continue
        end = life - frame
        shift = keys[-1]["t"] - end
        floor = keys[-3]["t"] + 1 if len(keys) > 2 else 0
        keys[-2]["t"] = max(floor, keys[-2]["t"] - shift)
        keys[-1]["t"] = max(keys[-2]["t"] + 1, end)


def options(preset: str, words: str, items, heading: str, image, image_ms, mode: str) -> tuple[list[str], str]:
    """The preset's own arguments checked: (the items, the title). PresetError says why in plain words."""
    if image or image_ms:
        raise PresetError(f"The {preset} overlay takes no image.")
    if mode and mode not in MODES[preset]:
        raise PresetError(f"The {preset} overlay's mode is one of {', '.join(MODES[preset])}.")
    low, high = ITEM_LIMITS.get(preset, (0, 0))
    if items and not high:
        raise PresetError(f"The {preset} overlay takes no items.")
    labels = _clean_items(items, max(high, 1)) if high else []
    if not low <= len(labels) <= max(high, low):
        raise PresetError(f"The {preset} overlay takes {low}-{high} items." if low else
                          f"The {preset} overlay takes at most {high} items.")
    if len(heading) > MAX_TITLE:
        raise PresetError(f"Keep the title short (at most {MAX_TITLE} letters).")
    if preset in NEEDS_TEXT and not words:
        raise PresetError(f"The {preset} overlay needs its words (text).")
    if preset == "serif_keyword" and words.count("*") not in (0, 2):
        raise PresetError("Mark ONE key word with two stars: 'and the *Reason* why I say'.")
    if preset == "news_banner" and len(words) > 70:
        raise PresetError("A news headline is at most 70 letters.")
    for value, where in ((words, "The text"), (heading, "The title"), *((label, "An item") for label in labels)):
        _check_words(value, where)
    return labels, heading


def values(editor, preset: str, asset_ids, value, blur) -> dict:
    """``value`` checked ({"value"}); the Islamic presets only in an Islamic video."""
    if asset_ids or blur:
        raise PresetError(f"The {preset} overlay takes no asset_ids or blur.")
    if type(value) not in (int, float) or not math.isfinite(value):
        raise PresetError("value is a number.")
    if value != -1:
        if preset not in VALUES:
            raise PresetError(f"The {preset} overlay takes no value (rating_stars, quiz_card and prayer_times do).")
        low, high = VALUES[preset]
        if not low <= value <= high:
            raise PresetError(f"The {preset} overlay's value is from {low:g} to {high:g}.")
    if preset in ISLAMIC_ONLY:
        import nasheeds
        if not nasheeds.is_islamic(getattr(editor, "project", None)):
            raise PresetError(f"The {preset} overlay is for Islamic videos only (turn on Islamic video for this "
                              "project).")
    return {"value": float(value)}


# ----------------------------------------------------------------------------- motion.anim_presets (for planners)
def preset_cards(path: Path | None = None) -> dict:
    """The presets' knowledge cards (knowledge/cards/animation_library.json "presets")."""
    data = json.loads(Path(path or CARDS_FILE).read_text(encoding="utf-8"))
    return dict(data.get("presets") or {})


def anim_presets(self, words: str = "", kind: str = "", limit: int = 8) -> dict:
    """motion.anim_presets: the animation library's ready presets for graphic.insert_motion_overlay with their
    knowledge cards (when, when not, why, where, how, by kind of video, goes with, limits), the best matches for
    ``words`` first; the Islamic presets only in an Islamic video. Changes nothing."""
    import nasheeds
    islamic = nasheeds.is_islamic(getattr(self, "project", None))
    cards = preset_cards()
    wanted = [word for word in re.findall(r"[\w%$]+", str(words or "").lower()) if len(word) > 1]
    found = []
    for preset, card in cards.items():
        if preset not in PRESETS or (preset in ISLAMIC_ONLY and not islamic):
            continue
        blob = " ".join([preset.replace("_", " "), PRESETS[preset], str(card.get("when", "")),
                         str(card.get("where", ""))]).lower()
        score = sum(blob.count(word) for word in wanted)
        if wanted and not score:
            continue
        entry = {"preset": preset, "what": PRESETS[preset], "modes": list(MODES[preset]), **card}
        if kind:
            entry["by_kind"] = {kind: card.get("by_kind", {}).get(kind, "")}
        found.append((score, entry))
    found.sort(key=lambda pair: -pair[0])
    hits = [entry for _score, entry in found[:max(1, min(30, int(limit)))]]
    note = ("Place one with graphic.insert_motion_overlay (preset, text, title, items, value, mode, x, y, size). "
            "Never over recitation, a verse, a hadith or a dua; one big card at a time.")
    if kind == "recitation":
        note = "A recitation gets no motion graphics over it. " + note
    return {"presets": hits, "total": len(found), "note": note}


METHODS = {"anim_presets": anim_presets}


def attach(editor_class) -> None:
    """Give the Editor motion.anim_presets."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["BUILDERS", "ISLAMIC_ONLY", "MODES", "PRESETS", "anim_presets", "attach", "build_layers", "options",
           "plan", "preset_cards", "values"]
