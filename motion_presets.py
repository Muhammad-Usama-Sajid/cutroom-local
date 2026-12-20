"""Ready motion presets from the owner's training batch 1 (OWNER_REQUESTS 110; docs/research/training-batch1/README.md,
"Missing techniques to build"): what professional motion-edited Shorts use most and Cutroom could not make in one
step. The edit brain NAMES a preset and fills its words - it never designs one.

graphic.insert_motion_overlay presets (drawn by the fast ThorVG engine, overlay_renderer.py; plain plans):
  pill_label       1-4 words in a rounded pill; with ``items`` a stack of 2-4 pills that build in one by one
  info_card        a floating app-style panel: a ``title`` and 1-5 rows (``items``); mode "checklist": each row's
                   box fills and a tick pops in turn
  photo_card       the owner's own picture (or a still of his video) in a card with a soft shadow, a small tilt and
                   a pop-in; mode "full": the picture fills the frame with the key word over it
  message_bubble   a chat bubble that types in after three dots (mode "question" from the left, "answer" from the
                   right); mode "comment_box": the ending call to action - one keyword in a comment box with a send
                   arrow
  grid_stage       a full-screen stage in the look's colours with a faint grid (or dots) and a headline
  device_frame     a plain phone frame (no brand shapes) that holds the owner's picture or a still of his video
  drawn_underline  a hand-drawn line (or a marker stroke) drawn on under a word
layout.speaker (speaker_layout): the footage clip moves to make room - speaker_circle (the footage shrinks into a
  ringed circle while a stage shows beside it), speaker_bottom (the footage moves down, a panel with the words on
  top), speaker_side (the footage in a card on one side, the words on the other) - a Transform on the footage clip
  plus a stage overlay, in ONE undo.

Timing is the README's: in 200-400 ms, out 150-300 ms, rows 150-300 ms apart, checklist ticks 0.6-1.2 s apart,
stacked pills 0.4-0.9 s apart. Colours and fonts come from a motion look (motion_look.py; one accent colour). Urdu
is shaped right to left by Qt (HarfBuzz) and drawn in the look's Nastaliq with a stroke of its own colour. Every
preset accepts a place (x / y, shares of the frame) and a size. Islamic channel rules: no music, nothing over a
protected part (the command refuses it), no brand logos or real app screens, no emoji faces, and an Arabic
quotation (a verse, a hadith) is never put in a pill, a card or a bubble.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

PRESETS = {
    "pill_label": "1-4 words in a rounded pill (text), or a stack of 2-4 pills (items) that build in one by one.",
    "info_card": "A floating app-style card: a title and 1-5 rows (items); mode checklist ticks the rows in turn.",
    "photo_card": "The owner's picture or a still of his video (image) in a card with a soft shadow and a small "
                  "tilt; mode full fills the frame; text: a key word.",
    "message_bubble": "A chat bubble that types in after three dots (text; title: the name); mode answer comes from "
                      "the right; mode comment_box: the ending 'comment KEYWORD' box with a send arrow.",
    "grid_stage": "A full-screen stage in the look's colours with a faint grid (mode dots: dots) and a headline "
                  "(text; title: a small line above).",
    "device_frame": "A plain phone frame holding the owner's picture or a still of his video (image); text: a "
                    "line under it.",
    "drawn_underline": "A hand-drawn line drawn on under a word (mode marker: a highlighter stroke); text: the word "
                       "it is under (not drawn; Urdu draws right to left).",
}
MODES = {"pill_label": ("dark", "accent"), "info_card": ("rows", "checklist"), "photo_card": ("card", "full"),
         "message_bubble": ("question", "answer", "comment_box"), "grid_stage": ("grid", "dots"),
         "device_frame": ("phone",), "drawn_underline": ("line", "marker")}
ASSET_FORMATS = {"pill_label": ("svg",), "info_card": ("svg",)}   # An optional line icon (motion.assets_search).
NEEDS_IMAGE = ("photo_card", "device_frame")
NEEDS_TEXT = ("message_bubble", "grid_stage")
MAX_ITEMS = 5
MAX_ITEM_TEXT = 48
MAX_TITLE = 60
ENTER_MS = 250          # The README's measured entrances: 200-400 ms.
POP_MS = 150            # A pill's pop (Back-out, scale 0.8 to 1).
EXIT_MS = 200           # The README's exits: 150-300 ms.
ROW_STEP_MS = 220       # Card rows: 150-300 ms apart.
TICK_STEP_MS = (600, 1200)   # Checklist ticks: 0.6-1.2 s apart.
PILL_STEP_MS = (400, 900)    # Stacked pills: 0.4-0.9 s apart.
TYPING_MS = 400         # The typing dots before a bubble's words.
LAYOUTS = {
    "speaker_circle": "The footage shrinks into a circle with a ring; a stage with the words shows beside it.",
    "speaker_bottom": "The footage moves down; a panel with the words fills the top.",
    "speaker_side": "The footage moves into a card on one side; the words go on the other side.",
}
LAYOUT_MOVE_MS = 400    # The README's reframe move: 300-500 ms.
LAYOUT_TRACK = "Speaker layout"


class PresetError(ValueError):
    """The preset cannot be made; the message says why in plain words."""


# ----------------------------------------------------------------------------- small helpers
def _keys(points) -> list[dict]:
    from motion_overlay import _keys as keys
    return keys(points)


def _alpha(colour: str, share: float) -> str:
    """#rrggbb with an alpha share -> #rrggbbaa."""
    return colour[:7] + f"{max(0, min(255, round(share * 255))):02x}"


def _readable(look, colour: str, ground: str) -> str:
    """``colour`` for small words on ``ground`` when it can be read there (contrast 3:1 or more), else the look's
    white: the accent stays for shapes and big words."""
    import motion_look
    return colour if motion_look.contrast(colour[:7], ground[:7]) >= 3.0 else look.palette["text"]


def _urdu(text: str) -> bool:
    import motion_look
    return motion_look.is_urdu_or_arabic(text)


def _check_words(text: str, where: str) -> None:
    """An Arabic quotation (a verse, a hadith, a dua) never goes into a pill, a card or a bubble."""
    from caption_translate import arabic_spans
    if arabic_spans(str(text)):
        raise PresetError(f"{where} holds an Arabic quotation (a verse, a hadith or a dua). It is never put in a "
                          "pill, a card or a bubble; show it with Quran captions instead.")


_MEASURED: dict[str, tuple[float, float]] = {}


def _measure(layer: dict) -> tuple[float, float]:
    """The ink size (w, h) of a text layer as overlay_renderer draws it (Qt shapes it once; kept per text)."""
    import overlay_renderer
    probe = {key: layer[key] for key in ("text", "font", "font_size", "bold", "max_width", "align", "stroke")
             if key in layer}
    key = json.dumps(probe, sort_keys=True, ensure_ascii=False)
    if key not in _MEASURED:
        import fonts
        # Measuring is not drawing: Qt's font list stays as the command found it. Shaping registers Cutroom's
        # fonts and the Segoe UI stand-in (fonts.register) for the whole process, which changed how later text
        # in the stock font was drawn (test_graphic_styles after test_command_roundtrip ran layout.speaker). The
        # window registers them at start, so there this takes nothing away; a render registers them as before.
        saved = fonts.state()
        try:
            checked = overlay_renderer.validate_plan({"width": 16, "height": 16, "duration_ms": 1, "layers": [
                {**probe, "id": "measure", "kind": "text", "duration_ms": 1}]})["layers"][0]
            box = overlay_renderer.shape_text(checked)["box"]
        finally:
            if fonts.state() != saved:
                fonts.restore(saved)
        _MEASURED[key] = (float(box[2]), float(box[3]))
    return _MEASURED[key]


def _words(look, role: str, text: str, px: float, fill: str, *, bold: bool = False, max_width: float | None = None,
           align: str = "center", fit: float | None = None) -> tuple[dict, float, float]:
    """A text layer (no id, time or place yet) in the look's ``role``, its ink width and height. Urdu: the look's
    Nastaliq, a little larger, with a stroke of its own colour (a thin Nastaliq cannot be read on footage).
    ``fit``: the words are made smaller until they are at most that wide."""
    import motion_look
    used = motion_look.role_for(text, role)
    spec = look.type[used]
    words = text.upper() if spec.caps and used != "urdu" else text
    size = px * (1.12 if used == "urdu" else 1.0)
    layer = {"kind": "text", "text": words, "font": motion_look.family(look, role, text), "font_size": round(size, 1),
             "fill": fill, "align": align}
    if (bold and used not in ("urdu", "headline", "section", "script")
            or used == "headline" and spec.bold):  # A look's bold sans headline (Glass Blue); Anton never.
        layer["bold"] = True
    if max_width:
        layer["max_width"] = round(max_width, 1)
    if used == "urdu":
        layer["stroke"] = {"color": fill[:7], "width": round(max(2.0, size / 40), 1)}
    w, h = _measure(layer)
    if fit and w > fit:
        layer["font_size"] = round(max(4.0, layer["font_size"] * fit / w * 0.98), 1)
        if "stroke" in layer:
            layer["stroke"]["width"] = round(max(1.5, layer["font_size"] / 40), 1)
        w, h = _measure(layer)
    return layer, w, h


def _part(layer: dict, ident: str, left: float, top: float) -> dict:
    """A layer of a group: its own box's top left corner at (left, top) from the group's origin. The anchor is the
    group's origin, so a group scales, turns and moves as one."""
    return {**layer, "id": ident, "anchor": [round(-left, 2), round(-top, 2)]}


def _rect(w: float, h: float, radius: float, fill, **extra) -> dict:
    return {"kind": "shape", "shape": "rect", "width": round(max(0.5, w), 2), "height": round(max(0.5, h), 2),
            "radius": round(max(0.0, min(radius, w / 2, h / 2)), 2), "fill": fill, **extra}


def _ellipse(w: float, h: float, fill, **extra) -> dict:
    return {"kind": "shape", "shape": "ellipse", "width": round(max(0.5, w), 2), "height": round(max(0.5, h), 2),
            "fill": fill, **extra}


def _shadow(unit: float, look, strength: float = 0.55) -> dict:
    """The look's soft card shadow as a glow (a shadow at zero distance)."""
    return {"color": look.palette["shadow"], "radius": round(min(200.0, max(1.0, 0.03 * unit)), 1),
            "strength": strength}


def _timed(part: dict, start: int, duration: int, transform: dict) -> dict:
    return {**part, "start_ms": int(start), "duration_ms": max(1, int(duration)), "transform": transform}


def _fade(enter: int, leave: int, end: int, *, ease_in: str = "Ease Out", ease_out: str = "Exit") -> list[dict]:
    """Opacity keys from a layer's start: in over ``enter`` ms, full until ``leave``, out by ``end``."""
    return _keys([(0, 0.0, ease_in), (max(1, enter), 1.0, "hold"), (max(enter + 1, leave), 1.0, ease_out),
                  (max(enter + 2, end), 0.0, "linear")])


def _cubic_circle(cx: float, cy: float, r: float, *, reverse: bool = False) -> list:
    k = 0.5523 * r
    if not reverse:  # clockwise on the screen (y points down)
        return [["M", cx + r, cy], ["C", cx + r, cy + k, cx + k, cy + r, cx, cy + r],
                ["C", cx - k, cy + r, cx - r, cy + k, cx - r, cy], ["C", cx - r, cy - k, cx - k, cy - r, cx, cy - r],
                ["C", cx + k, cy - r, cx + r, cy - k, cx + r, cy], ["Z"]]
    return [["M", cx + r, cy], ["C", cx + r, cy - k, cx + k, cy - r, cx, cy - r],
            ["C", cx - k, cy - r, cx - r, cy - k, cx - r, cy], ["C", cx - r, cy + k, cx - k, cy + r, cx, cy + r],
            ["C", cx + k, cy + r, cx + r, cy + k, cx + r, cy], ["Z"]]


def _rounded_hole(x: float, y: float, w: float, h: float, r: float) -> list:
    """A rounded rectangle drawn the other way round from the frame (a hole in a filled frame)."""
    r = max(0.0, min(r, w / 2, h / 2))
    k = 0.5523 * r
    return [["M", x + w, y + h - r], ["L", x + w, y + r], ["C", x + w, y + r - k, x + w - r + k, y, x + w - r, y],
            ["L", x + r, y], ["C", x + r - k, y, x, y + r - k, x, y + r], ["L", x, y + h - r],
            ["C", x, y + h - r + k, x + r - k, y + h, x + r, y + h], ["L", x + w - r, y + h],
            ["C", x + w - r + k, y + h, x + w, y + h - r + k, x + w, y + h - r], ["Z"]]


def _round_points(path: list) -> list:
    return [[item[0], *(round(value, 2) for value in item[1:])] for item in path]


def _stage_fill(look, width: float, height: float) -> dict:
    """The stage: the look's two stage tones in a soft vertical gradient."""
    palette = look.palette
    return {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": round(height, 1),
            "stops": [[0, palette["stage"]], [1, palette["stage_deep"]]]}


