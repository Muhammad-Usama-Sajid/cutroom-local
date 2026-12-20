"""The owner's b1v03 pieces rendered with Remotion (the owner, 17 Nov 2026: Vidu uses a Remotion version of a b1v03
piece when it looks better than Cutroom's own drawing - all 11 do on the IMG_7188 review sheet).

The Remotion project "b1v03" (D:\\projects\\CutroomEngines\\remotion\\b1v03, the owner's engines folder) has one
composition per piece. When it is installed, Vidu's step for a piece (graphic.insert_ui_moment with the piece's
moment and params, from preset_registry.fill) becomes an engine.render_layer step of that composition with the same
words and numbers; otherwise Cutroom draws its own version, as before.

configure(data_dir)   the data folder whose engines.json names the engine folders (the window sets it)
ready()               the Remotion b1v03 project is there (checked once per configure)
step_for(step)        the engine.render_layer step for a ui moment step, or None (not a b1v03 piece / not ready)
props_for(moment, params)  the composition's props from the moment's params
"""

from __future__ import annotations

import threading

PROJECT = "b1v03"
COMPOSITIONS = {"value_ring": "ValueRing", "media_card": "MediaCard", "paper_fall": "PaperFall",
                "link_rows": "LinkRows", "count_grid": "CountGrid", "phone_stage": "PhoneStage",
                "notice_stack": "NoticeStack", "day_grid": "DayGrid", "card_row": "CardRow",
                "inverted_word": "InvertedWord", "select_line": "SelectLine"}
# Where each piece sits (shares of the frame): the value ring around his head, as on the review sheet the owner judged
# good (16 Nov 2026); each card with its top at 68 % of the height and the captions just above it, as in his
# approved IMG_7188 edit like b1v03 (measured on its frames; the natural edits of 17 Nov put the captions over his
# mouth when the cards sat higher). The tall day grid is a little smaller, so it ends near 93 %.
PLACES = {"ValueRing": {"x": 0.5, "y": 0.21, "size": 0.6}, "MediaCard": {"x": 0.5, "y": 0.77, "size": 0.7},
          "PaperFall": {"x": 0.5, "y": 0.5}, "LinkRows": {"x": 0.506, "y": 0.76, "size": 0.29},
          "CountGrid": {"x": 0.515, "y": 0.81, "size": 0.37}, "PhoneStage": {"x": 0.5, "y": 0.6, "size": 0.56},
          "NoticeStack": {"x": 0.49, "y": 0.77, "size": 0.62}, "DayGrid": {"x": 0.5, "y": 0.79, "size": 0.4},
          "CardRow": {"x": 0.514, "y": 0.76}, "InvertedWord": {"x": 0.5, "y": 0.6, "size": 0.075},
          "SelectLine": {"x": 0.5, "y": 0.64, "size": 0.5}}
# Full-frame pieces (no card under the captions): falling notes across the frame, the phone stage, the turn word.
NO_CARD = ("PaperFall", "PhoneStage", "InvertedWord", "SelectLine")
# How far above its place (y) each card reaches, measured on the first natural edits (17 Nov 2026); others 0.1.
CARD_REACH = {"MediaCard": 0.09, "LinkRows": 0.08, "CountGrid": 0.13, "NoticeStack": 0.09, "DayGrid": 0.11,
              "CardRow": 0.08}
CARD_TOP = 0.1
# The smallest words of a piece and the width it reaches (shares of the frame's width), read from its Remotion source:
# LinkRows' status line is 0.016 W (17 px at 1080) and its title 0.022 W; from the person node to the rows' right end
# it is 0.688 W. Proof run 7 (4 Dec 2026): Claude's review removed it twice - "a tiny avatar and 'People' pill ...
# too small to read" - and its own fix (size 1.4) was refused by the size limit. Such a piece is placed larger
# around its place (engine.render_layer "grow") until its words are at least motion_presets.MIN_TEXT_PX, as long
# as it stays inside GROWN_SPAN of the width.
SMALL_WORDS = {"LinkRows": (0.016, 0.688)}
GROWN_SPAN = 0.92


def grow_for(composition: str) -> float:
    """How much larger a piece is placed so its smallest words read (1.0: as it is), two decimals."""
    name = str(composition or "").rpartition("/")[2]
    if name not in SMALL_WORDS:
        return 1.0
    import math

    import engines
    from motion_presets import MIN_TEXT_PX
    words, span = SMALL_WORDS[name]
    return max(1.0, math.floor(min(MIN_TEXT_PX / 1080 / words, GROWN_SPAN / span, engines.MAX_GROW) * 100) / 100)
# The b1v03 compositions' sample words (Root.tsx defaults: "Ali|Sara|Usman", "Needs video edits", "644 views" ...):
# names, messages and numbers he never says. A prop the step does not fill is sent empty, so the sample never shows
# (the owner's proof, 20 Nov 2026: IMG_7188's LinkRows showed Ali, Sara and Usman and Claude's review removed it).
SAMPLE_WORDS = {"LinkRows": ("rows", "notes", "badges"), "NoticeStack": ("names", "texts", "tags", "badges"),
                "CardRow": ("captions",)}
NEEDED_WORDS = {"LinkRows": ("rows",), "NoticeStack": ("names",)}  # Empty: the piece would show nothing.
HEAD_ZONE = 0.4      # A piece placed higher than this sits around the head: behind the speaker.
_STATE = {"data_dir": None, "ready": None}
_LOCK = threading.Lock()