def _grid_path(box, cells: int) -> list:
    """Faint guide lines inside ``box`` (x, y, w, h): ``cells`` cells across, square cells."""
    x, y, w, h = box
    step = w / cells
    path = []
    for index in range(1, cells):
        path += [["M", x + index * step, y], ["L", x + index * step, y + h]]
    rows = int(h // step)
    for index in range(1, rows + 1):
        if y + index * step < y + h - 1:
            path += [["M", x, y + index * step], ["L", x + w, y + index * step]]
    return _round_points(path)


def _dots_path(box, cells: int, radius: float) -> list:
    x, y, w, h = box
    step = w / cells
    path = []
    rows = max(1, int(h // step))
    for row in range(rows + 1):
        for column in range(cells + 1):
            cx, cy = x + column * step, y + row * step
            if cy <= y + h:
                path += _cubic_circle(cx, cy, radius)
    return _round_points(path)


# ----------------------------------------------------------------------------- the presets
def build_layers(preset: str, width: int, height: int, duration: int, look, *, text: str = "", items=None,
                 title: str = "", asset: dict | None = None, picture: dict | None = None, x: float = -1.0,
                 y: float = -1.0, size: float = 0.0, color: str = "", mode: str = "", assets=None,
                 value: float = -1.0, blur: float = 0.0) -> list[dict]:
    """The layers of a preset for a ``width`` x ``height`` frame, ``duration`` ms long. ``picture`` is
    {"path", "width", "height"} (a PNG or JPEG), ``asset`` an icon of the motion asset library (motion_overlay's
    fetch), ``x`` / ``y`` the middle as shares of the frame (-1: the preset's own place), ``size`` the preset's
    main size as a share of the frame's shorter side (0: its own), ``color`` the accent (#rrggbb; "" = the look's).
    The UI animations (UI_PRESETS) also take ``assets`` (fetched icons), ``value`` and ``blur``."""
    builder = {"pill_label": _pill_label, "info_card": _info_card, "photo_card": _photo_card,
               "message_bubble": _message_bubble, "grid_stage": _grid_stage, "device_frame": _device_frame,
               "drawn_underline": _drawn_underline, **UI_BUILDERS}[preset]
    context = {"width": float(width), "height": float(height), "unit": float(min(width, height)),
               "duration": int(duration), "look": look,
               "accent": color or (_soft(look.palette["accent"]) if preset in UI_BUILDERS else look.palette["accent"]),
               "x": x, "y": y, "size": size, "mode": mode or MODES[preset][0], "asset": asset,
               "assets": list(assets or []), "value": float(value), "blur": float(blur), "color": color}
    return builder(context, text=text, items=list(items or []), title=title, picture=picture)


def _place(context, default_x: float, default_y: float) -> tuple[float, float]:
    x, y = context["x"], context["y"]
    return (context["width"] * (x if x >= 0 else default_x), context["height"] * (y if y >= 0 else default_y))


def _icon(context, ident: str, side: float, colour: str) -> dict | None:
    asset = context["asset"]
    if asset is None:
        return None
    from motion_overlay import _asset_layer
    layer = _asset_layer(ident, asset, side, colour)
    layer.pop("id", None)
    return layer


def _pill_label(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    labels = items or [text]
    h = (context["size"] or 0.075) * unit
    pad, dot, gap = 0.42 * h, 0.26 * h, 0.24 * h
    accent_mode = context["mode"] == "accent"
    fill = context["accent"] if accent_mode else _alpha(palette["navy"], 0.9)
    import motion_look
    ink = motion_look.on(look, context["accent"]) if accent_mode else palette["text"]
    rtl = _urdu(" ".join(labels))
    pills = []
    for label in labels:
        words, tw, th = _words(look, "kicker", label, 0.44 * h, ink, bold=True, fit=0.9 * context["width"])
        pills.append((words, tw, th, pad + dot + gap + tw + pad))
    widest = max(pill[3] for pill in pills)
    spacing = 0.3 * h
    stack_h = len(pills) * h + (len(pills) - 1) * spacing
    left_default = 0.07 + widest / 2 / context["width"]
    cx, cy = _place(context, (1 - left_default) if rtl else left_default, 0.3)
    left_edge, top_edge = cx - widest / 2, cy - stack_h / 2
    count = len(pills)
    step = 0 if count == 1 else max(120, min(PILL_STEP_MS[1], max(PILL_STEP_MS[0], (duration - 900) // (count - 1))))
    if count > 1 and step * (count - 1) > duration - POP_MS - EXIT_MS - 200:
        step = max(60, (duration - POP_MS - EXIT_MS - 200) // (count - 1))
    layers = []
    for index, (words, tw, th, pw) in enumerate(pills):
        start = index * step
        life = duration - start
        px = (left_edge + widest - pw / 2) if rtl else (left_edge + pw / 2)
        py = top_edge + index * (h + spacing) + h / 2
        slide = -0.27 * h if not rtl else 0.27 * h
        transform = {"x": _keys([(0, px + slide, "Back Out"), (POP_MS, px, "hold")]), "y": round(py, 2),
                     "scale": _keys([(0, 0.8, "Back Out"), (POP_MS, 1.0, "hold")]),
                     "opacity": _fade(min(120, POP_MS), life - EXIT_MS, life)}
        parts = [_part(_rect(pw, h, h / 2, fill, **({} if accent_mode else {"stroke": {
            "color": _alpha(palette["line"], 0.22), "width": round(max(1.0, 0.02 * h), 1)}})), "pill", -pw / 2,
                       -h / 2)]
        mark_x = (pw / 2 - pad - dot) if rtl else (-pw / 2 + pad)
        icon = _icon(context, "icon", dot * 1.9, ink if accent_mode else context["accent"])
        if icon is not None:
            side = icon["size"]
            parts.append(_part(icon, "icon", mark_x + dot / 2 - side[0] / 2, -side[1] / 2))
        else:
            parts.append(_part(_ellipse(dot, dot, ink if accent_mode else context["accent"]), "dot", mark_x,
                               -dot / 2))
        text_x = (-pw / 2 + pad) if rtl else (-pw / 2 + pad + dot + gap)
        parts.append(_part(words, "words", text_x, -th / 2))
        for part in parts:
            layers.append(_timed({**part, "id": f"pill{index + 1}-{part['id']}"}, start, life, transform))
    return layers


def _info_card(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    rows = items or ([text] if text else [])
    checklist = context["mode"] == "checklist"
    cw = (context["size"] or 0.8) * unit
    cw = min(cw, 0.94 * context["width"])
    pad = 0.06 * cw
    row_px, title_px = 0.05 * cw, 0.062 * cw
    rtl = _urdu(" ".join([title, *rows]))
    align = "right" if rtl else "left"
    mark = 0.95 * row_px if checklist else 0.34 * row_px
    gap = 0.5 * row_px
    inner = cw - 2 * pad
    texts = [_words(look, "body", row, row_px, palette["text"], fit=inner - mark - gap, align=align) for row in rows]
    heading = (_words(look, "kicker", title, title_px, palette["text"], bold=True, fit=inner - 0.6 * title_px,
                      align=align) if title else None)
    row_h = max([1.85 * row_px] + [th + 0.55 * row_px for _words_layer, _tw, th in texts])  # Nastaliq is tall.
    head_h = (heading[2] + 0.9 * row_px) if heading else 0.0
    ch = pad + head_h + len(texts) * row_h + 0.55 * pad
    cx, cy = _place(context, 0.5, 0.62)
    radius = 0.04 * cw
    rise = 0.014 * unit
    card_transform = {"x": round(cx, 2), "y": _keys([(0, cy + rise, look.timing["card_rise"].preset),
                                                     (ENTER_MS, cy, "hold")]),
                      "opacity": _fade(ENTER_MS - 50, duration - EXIT_MS, duration)}
    left, top = -cw / 2, -ch / 2
    layers = [_timed(_part(_rect(cw, ch, radius, _alpha(palette["navy"], 0.88),
                                 stroke={"color": _alpha(palette["line"], 0.2), "width": round(max(1.0, 0.002 * unit),
                                                                                                   1)},
                                 glow=_shadow(unit, look)), "card", left, top), 0, duration, card_transform)]
    y_cursor = top + pad
    if heading:
        words, tw, th = heading
        bar_w = 0.32 * title_px
        bar_x = (cw / 2 - pad - bar_w) if rtl else (left + pad)
        icon = _icon(context, "title-icon", 1.1 * title_px, context["accent"])
        if icon is not None:
            side = icon["size"]
            layers.append(_timed(_part(icon, "title-icon", bar_x + bar_w / 2 - side[0] / 2, y_cursor + th / 2
                                       - side[1] / 2), 0, duration, card_transform))
            bar_w = side[0]
        else:
            layers.append(_timed(_part(_rect(bar_w, th, bar_w / 2, context["accent"]), "title-bar", bar_x, y_cursor),
                                 0, duration, card_transform))
        tx = (cw / 2 - pad - bar_w - 0.4 * title_px - tw) if rtl else (left + pad + bar_w + 0.4 * title_px)
        layers.append(_timed(_part(words, "title", tx, y_cursor), 0, duration, card_transform))
        y_cursor += th + 0.45 * row_px
        layers.append(_timed(_part(_rect(inner, max(1.0, 0.0018 * unit), 0, _alpha(palette["line"], 0.18)),
                                   "divider", left + pad, y_cursor), 0, duration, card_transform))
        y_cursor += 0.45 * row_px
    count = len(texts)
    if checklist:
        room = duration - ENTER_MS - 1000 - EXIT_MS
        step = max(TICK_STEP_MS[0], min(TICK_STEP_MS[1], room // max(1, count - 1))) if count > 1 else 0
        if count > 1 and step * (count - 1) > duration - ENTER_MS - EXIT_MS - 300:
            step = max(150, (duration - ENTER_MS - EXIT_MS - 300) // (count - 1))
        first = ENTER_MS + 100
    else:
        step, first = ROW_STEP_MS, ENTER_MS
        if count > 1 and first + step * (count - 1) > duration - EXIT_MS - 200:
            step = max(60, (duration - EXIT_MS - 200 - first) // (count - 1))
    for index, (words, tw, th) in enumerate(texts):
        start = first + index * step
        life = duration - start
        if life <= EXIT_MS + 20:
            break
        middle = y_cursor + row_h * index + row_h / 2
        slide = 0.012 * unit
        row_transform = {"x": round(cx, 2), "y": _keys([(0, cy + slide, "Ease Out"), (200, cy, "hold")]),
                         "opacity": _fade(160, life - EXIT_MS, life)}
        mark_x = (cw / 2 - pad - mark) if rtl else (left + pad)
        tx = (cw / 2 - pad - mark - gap - tw) if rtl else (left + pad + mark + gap)
        name = f"row{index + 1}"
        if checklist:
            layers.append(_timed(_part(_rect(mark, mark, 0.22 * mark, None, stroke={
                "color": _alpha(palette["line"], 0.7), "width": round(max(1.5, 0.08 * mark), 1)}), f"{name}-box",
                mark_x, middle - mark / 2), start, life, row_transform))
            tick_at = 150
            fill_transform = {"x": round(cx, 2), "y": round(cy, 2),
                              "opacity": _keys([(0, 0.0, "hold"), (tick_at, 1.0, "hold"),
                                                (life - EXIT_MS, 1.0, "Exit"), (life, 0.0, "linear")])}
            layers.append(_timed(_part(_rect(mark, mark, 0.22 * mark, context["accent"]), f"{name}-fill", mark_x,
                                       middle - mark / 2), start, life, fill_transform))
            tick = _round_points([["M", 0.2 * mark, 0.52 * mark], ["L", 0.42 * mark, 0.74 * mark],
                                  ["L", 0.8 * mark, 0.28 * mark]])
            tick_layer = {"kind": "shape", "shape": "path", "path": tick, "fill": None,
                          "stroke": {"color": palette["text"], "width": round(max(2.0, 0.13 * mark), 1),
                                     "cap": "round", "join": "round"}}
            tick_transform = {"x": round(cx, 2), "y": round(cy, 2),
                              "draw": _keys([(0, 0.0, "hold"), (tick_at, 0.0, "Ease Out"), (tick_at + 200, 1.0,
                                                                                            "hold")]),
                              "opacity": _keys([(0, 0.0, "hold"), (tick_at, 1.0, "hold"), (life - EXIT_MS, 1.0,
                                                                                           "Exit"),
                                                (life, 0.0, "linear")])}
            # A path's own units are its points: its origin goes to the box's top left corner.
            layers.append(_timed(_part(tick_layer, f"{name}-tick", mark_x, middle - mark / 2), start, life,
                                 tick_transform))
        else:
            layers.append(_timed(_part(_ellipse(mark, mark, context["accent"]), f"{name}-dot", mark_x,
                                       middle - mark / 2), start, life, row_transform))
        layers.append(_timed(_part(words, f"{name}-words", tx, middle - th / 2), start, life, row_transform))
    return layers


def _photo_card(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width, height = context["width"], context["height"]
    pw, ph = float(picture["width"]), float(picture["height"])
    layers = []
    if context["mode"] == "full":
        photo = {"kind": "sprite", "file": picture["path"], "size": [width, height], "cover": True}
        layers.append({**photo, "id": "photo", "start_ms": 0, "duration_ms": duration,
                       "transform": {"x": width / 2, "y": height / 2,
                                     "scale": _keys([(0, 1.0, "linear"), (duration, 1.04, "linear")]),
                                     "opacity": _fade(150, duration - EXIT_MS, duration)}})
        if text:
            cx, cy = _place(context, 0.5, 0.72)
            words, _tw, _th = _words(look, "headline", text, (look.type["headline"].size * unit), palette["text"],
                                     max_width=0.86 * width)
            words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.025 * unit), 1),
                             "strength": 0.9}
            layers.append({**words, "id": "key-word", "start_ms": 120, "duration_ms": duration - 120,
                           "transform": {"x": round(cx, 2), "y": round(cy, 2),
                                         "scale": _keys([(0, 0.85, look.timing["card_rise"].preset),
                                                         (ENTER_MS + 50, 1.0, "hold")]),
                                         "opacity": _fade(120, duration - 120 - EXIT_MS, duration - 120)}})
        return layers
    cw = (context["size"] or 0.62) * unit
    chh = cw * ph / max(pw, 1.0)
    if chh > 0.62 * height:
        chh = 0.62 * height
        cw = chh * pw / max(ph, 1.0)
    border = 0.02 * cw
    radius = 0.03 * cw
    cx, cy = _place(context, 0.5, 0.42)
    tilt = 4.0 if cx > width / 2 else -4.0
    rise = 0.02 * height
    transform = {"x": round(cx, 2), "y": _keys([(0, cy + rise, look.timing["card_rise"].preset),
                                                (ENTER_MS, cy, "hold")]),
                 "rotation": _keys([(0, tilt * 2.2, look.timing["card_rise"].preset), (ENTER_MS, tilt, "hold")]),
                 "scale": _keys([(0, 0.88, look.timing["card_rise"].preset), (ENTER_MS, 1.0, "linear"),
                                 (duration - EXIT_MS, 1.03, "Exit"), (duration, 0.97, "linear")]),
                 "opacity": _fade(ENTER_MS - 80, duration - EXIT_MS, duration)}
    frame = _rect(cw + 2 * border, chh + 2 * border, radius + border, palette["paper"], glow=_shadow(unit, look, 0.6))
    layers.append(_timed(_part(frame, "frame", -cw / 2 - border, -chh / 2 - border), 0, duration, transform))
    photo = {"kind": "sprite", "file": picture["path"], "size": [round(cw, 2), round(chh, 2)], "cover": True,
             "radius": round(radius, 2)}
    layers.append(_timed(_part(photo, "photo", -cw / 2, -chh / 2), 0, duration, transform))
    if text:
        words, tw, th = _words(look, "headline", text, 0.6 * look.type["headline"].size * unit, palette["text"],
                               fit=0.9 * width)
        words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.02 * unit), 1), "strength": 0.85}
        ty = cy + chh / 2 + border + 0.05 * unit + th / 2
        word_transform = {"x": round(cx, 2), "y": round(min(ty, height - th), 2),
                          "scale": _keys([(0, 0.7, look.timing["card_rise"].preset), (ENTER_MS + 50, 1.0, "hold")]),
                          "opacity": _fade(120, duration - 180 - EXIT_MS, duration - 180)}
        layers.append({**words, "id": "key-word", "start_ms": 180, "duration_ms": duration - 180,
                       "transform": word_transform})
    return layers


def _typing_dots(ident: str, cx: float, cy: float, h: float, fill: str, dot_colour: str, until: int,
                 start: int = 0) -> list[dict]:
    """A small bubble with three dots centred at (cx, cy) that blink from ``start`` for ``until`` ms (someone is
    typing)."""
    w = 2.6 * h
    shape = {"x": round(cx, 2), "y": round(cy, 2), "scale": _keys([(0, 0.6, "Back Out"), (180, 1.0, "hold")]),
             "opacity": _keys([(0, 0.0, "Ease Out"), (120, 1.0, "hold"), (until - 60, 1.0, "linear"),
                               (until, 0.0, "linear")])}
    layers = [_timed(_part(_rect(w, h, h / 2, fill), f"{ident}-bubble", -w / 2, -h / 2), start, until, shape)]
    dot = 0.22 * h
    for index in range(3):
        offset = (index - 1) * 0.55 * h
        phase = index * 110
        blink = [(0, 0.35, "ease_in_out")]
        t = phase
        while t < until:
            blink.append((t, 1.0 if len(blink) % 2 else 0.35, "ease_in_out"))
            t += 220
        blink.append((until, 0.0, "linear"))
        layers.append(_timed(_part(_ellipse(dot, dot, dot_colour), f"{ident}-dot{index + 1}", offset - dot / 2,
                                   -dot / 2), start, until, {**shape, "opacity": _keys(blink)}))
    return layers


def _message_bubble(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    import motion_look
    rtl = _urdu(text)
    if context["mode"] == "comment_box":
        return _comment_box(context, text=text, title=title, rtl=rtl)
    answer = context["mode"] == "answer"
    px = (context["size"] or 0.045) * unit
    pad, radius = 0.85 * px, 1.05 * px
    fill = context["accent"] if answer else palette["paper"]
    ink = motion_look.on(look, fill) if answer else palette["ink"]
    max_w = min(0.74 * unit, 0.86 * width)
    words, tw, th = _words(look, "body", text, px, ink, max_width=max_w - 2 * pad, align="right" if rtl else "left")
    bw, bh = tw + 2 * pad, th + 2 * pad
    avatar = 1.9 * px if title else 0.0
    side_gap = 0.35 * px if title else 0.0
    total_w = bw + avatar + side_gap
    default_x = (1 - 0.07 - total_w / 2 / width) if answer else (0.07 + total_w / 2 / width)
    cx, cy = _place(context, default_x, 0.62)
    left = cx - total_w / 2
    bubble_left = left + (0 if answer else avatar + side_gap)
    tail_x = bubble_left + (bw if answer else 0)
    origin = (tail_x, cy + bh / 2)  # The bubble grows from its tail's corner.
    start = TYPING_MS
    life = duration - start
    if life < ENTER_MS + EXIT_MS:
        start, life = 0, duration
    layers = []
    if start:
        dots_cx = bubble_left + (bw - 1.3 * px if answer else 1.3 * px)
        layers += _typing_dots("typing", dots_cx, cy + bh / 2 - 0.5 * px, 1.0 * px, fill, _alpha(ink, 0.8), start)
    grow = {"x": round(origin[0], 2), "y": round(origin[1], 2),
            "scale": _keys([(0, 0.6, "Back Out"), (ENTER_MS, 1.0, "hold")]),
            "opacity": _fade(120, life - EXIT_MS, life)}
    ox, oy = origin
    body = _rect(bw, bh, radius, fill, glow=_shadow(unit, look, 0.4))
    layers.append(_timed(_part(body, "bubble", bubble_left - ox, cy - bh / 2 - oy), start, life, grow))
    tail = 0.7 * px
    side = 1 if answer else -1  # The tail fills the bubble's lower corner and points out of it, down and outward.
    path = [["M", 0, -tail * 1.7], ["L", side * tail * 0.75, tail * 0.2], ["L", -side * tail * 1.7, 0], ["Z"]]
    tail_layer = {"kind": "shape", "shape": "path", "path": _round_points(path), "fill": fill}
    layers.append(_timed(_part(tail_layer, "tail", 0, 0), start, life, grow))  # Its points are from the corner.
    text_grow = {**grow, "opacity": _keys([(0, 0.0, "hold"), (120, 0.0, "Ease Out"), (260, 1.0, "hold"),
                                           (life - EXIT_MS, 1.0, "Exit"), (life, 0.0, "linear")])}
    layers.append(_timed(_part(words, "words", bubble_left + pad - ox, cy - th / 2 - oy), start, life, text_grow))
    if title:
        name, nw, nh = _words(look, "kicker", title, 0.62 * px, _alpha(palette["text"], 0.85), bold=True,
                              fit=max_w)
        nx = (bubble_left + bw - nw) if answer else bubble_left
        name_motion = {"x": 0.0, "y": 0.0, "opacity": _fade(160, duration - EXIT_MS, duration)}
        layers.append(_timed({**name, "id": "name", "anchor": [0, 0], "transform": {}}, 0, duration,
                             {**name_motion, "x": round(nx, 2), "y": round(cy - bh / 2 - nh - 0.35 * px, 2)}))
        ax = (left + total_w - avatar / 2) if answer else (left + avatar / 2)
        ay = cy + bh / 2 - avatar / 2
        badge = {"x": round(ax, 2), "y": round(ay, 2), "scale": _keys([(0, 0.6, "Back Out"), (ENTER_MS, 1.0, "hold")]),
                 "opacity": _fade(120, duration - EXIT_MS, duration)}
        layers.append(_timed(_part(_ellipse(avatar, avatar, palette["navy_soft"], stroke={
            "color": _alpha(palette["line"], 0.6), "width": round(max(1.0, 0.05 * avatar), 1)}), "avatar",
            -avatar / 2, -avatar / 2), 0, duration, badge))
        letter, lw, lh = _words(look, "kicker", title.strip()[:1], 0.5 * avatar, palette["text"], bold=True)
        layers.append(_timed(_part(letter, "avatar-letter", -lw / 2, -lh / 2), 0, duration, badge))
    return layers


def _comment_box(context, *, text, title, rtl) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    h = (context["size"] or 0.1) * unit
    bw = min(0.84 * width, 0.86 * unit)
    label = title or ("کمنٹ کریں" if rtl else "Comment")
    cx, cy = _place(context, 0.5, 0.72)
    send = 0.72 * h
    pad = 0.32 * h
    quoted = f"“{text}”" if not rtl else text
    words, tw, th = _words(look, "kicker", quoted, 0.42 * h, _readable(look, context["accent"], palette["navy"]),
                           bold=True, fit=bw - 3 * pad - send, align="right" if rtl else "left")
    head, hw, hh = _words(look, "kicker", label, 0.3 * h, palette["text"], bold=True, fit=bw)
    box = {"x": round(cx, 2), "y": _keys([(0, cy + 0.012 * unit, look.timing["card_rise"].preset),
                                         (ENTER_MS, cy, "hold")]),
           "scale": _keys([(0, 0.85, look.timing["card_rise"].preset), (ENTER_MS, 1.0, "hold")]),
           "opacity": _fade(150, duration - EXIT_MS, duration)}
    layers = [_timed(_part(_rect(bw, h, h / 2, _alpha(palette["navy"], 0.9), stroke={
        "color": _alpha(palette["line"], 0.35), "width": round(max(1.0, 0.02 * h), 1)}, glow=_shadow(unit, look)),
        "box", -bw / 2, -h / 2), 0, duration, box)]
    head_x = (bw / 2 - 0.4 * h - hw) if rtl else (-bw / 2 + 0.4 * h)
    layers.append(_timed(_part(head, "label", head_x, -h / 2 - hh - 0.18 * h), 0, duration, box))
    send_x = (-bw / 2 + pad) if rtl else (bw / 2 - pad - send)
    layers.append(_timed(_part(_ellipse(send, send, context["accent"]), "send", send_x, -send / 2), 0, duration, box))
    arrow = 0.42 * send
    flip = -1 if rtl else 1
    path = _round_points([["M", -0.45 * arrow * flip, -0.5 * arrow], ["L", 0.55 * arrow * flip, 0],
                          ["L", -0.45 * arrow * flip, 0.5 * arrow], ["L", -0.2 * arrow * flip, 0], ["Z"]])
    import motion_look
    layers.append(_timed(_part({"kind": "shape", "shape": "path", "path": path,
                                "fill": motion_look.on(look, context["accent"])}, "send-arrow",
                               send_x + send / 2, 0), 0, duration, box))  # Its points are from the circle's middle.
    typed = min(duration - EXIT_MS - 200, ENTER_MS + TYPING_MS)
    if typed > ENTER_MS:  # The dots type inside the box once it has settled.
        dots_x = cx + ((bw / 2 - h) if rtl else (-bw / 2 + h))
        layers += _typing_dots("typing", dots_x, cy, 0.42 * h, _alpha(palette["line"], 0.15), palette["text"],
                               typed - ENTER_MS, ENTER_MS)
    text_x = (bw / 2 - pad - 0.1 * h - tw) if rtl else (-bw / 2 + 0.4 * h)
    layers.append(_timed(_part(words, "keyword", text_x, -th / 2), typed, duration - typed,
                         {"x": round(cx, 2), "y": round(cy, 2),
                          "scale": _keys([(0, 0.9, "Back Out"), (POP_MS, 1.0, "hold")]),
                          "opacity": _fade(100, duration - typed - EXIT_MS, duration - typed)}))
    return layers


def _grid_stage(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width, height = context["width"], context["height"]
    fade = _fade(150, duration - 150, duration, ease_out="Ease In")
    layers = [{**_rect(width, height, 0, _stage_fill(look, width, height)), "id": "stage", "anchor": [0, 0],
               "start_ms": 0, "duration_ms": duration, "transform": {"x": 0, "y": 0, "opacity": fade}}]
    cx, cy = _place(context, 0.5, 0.45)
    glow_w = 0.95 * width
    layers.append({**_ellipse(glow_w, glow_w, {"type": "radial", "cx": glow_w / 2, "cy": glow_w / 2, "r": glow_w / 2,
                                               "stops": [[0, _alpha(context["accent"], 0.3)],
                                                         [1, _alpha(context["accent"], 0.0)]]}),
                   "id": "light", "start_ms": 0, "duration_ms": duration,
                   "transform": {"x": round(cx, 2), "y": round(cy, 2), "opacity": fade}})
    cells = 8
    line = _alpha(palette["line"], 0.16)
    if context["mode"] == "dots":
        layers.append({"id": "dots", "kind": "shape", "shape": "path", "fill": _alpha(palette["line"], 0.22),
                       "path": _dots_path((0, 0, width, height), cells, max(1.5, 0.0035 * unit)),
                       "start_ms": 0, "duration_ms": duration, "transform": {"opacity": fade}})
    else:
        layers.append({"id": "grid", "kind": "shape", "shape": "path", "fill": None,
                       "path": _grid_path((0, 0, width, height), cells),
                       "stroke": {"color": line, "width": round(max(1.5, 0.0018 * unit), 1), "cap": "butt"},
                       "start_ms": 0, "duration_ms": duration,
                       "transform": {"opacity": fade, "draw": _keys([(0, 0.0, "Move"), (300, 1.0, "hold")])}})
    px = (context["size"] or look.type["headline"].size * 0.85) * unit
    words, tw, th = _words(look, "headline", text, px, palette["text"], max_width=0.84 * width)
    if tw > 0.86 * width:
        words, tw, th = _words(look, "headline", text, px, palette["text"], max_width=0.84 * width, fit=0.84 * width)
    begin = 120
    life = duration - begin
    headline = {"x": round(cx, 2), "y": round(cy, 2),
                "scale": _keys([(0, 0.85, look.timing["card_rise"].preset), (300, 1.0, "hold")]),
                "opacity": _fade(150, life - 150, life, ease_out="Ease In")}
    layers.append(_timed({**words, "id": "headline", "anchor": [round(tw / 2, 2), round(th / 2, 2)]}, begin, life,
                         headline))
    bar_w, bar_h = 0.18 * width, max(3.0, 0.008 * unit)
    under = {"kind": "shape", "shape": "rect", "width": round(bar_w, 1), "height": round(bar_h, 1),
             "radius": round(bar_h / 2, 1), "fill": context["accent"]}
    bar_y = cy + th / 2 + 0.035 * unit
    layers.append(_timed({**under, "id": "underline", "anchor": [0 if not _urdu(text) else round(bar_w, 1),
                                                                 round(bar_h / 2, 1)]}, begin + 200, life - 200,
                         {"x": round(cx - bar_w / 2 if not _urdu(text) else cx + bar_w / 2, 2),
                          "y": round(bar_y, 2), "scale": _keys([(0, 0.02, "Move"), (300, 1.0, "hold")]),
                          "opacity": _fade(60, life - 200 - 150, life - 200, ease_out="Ease In")}))
    if title:
        kicker, kw, kh = _words(look, "kicker", title, 0.046 * unit, _readable(look, context["accent"],
                                                                                 palette["stage"]),
                                bold=True, fit=0.84 * width)
        layers.append(_timed({**kicker, "id": "kicker", "anchor": [round(kw / 2, 2), round(kh, 2)]}, begin, life,
                             {"x": round(cx, 2), "y": round(cy - th / 2 - 0.04 * unit, 2),
                              "opacity": _fade(200, life - 150, life, ease_out="Ease In")}))
    return layers


def _device_frame(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width, height = context["width"], context["height"]
    pw = (context["size"] or 0.52) * unit
    ph = 2.05 * pw
    if ph > 0.8 * height:
        ph = 0.8 * height
        pw = ph / 2.05
    bezel = 0.035 * pw
    cx, cy = _place(context, 0.5, 0.46)
    travel = 0.22 * height
    motion = {"x": round(cx, 2), "y": _keys([(0, cy + travel, look.timing["card_rise"].preset), (320, cy, "hold"),
                                             (duration - EXIT_MS, cy, "Exit"), (duration, cy + 0.04 * height,
                                                                                "linear")]),
              "opacity": _fade(180, duration - EXIT_MS, duration)}
    body = _rect(pw, ph, 0.13 * pw, "#101215", stroke={"color": "#3a3f47", "width": round(max(1.5, 0.012 * pw), 1)},
                 glow=_shadow(unit, look, 0.6))
    layers = [_timed(_part(body, "body", -pw / 2, -ph / 2), 0, duration, motion)]
    sw, sh = pw - 2 * bezel, ph - 2 * bezel
    screen = {"kind": "sprite", "file": picture["path"], "size": [round(sw, 2), round(sh, 2)], "cover": True,
              "radius": round(0.1 * pw, 2)}
    layers.append(_timed(_part(screen, "screen", -sw / 2, -sh / 2), 0, duration, motion))
    camera = 0.045 * pw
    layers.append(_timed(_part(_ellipse(camera, camera, "#05070a", stroke={"color": "#2a2e35", "width": 1.0}),
                               "camera", -camera / 2, -ph / 2 + bezel + 0.03 * pw), 0, duration, motion))
    if text:
        words, tw, th = _words(look, "headline", text, 0.5 * look.type["headline"].size * unit, palette["text"],
                               fit=0.9 * width)
        words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.02 * unit), 1), "strength": 0.85}
        ty = min(cy + ph / 2 + 0.04 * unit + th / 2, height - th / 2 - 4)
        layers.append({**words, "id": "words", "start_ms": 250, "duration_ms": duration - 250,
                       "transform": {"x": round(cx, 2), "y": round(ty, 2),
                                     "scale": _keys([(0, 0.8, "Back Out"), (ENTER_MS, 1.0, "hold")]),
                                     "opacity": _fade(120, duration - 250 - EXIT_MS, duration - 250)}})
    return layers


def _drawn_underline(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    lw = (context["size"] or 0.32) * unit
    cx, cy = _place(context, 0.5, 0.66)
    rtl = _urdu(text)
    marker = context["mode"] == "marker"
    if marker:
        thick = 0.045 * unit
        path = [["M", 0, 0.012 * lw], ["C", 0.3 * lw, 0.004 * lw, 0.7 * lw, -0.004 * lw, lw, -0.01 * lw]]
        stroke = {"color": _alpha(context["accent"], 0.55), "width": round(thick, 1), "cap": "butt"}
        draw_ms = 250
    else:
        wob = 0.018 * lw
        path = [["M", 0, wob], ["C", 0.18 * lw, -0.4 * wob, 0.34 * lw, 1.2 * wob, 0.5 * lw, 0.3 * wob],
                ["C", 0.66 * lw, -0.5 * wob, 0.84 * lw, 0.2 * wob, lw, -1.4 * wob]]
        stroke = {"color": context["accent"], "width": round(max(3.0, 0.008 * unit), 1), "cap": "round"}
        draw_ms = 300
    if rtl:  # Urdu reads right to left: the same line, drawn from its right end (each curve walked backwards).
        path = [["M", path[-1][-2], path[-1][-1]]] + [
            ["C", item[3], item[4], item[1], item[2], prev[-2], prev[-1]]
            for prev, item in reversed(list(zip(path, path[1:])))]
    path = _round_points(path)
    ys = [value for item in path if len(item) > 1 for value in item[2::2]]
    layer = {"id": "line", "kind": "shape", "shape": "path", "path": path, "fill": None, "stroke": stroke,
             "start_ms": 0, "duration_ms": duration,
             "anchor": [round(lw / 2, 2), round((min(ys) + max(ys)) / 2, 2)],
             "transform": {"x": round(cx, 2), "y": round(cy, 2),
                           "draw": _keys([(0, 0.0, "Move"), (draw_ms, 1.0, "hold")]),
                           "opacity": _keys([(0, 1.0, "hold"), (max(draw_ms + 1, duration - EXIT_MS), 1.0, "Exit"),
                                             (duration, 0.0, "linear")])}}
    return [layer]


# ----------------------------------------------------------------------------- pictures for the cards
def picture_for(editor, image: str, image_ms: int = 0) -> dict:
    """{"path", "width", "height"} of the picture a card shows: a PNG or JPEG file, an Image source of the project
    by its id, or a Video source by its id (the still at ``image_ms`` of the source is written once into the
    motion asset library's folder, stills/)."""
    from PySide6.QtGui import QImageReader
    image = str(image or "").strip()
    if not image:
        raise PresetError("This preset needs a picture: image is a PNG or JPEG file or a picture or video in the "
                          "Media Bin (its source id).")
    source = next((item for item in editor.project.sources if item.id == image), None)
    if source is not None:
        if source.media_type == "Image" and source.path:
            path = Path(source.path)
        elif source.media_type == "Video" and source.path:
            path = _still(editor, Path(source.path), int(image_ms))
        else:
            raise PresetError("The picture must be a photo or a video of the Media Bin (not a sound or a graphic).")
    else:
        path = Path(image)
    if path.suffix.lower() not in (".png", ".jpg", ".jpeg") or not path.is_file():
        raise PresetError(f"The picture must be a PNG or JPEG file that exists ({path.name}).")
    size = QImageReader(str(path)).size()
    if size.width() <= 0 or size.height() <= 0:
        raise PresetError(f"The picture could not be read ({path.name}).")
    gate = getattr(editor, "content_gate", None)
    if gate is not None:  # The content policy sees the picture as it sees every placed file.
        from project import Source, new_id
        gate(Source(new_id(), str(path), path.name, "Image", 5000, True, False, size.width(), size.height()))
    return {"path": str(path.resolve()), "width": size.width(), "height": size.height()}


def _still(editor, video: Path, at_ms: int) -> Path:
    """The frame at ``at_ms`` of a video as a PNG in the motion asset library's folder (made once)."""
    import subprocess
    import media_engine
    import motion_assets
    library = motion_assets.library_of(editor)
    if library.root is None:
        raise PresetError("A still of a video needs Cutroom's data folder; open the project in the window or give "
                          "a PNG or JPEG picture.")
    try:
        stamp = video.stat().st_mtime_ns
    except OSError:
        raise PresetError(f"The video {video.name} is not there.") from None
    digest = hashlib.sha256(f"{video.resolve()}|{stamp}|{at_ms}".encode("utf-8")).hexdigest()[:24]
    folder = library.root / "stills"
    target = folder / f"{digest}.png"
    if target.is_file():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    ffmpeg = media_engine.discover_tools()[0]
    part = folder / f"{digest}.part.png"
    import proc_guard  # Every child process ends with Cutroom (tests/test_proc_guard checks every call site).
    run = proc_guard.run([ffmpeg, "-v", "error", "-y", "-ss", f"{max(0, at_ms) / 1000:.3f}", "-i", str(video),
                          "-frames:v", "1", str(part)], capture_output=True, timeout=120,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if run.returncode != 0 or not part.is_file():
        part.unlink(missing_ok=True)
        raise PresetError(f"The still at {at_ms / 1000:g} s of {video.name} could not be made.")
    part.replace(target)
    return target


# ----------------------------------------------------------------------------- the speaker layouts (one command)
def _move_keys(start: int, end: int, rest: float, moved: float):
    """Effect keyframes (effect clock): ``rest`` until ``start``, to ``moved`` in LAYOUT_MOVE_MS, held, and back to
    ``rest`` by ``end``."""
    from effects import Keyframe
    import easing
    curve = easing.preset_curve("Move")
    move = min(LAYOUT_MOVE_MS, max(1, (end - start) // 3))
    return [Keyframe(start, rest, "cubic", list(curve)), Keyframe(start + move, moved, "hold"),
            Keyframe(end - move, moved, "cubic", list(curve)), Keyframe(end, rest, "hold")]


def layout_plan(layout: str, width: int, height: int, fps, duration: int, look, *, text: str = "", title: str = "",
                items=None, face_x: float = 0.5, face_y: float = 0.36, color: str = "") -> tuple[dict, dict]:
    """(the stage overlay plan, the footage's move {"scale", "x", "y"} in pixels) of a speaker layout."""
    from fractions import Fraction
    palette = look.palette
    accent = color or palette["accent"]
    w, h = float(width), float(height)
    unit = min(w, h)
    tall = h >= w
    move = min(LAYOUT_MOVE_MS, max(1, duration // 3))
    fade = _fade(min(200, move), duration - min(200, move), duration, ease_out="Ease In")
    face = (face_x * w, face_y * h)
    anchor = (w / 2, h / 2)
    layers: list[dict] = []
    if layout == "speaker_circle":
        d = 0.42 * unit
        centre = (w / 2, 0.27 * h) if tall else (0.27 * w, h / 2)
        scale = d / (0.55 * unit)
        hole = _cubic_circle(centre[0], centre[1], d / 2, reverse=True)
        window = (centre[0] - d / 2, centre[1] - d / 2, d, d)
        free = (0.07 * w, centre[1] + d / 2 + 0.05 * h, 0.86 * w, h - centre[1] - d / 2 - 0.1 * h) if tall else \
            (centre[0] + d / 2 + 0.05 * w, 0.1 * h, w - centre[0] - d / 2 - 0.1 * w, 0.8 * h)
    elif layout == "speaker_side":
        card_w, card_h = (0.48 * w, 0.56 * h) if tall else (0.42 * w, 0.8 * h)
        card_x, card_y = 0.04 * w, (h - card_h) / 2
        scale = max(0.62 if tall else 0.7, 1.02 * card_w / w, 1.02 * card_h / h)
        centre = (card_x + card_w / 2, card_y + 0.42 * card_h)
        hole = _rounded_hole(card_x, card_y, card_w, card_h, 0.04 * unit)
        window = (card_x, card_y, card_w, card_h)
        free = (card_x + card_w + 0.04 * w, card_y, w - card_x - card_w - 0.08 * w, card_h)
    elif layout == "speaker_bottom":
        scale = 1.0
        drop = max(0.0, (0.72 * h) - face[1])
        drop = min(drop, 0.5 * h)
        centre = (face[0], face[1] + drop)
        hole = None
        free = (0.07 * w, 0.06 * h, 0.86 * w, max(0.1 * h, drop - 0.1 * h))
    else:
        raise PresetError(f"Choose a speaker layout: {', '.join(LAYOUTS)}.")
    if layout == "speaker_bottom":
        dx, dy = 0.0, round(drop, 2)
        panel_h = drop + 2.0
        layers.append({**_rect(w, panel_h, 0, _stage_fill(look, w, panel_h)), "id": "panel",
                       "anchor": [round(w / 2, 2), round(panel_h, 2)], "start_ms": 0, "duration_ms": duration,
                       "transform": {"x": round(w / 2, 2), "y": _keys([(0, 0.0, "Move"), (move, panel_h, "hold"),
                                                                       (duration - move, panel_h, "Move"),
                                                                       (duration, 0.0, "linear")])}})
        line_h = max(3.0, 0.006 * unit)
        layers.append({**_rect(w, line_h, 0, accent), "id": "edge", "anchor": [round(w / 2, 2), round(line_h, 2)],
                       "start_ms": 0, "duration_ms": duration,
                       "transform": {"x": round(w / 2, 2), "y": _keys([(0, 0.0, "Move"), (move, panel_h, "hold"),
                                                                       (duration - move, panel_h, "Move"),
                                                                       (duration, 0.0, "linear")])}})
    else:
        dx = centre[0] - anchor[0] - scale * (face[0] - anchor[0])
        dy = centre[1] - anchor[1] - scale * (face[1] - anchor[1])
        # The moved footage always covers the window (no black edge in the hole): its edges are kept outside it.
        low_x, low_y = anchor[0] - scale * anchor[0], anchor[1] - scale * anchor[1]
        dx = min(max(dx, window[0] + window[2] - low_x - scale * w), window[0] - low_x)
        dy = min(max(dy, window[1] + window[3] - low_y - scale * h), window[1] - low_y)
        dx, dy = round(dx, 2), round(dy, 2)
        frame = _round_points([["M", 0, 0], ["L", w, 0], ["L", w, h], ["L", 0, h], ["Z"]]) + _round_points(hole)
        layers.append({"id": "stage", "kind": "shape", "shape": "path", "path": frame, "fill": _stage_fill(look, w, h),
                       "start_ms": 0, "duration_ms": duration, "transform": {"opacity": fade}})
        layers.append({"id": "grid", "kind": "shape", "shape": "path", "fill": None,
                       "path": _grid_path(free, 6), "start_ms": 0, "duration_ms": duration,
                       "stroke": {"color": _alpha(palette["line"], 0.12), "width": round(max(1.5, 0.0018 * unit), 1),
                                  "cap": "butt"},
                       "transform": {"opacity": fade, "draw": _keys([(0, 0.0, "hold"), (move, 0.0, "Move"),
                                                                     (move + 300, 1.0, "hold")])}})
        if layout == "speaker_circle":
            ring_d = d + 0.03 * unit
            ring = _ellipse(ring_d, ring_d, None, stroke={"color": accent, "width": round(max(2.0, 0.008 * unit), 1)})
            layers.append({**ring, "id": "ring", "start_ms": 0, "duration_ms": duration,
                           "transform": {"x": round(centre[0], 2), "y": round(centre[1], 2), "rotation": -90,
                                         "opacity": fade, "draw": _keys([(0, 0.0, "hold"), (move, 0.0, "Ease Out"),
                                                                         (move + 400, 1.0, "hold")])}})
        else:
            edge =_rect(card_w, card_h, 0.04 * unit, None, stroke={"color": accent,
                                                                     "width": round(max(2.0, 0.006 * unit), 1)})
            layers.append({**edge, "id": "card-edge", "anchor": [0, 0], "start_ms": 0, "duration_ms": duration,
                           "transform": {"x": round(card_x, 2), "y": round(card_y, 2), "opacity": fade,
                                         "draw": _keys([(0, 0.0, "hold"), (move, 0.0, "Ease Out"),
                                                        (move + 400, 1.0, "hold")])}})
    _layout_words(layers, look, free, duration, move, text=text, title=title, items=list(items or []),
                  accent=accent, unit=unit)
    rate = Fraction(fps).limit_denominator(1001)
    plan = {"width": int(width), "height": int(height), "fps": [rate.numerator, rate.denominator],
            "duration_ms": int(duration), "layers": layers}
    return plan, {"scale": round(scale, 4), "x": dx, "y": dy}


def _layout_words(layers: list, look, free, duration: int, move: int, *, text: str, title: str, items: list,
                  accent: str, unit: float) -> None:
    """The headline, the small line above it and up to five pills in the free part of a layout."""
    palette = look.palette
    x, y, w, h = free
    begin = move + 80
    life = duration - begin
    if life <= ENTER_MS + EXIT_MS:
        return
    cursor = y + 0.02 * unit
    rtl = _urdu(" ".join([text, title, *items]))
    align_x = x + w if rtl else x
    if title:
        kicker, kw, kh = _words(look, "kicker", title, 0.042 * unit, _readable(look, accent, palette["stage"]),
                                bold=True, fit=w)
        layers.append(_timed({**kicker, "id": "kicker", "anchor": [round(kw if rtl else 0, 2), 0]}, begin, life,
                             {"x": round(align_x, 2), "y": round(cursor, 2),
                              "opacity": _fade(160, life - EXIT_MS, life)}))
        cursor += kh + 0.02 * unit
    if text:
        size = look.type["headline"].size * unit * (0.62 if w < 0.6 * unit else 0.8)
        words, tw, th = _words(look, "headline", text, size, palette["text"], max_width=w,
                               align="right" if rtl else "left")
        if th > 0.6 * h:
            words, tw, th = _words(look, "headline", text, size * 0.6 * h / th, palette["text"], max_width=w,
                                   align="right" if rtl else "left")
        layers.append(_timed({**words, "id": "headline", "anchor": [round(tw if rtl else 0, 2), 0]}, begin, life,
                             {"x": round(align_x, 2), "y": _keys([(0, cursor + 0.02 * unit, "Ease Out"),
                                                                  (ENTER_MS, cursor, "hold")]),
                              "opacity": _fade(180, life - EXIT_MS, life)}))
        cursor += th + 0.04 * unit
    pill_h = 0.065 * unit
    for index, label in enumerate(items[:MAX_ITEMS]):
        top = cursor + index * 1.3 * pill_h
        if top + pill_h > y + h + 0.05 * unit:
            break
        start = begin + 250 + index * 450
        if duration - start <= POP_MS + EXIT_MS:
            break
        words, tw, th = _words(look, "kicker", label, 0.44 * pill_h, palette["text"], bold=True, fit=w - pill_h)
        pw = tw + 0.84 * pill_h
        px = (align_x - pw / 2) if rtl else (align_x + pw / 2)
        motion = {"x": round(px, 2), "y": round(top + pill_h / 2, 2),
                  "scale": _keys([(0, 0.8, "Back Out"), (POP_MS, 1.0, "hold")]),
                  "opacity": _fade(120, duration - start - EXIT_MS, duration - start)}
        layers.append(_timed(_part(_rect(pw, pill_h, pill_h / 2, accent if index == 0 else _alpha(
            palette["navy"], 0.9)), f"item{index + 1}-pill", -pw / 2, -pill_h / 2), start, duration - start, motion))
        layers.append(_timed(_part(words, f"item{index + 1}-words", -tw / 2, -th / 2), start, duration - start,
                             motion))


def speaker_layout(self, clip_id: str, layout: str = "speaker_circle", start_ms: int = 0, duration_ms: int = 3000,
                   text: str = "", title: str = "", items: list | None = None, face_x: float = 0.5,
                   face_y: float = 0.36, look: str = "", color: str = "") -> dict:
    """layout.speaker: the footage clip ``clip_id`` makes room for words from ``start_ms`` for ``duration_ms``
    (timeline ms; inside the clip): a Transform with keyframes on the clip (it moves there in 400 ms and back at
    the end) and a stage overlay with the words (text, title, items) on a "Speaker layout" track right above it.
    ``face_x`` / ``face_y``: where the face is in the frame (shares; the video map's face box). ONE undo. Never
    over a protected part (recitation, quotations)."""
    import motion_look
    import overlay_renderer
    from broll import protected_spans
    from effects import Graphic, new_effect
    from motion_overlay import MotionOverlayError, MIN_DURATION_MS, MAX_DURATION_MS, MAX_TEXT
    from project import Clip, Source, Track, new_id
    if layout not in LAYOUTS:
        raise MotionOverlayError(f"Choose a speaker layout: {', '.join(LAYOUTS)}.")
    for value, name, low, high in ((start_ms, "start_ms", 0, 7 * 24 * 3600 * 1000),
                                   (duration_ms, "duration_ms", max(MIN_DURATION_MS, 1000), MAX_DURATION_MS)):
        if type(value) is not int or not low <= value <= high:
            raise MotionOverlayError(f"{name} must be whole milliseconds from {low} to {high}.")
    for value, name in ((face_x, "face_x"), (face_y, "face_y")):
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise MotionOverlayError(f"{name} is where the face is, a share of the frame from 0 to 1.")
    words, heading = str(text or "").strip(), str(title or "").strip()
    labels = _clean_items(items)
    if len(words) > MAX_TEXT or len(heading) > MAX_TITLE:
        raise MotionOverlayError(f"Keep the words short (text at most {MAX_TEXT} letters, title {MAX_TITLE}).")
    for value, where in ((words, "The text"), (heading, "The title"), *((label, "An item") for label in labels)):
        _check_words(value, where)
    if color and not (isinstance(color, str) and len(color) == 7 and color.startswith("#")
                      and all(ch in "0123456789abcdefABCDEF" for ch in color[1:])):
        raise MotionOverlayError("color is #RRGGBB, or empty for the look's colour.")
    try:
        chosen = motion_look.look(look or motion_look.DEFAULT_LOOK)
    except ValueError as error:
        raise MotionOverlayError(str(error)) from None
    end = start_ms + duration_ms
    sequence = self.project
    clip = sequence.clip(clip_id)
    source = sequence.source(clip.source_id)
    if sequence.track(clip.track_id).kind != "Video" or source.media_type not in ("Video", "Image"):
        raise MotionOverlayError("Choose the speaker's video clip (a picture or video on a video track).")
    if not (clip.start_ms <= start_ms and end <= clip.end_ms):
        raise MotionOverlayError(f"The layout must lie inside the clip ({clip.start_ms / 1000:g} to "
                                 f"{clip.end_ms / 1000:g} s on the timeline).")
    if sequence.width % 2 or sequence.height % 2:
        raise MotionOverlayError("Speaker layouts need a sequence with an even width and height.")

    def refuse_protected(project) -> None:
        for first, last in protected_spans(project):
            if first < end and start_ms < last:
                raise MotionOverlayError("The speaker layout would move a protected part (recitation or a "
                                         f"quotation, {first / 1000:g} to {last / 1000:g} s on the timeline); it is "
                                         "never touched. Choose another time.")

    refuse_protected(sequence)
    try:
        plan, moved = layout_plan(layout, sequence.width, sequence.height, sequence.frame_rate, duration_ms, chosen,
                                  text=words, title=heading, items=labels, face_x=float(face_x),
                                  face_y=float(face_y), color=color.lower())
        overlay_renderer.validate_plan(plan)
    except (PresetError, overlay_renderer.OverlayPlanError) as error:
        raise MotionOverlayError(f"The speaker layout could not be made: {error}") from None
    name = f"Speaker layout: {layout}" + (f" - {words}" if words else "")

    def change(project) -> dict:
        refuse_protected(project)
        target = project.clip(clip_id)
        self._unlocked(project, target.track_id, target)
        offset = start_ms - target.start_ms + int(getattr(target, "effect_offset_ms", 0) or 0)
        effect = new_effect("transform")
        effect.keyframes = {"scale": _move_keys(offset, offset + duration_ms, 1.0, moved["scale"]),
                            "x": _move_keys(offset, offset + duration_ms, 0.0, moved["x"]),
                            "y": _move_keys(offset, offset + duration_ms, 0.0, moved["y"])}
        target.effects.append(effect)
        below = project.tracks.index(project.track(target.track_id))
        track = next((item for item in project.tracks[below + 1:below + 2] if item.kind == "Video"
                      and item.name.startswith(LAYOUT_TRACK) and not item.locked and not any(
                          other.track_id == item.id and other.start_ms < end and other.end_ms > start_ms
                          for other in project.clips)), None)
        if track is None:
            taken = {item.name for item in project.tracks}
            number, label = 1, LAYOUT_TRACK
            while label in taken:
                number += 1
                label = f"{LAYOUT_TRACK} {number}"
            track = Track(new_id(), label, "Video")
            project.tracks.insert(below + 1, track)
        graphic = Graphic(kind="motion_overlay", text="", x=0, y=0, width=project.width, height=project.height,
                          overlay=json.loads(json.dumps(plan)))
        stage = Source(new_id(), "", name[:120], "Graphic", duration_ms, True, False, project.width,
                       project.height, graphic=graphic)
        project.sources.append(stage)
        placed = Clip(new_id(), stage.id, track.id, start_ms, 0, duration_ms)
        placed.label = name[:80]
        project.clips.append(placed)
        return {"clip_id": placed.id, "track_id": track.id, "source_id": stage.id, "effect_id": effect.id}

    result = self._change(change)
    return {**result, "layout": layout, "look": chosen.key, "layers": len(plan["layers"]), "move": moved,
            "seconds": round(duration_ms / 1000, 3)}


def _clean_items(items, limit: int = MAX_ITEMS) -> list[str]:
    from motion_overlay import MotionOverlayError
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > limit or not all(isinstance(item, str) for item in items):
        raise MotionOverlayError(f"items is a list of at most {limit} short texts.")
    cleaned = [item.strip() for item in items if item.strip()]
    if any(len(item) > MAX_ITEM_TEXT for item in cleaned):
        raise MotionOverlayError(f"Keep each item short (at most {MAX_ITEM_TEXT} letters).")
    return cleaned


METHODS = {"speaker_layout": speaker_layout}


def attach(editor_class) -> None:
    """Give the Editor layout.speaker."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["LAYOUTS", "MODES", "PRESETS", "PresetError", "attach", "build_layers", "layout_plan", "picture_for",
           "speaker_layout"]


# ============================================================================= UI animations (OWNER_REQUESTS 114)
# The owner's own words about his training videos' "UI animations" (16 Nov 2026): "we set out to combine After
# Effects and Premiere; they must be achievable". Ready presets of graphic.insert_motion_overlay, drawn by ThorVG,
# in the look's colours and fonts, Urdu right to left, in 200-400 ms and out 150-300 ms, never over a protected
# part. Three take arguments the older presets do not: ``asset_ids`` (icon_row, orbit_icons: a few icons of the
# motion asset library), ``value`` (progress_line, timer_ring, number_ring: a share 0-1; step_counter: the current
# step) and ``blur`` (falling_assets: 0 sharp to 1 soft).
UI_PRESETS = {
    "object_sticker": "A 3D-looking object picture (asset_id: an 'object' of motion.assets_search, such as "
                      "fluent-3d:hot-beverage) on a round or rounded-square shape with a soft gradient; 1-3 short "
                      "labels (items, or text) pop in as pills beside it; the object floats gently.",
    "progress_line": "A bar that fills to value (0-1) with its label (title or text) and the percent counting up, "
                     "in a dark pill (mode bar); mode thin: a thin line across the frame that fills over the "
                     "whole time.",
    "timer_ring": "A ring that fills over the time (or to value); text in the middle (mode countdown: the seconds "
                  "count down); title under it.",
    "step_counter": "Numbered steps on a line ('1 - 2 - 3') that light up in turn (mode turn); mode current: steps "
                    "before value are lit and step value lights now; items: the step names, shown above the line.",
    "number_ring": "A big number (text, such as 300 or 70%) slams in inside a ring that draws on to value; mode "
                   "count: the number counts up from 0; title: a small line above.",
    "icon_row": "3-6 icons (asset_ids) pop in one after another on small tiles in a row (mode grid: a grid); the "
                "earlier ones dim when the next comes; items: a short label under each.",
    "orbit_icons": "A ring with round icon badges (asset_ids; none: coloured dots) turning slowly round a circle; "
                   "text above, title below. Its x / y / size are the circle's middle and width, the same as "
                   "layout.speaker speaker_circle's (0.5 / 0.27 / 0.42 on a tall frame), so they line up; mode "
                   "ring also draws the circle's own ring.",
    "echo_stack": "One short phrase (text) repeated in a stack: the middle copy sharp, the copies above and below "
                  "fading out (mode blur: and blurred).",
    "text_sequence": "2-4 short phrases (items) one after another in one place, each replacing the last (mode "
                     "swap), or each added under the last while the earlier ones dim (mode stack).",
    "word_wall": "A growing list of 2-12 words (items) that appear one by one as they are said: mode list, "
                 "numbered (01., 02. ... shown first, each word fills its slot) or pills (tilted pills).",
    "cross_out": "A cross drawn over a word or number at x / y (mode cross), a strike line through it (strike) or "
                 "a check mark (check); asset_id: a flat cross icon (svg or png) slams on instead; text: the word "
                 "(not drawn; Urdu draws from the right).",
    "name_tag_sticker": "A sticker name tag (text: the name, title: a short line under it), slightly tilted, with "
                        "a white border and a strip of tape; on its own or on a cut-out person. Also kept as the "
                        "'Name tag sticker' template of the library, to rename and reuse.",
    "falling_assets": "Falling paper (mode paper), petals (petals) or soft light (light) over the footage: a looping "
                      "asset video with transparency or on black (asset_id: another 'particles' video of the "
                      "library); blur 0-1 softens it. No money rain.",
}
UI_MODES = {"object_sticker": ("circle", "square"), "progress_line": ("bar", "thin"),
            "timer_ring": ("fill", "countdown"), "step_counter": ("turn", "current"), "number_ring": ("slam", "count"),
            "icon_row": ("row", "grid"), "orbit_icons": ("orbit", "ring"), "echo_stack": ("fade", "blur"),
            "text_sequence": ("swap", "stack"), "word_wall": ("list", "numbered", "pills"),
            "cross_out": ("cross", "strike", "check"), "name_tag_sticker": ("note", "dark"),
            "falling_assets": ("paper", "petals", "light")}
UI_ASSET_FORMATS = {"object_sticker": ("png",), "cross_out": ("svg", "png"), "falling_assets": ("mp4", "webm")}
UI_ICON_FORMATS = ("svg", "png")                 # asset_ids: icons for icon_row and orbit_icons
UI_ITEM_LIMITS = {"object_sticker": 3, "step_counter": 6, "icon_row": 6, "text_sequence": 4, "word_wall": 12}
UI_VALUES = {"progress_line": (0.0, 1.0), "timer_ring": (0.0, 1.0), "number_ring": (0.0, 1.0),
             "step_counter": (1.0, 6.0)}
UI_ICON_COUNTS = {"icon_row": (3, 6), "orbit_icons": (0, 6)}
FALLING_ASSETS = {"paper": "cutroom-fx:falling-paper", "petals": "cutroom-fx:falling-petals",
                  "light": "cutroom-fx:floating-light"}
NAME_TAG_TEMPLATE = "Name tag sticker"
COUNT_STEPS = 14          # A number that counts up: this many shown values.
COUNT_MS = 900            # ... over this long.
ORBIT_MS = 16000          # One turn of the orbiting icons (slow: the eye can follow each icon).
FLOAT_MS = 1100           # Half a breath of a floating object.
PRESETS.update(UI_PRESETS)
MODES.update(UI_MODES)
ASSET_FORMATS.update(UI_ASSET_FORMATS)


def _mix(colour: str, other: str, share: float) -> str:
    """``colour`` moved ``share`` of the way to ``other`` (#rrggbb)."""
    first = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    second = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a + (b - a) * share):02x}" for a, b in zip(first, second))


def _pop(cx: float, cy, life: int, *, low: float = 0.7, enter: int = ENTER_MS, ease: str = "Back Out",
         fade_in: int = 150, out_scale: float = 0.94) -> dict:
    """A group at (cx, cy) that scales up from ``low`` with an overshoot, holds, and pulls back as it fades out."""
    leave = max(enter + 2, life - EXIT_MS)
    return {"x": round(cx, 2), "y": cy if isinstance(cy, list) else round(cy, 2),
            "scale": _keys([(0, low, ease), (enter, 1.0, "hold"), (leave, 1.0, "Exit"), (life, out_scale, "linear")]),
            "opacity": _fade(min(fade_in, enter), leave, life)}


def _ring_layer(diameter: float, colour, width: float, *, reverse: bool = False) -> dict:
    """A ring as a path that starts at its right (turned -90 it starts at the top), clockwise on the screen;
    ``reverse``: anticlockwise (Urdu reads right to left)."""
    r = diameter / 2
    return {"kind": "shape", "shape": "path", "path": _round_points(_cubic_circle(r, r, r, reverse=reverse)),
            "fill": None, "stroke": {"color": colour, "width": round(max(1.0, width), 1), "cap": "round"}}


def _glass_disc(d: float, look, unit: float) -> dict:
    """A dark glass disc: the look's navy, see-through, a thin light border and a soft shadow (training batch 1)."""
    palette = look.palette
    return _ellipse(d, d, {"type": "radial", "cx": round(d / 2, 2), "cy": round(0.3 * d, 2), "r": round(0.75 * d, 2),
                           "stops": [[0, _alpha(palette["navy_soft"], 0.72)], [1, _alpha(palette["navy"], 0.82)]]},
                    stroke={"color": _alpha(palette["line"], 0.16), "width": round(max(1.0, 0.004 * d), 1)},
                    glow=_shadow(unit, look, 0.45))


def _ring_glow(colour: str, d: float) -> dict:
    """The soft glow of a thin ring or bar in the accent colour."""
    return {"color": colour[:7], "radius": round(max(1.0, 0.035 * d), 1), "strength": 0.75}


_NUMBER = None


def _number_parts(text: str):
    """(prefix, value, suffix, decimals, separators) of the first number in ``text`` (western digits), else None."""
    import re
    global _NUMBER
    if _NUMBER is None:
        _NUMBER = re.compile(r"^(.*?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(.*)$", re.S)
    found = _NUMBER.match(str(text))
    if not found:
        return None
    whole, fraction = found.group(2), found.group(3) or ""
    value = float(whole.replace(",", "") + fraction)
    return found.group(1), value, found.group(4), max(0, len(fraction) - 1), "," in whole


def _count_texts(text: str, steps: int = COUNT_STEPS) -> list[str]:
    """The values a number counts through from 0 to the one in ``text`` (ease out), each written like it."""
    parts = _number_parts(text)
    if parts is None:
        return [text]
    prefix, value, suffix, decimals, commas = parts
    shown = []
    for index in range(0, steps + 1):
        share = 1 - (1 - index / steps) ** 3
        number = value * share
        words = f"{number:,.{decimals}f}" if commas else f"{number:.{decimals}f}"
        words = prefix + words + suffix
        if not shown or shown[-1] != words:
            shown.append(words)
    shown[-1] = text
    return shown


def _float_keys(base: float, amplitude: float, begin: int, end: int, *, first: float | None = None,
                ease: str = "Back Out") -> list[dict]:
    """A value that settles at ``base`` by ``begin`` (from ``first``) and then floats gently up and down."""
    points = [(0, base if first is None else first, ease), (begin, base, "ease_in_out")]
    t, up = begin, True
    while t + FLOAT_MS < end:
        t += FLOAT_MS
        points.append((t, base - amplitude if up else base + amplitude * 0.6, "ease_in_out"))
        up = not up
    points.append((end, points[-1][1], "hold"))
    return _keys(points)


def _glass_pill(look, label: str, h: float, accent: str, ident: str, *, fit: float,
                dot: bool = True) -> tuple[list[dict], float]:
    """A dark glass pill with ``label`` centred on the group's origin, a thin accent border and a glowing accent
    dot before the words (after them for Urdu): (its parts, its width)."""
    palette = look.palette
    words, tw, th = _words(look, "kicker", label, 0.42 * h, palette["text"], bold=True, fit=fit)
    side = 0.24 * h if dot else 0.0
    gap = 0.28 * h if dot else 0.0
    pad = 0.45 * h
    pw = tw + 2 * pad + side + gap
    rtl = _urdu(label)
    parts = [_part(_rect(pw, h, h / 2, _alpha(palette["navy"], 0.76), stroke={
        "color": _alpha(accent, 0.75), "width": round(max(1.0, 0.035 * h), 1)},
        glow={"color": palette["shadow"], "radius": round(max(1.0, 0.25 * h), 1), "strength": 0.5}),
        f"{ident}-pill", -pw / 2, -h / 2)]
    if dot:
        dot_x = (pw / 2 - pad - side) if rtl else (-pw / 2 + pad)
        parts.append(_part(_ellipse(side, side, accent, glow={"color": accent[:7], "radius": round(
            max(1.0, 0.25 * h), 1), "strength": 0.8}), f"{ident}-dot", dot_x, -side / 2))
    text_x = (-pw / 2 + pad) if rtl else (-pw / 2 + pad + side + gap)
    parts.append(_part(words, f"{ident}-words", text_x, -th / 2))
    return parts, pw


def _soft(colour: str) -> str:
    """A refined accent: a pure saturated primary (Clean Cards' #fb0000) is moved a little towards white and grey,
    so rings and fills do not look harsh next to the training videos; refined accents stay as they are."""
    import colorsys
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    _h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.88 or v < 0.85:
        return colour
    return _mix(_mix(colour, "#ffffff", 0.14), "#7f7f7f", 0.16)


# ----------------------------------------------------------------------------- 1. object_sticker
def _object_sticker(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width, height = context["width"], context["height"]
    labels = items or ([text] if text else [])
    d = (context["size"] or 0.5) * unit
    cx, cy = _place(context, 0.5, 0.68)
    accent = context["accent"]
    light, deep = _mix(palette["cream"], accent, 0.12), _mix(palette["cream"], accent, 0.34)
    fill = {"type": "radial", "cx": round(d * 0.42, 2), "cy": round(d * 0.36, 2), "r": round(d * 0.7, 2),
            "stops": [[0, light], [1, deep]]}
    if context["mode"] == "square":
        ground = _rect(d, d, 0.22 * d, fill, glow=_shadow(unit, look, 0.45))
    else:
        ground = _ellipse(d, d, fill, glow=_shadow(unit, look, 0.45))
    layers = [_timed({**ground, "id": "ground"}, 0, duration, _pop(cx, cy, duration, low=0.6))]
    rim = (_rect(0.9 * d, 0.9 * d, 0.2 * d, None, stroke={"color": _alpha("#ffffff", 0.35), "width": round(
        max(1.0, 0.006 * d), 1)}) if context["mode"] == "square" else _ellipse(0.9 * d, 0.9 * d, None, stroke={
            "color": _alpha("#ffffff", 0.35), "width": round(max(1.0, 0.006 * d), 1)}))
    layers.append(_timed({**rim, "id": "rim"}, 0, duration, _pop(cx, cy, duration, low=0.6)))
    begin = 140
    life = duration - begin
    side = 0.66 * d
    shadow_y = cy + 0.3 * d
    layers.append(_timed({**_ellipse(0.42 * d, 0.07 * d, _alpha(palette["shadow"], 0.28)), "id": "contact"},
                         begin, life, {"x": round(cx, 2), "y": round(shadow_y, 2),
                                       "scale": _float_keys(1.0, -0.06, 300, life, first=0.5),
                                       "opacity": _fade(200, life - EXIT_MS, life)}))
    rtl = _urdu(" ".join(labels))
    spots = [(0.36, -0.3), (0.3, 0.08), (-0.38, 0.32)]  # Each pill's inner end over the shape's edge.
    pill_h = max(0.042 * unit, 0.1 * d)
    pills = []
    for index, label in enumerate(labels[:3]):
        parts, pw = _glass_pill(look, label, pill_h, accent, f"label{index + 1}", fit=0.6 * width)
        dx, dy = spots[index]
        dx = -dx if rtl else dx
        px = cx + dx * d + (pw / 2 if dx > 0 else -pw / 2)
        px = min(max(px, pw / 2 + 0.03 * width), width - pw / 2 - 0.03 * width)
        py = min(max(cy + dy * d, pill_h), height - pill_h)
        start = begin + 260 + index * 300
        plife = duration - start
        if plife <= POP_MS + EXIT_MS:
            break
        slide = (0.04 * unit) * (1 if dx > 0 else -1)
        motion = {"x": _keys([(0, px - slide, "Back Out"), (POP_MS + 100, px, "hold")]), "y": round(py, 2),
                  "scale": _keys([(0, 0.6, "Back Out"), (POP_MS + 100, 1.0, "hold")]),
                  "opacity": _fade(120, plife - EXIT_MS, plife)}
        pills.append([_timed(part, start, plife, motion) for part in parts])
    obj = None
    if context["asset"] is not None:
        obj = _icon(context, "object", side, palette["text"])
    if obj is None:
        raise PresetError("The object_sticker preset needs its object: asset_id is an 'object' picture of "
                          "motion.assets_search (for example fluent-3d:hot-beverage).")
    motion = {"x": round(cx, 2), "y": _float_keys(cy - 0.04 * d, 0.025 * d, 320, life, first=cy + 0.08 * d),
              "scale": _keys([(0, 0.4, "Back Out"), (320, 1.0, "hold"), (life - EXIT_MS, 1.0, "Exit"),
                              (life, 0.9, "linear")]),
              "rotation": _float_keys(0.0, 2.0, 320, life, first=-8.0),
              "opacity": _fade(120, life - EXIT_MS, life)}
    behind = pills[1:2]  # The second label sits behind the object, the others in front of it.
    for group in behind:
        layers += group
    layers.append(_timed({**obj, "id": "object"}, begin, life, motion))
    for group in pills[:1] + pills[2:]:
        layers += group
    return layers


# ----------------------------------------------------------------------------- 2. progress_line, timer_ring, steps
MIN_TEXT_PX = 30  # The smallest words of a piece, in px at 1080 (the rule 'Text at least 28 px at 1080p').


def _progress_line(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    label = title or text
    rtl = _urdu(label)
    accent = context["accent"]
    if context["mode"] == "thin":
        share = context["value"] if context["value"] >= 0 else 1.0
        lw = min((context["size"] or 0.86) * unit, 0.94 * width)
        cx, cy = _place(context, 0.5, 0.06)
        thick = max(4.0, 0.008 * unit)
        start_x, end_x = (lw, 0.0) if rtl else (0.0, lw)
        track = {"kind": "shape", "shape": "path", "path": [["M", 0, 0], ["L", round(lw, 2), 0]], "fill": None,
                 "stroke": {"color": _alpha(palette["line"], 0.25), "width": round(thick, 1), "cap": "round"}}
        bar = {**track, "path": [["M", round(start_x, 2), 0], ["L", round(end_x, 2), 0]],
               "stroke": {"color": accent, "width": round(thick, 1), "cap": "round"}}
        fade = _fade(150, duration - EXIT_MS, duration)
        layers = [_timed({**track, "id": "track", "anchor": [round(lw / 2, 2), 0]}, 0, duration,
                         {"x": round(cx, 2), "y": round(cy, 2), "opacity": fade})]
        layers.append(_timed({**bar, "id": "fill", "anchor": [round(lw / 2, 2), 0]}, 0, duration,
                             {"x": round(cx, 2), "y": round(cy, 2), "opacity": fade,
                              "draw": _keys([(0, 0.0, "linear"), (max(1, duration - EXIT_MS), share, "hold")])}))
        if label:
            words, tw, th = _words(look, "kicker", label, 0.032 * unit, palette["text"], bold=True, fit=lw)
            words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.012 * unit), 1), "strength": 0.8}
            lx = cx + lw / 2 - tw / 2 if rtl else cx - lw / 2 + tw / 2
            layers.append(_timed({**words, "id": "label"}, 0, duration,
                                 {"x": round(lx, 2), "y": round(cy + thick + 0.012 * unit + th / 2, 2),
                                  "opacity": fade}))
        return layers
    share = context["value"] if context["value"] >= 0 else 0.8
    pw = min((context["size"] or 0.62) * unit, 0.94 * width)
    # High enough for words of at least MIN_TEXT_PX at 1080 (its words are 0.3 of it): at 0.11 of a 670 px panel the
    # "0%" was 16 px high and the check refused the piece (proof run 7, 4 Dec 2026).
    ph = max(0.11 * pw, MIN_TEXT_PX * unit / 1080 / 0.3)
    cx, cy = _place(context, 0.5, 0.1)
    pad = 0.45 * ph
    layers = [_timed(_part(_rect(pw, ph, ph / 2, _alpha(palette["navy"], 0.88), stroke={
        "color": _alpha(palette["line"], 0.2), "width": round(max(1.0, 0.02 * ph), 1)}, glow=_shadow(unit, look, 0.4)),
        "panel", -pw / 2, -ph / 2), 0, duration, _pop(cx, cy, duration, low=0.9, ease="Ease Out"))]
    left = -pw / 2 + pad
    right = pw / 2 - pad
    if label:
        words, tw, th = _words(look, "kicker", label, 0.3 * ph, _alpha(palette["text"], 0.9), bold=True,
                               fit=0.38 * pw)
        if words["font_size"] >= 0.3 * ph - 0.5:  # It fits beside the bar at its size.
            lx = (right - tw) if rtl else left
            layers.append(_timed(_part(words, "label", lx, -th / 2), 0, duration, _pop(cx, cy, duration, low=0.9,
                                                                                     ease="Ease Out")))
            if rtl:
                right -= tw + 0.6 * pad
            else:
                left += tw + 0.6 * pad
        else:  # A long label goes above the bar at a readable size, never shrunk under MIN_TEXT_PX (proof run 7).
            words, tw, th = _words(look, "kicker", label, 0.3 * ph, palette["text"], bold=True, fit=pw)
            words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.012 * unit), 1), "strength": 0.8}
            lx = (pw / 2 - tw) if rtl else -pw / 2
            layers.append(_timed(_part(words, "label", lx, -ph / 2 - 0.25 * ph - th), 0, duration,
                                 _pop(cx, cy, duration, low=0.9, ease="Ease Out")))
    counts = _count_texts(f"{round(share * 100)}%", 10)
    widest = max(_words(look, "kicker", value, 0.32 * ph, palette["text"], bold=True)[1] for value in counts)
    if rtl:
        left += widest + 0.6 * pad
    else:
        right -= widest + 0.6 * pad
    track_len = max(0.1 * pw, right - left)
    bar_h = 0.13 * ph
    start_x, end_x = (right, left) if rtl else (left, right)
    track = {"kind": "shape", "shape": "path", "path": _round_points([["M", start_x, 0], ["L", end_x, 0]]),
             "fill": None, "stroke": {"color": _alpha(palette["line"], 0.2), "width": round(bar_h, 1), "cap": "round"}}
    group = _pop(cx, cy, duration, low=0.9, ease="Ease Out")
    # A path's own units are its points: its origin goes to the group's origin.
    layers.append(_timed({**track, "id": "track", "anchor": [0, 0]}, 0, duration, group))
    fill_from, fill_to = 300, 300 + COUNT_MS
    layers.append(_timed({**track, "id": "fill", "anchor": [0, 0], "glow": _ring_glow(accent, 4 * ph),
                          "stroke": {"color": accent, "width": round(bar_h, 1), "cap": "round"}}, 0, duration,
                         {**group, "draw": _keys([(0, 0.0, "hold"), (fill_from, 0.0, "Ease Out"),
                                                  (fill_to, share, "hold")])}))
    number_x = (-pw / 2 + pad + widest / 2) if rtl else (pw / 2 - pad - widest / 2)
    _counting(layers, look, counts, 0.32 * ph, palette["text"], cx + number_x, cy, fill_from, fill_to, duration,
              ident="percent")
    return layers


def _counting(layers: list, look, counts: list[str], px: float, fill: str, cx: float, cy: float, begin: int,
              end: int, duration: int, *, ident: str, role: str = "kicker", bold: bool = True,
              glow: dict | None = None, max_width: float | None = None) -> None:
    """Text layers showing ``counts`` one after another from ``begin`` to ``end`` (the last stays to the end)."""
    count = len(counts)
    times = [0] + [begin + round((end - begin) * index / max(1, count - 1)) for index in range(1, count)]
    for index, value in enumerate(counts):
        start = times[index]
        stop = times[index + 1] if index + 1 < count else duration
        if stop <= start:
            continue
        words, _tw, _th = _words(look, role, value, px, fill, bold=bold, fit=max_width)
        if glow:
            words["glow"] = glow
        last = index + 1 == count
        life = stop - start
        if index == 0 and last:
            opacity = _fade(150, life - EXIT_MS, life)
        elif index == 0:
            opacity = _keys([(0, 0.0, "Ease Out"), (min(150, life), 1.0, "hold")])
        elif last:
            opacity = _keys([(0, 1.0, "hold"), (max(1, life - EXIT_MS), 1.0, "Exit"), (life, 0.0, "linear")])
        else:
            opacity = 1.0
        layers.append(_timed({**words, "id": f"{ident}{index + 1}"}, start, stop - start,
                             {"x": round(cx, 2), "y": round(cy, 2), "opacity": opacity}))


def _timer_ring(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    d = (context["size"] or 0.28) * unit
    cx, cy = _place(context, 0.5, 0.15)
    rtl = _urdu(" ".join([text, title]))
    stroke = 0.04 * d
    group = _pop(cx, cy, duration, low=0.85, ease="Ease Out")
    layers = [_timed({**_glass_disc(d, look, unit), "id": "disc"}, 0, duration, group)]
    layers.append(_timed({**_ring_layer(d - 3 * stroke, _alpha(palette["line"], 0.16), stroke), "id": "track"}, 0,
                         duration, group))
    share = context["value"] if context["value"] >= 0 else 1.0
    run_end = max(ENTER_MS + 1, duration - EXIT_MS)
    layers.append(_timed({**_ring_layer(d - 3 * stroke, context["accent"], stroke, reverse=rtl),
                          "glow": _ring_glow(context["accent"], d), "id": "progress"}, 0,
                         duration, {**group, "rotation": -90.0,
                                    "draw": _keys([(0, 0.0, "hold"), (ENTER_MS, 0.0, "linear"),
                                                   (run_end, share, "hold")])}))
    inner = 0.62 * d
    if context["mode"] == "countdown":
        seconds = max(1, math.ceil((run_end - ENTER_MS) / 1000))
        for index in range(seconds):
            start = ENTER_MS + index * 1000
            stop = min(duration, start + 1000) if index + 1 < seconds else duration
            if stop <= start:
                break
            words, _tw, _th = _words(look, "body", f"00:{seconds - index:02d}", 0.2 * d, palette["text"], bold=True,
                                     fit=inner)
            life = stop - start
            last = index + 1 == seconds
            layers.append(_timed({**words, "id": f"second{index + 1}"}, start, life, {
                "x": round(cx, 2), "y": _keys([(0, cy + 0.05 * d, "Ease Out"), (200, cy, "hold")]),
                "opacity": _fade(80, life - (EXIT_MS if last else 1), life)}))
    elif text:
        words, _tw, _th = _words(look, "body", text, 0.22 * d, palette["text"], bold=True, fit=inner)
        layers.append(_timed({**words, "id": "words"}, 120, duration - 120,
                             _pop(cx, cy, duration - 120, low=0.8, ease="Ease Out")))
    if title:
        words, _tw, th = _words(look, "kicker", title, 0.1 * d, palette["text"], bold=True, fit=0.9 * context["width"])
        words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.012 * unit), 1), "strength": 0.8}
        layers.append(_timed({**words, "id": "title"}, 200, duration - 200,
                             {"x": round(cx, 2), "y": round(cy + d / 2 + 0.03 * unit + th / 2, 2),
                              "opacity": _fade(160, duration - 200 - EXIT_MS, duration - 200)}))
    return layers


def _step_counter(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    count = len(items) if items else 3
    lw = min((context["size"] or 0.6) * unit, 0.9 * width)
    cx, cy = _place(context, 0.5, 0.6)
    rtl = _urdu(" ".join(items))
    node = 0.068 * unit
    xs = [cx - lw / 2 + lw * index / (count - 1) for index in range(count)]
    if rtl:
        xs.reverse()
    fade = _fade(150, duration - EXIT_MS, duration)
    first, last = (lw / 2, -lw / 2) if rtl else (-lw / 2, lw / 2)
    line = {"kind": "shape", "shape": "path", "path": _round_points([["M", first, 0], ["L", last, 0]]), "fill": None,
            "stroke": {"color": _alpha(palette["line"], 0.55), "width": round(max(2.0, 0.0035 * unit), 1),
                       "cap": "round"}}
    layers = [_timed({**line, "id": "line", "anchor": [0, 0]}, 0, duration,
                     {"x": round(cx, 2), "y": round(cy, 2), "opacity": fade,
                      "draw": _keys([(0, 0.0, "Ease Out"), (ENTER_MS, 1.0, "hold")])})]
    if context["mode"] == "current":
        current = int(min(count, max(1, round(context["value"]) if context["value"] >= 1 else 1)))
        lit_at = [0 if index + 1 < current else ENTER_MS + 150 if index + 1 == current else None
                  for index in range(count)]
    else:
        room = duration - ENTER_MS - EXIT_MS - 500
        step = max(300, min(1500, room // max(1, count - 1))) if count > 1 else 0
        lit_at = [ENTER_MS + index * step for index in range(count)]
        lit_at = [at if at < duration - EXIT_MS - 100 else None for at in lit_at]
    import motion_look
    for index, x in enumerate(xs):
        number = str(index + 1)
        start = 80 * index
        life = duration - start
        base = {"x": round(x, 2), "y": round(cy, 2), "scale": _keys([(0, 0.4, "Back Out"), (POP_MS + 80, 1.0, "hold")]),
                "opacity": _fade(100, life - EXIT_MS, life)}
        layers.append(_timed({**_ellipse(node, node, _alpha(palette["navy"], 0.75), stroke={
            "color": _alpha(palette["line"], 0.75), "width": round(max(1.5, 0.05 * node), 1)}),
            "id": f"step{number}-node"}, start, life, base))
        digit, _w, _h = _words(look, "kicker", number, 0.44 * node, palette["text"], bold=True)
        layers.append(_timed({**digit, "id": f"step{number}-number"}, start, life, base))
        at = lit_at[index]
        if at is None:
            continue
        on_life = duration - at
        lit = {"x": round(x, 2), "y": round(cy, 2),
               "scale": _keys([(0, 1.35, "Back Out"), (POP_MS + 100, 1.0, "hold")]),
               "opacity": _fade(80, on_life - EXIT_MS, on_life)}
        layers.append(_timed({**_ellipse(node, node, palette["text"], glow={
            "color": palette["text"], "radius": round(max(1.0, 0.22 * node), 1), "strength": 0.45}),
            "id": f"step{number}-lit"}, at, on_life, lit))
        dark, _w, _h = _words(look, "kicker", number, 0.44 * node, motion_look.on(look, palette["text"]), bold=True)
        layers.append(_timed({**dark, "id": f"step{number}-lit-number"}, at, on_life, lit))
        if items:
            following = [later for later in lit_at[index + 1:] if later is not None]
            stop = following[0] if following else duration
            words, _tw, th = _words(look, "kicker", items[index], 0.036 * unit, palette["text"], bold=True,
                                    fit=0.9 * width)
            words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.012 * unit), 1), "strength": 0.85}
            span = stop - at
            if span > 2:
                layers.append(_timed({**words, "id": f"step{number}-label"}, at, span, {
                    "x": round(min(max(x, 0.3 * width), 0.7 * width), 2),
                    "y": _keys([(0, cy - node - th / 2 + 0.015 * unit, "Ease Out"), (200, cy - node - th / 2, "hold")]),
                    "opacity": _fade(120, span - (EXIT_MS if stop == duration else 120), span)}))
    return layers


# ----------------------------------------------------------------------------- 3. number_ring
def _number_ring(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    d = (context["size"] or 0.42) * unit
    cx, cy = _place(context, 0.5, 0.2)
    stroke = 0.028 * d
    group = _pop(cx, cy, duration, low=0.85, ease="Ease Out")
    layers = [_timed({**_glass_disc(d, look, unit), "id": "disc"}, 0, duration, group)]
    layers.append(_timed({**_ring_layer(d - 4 * stroke, _alpha(palette["line"], 0.14), stroke), "id": "track"}, 0,
                         duration, group))
    share = context["value"] if context["value"] >= 0 else 1.0
    draw_end = 150 + (COUNT_MS if context["mode"] == "count" else 650)
    layers.append(_timed({**_ring_layer(d - 4 * stroke, context["accent"], stroke),
                          "glow": _ring_glow(context["accent"], d), "id": "arc"}, 0, duration,
                         {**group, "rotation": -90.0, "draw": _keys([(0, 0.0, "hold"), (150, 0.0, "Ease Out"),
                                                                    (draw_end, share, "hold")])}))
    px, fit = 0.2 * d, 0.7 * d
    glow = {"color": palette["shadow"], "radius": round(max(1.0, 0.02 * d), 1), "strength": 0.6}
    number_y = cy + (0.05 * d if title else 0.0)
    if context["mode"] == "count" and _number_parts(text) is not None:
        _counting(layers, look, _count_texts(text), px, palette["text"], cx, number_y, 150, draw_end, duration,
                  ident="count", role="body", bold=True, glow=glow, max_width=fit)
    else:
        words, _tw, _th = _words(look, "body", text, px, palette["text"], bold=True, fit=fit)
        words["glow"] = glow
        life = duration - 100
        layers.append(_timed({**words, "id": "number"}, 100, life, {
            "x": round(cx, 2), "y": round(number_y, 2),
            "scale": _keys([(0, 1.9, "Back Out"), (240, 1.0, "hold"), (life - EXIT_MS, 1.0, "Exit"),
                            (life, 0.94, "linear")]),
            "opacity": _fade(70, life - EXIT_MS, life)}))
    if title:  # A small label inside the ring, over the number (the training videos' "Views 10,000").
        words, _tw, th = _words(look, "body", title, 0.075 * d, _alpha(palette["text"], 0.8), fit=0.6 * d)
        layers.append(_timed({**words, "id": "title"}, 60, duration - 60,
                             {"x": round(cx, 2), "y": _keys([(0, cy - 0.12 * d, "Ease Out"),
                                                             (300, cy - 0.15 * d, "hold")]),
                              "opacity": _fade(150, duration - 60 - EXIT_MS, duration - 60)}))
    return layers


# ----------------------------------------------------------------------------- 4. icon_row
def _icon_part(asset: dict, ident: str, side: float, colour: str) -> dict:
    from motion_overlay import _asset_layer
    layer = _asset_layer(ident, asset, side, colour)
    layer.pop("id", None)
    return layer


def _icon_row(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    icons = context["assets"]
    count = len(icons)
    if count < 1:
        raise PresetError("The icon_row preset needs 3-6 icons: asset_ids from motion.assets_search.")
    s = (context["size"] or 0.13) * unit
    gap = 0.24 * s
    columns = count if context["mode"] == "row" else (3 if count > 4 else 2 if count > 1 else 1)
    rows = math.ceil(count / columns)
    label_h = 0.0
    labels = list(items[:count])
    if labels:
        label_h = 0.42 * s
    total_w = columns * s + (columns - 1) * gap
    if total_w > 0.94 * width:
        s *= 0.94 * width / total_w
        gap = 0.24 * s
        total_w = columns * s + (columns - 1) * gap
    total_h = rows * (s + label_h) + (rows - 1) * gap
    cx, cy = _place(context, 0.5, 0.76)
    rtl = _urdu(" ".join(labels))
    room = duration - ENTER_MS - EXIT_MS - 300
    step = max(120, min(450, room // max(1, count))) if count > 1 else 0
    layers = []
    starts = [100 + index * step for index in range(count)]
    for index, asset in enumerate(icons):
        column, row = index % columns, index // columns
        if rtl:
            column = columns - 1 - column
        x = cx - total_w / 2 + column * (s + gap) + s / 2
        y = cy - total_h / 2 + row * (s + label_h + gap) + s / 2
        start = starts[index]
        life = duration - start
        if life <= POP_MS + EXIT_MS:
            break
        nxt = starts[index + 1] - start if index + 1 < count else None
        dim = 0.42
        if nxt is not None and nxt + 250 < life - EXIT_MS:
            opacity = _keys([(0, 0.0, "Ease Out"), (120, 1.0, "hold"), (nxt, 1.0, "Ease Out"), (nxt + 220, dim, "hold"),
                             (life - EXIT_MS, dim, "Exit"), (life, 0.0, "linear")])
        else:
            opacity = _fade(120, life - EXIT_MS, life)
        motion = {"x": round(x, 2), "y": round(y, 2), "scale": _keys([(0, 0.5, "Back Out"), (POP_MS + 100, 1.0,
                                                                                              "hold")]),
                  "opacity": opacity}
        name = f"icon{index + 1}"
        layers.append(_timed(_part(_rect(s, s, 0.22 * s, _alpha(palette["navy"], 0.85), stroke={
            "color": _alpha(palette["line"], 0.2), "width": round(max(1.0, 0.012 * s), 1)},
            glow=_shadow(unit, look, 0.35)), f"{name}-tile", -s / 2, -s / 2), start, life, motion))
        icon = _icon_part(asset, f"{name}-icon", 0.56 * s, palette["text"])
        iw, ih = icon["size"]
        layers.append(_timed(_part(icon, f"{name}-icon", -iw / 2, -ih / 2), start, life, motion))
        if labels and index < len(labels):
            words, tw, th = _words(look, "kicker", labels[index], 0.17 * s, palette["text"], bold=True,
                                   fit=s + gap * 0.9)
            words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.05 * s), 1), "strength": 0.8}
            layers.append(_timed(_part(words, f"{name}-label", -tw / 2, s / 2 + 0.08 * s), start, life, motion))
    return layers


# ----------------------------------------------------------------------------- 5. orbit_icons
def orbit_centre(width: int, height: int) -> tuple[float, float, float]:
    """(x share, y share, size share) of layout.speaker's speaker_circle: orbit_icons' own place."""
    return (0.5, 0.27, 0.42) if height >= width else (0.27, 0.5, 0.42 * height / min(width, height))


def _orbit_icons(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width, height = context["width"], context["height"]
    default_x, default_y, default_size = orbit_centre(int(width), int(height))
    d = (context["size"] or default_size) * unit
    cx, cy = _place(context, default_x, default_y)
    radius = 0.5 * d * 1.48
    badge = 0.115 * unit
    fade = _fade(200, duration - EXIT_MS, duration)
    orbit = _ring_layer(2 * radius, _alpha(palette["line"], 0.4), max(1.5, 0.003 * unit))
    layers = [_timed({**orbit, "id": "orbit"}, 0, duration,
                     {"x": round(cx, 2), "y": round(cy, 2), "rotation": -90.0, "opacity": fade,
                      "draw": _keys([(0, 0.0, "Ease Out"), (450, 1.0, "hold")])})]
    if context["mode"] == "ring":
        ring = {**_ring_layer(d + 0.03 * unit, context["accent"], max(2.0, 0.005 * unit)),
                "glow": _ring_glow(context["accent"], d)}
        layers.append(_timed({**ring, "id": "ring"}, 0, duration,
                             {"x": round(cx, 2), "y": round(cy, 2), "rotation": -90.0, "opacity": fade,
                              "draw": _keys([(0, 0.0, "Ease Out"), (400, 1.0, "hold")])}))
    icons = context["assets"]
    count = len(icons) or 5
    tones = [palette["navy_soft"], context["accent"], palette["ring"], palette["pink"], palette["headline"],
             palette["muted"]]
    for index in range(count):
        start = 200 + index * 120
        life = duration - start
        if life <= POP_MS + EXIT_MS:
            break
        angle0 = -90.0 + 360.0 * index / count + 360.0 * start / ORBIT_MS
        xs, ys = [], []
        t = 0
        while True:
            angle = math.radians(angle0 + 360.0 * t / ORBIT_MS)
            xs.append((t, cx + radius * math.cos(angle), "linear"))
            ys.append((t, cy + radius * math.sin(angle), "linear"))
            if t >= life:
                break
            t = min(life, t + 100)
        motion = {"x": _keys(xs), "y": _keys(ys), "scale": _keys([(0, 0.2, "Back Out"), (300, 1.0, "hold"),
                                                                  (life - EXIT_MS, 1.0, "Exit"), (life, 0.8,
                                                                                                  "linear")]),
                  "opacity": _fade(100, life - EXIT_MS, life)}
        name = f"badge{index + 1}"
        if icons:
            layers.append(_timed(_part(_ellipse(badge, badge, palette["paper"], glow=_shadow(unit, look, 0.4)),
                                       f"{name}-disc", -badge / 2, -badge / 2), start, life, motion))
            icon = _icon_part(icons[index], f"{name}-icon", 0.54 * badge, context["accent"])
            iw, ih = icon["size"]
            layers.append(_timed(_part(icon, f"{name}-icon", -iw / 2, -ih / 2), start, life, motion))
        else:
            dot = 0.62 * badge
            layers.append(_timed(_part(_ellipse(dot, dot, tones[index % len(tones)], stroke={
                "color": palette["text"], "width": round(max(1.5, 0.06 * dot), 1)}, glow=_shadow(unit, look, 0.35)),
                f"{name}-dot", -dot / 2, -dot / 2), start, life, motion))
    import motion_look
    if text:
        h = 0.06 * unit
        words, tw, th = _words(look, "kicker", text, 0.5 * h, motion_look.on(look, context["accent"]), bold=True,
                               fit=0.86 * width)
        bw = tw + 0.8 * h
        top = max(h / 2 + 4, cy - radius - badge / 2 - 0.035 * unit - h / 2)
        box = _pop(cx, top, duration - 100, low=0.8)
        layers.append(_timed(_part(_rect(bw, h, 0.12 * h, context["accent"], glow=_shadow(unit, look, 0.4)),
                                   "heading-box", -bw / 2, -h / 2), 100, duration - 100, box))
        layers.append(_timed(_part(words, "heading", -tw / 2, -th / 2), 100, duration - 100, box))
    if title:
        words, _tw, th = _words(look, "kicker", title, 0.036 * unit, palette["text"], bold=True, fit=0.86 * width)
        words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.012 * unit), 1), "strength": 0.85}
        below = min(height - th / 2 - 4, cy + radius + badge / 2 + 0.03 * unit + th / 2)
        layers.append(_timed({**words, "id": "caption"}, 250, duration - 250,
                             {"x": round(cx, 2), "y": round(below, 2),
                              "opacity": _fade(160, duration - 250 - EXIT_MS, duration - 250)}))
    return layers


# ----------------------------------------------------------------------------- 6. text animations
def _echo_stack(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    px = (context["size"] or look.type["headline"].size * 0.62) * unit
    cx, cy = _place(context, 0.5, 0.66)
    main = context["color"] or palette["text"]
    words, tw, th = _words(look, "headline", text, px, main, fit=0.9 * width)
    copies = (-2, -1, 1, 2) if tw < 0.7 * width else (-1, 1)
    spacing = (1.05 if _urdu(text) else 0.86) * th  # Nastaliq's tall letters need a little more room.
    blur = context["mode"] == "blur"
    layers = []
    for offset in sorted(copies, key=abs, reverse=True):  # The far copies first: the sharp one is on top.
        target = {1: 0.42, 2: 0.16}[abs(offset)]
        start = 60 + 70 * abs(offset)
        life = duration - start
        copy = {**words, "fill": palette["text"], "id": f"echo{'+' if offset > 0 else '-'}{abs(offset)}"}
        copy.pop("glow", None)
        if "stroke" in copy:
            copy["stroke"] = {**copy["stroke"], "color": palette["text"]}
        if blur:
            copy["blur"] = round(max(1.0, 0.035 * px * abs(offset)), 1)
        layers.append(_timed(copy, start, life, {
            "x": round(cx, 2), "y": _keys([(0, cy, "Ease Out"), (300, cy + offset * spacing, "hold")]),
            "opacity": _keys([(0, 0.0, "Ease Out"), (220, target, "hold"), (life - EXIT_MS, target, "Exit"),
                              (life, 0.0, "linear")])}))
    sharp = {**words, "id": "phrase", "glow": {"color": palette["shadow"], "radius": round(max(1.0, 0.02 * unit), 1),
                                               "strength": 0.85}}
    layers.append(_timed(sharp, 0, duration, {
        "x": round(cx, 2), "y": round(cy, 2), "scale": _keys([(0, 1.3, "Back Out"), (220, 1.0, "hold"),
                                                            (duration - EXIT_MS, 1.0, "Exit"),
                                                            (duration, 0.94, "linear")]),
        "opacity": _fade(80, duration - EXIT_MS, duration)}))
    return layers


def _text_sequence(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    phrases = items or [text]
    px = (context["size"] or look.type["headline"].size * 0.6) * unit
    cx, cy = _place(context, 0.5, 0.66)
    count = len(phrases)
    slot = duration / count
    stack = context["mode"] == "stack"
    shaped = []
    for index, phrase in enumerate(phrases):
        last = index + 1 == count
        fill = (_readable(look, context["accent"], palette["shadow"]) if last and count > 1 else palette["text"])
        size = px * (0.62 if stack and index % 2 else 1.0)
        words, tw, th = _words(look, "headline", phrase, size, fill, fit=0.88 * width)
        words["glow"] = {"color": palette["shadow"], "radius": round(max(1.0, 0.02 * unit), 1), "strength": 0.85}
        shaped.append((words, tw, th))
    total_h = sum(th for _w, _tw, th in shaped) * 0.95
    top = cy - total_h / 2
    layers = []
    for index, (words, _tw, th) in enumerate(shaped):
        start = round(index * slot)
        last = index + 1 == count
        if stack:
            y = top + th / 2
            top += th * 0.95
            life = duration - start
            dim_at = round(slot)
            opacity = _keys([(0, 0.0, "Ease Out"), (180, 1.0, "hold"), *(
                [(dim_at, 1.0, "Ease Out"), (dim_at + 200, 0.45, "hold"), (life - EXIT_MS, 0.45, "Exit")]
                if not last and dim_at + 200 < life - EXIT_MS else [(life - EXIT_MS, 1.0, "Exit")]),
                (life, 0.0, "linear")])
            motion = {"x": round(cx, 2), "y": _keys([(0, y + 0.03 * unit, "Ease Out"), (250, y, "hold")]),
                      "scale": _keys([(0, 0.85, "Back Out"), (250, 1.0, "hold")]), "opacity": opacity}
        else:
            stop = duration if last else round((index + 1) * slot) + 120
            life = max(2, stop - start)
            rise = 0.025 * unit
            motion = {"x": round(cx, 2),
                      "y": _keys([(0, cy + rise, "Ease Out"), (ENTER_MS, cy, "hold"),
                                  (max(ENTER_MS + 1, life - (EXIT_MS if last else 150)), cy, "Exit"),
                                  (life, cy - (0 if last else rise), "linear")]),
                      "scale": _keys([(0, 0.82, "Back Out"), (ENTER_MS, 1.0, "hold")]),
                      "opacity": _fade(140, life - (EXIT_MS if last else 150), life)}
        layers.append(_timed({**words, "id": f"phrase{index + 1}"}, start, life, motion))
    return layers


def _word_wall(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    words_list = items or [part.strip() for part in text.replace("،", ",").split(",") if part.strip()]
    count = len(words_list)
    mode = context["mode"]
    px = (context["size"] or (0.055 if mode == "pills" else 0.042)) * unit
    rtl = _urdu(" ".join(words_list))
    columns = 2 if count > 6 and mode != "pills" else 1
    per_column = math.ceil(count / columns)
    line_h = (1.7 if mode == "pills" else 1.55) * px * (1.25 if rtl else 1.0)
    col_w = (0.86 * width) / columns
    cx, cy = _place(context, 0.5, 0.62)
    block_h = per_column * line_h
    top = cy - block_h / 2
    room = duration - ENTER_MS - EXIT_MS - 400
    step = max(150, min(900, room // max(1, count - 1))) if count > 1 else 0
    if count > 1 and ENTER_MS + step * (count - 1) > duration - EXIT_MS - 150:
        step = max(60, (duration - EXIT_MS - 150 - ENTER_MS) // (count - 1))
    glow = {"color": palette["shadow"], "radius": round(max(1.0, 0.012 * unit), 1), "strength": 0.9}
    layers = []
    for index, word in enumerate(words_list):
        column, row = index // per_column, index % per_column
        if rtl:
            column = columns - 1 - column
        left = cx - 0.43 * width + column * col_w
        right = left + col_w
        y = top + row * line_h + line_h / 2
        start = ENTER_MS // 2 + index * step
        life = duration - start
        if life <= 150 + EXIT_MS:
            break
        name = f"word{index + 1}"
        if mode == "pills":
            h = 1.35 * px
            parts, pw = _glass_pill(look, word, h, context["accent"], name, fit=0.8 * width)
            tilt = 3.0 if index % 2 else -3.0
            motion = {"x": round(cx, 2), "y": round(y, 2), "rotation": round(tilt, 1),
                      "scale": _keys([(0, 0.6, "Back Out"), (POP_MS + 100, 1.0, "hold")]),
                      "opacity": _fade(100, life - EXIT_MS, life)}
            layers += [_timed(part, start, life, motion) for part in parts]
            continue
        number_w = 0.0
        if mode == "numbered":
            label = f"{index + 1:02d}."
            number, number_w, nh = _words(look, "kicker", label, px, palette["text"], bold=True)
            number["glow"] = glow
            nx = right - number_w / 2 if rtl else left + number_w / 2
            layers.append(_timed({**number, "id": f"{name}-number"}, 0, duration,
                                 {"x": round(nx, 2), "y": round(y, 2), "opacity": _keys([
                                     (0, 0.0, "Ease Out"), (200, 0.85, "hold"), (duration - EXIT_MS, 0.85, "Exit"),
                                     (duration, 0.0, "linear")])}))
            number_w += 0.3 * px
        words, tw, th = _words(look, "kicker", word, px, palette["text"], bold=True,
                               fit=col_w - number_w - (0.8 if columns > 1 else 0.2) * px)  # A gap between columns.
        words["glow"] = glow
        x = right - number_w - tw / 2 if rtl else left + number_w + tw / 2
        slide = (-1 if rtl else 1) * 0.02 * unit
        layers.append(_timed({**words, "id": name}, start, life, {
            "x": _keys([(0, x - slide, "Ease Out"), (220, x, "hold")]), "y": round(y, 2),
            "opacity": _fade(160, life - EXIT_MS, life)}))
    return layers


# ----------------------------------------------------------------------------- 7. cross_out
def _cross_out(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    lw = (context["size"] or 0.32) * unit
    cx, cy = _place(context, 0.5, 0.5)
    rtl = _urdu(text)
    mode = context["mode"]
    colour = context["accent"] if mode != "check" else (context["color"] or look.palette["ring"])
    thick = max(4.0, 0.014 * unit)
    out = _keys([(0, 1.0, "hold"), (max(400, duration - EXIT_MS), 1.0, "Exit"), (duration, 0.0, "linear")])
    if context["asset"] is not None:
        icon = _icon(context, "icon", 0.62 * lw, colour)
        return [_timed({**icon, "id": "icon"}, 0, duration, {
            "x": round(cx, 2), "y": round(cy, 2),
            "scale": _keys([(0, 1.6, "Back Out"), (220, 1.0, "hold"), (duration - EXIT_MS, 1.0, "Exit"),
                            (duration, 0.9, "linear")]),
            "rotation": _keys([(0, -12.0, "Back Out"), (220, 0.0, "hold")]),
            "opacity": _fade(70, duration - EXIT_MS, duration)})]
    h = 0.42 * lw
    wob = 0.04 * h
    if mode == "check":
        s = 0.5 * lw
        strokes = [[["M", -0.42 * s, 0.02 * s], ["L", -0.12 * s, 0.32 * s], ["L", 0.46 * s, -0.36 * s]]]
        times = [(0, 300)]
    elif mode == "strike":
        strokes = [[["M", -lw / 2, wob], ["C", -lw / 6, -wob, lw / 6, 2 * wob, lw / 2, -wob]]]
        times = [(0, 260)]
    else:
        strokes = [[["M", -lw / 2, -h / 2], ["C", -lw / 6, -h / 6 + wob, lw / 6, h / 6 - wob, lw / 2, h / 2]],
                   [["M", lw / 2, -h / 2], ["C", lw / 6, -h / 6 - wob, -lw / 6, h / 6 + wob, -lw / 2, h / 2]]]
        times = [(0, 220), (170, 390)]
    if rtl and mode != "check":  # Urdu reads right to left: each stroke starts from its right end.
        strokes = [[[item[0], *(-value if index % 2 == 0 else value for index, value in enumerate(item[1:]))]
                    for item in stroke] for stroke in strokes]
    layers = []
    for index, (path, (begin, end)) in enumerate(zip(strokes, times)):
        layer = {"kind": "shape", "shape": "path", "path": _round_points(path), "fill": None,
                 "stroke": {"color": colour, "width": round(thick * (1.15 if mode == "strike" else 1.0), 1),
                            "cap": "round", "join": "round"},
                 "glow": {"color": look.palette["shadow"], "radius": round(max(1.0, 0.008 * unit), 1),
                          "strength": 0.6}}
        layers.append(_timed({**layer, "id": f"stroke{index + 1}", "anchor": [0, 0]}, 0, duration, {
            "x": round(cx, 2), "y": round(cy, 2), "opacity": out,
            "draw": _keys([(0, 0.0, "hold"), (begin, 0.0, "Ease Out"), (end, 1.0, "hold")])}))
    return layers


# ----------------------------------------------------------------------------- 8. name_tag_sticker
def _name_tag_sticker(context, *, text, items, title, picture) -> list[dict]:
    look, unit, duration = context["look"], context["unit"], context["duration"]
    palette = look.palette
    width = context["width"]
    tw_max = min((context["size"] or 0.5) * unit, 0.92 * width)
    dark = context["mode"] == "dark"
    fill = palette["navy"] if dark else palette["cream"]
    ink = palette["text"] if dark else palette["ink"]
    rtl = _urdu(" ".join([text, title]))
    pad = 0.07 * tw_max
    name, nw, nh = _words(look, "kicker", text, 0.12 * tw_max, ink, bold=True, fit=tw_max - 2 * pad)
    line = _words(look, "body", title, 0.075 * tw_max, _alpha(ink, 0.8), fit=tw_max - 2 * pad) if title else None
    w = tw_max
    bar_h = max(2.0, 0.012 * w)
    h = pad + nh + (0.08 * w + bar_h + (line[2] if line else 0)) + pad * (1.0 if line else 0.4)
    cx, cy = _place(context, 0.5, 0.72)
    tilt = 4.0 if rtl else -4.0
    border = max(3.0, 0.03 * w)
    motion = {"x": round(cx, 2), "y": _keys([(0, cy + 0.03 * unit, look.timing["card_rise"].preset),
                                             (ENTER_MS, cy, "hold")]),
              "rotation": _keys([(0, tilt * 3, "Back Out"), (ENTER_MS, tilt, "hold")]),
              "scale": _keys([(0, 0.6, "Back Out"), (ENTER_MS, 1.0, "hold"), (duration - EXIT_MS, 1.0, "Exit"),
                              (duration, 0.94, "linear")]),
              "opacity": _fade(120, duration - EXIT_MS, duration)}
    layers = [_timed(_part(_rect(w, h, 0.06 * w, fill, stroke={"color": "#ffffff", "width": round(border, 1)},
                                 glow=_shadow(unit, look, 0.55)), "tag", -w / 2, -h / 2), 0, duration, motion)]
    left, right = -w / 2 + pad, w / 2 - pad
    y = -h / 2 + pad
    layers.append(_timed(_part(name, "name", (right - nw) if rtl else left, y), 0, duration, motion))
    y += nh + 0.05 * w
    bar_w = 0.28 * w
    layers.append(_timed(_part(_rect(bar_w, bar_h, bar_h / 2, context["accent"]), "line-bar",
                               (right - bar_w) if rtl else left, y), 0, duration, motion))
    y += bar_h + 0.03 * w
    if line:
        words, lw, _lh = line
        layers.append(_timed(_part(words, "role", (right - lw) if rtl else left, y), 0, duration, motion))
    tape_w, tape_h = 0.3 * w, 0.1 * w
    layers.append(_timed(_part(_rect(tape_w, tape_h, 0.01 * w, _alpha("#ffffff", 0.6)), "tape", -tape_w / 2,
                               -h / 2 - tape_h / 2), 0, duration, motion))
    return layers


def name_tag_template(name: str = "Name", line: str = "Role", aspect: str = "9:16", look=None) -> dict:
    """The 'Name tag sticker' text template (template format version 2): a tilted cream tag with a white border, the
    name and a line under it - both renamable values, with its colours and its length. One library entry per
    aspect and look (the words are its values)."""
    from chart_generator import Builder, color_param, digest_id, duration_param, finish, text_param
    from effects import Effect, Graphic
    import motion_look
    chosen = motion_look.look(look or motion_look.DEFAULT_LOOK)
    palette = chosen.palette
    builder = Builder(NAME_TAG_TEMPLATE, aspect, 4000)
    width, height = builder.width, builder.height
    unit = min(width, height)
    w, h = round(0.5 * unit, 1), round(0.2 * unit, 1)
    x, y = round((width - w) / 2, 1), round(0.72 * height - h / 2, 1)

    def tilted(number: int):
        return [Effect(f"tilt-{number}", "transform", params={"x": 0.0, "y": 0.0, "scale": 1.0, "rotation": -4.0,
                                                               "opacity": 1.0, "anchor_x": 0.5, "anchor_y": 0.5})]
    tag = Graphic(kind="rectangle", text="", x=x, y=y, width=w, height=h, color=palette["cream"],
                  stroke_color="#ffffff", stroke_width=round(0.03 * w, 1))
    builder.layer("Tag", tag, effects=tilted(1), fade_in_ms=200)
    name_box = Graphic(kind="text", text=str(name or "Name")[:60], x=round(x + 0.07 * w, 1), y=round(y + 0.12 * h, 1),
                       width=round(0.86 * w, 1), height=round(0.42 * h, 1), color=palette["ink"], font_size=round(
                           0.12 * w), bold=True, alignment="left")
    builder.layer("Name", name_box, effects=tilted(2), fade_in_ms=200)
    role = Graphic(kind="text", text=str(line or "")[:80] or " ", x=round(x + 0.07 * w, 1), y=round(y + 0.6 * h, 1),
                   width=round(0.86 * w, 1), height=round(0.3 * h, 1), color=palette["muted"],
                   font_size=round(0.075 * w), alignment="left")
    builder.layer("Line", role, effects=tilted(3), fade_in_ms=200)
    parameters = [text_param("name", "Name", str(name or "Name")[:60], [("Name", "text")], max_length=60),
                  text_param("line", "Line", str(line or "")[:80], [("Line", "text")], max_length=80),
                  color_param("tag_color", "Tag colour", palette["cream"], [("Tag", "color")]),
                  color_param("text_color", "Name colour", palette["ink"], [("Name", "color")], role="text"),
                  duration_param(4000, 1000)]
    generator = {"kind": "name_tag_sticker", "aspect": aspect}
    return finish(digest_id("name_tag_sticker", aspect, chosen.key, str(name or "Name")[:60], str(line or "")[:80]),
                  NAME_TAG_TEMPLATE,
                  "A sticker name tag for a person on screen (a guest, the speaker, a cut-out person): rename the name "
                  "and the line under it.", ["name tag", "sticker", "label", "lower third"], aspect, builder,
                  parameters, generator)


# ----------------------------------------------------------------------------- 9. falling_assets
def _falling_assets(context, *, text, items, title, picture) -> list[dict]:
    duration = context["duration"]
    width, height = context["width"], context["height"]
    asset = context["asset"]
    if asset is None:
        raise PresetError("The falling_assets preset needs its asset video (mode paper, petals or light picks one).")
    flags = set(asset.get("flags") or ())
    import overlay_renderer
    info = overlay_renderer.movie_info(asset["path"])
    vw, vh = info["width"], info["height"]
    if context["size"]:
        side = context["size"] * context["unit"]
        size = [side, side * vh / vw]
    else:  # Cover the whole frame (the video keeps its shape; what is outside the frame is not seen).
        scale = max(width / vw, height / vh)
        size = [vw * scale, vh * scale]
    cx, cy = _place(context, 0.5, 0.5)
    layer = {"id": "falling", "kind": "movie", "file": asset["path"], "size": [round(size[0], 2), round(size[1], 2)],
             "loop": True, "key": "alpha" if "alpha" in flags else "black", "start_ms": 0, "duration_ms": duration,
             "transform": {"x": round(cx, 2), "y": round(cy, 2), "opacity": _fade(300, duration - 300, duration)}}
    if context["blur"] > 0:
        layer["blur"] = round(max(0.5, context["blur"] * 0.02 * context["unit"]), 1)
    return [layer]


UI_BUILDERS = {"object_sticker": _object_sticker, "progress_line": _progress_line, "timer_ring": _timer_ring,
               "step_counter": _step_counter, "number_ring": _number_ring, "icon_row": _icon_row,
               "orbit_icons": _orbit_icons, "echo_stack": _echo_stack, "text_sequence": _text_sequence,
               "word_wall": _word_wall, "cross_out": _cross_out, "name_tag_sticker": _name_tag_sticker,
               "falling_assets": _falling_assets}


# ----------------------------------------------------------------------------- their options (the command checks)
def ui_options(preset: str, words: str, items, heading: str, image, image_ms, mode: str) -> tuple[list[str], str]:
    """The UI animations' own arguments checked: (the items, the title). PresetError says why in plain words."""
    from motion_overlay import MotionOverlayError
    if image or image_ms:
        raise PresetError(f"The {preset} overlay takes no image.")
    if mode and mode not in UI_MODES[preset]:
        raise PresetError(f"The {preset} overlay's mode is one of {', '.join(UI_MODES[preset])}.")
    limit = UI_ITEM_LIMITS.get(preset, 0)
    if items and not limit:
        raise PresetError(f"The {preset} overlay takes no items.")
    try:
        labels = _clean_items(items, max(limit, 1))
    except MotionOverlayError as error:
        raise PresetError(str(error)) from None
    if len(heading) > MAX_TITLE:
        raise PresetError(f"Keep the title short (at most {MAX_TITLE} letters).")
    needs = {"echo_stack": "the phrase (text)", "name_tag_sticker": "the name (text)",
             "number_ring": "the number (text, such as 300 or 70%)"}
    if preset in needs and not words:
        raise PresetError(f"The {preset} overlay needs {needs[preset]}.")
    if preset == "text_sequence" and len(labels) < 2:
        raise PresetError("The text_sequence overlay needs 2-4 phrases (items).")
    if preset == "word_wall" and len(labels) < 2 and len([part for part in words.replace("،", ",").split(",")
                                                          if part.strip()]) < 2:
        raise PresetError("The word_wall overlay needs 2-12 words (items).")
    if preset == "step_counter" and len(labels) == 1:
        raise PresetError("The step_counter overlay needs 2-6 step names (items), or none for 1 - 2 - 3.")
    if preset == "echo_stack" and len(words) > 40:
        raise PresetError("An echo stack repeats one SHORT phrase (at most 40 letters).")
    checked = [(heading, "The title"), *((label, "An item") for label in labels)]
    if preset != "cross_out":  # The crossed-out word is not drawn.
        checked.insert(0, (words, "The text"))
    for value, where in checked:
        _check_words(value, where)
    return labels, heading


def ui_values(preset: str, asset_id: str, asset_ids, value, blur) -> dict:
    """``asset_ids``, ``value`` and ``blur`` checked for a UI animation: {"asset_ids", "value", "blur"}."""
    if preset == "object_sticker" and not str(asset_id or "").strip():
        raise PresetError("The object_sticker overlay needs its object: asset_id is an 'object' picture of "
                          "motion.assets_search (for example fluent-3d:hot-beverage).")
    ids = []
    if asset_ids:
        if preset not in UI_ICON_COUNTS:
            raise PresetError(f"The {preset} overlay takes no asset_ids (icon_row and orbit_icons do).")
        if not isinstance(asset_ids, list) or not all(isinstance(item, str) and item.strip() for item in asset_ids):
            raise PresetError("asset_ids is a list of icon ids from motion.assets_search.")
        ids = [item.strip() for item in asset_ids]
    if preset in UI_ICON_COUNTS:
        low, high = UI_ICON_COUNTS[preset]
        if not low <= len(ids) <= high:
            raise PresetError(f"The {preset} overlay takes {low}-{high} icons (asset_ids from motion.assets_search)."
                              if low else f"The {preset} overlay takes at most {high} icons (asset_ids).")
    if type(value) not in (int, float) or not math.isfinite(value):
        raise PresetError("value is a number.")
    if value != -1:
        if preset not in UI_VALUES:
            raise PresetError(f"The {preset} overlay takes no value (progress_line, timer_ring, number_ring and "
                              "step_counter do).")
        low, high = UI_VALUES[preset]
        if not low <= value <= high:
            raise PresetError(f"The {preset} overlay's value is from {low:g} to {high:g}"
                              + (" (the current step)." if preset == "step_counter" else " (a share: 0.75 is 75 %)."))
    if type(blur) not in (int, float) or not 0 <= blur <= 1:
        raise PresetError("blur is from 0 (sharp) to 1 (soft).")
    if blur and preset != "falling_assets":
        raise PresetError(f"The {preset} overlay takes no blur (falling_assets does).")
    return {"asset_ids": ids, "value": float(value), "blur": float(blur)}


def after_place(editor, preset: str, words: str, heading: str) -> None:
    """After a UI animation is placed: the name tag is also kept as a library template (to rename and reuse) when
    the editor has a template library. The library's own data: no undo."""
    if preset != "name_tag_sticker" or getattr(editor, "template_store", None) is None:
        return
    from chart_generator import ensure_in_library
    from template_format import aspect_of
    try:
        aspect = aspect_of(editor.project.width, editor.project.height)
    except ValueError:
        return
    ensure_in_library(editor._template_library(), name_tag_template(aspect=aspect))


# ----------------------------------------------------------------------------- the falling assets' own videos
def falling_plan(kind: str, width: int = 720, height: int = 1280, duration_ms: int = 4000, seed: int = 7) -> dict:
    """A seamless loop of falling paper, petals or soft light (Cutroom's own drawing; the shipped asset videos
    cutroom-fx:* were made from these plans by make_falling_assets)."""
    import random
    rng = random.Random(f"{kind}-{seed}")
    unit = min(width, height)
    layers = []
    count = {"paper": 13, "petals": 24, "light": 34}[kind]
    for number in range(count):
        cycles = rng.choice((1, 1, 2)) if kind != "light" else 1
        period = duration_ms / cycles
        phase = rng.random()
        x0 = rng.uniform(0.04, 0.96) * width
        sway = rng.uniform(0.02, 0.06) * unit
        sway_turns = rng.choice((1, 2))
        spin = rng.choice((-1, 1)) * rng.choice((1, 1, 2)) * (0 if kind == "light" else 1)
        tilt0 = rng.uniform(0, 360)
        if kind == "paper":
            w, h = rng.uniform(0.055, 0.085) * unit, 0.0
            h = w * 1.3
            shape = _rect(w, h, 0.04 * w, rng.choice(("#f7f4ec", "#ffffff", "#ece6d8")),
                          stroke={"color": "#cfc8b8", "width": 1.2})
            margin = h
        elif kind == "petals":
            w = rng.uniform(0.022, 0.036) * unit
            h = w * 1.45
            path = [["M", w / 2, 0], ["C", w * 1.05, h * 0.3, w * 0.8, h * 0.85, w / 2, h],
                    ["C", w * 0.2, h * 0.85, -w * 0.05, h * 0.3, w / 2, 0], ["Z"]]
            colour = rng.choice(("#f6c1cc", "#f29aab", "#fbe3e8", "#ffffff"))
            shape = {"kind": "shape", "shape": "path", "path": _round_points(path),
                     "fill": {"type": "linear", "x1": 0, "y1": 0, "x2": 0, "y2": round(h, 1),
                              "stops": [[0, colour], [1, _mix(colour, "#c25a72", 0.35)]]}}
            margin = h
        else:
            w = rng.uniform(0.012, 0.05) * unit
            h = w
            warm = rng.choice(("#fff4d6", "#ffe8b0", "#ffffff"))
            shape = _ellipse(w, w, {"type": "radial", "cx": w / 2, "cy": w / 2, "r": w / 2,
                                    "stops": [[0, warm + "ff"], [0.35, warm + "b0"], [1, warm + "00"]]})
            margin = w
        travel = height + 2 * margin
        y0 = rng.uniform(0.05, 0.95) * height
        # Each fall is cut where it wraps from the bottom back to the top: one layer per piece of the loop. Light
        # does not fall: each dot drifts round its own place and twinkles (one piece).
        cuts = [0, duration_ms] if kind == "light" else sorted(
            {0, duration_ms} | {round((k - phase) * period) for k in range(0, cycles + 2)
                                if 0 < round((k - phase) * period) < duration_ms})
        for piece, (begin, end) in enumerate(zip(cuts, cuts[1:])):
            if end - begin < 2:
                continue
            xs, ys, turns, glows = [], [], [], []
            t = begin
            while True:
                share = ((t / period) + phase) % 1.0 if t < end else ((((end - 1) / period) + phase) % 1.0)
                if kind == "light":
                    y = y0 - 0.05 * unit * math.sin(2 * math.pi * t / duration_ms + 2 * math.pi * phase)
                else:
                    y = -margin + travel * share
                x = x0 + sway * math.sin(2 * math.pi * sway_turns * t / duration_ms + number)
                local = t - begin
                xs.append((local, round(x, 2), "linear"))
                ys.append((local, round(y, 2), "linear"))
                turns.append((local, round(tilt0 + 360.0 * spin * t / duration_ms, 2), "linear"))
                glows.append((local, round(0.55 + 0.45 * math.sin(2 * math.pi * 2 * t / duration_ms + number), 3),
                              "linear"))
                if t >= end:
                    break
                t = min(end, t + 100)
            transform = {"x": _keys(xs), "y": _keys(ys), "rotation": _keys(turns)}
            if kind == "light":
                transform["opacity"] = _keys(glows)
            layers.append({**shape, "id": f"p{number}-{piece}", "start_ms": begin, "duration_ms": end - begin,
                           "transform": transform})
    return {"width": width, "height": height, "fps": [30, 1], "duration_ms": duration_ms, "layers": layers}


def make_falling_assets(folder) -> dict:
    """Render the three looping falling-asset videos into ``folder`` (falling-paper.webm and falling-petals.webm
    with transparency, floating-light.mp4 on black); {file name: SHA-256}. Run once by hand when they change:
    python -c "import motion_presets; print(motion_presets.make_falling_assets('resources/motion_assets/cutroom-fx'))"
    """
    import subprocess
    import media_engine
    import overlay_renderer
    import proc_guard
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    ffmpeg = media_engine.discover_tools()[0]
    made = {}
    for kind, name in (("paper", "falling-paper.webm"), ("petals", "falling-petals.webm"),
                       ("light", "floating-light.mp4")):
        plan = overlay_renderer.compile_plan(falling_plan(kind))
        size = f"{plan['width']}x{plan['height']}"
        if name.endswith(".webm"):
            output = ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-crf", "36", "-b:v", "0", "-row-mt", "1",
                      "-deadline", "good", "-cpu-used", "2"]
            graph = []
        else:
            graph = ["-filter_complex", f"color=c=black:s={size}:r=30[b];[b][0:v]overlay=shortest=1:format=auto,"
                                        "format=yuv420p"]
            output = ["-c:v", "libx264", "-crf", "22", "-preset", "slow", "-movflags", "+faststart"]
        target = folder / name
        process = proc_guard.popen([ffmpeg, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", size,
                                    "-framerate", "30", "-i", "pipe:0", *graph, *output, "-an", str(target)],
                                   stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def sink(_index, view, stream=process.stdin):
            stream.write(view)
            return True
        overlay_renderer.stream_frames(plan, sink, workers=2)
        process.stdin.close()
        if process.wait(timeout=600) != 0:
            raise PresetError(f"FFmpeg could not make {name}.")
        made[name] = hashlib.sha256(target.read_bytes()).hexdigest()
    return made


__all__ += ["FALLING_ASSETS", "UI_MODES", "UI_PRESETS", "after_place", "falling_plan", "make_falling_assets",
            "name_tag_template", "orbit_centre", "ui_options", "ui_values"]