def configure(data_dir) -> None:
    with _LOCK:
        _STATE["data_dir"], _STATE["ready"] = data_dir, None


def ready() -> bool:
    """Whether the b1v03 Remotion project can be found (the engines folder of the configured data folder)."""
    with _LOCK:
        if _STATE["ready"] is None:
            try:
                import engines
                runner = engines.EngineRunner.from_settings(_STATE["data_dir"])
                runner.find("remotion", f"{PROJECT}/{COMPOSITIONS['value_ring']}")
                _STATE["ready"] = True
            except Exception:  # noqa: BLE001 - not installed: Cutroom's own drawings
                _STATE["ready"] = False
        return bool(_STATE["ready"])


def _joined(values) -> str:
    return "|".join(" ".join(str(value).split()) for value in values if str(value).strip())


def props_for(moment: str, params: dict) -> dict:
    """The composition's props from the ui moment's params: numbers and words as they are, lists joined with "|",
    rows split into their names and lines, the place (x, y) kept."""
    params = dict(params or {})
    props: dict = {}
    rows = params.pop("rows", None)
    if isinstance(rows, list) and rows:
        # A link row's words are its "title" (preset_registry.fill, the ui moment's own rows), a notice its "name".
        names = [(row.get("name") or row.get("title") or "") if isinstance(row, dict) else str(row) for row in rows]
        lines = [row.get("text") or row.get("note") or "" if isinstance(row, dict) else "" for row in rows]
        if moment == "link_rows":
            props["rows"] = _joined(names)
            if any(lines):
                props["notes"] = _joined(lines)
        else:
            props["names"] = _joined(names)
            if any(lines):
                props["texts"] = "|".join(" ".join(line.split()) for line in lines)
    for key, value in params.items():
        if isinstance(value, bool) or isinstance(value, (int, float)):
            props[key] = value
        elif isinstance(value, str):
            if value.strip():
                props[key] = value
        elif isinstance(value, (list, tuple)):
            if value:
                props[key] = _joined(value)
    if moment == "day_grid" and "title" in props and "days" in props:
        props.setdefault("filled", props["days"])
    return props


# Each piece's colour settings and the motion look's colour role that fills it (motion_look.LOOKS palettes; Glass
# Blue gives the pieces' own colours back).
COLOUR_ROLES = {"accent": "accent", "fill": "navy", "cream": "cream"}
STAGE_PIECES = ("PhoneStage",)   # Its "color" is the full-screen stage.


def look_colours(composition: str, look: str) -> dict:
    """The colour settings of a piece in the motion look ``look`` ("" or an unknown look: none - its own colours);
    natural edit 3 (17 Nov 2026): "a warm orange look" and every piece stayed blue."""
    if not look:
        return {}
    import motion_look
    try:
        palette = motion_look.look(look).palette
    except (KeyError, ValueError):
        return {}
    name = str(composition or "").rpartition("/")[2]
    colours = {key: palette[role] for key, role in COLOUR_ROLES.items() if role in palette}
    if name in STAGE_PIECES and "stage" in palette:
        colours["color"] = palette["stage"]
    if name == "MediaCard":
        return {key: colours[key] for key in ("accent", "fill") if key in colours}
    if name == "PhoneStage":
        return {key: colours[key] for key in ("accent", "cream", "color") if key in colours}
    return {"accent": colours["accent"]} if "accent" in colours else {}


def step_for(step, look: str = ""):
    """The engine.render_layer step that renders this ui moment step's b1v03 piece with Remotion, in the colours of
    the motion look ``look``; None when the step is no b1v03 piece or Remotion's b1v03 project is not here."""
    from auto_plan import Step
    if getattr(step, "cmd", "") != "graphic.insert_ui_moment":
        return None
    moment = str(step.args.get("moment") or "")
    if moment not in COMPOSITIONS or not ready():
        return None
    composition = COMPOSITIONS[moment]
    props = {**props_for(moment, step.args.get("params") or {}), **PLACES[composition],
             **look_colours(composition, look)}
    if any(not str(props.get(key) or "").strip() for key in NEEDED_WORDS.get(composition, ())):
        return None  # Without the words he says it would show its sample names: no Remotion piece.
    for key in SAMPLE_WORDS.get(composition, ()):  # Never the composition's sample people, messages or numbers.
        props.setdefault(key, "")
    args = {"engine": "remotion", "composition": f"{PROJECT}/{COMPOSITIONS[moment]}", "props": props,
            "start_ms": int(step.args.get("start_ms", 0) or 0)}
    if grow_for(composition) > 1:
        args["grow"] = grow_for(composition)
    return Step("engine.render_layer", args, f"{step.reason} (Remotion)", step.confidence)


def top_of(composition: str, props: dict, grow: float = 1.0) -> float | None:
    """The share of the frame a card under the captions reaches up to (placed ``grow`` times larger around its
    place), None for a piece that is no such card (a full-frame piece, or one around the head)."""
    name = str(composition or "").rpartition("/")[2]
    y = (props or {}).get("y")
    if name in NO_CARD or not isinstance(y, (int, float)) or isinstance(y, bool) or y < 0.5:
        return None
    return round(float(y) - CARD_REACH.get(name, CARD_TOP) * float(grow or 1.0), 4)


__all__ = ["COMPOSITIONS", "GROWN_SPAN", "HEAD_ZONE", "NEEDED_WORDS", "NO_CARD", "PLACES", "PROJECT", "SAMPLE_WORDS",
           "SMALL_WORDS", "configure", "grow_for", "props_for", "ready", "step_for", "top_of"]
