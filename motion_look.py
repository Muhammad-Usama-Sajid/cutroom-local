"""Motion looks: one clean, reusable visual style for every motion overlay and card scene (the owner's request 102 of
15 November 2026: the reference video's look, as a style - never its content).

A look is plain data in five parts, so every generator, recipe and title can share it:

  palette  colours with roles: the stage behind cards, the card papers, the headline colour, ONE loud accent, a pink
           marker and script colour, the hand-drawn ring, ink for words on cards and white for words on footage
  type     text roles: headline (a bold condensed font, caps), kicker (small bold caps), script (a handwritten accent
           word, Latin only), section (very wide spaced caps), body (a small sans) and urdu (Nastaliq, thickened with
           a stroke of its own colour: a thin Nastaliq could not be read, OWNER_REQUESTS 100). Sizes are shares of the
           frame's shorter side; each role has a fallback font for a PC where its own font is missing
  shapes   the card's corner radius and soft shadow, the thin line weight, a hand-drawn ellipse path and a marker box
  timing   motion roles as easing presets the keyframe, spring, stagger and Draw On code already knows (easing.py):
           micro moves 300-600 ms, parts staggered 70 ms apart, the card rising and settling, a line drawing on, a
           block wipe, the slow push-in while a card holds, the marker and the ring, the exit
  brand    which Brand Kit roles (brand_kit.COLOR_ROLES / FONT_ROLES) map to which look roles

LOOKS holds the looks by key ("clean_cards" today; more later - ``check`` says what a new one must have).

A Brand Kit and a look together (``resolve``): the look sets everything; a Brand Kit the project applied replaces
only what its owner really chose in it - a colour role that is not new_kit's stock colour and a font that is not
the stock Segoe UI - through the BRAND map (kit accent -> the accent, background -> the stage, primary -> the
headline colour, text -> words on footage, caption_highlight -> the marker; heading -> headline, body and caption
-> body). The script, section and Urdu fonts have no Brand Kit role and always stay the look's.

Generators (chart, counter, callout, kinetic type) take a look through their ``look`` argument: chart_generator's
insert_generated restyles the template (``styled_template``: the brand-role parameters' defaults, a new id) and
gives the look's values first, so the instance shows the look even where a project kit is applied (the kit's own
choices are already in the resolved look). Template instances of any other template take a look the same way:
``template_values`` gives the values for template.insert. A starter or motion title (lower third, quote card,
vertical caption) is restyled with ``style_title``.

Fonts: Anton (headline), Mr Dafoe (script) and Krona One (section) ship in resources/fonts with their OFL.txt
(DEPENDENCIES.md); Noto Sans and Gulzar were there already. ``family`` gives a role's font when Cutroom ships it or
Qt has it, else the role's fallback.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
import math
import random
import re

import easing
import fonts

LOOK_VERSION = 1
PALETTE_ROLES = ("stage", "stage_deep", "paper", "cream", "navy", "navy_soft", "headline", "accent", "pink", "ring",
                 "ink", "muted", "text", "line", "shadow")
TYPE_ROLES = ("headline", "kicker", "script", "section", "body", "urdu")
TIMING_ROLES = ("micro", "card_rise", "push_in", "line_draw", "block_wipe", "marker", "ellipse", "carousel", "exit")
SHAPE_KEYS = ("card_radius", "line_weight", "ring_weight", "ring_tilt", "shadow_distance", "shadow_angle",
              "shadow_blur", "shadow_opacity", "marker_opacity", "marker_pad", "ring_pad", "push_in")
# Brand Kit roles -> look roles (brand_kit.COLOR_ROLES, brand_kit.FONT_ROLES).
BRAND_COLORS = {"primary": "headline", "accent": "accent", "background": "stage", "text": "text",
                "caption_highlight": "pink"}
BRAND_FONTS = {"heading": "headline", "body": "body", "caption": "body"}
# The colours of a Brand Kit nobody changed (brand_kit.new_kit): they never replace a look's colour.
STOCK_KIT_COLORS = {"primary": "#1f6feb", "accent": "#ffd400", "background": "#101418", "text": "#ffffff",
                    "caption_highlight": "#ffd400"}
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_ARABIC_SCRIPT = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
NASTALIQ = (fonts.URDU_FONT, fonts.NASTALIQ_FONT)
ARABIC = (fonts.ARABIC_FONT, fonts.NASKH_FONT, fonts.QURAN_FONT)


@dataclass(frozen=True)
class TypeRole:
    """One text role: its font (``fallback`` where that font is missing), its size as a share of the frame's
    shorter side, bold / italic, capitals, letter spacing as a share of the size, and the line height."""
    family: str
    fallback: str
    size: float
    bold: bool = False
    italic: bool = False
    caps: bool = False
    tracking: float = 0.0
    line: float = 1.2
    latin_only: bool = False


@dataclass(frozen=True)
class Timing:
    """One motion role: an easing preset easing.py knows (keyframe.motion_preset and effect.draw_on take its name),
    its length, and for staggered parts the step between them."""
    preset: str
    duration_ms: int
    words: str
    stagger_ms: int = 0

    @property
    def curve(self) -> list[float]:
        return easing.preset_curve(self.preset)

    def keys(self, from_value: float, to_value: float, start_ms: int = 0, duration_ms: int | None = None) -> list:
        """Two keyframes (time_ms, value, "cubic", curve) that make this move (easing.preset_keys)."""
        return easing.preset_keys(self.preset, from_value, to_value, start_ms,
                                  self.duration_ms if duration_ms is None else duration_ms)


@dataclass(frozen=True)
class Look:
    key: str
    name: str
    words: str
    palette: dict[str, str]
    type: dict[str, TypeRole]
    shapes: dict[str, float]
    timing: dict[str, Timing]
    spring: tuple[float, float, float] = (220.0, 22.0, 1.0)   # (stiffness, damping, mass) of a card that settles
    stagger_ms: int = 70
    version: int = LOOK_VERSION
    brand: dict[str, str] = field(default_factory=dict)       # what a Brand Kit replaced (resolve), for the record


CLEAN_CARDS = Look(
    key="clean_cards",
    name="Clean Cards",
    words="Paper cards on a teal stage, one loud red accent, a condensed headline with a handwritten word on a "
          "pink marker; small quick moves, staggered parts, cards that rise and settle.",
    palette={"stage": "#106276", "stage_deep": "#0b4a5a", "paper": "#eef7fa", "cream": "#fdf7e9", "navy": "#0d2232",
             "navy_soft": "#223c5b", "headline": "#1b4f7a", "accent": "#fb0000", "pink": "#f29a9f",
             "ring": "#e9b31f", "ink": "#2a2f33", "muted": "#696962", "text": "#ffffff", "line": "#ffffff",
             "shadow": "#04161c"},
    type={"headline": TypeRole("Anton", fonts.ENGLISH_FONT, 0.13, bold=False, caps=True, line=1.15),
          "kicker": TypeRole(fonts.ENGLISH_FONT, fonts.ENGLISH_FONT, 0.05, bold=True, caps=True, tracking=0.02),
          # The key word in the captions' heavy font, not a handwriting or an italic serif (the owner on proof run
          # 4, 2 Dec 2026: "the fonts are not a good choice"; QUESTIONS 210).
          "script": TypeRole(fonts.CAPTION_FONT, fonts.ENGLISH_FONT, 0.09, bold=True, line=1.2, latin_only=True),
          "section": TypeRole("Krona One", fonts.ENGLISH_FONT, 0.07, caps=True, tracking=0.16),
          "body": TypeRole(fonts.ENGLISH_FONT, fonts.ENGLISH_FONT, 0.028, line=1.35),
          "urdu": TypeRole(fonts.NASTALIQ_FONT, fonts.URDU_FONT, 0.085, line=1.0)},
    shapes={"card_radius": 0.022, "line_weight": 0.004, "ring_weight": 0.0045, "ring_tilt": -5.0,
            "shadow_distance": 0.012, "shadow_angle": 90.0, "shadow_blur": 22.0, "shadow_opacity": 0.38,
            "marker_opacity": 0.85, "marker_pad": 0.12, "ring_pad": 0.22, "push_in": 1.04},
    timing={"micro": Timing("Ease Out", 400, "a small move: a word, an icon, a part of a card (300-600 ms)", 70),
            "card_rise": Timing("Enter", 450, "a card rises from below and settles with a small overshoot", 70),
            "push_in": Timing("Linear", 2000, "a held card or shot grows slowly (100 % to 104 %) so it never stands "
                                              "still; the length is the hold"),
            "line_draw": Timing("Ease Out", 300, "a thin line draws itself on"),
            "block_wipe": Timing("Move", 350, "a block of colour wipes across"),
            "marker": Timing("Ease Out", 150, "the marker box behind a word"),
            "ellipse": Timing("Ease Out", 300, "the hand-drawn ring draws itself around a word"),
            "carousel": Timing("Move", 450, "the row of cards slides one place"),
            "exit": Timing("Exit", 350, "a part pulls back a little and leaves")},
    brand={},
)

LOOKS: dict[str, Look] = {CLEAN_CARDS.key: CLEAN_CARDS}
DEFAULT_LOOK = CLEAN_CARDS.key

# Premium looks measured from the training batch (OWNER_REQUESTS 114, the owner's "only high-end" rule, 16 Nov 2026):
# dark glass cards with a thin light border, one refined accent (never a pure primary), white words. The same roles
# as Clean Cards; only the colours and a few fonts differ.
_REFINED_TYPE = {**CLEAN_CARDS.type,
                 "headline": TypeRole(fonts.ENGLISH_FONT, fonts.ENGLISH_FONT, 0.11, bold=True, line=1.1),
                 "script": TypeRole(fonts.CAPTION_FONT, fonts.ENGLISH_FONT, 0.09, bold=True, line=1.2,
                                    latin_only=True)}
GLASS_BLUE = replace(
    CLEAN_CARDS, key="glass_blue", name="Glass Blue", type=_REFINED_TYPE,
    words="Dark glass cards with a thin light border on a slate-blue stage, an app-blue accent, white words and a "
          "cream serif for the key word (training video b1v03).",
    palette={"stage": "#3e5a85", "stage_deep": "#24375a", "paper": "#eef2f8", "cream": "#f3e6c4", "navy": "#0f121c",
             "navy_soft": "#2a3348", "headline": "#1d3c6e", "accent": "#2f7bf6", "pink": "#a9c4f5", "ring": "#e8c77a",
             "ink": "#1c2230", "muted": "#8a93a6", "text": "#ffffff", "line": "#ffffff", "shadow": "#070a12"})
WARM_ORANGE = replace(
    CLEAN_CARDS, key="warm_orange", name="Warm Orange",
    words="Black fading to deep orange, a warm orange accent, white words and a condensed headline (b1v01).",
    palette={"stage": "#2a1206", "stage_deep": "#0d0705", "paper": "#fff4ea", "cream": "#ffe6cc", "navy": "#120b07",
             "navy_soft": "#3a2214", "headline": "#7a3410", "accent": "#ee7f26", "pink": "#f6b27a", "ring": "#ffc46b",
             "ink": "#24170f", "muted": "#a08876", "text": "#ffffff", "line": "#ffffff", "shadow": "#050302"})
MONO_GOLD = replace(
    CLEAN_CARDS, key="mono_gold", name="Mono Gold", type={**_REFINED_TYPE, "headline": TypeRole(
        fonts.CAPTION_FONT, fonts.ENGLISH_FONT, 0.12, bold=True, line=1.1, latin_only=True)},
    words="Near-black glass, a soft gold accent, white words and a heavy clean headline.",
    palette={"stage": "#121212", "stage_deep": "#050505", "paper": "#f4efe6", "cream": "#efe3c8", "navy": "#0c0c0e",
             "navy_soft": "#2a2a2e", "headline": "#2b2b2b", "accent": "#d4b062", "pink": "#e9d9a8", "ring": "#d4b062",
             "ink": "#1a1a1a", "muted": "#8c877d", "text": "#ffffff", "line": "#ffffff", "shadow": "#000000"})
FRESH_GREEN = replace(
    CLEAN_CARDS, key="fresh_green", name="Fresh Green", type=_REFINED_TYPE,
    words="A calm teal stage, dark green glass, a fresh green accent and white words.",
    palette={"stage": "#0f4a45", "stage_deep": "#082e2b", "paper": "#eef7f3", "cream": "#f4f1e4", "navy": "#0b1f1d",
             "navy_soft": "#1f3d39", "headline": "#135c52", "accent": "#2bb88a", "pink": "#9fe0c6", "ring": "#e7c76b",
             "ink": "#1d2b29", "muted": "#6f8581", "text": "#ffffff", "line": "#ffffff", "shadow": "#031210"})
LOOKS.update({item.key: item for item in (GLASS_BLUE, WARM_ORANGE, MONO_GOLD, FRESH_GREEN)})
# The owner's own looks (a taught or measured style's, style_teacher.TaughtStyles.playbook), by key only. Kept apart
# from LOOKS: they come from his styles folder, are made again each time his style is used, and are never listed
# with Cutroom's own looks (names()).
TAUGHT: dict[str, Look] = {}


# ----------------------------------------------------------------------------- finding and checking looks
def names() -> list[str]:
    """The looks' keys."""
    return list(LOOKS)


def look(name) -> Look:
    """A look by key or by name, any case ("clean_cards", "Clean Cards"); a Look is returned as it is."""
    if isinstance(name, Look):
        return name
    wanted = re.sub(r"[\s_-]+", "", str(name or "")).casefold()
    for item in LOOKS.values():
        if wanted in (item.key.replace("_", "").casefold(), re.sub(r"\s+", "", item.name).casefold()):
            return item
    if str(name or "") in TAUGHT:  # The owner's own look, by its exact key ("taught_<name>").
        return TAUGHT[str(name)]
    raise ValueError(f"Unknown motion look: {name!r}. Choose one of {', '.join(item.name for item in LOOKS.values())}.")


def check(item: Look) -> Look:
    """A look is complete: every palette role a #rrggbb colour, every type role, every shape value a number, every
    timing role an easing preset easing.py knows. Returns it; raises ValueError naming what is missing."""
    problems = []
    for role in PALETTE_ROLES:
        if not _HEX.fullmatch(str(item.palette.get(role, ""))):
            problems.append(f"the colour '{role}'")
    problems += [f"the text role '{role}'" for role in TYPE_ROLES if not isinstance(item.type.get(role), TypeRole)]
    problems += [f"the shape value '{key}'" for key in SHAPE_KEYS
                 if type(item.shapes.get(key)) not in (int, float) or not math.isfinite(item.shapes[key])]
    for role in TIMING_ROLES:
        timing = item.timing.get(role)
        try:
            easing.preset_curve(timing.preset)
            easing.preset_duration(timing.preset, timing.duration_ms)
        except (AttributeError, ValueError):
            problems.append(f"the motion '{role}'")
    try:
        easing.validate_spring(*item.spring)
    except (TypeError, ValueError):
        problems.append("the spring")
    if problems:
        raise ValueError(f"The look '{item.name}' needs " + ", ".join(problems) + ".")
    return item


# ----------------------------------------------------------------------------- a look measured from references
def _mix(colour: str, other: str, share: float) -> str:
    """``colour`` moved ``share`` of the way to ``other`` (#rrggbb)."""
    parts = [round(int(colour[index:index + 2], 16) * (1 - share) + int(other[index:index + 2], 16) * share)
             for index in (1, 3, 5)]
    return "#" + "".join(f"{min(255, max(0, part)):02x}" for part in parts)


def measured_palette(*, stage: str = "", card: str = "", text: str = "", accent: str = "",
                     base=DEFAULT_LOOK) -> dict[str, str]:
    """Every palette role from the colours measured in reference videos (style_references): the stage, the card
    behind the words, the words' colour and one accent; the roles nothing measured keep ``base``'s colour.

    A dark card is the band behind light words (the "navy" role the Polish layouts draw, the words in "paper"); a
    light card is the paper card with the words in "ink" and "headline". Only #rrggbb colours are used."""
    palette = dict(look(base).palette)
    stage, card, text, accent = (colour.lower() if isinstance(colour, str) and _HEX.fullmatch(colour) else ""
                                 for colour in (stage, card, text, accent))
    if stage:
        palette["stage"], palette["stage_deep"] = stage, _mix(stage, "#000000", 0.28)
    if card and luminance(card) < 0.18:
        palette["navy"], palette["navy_soft"] = card, _mix(card, "#ffffff", 0.18)
        palette["ink"] = palette["headline"] = card
        if text and luminance(text) >= 0.4:
            palette["paper"] = palette["cream"] = text
    elif card:
        palette["paper"] = palette["cream"] = card
        if text and luminance(text) < 0.4:
            palette["ink"] = palette["headline"] = text
        if stage and luminance(stage) < 0.18:
            palette["navy"], palette["navy_soft"] = stage, _mix(stage, "#ffffff", 0.18)
    if text and luminance(text) >= 0.4:
        palette["text"] = palette["line"] = text
    if accent:
        palette["accent"] = accent
    return palette


def register(item: Look) -> Look:
    """Make a look made from data (a taught or measured style's, style_teacher.look_of) findable by its key, so code
    that takes a look by name (edit_compile's playbook "motion_look", polish_palette) can use it. It goes to TAUGHT
    (never to LOOKS, the shipped looks, which it can never replace); a newer look of the same key replaces the
    older one. Returns the checked look."""
    item = check(item)
    if item.key in LOOKS:
        raise ValueError(f"The look '{item.key}' is one of Cutroom's own looks and cannot be replaced.")
    TAUGHT[item.key] = item
    return item


# ----------------------------------------------------------------------------- a look with a Brand Kit
def resolve(name, kit: dict | None = None) -> Look:
    """The look with what a Brand Kit's owner chose in it: its colour roles that are not the stock colours and its
    fonts that are not the stock Segoe UI replace the matching look roles (BRAND_COLORS, BRAND_FONTS). The script,
    section and Urdu fonts stay the look's. ``brand`` on the result lists what the kit replaced."""
    base = look(name)
    if not isinstance(kit, dict):
        return base
    palette, types, taken = dict(base.palette), dict(base.type), {}
    colours = kit.get("colors") if isinstance(kit.get("colors"), dict) else {}
    for kit_role, look_role in BRAND_COLORS.items():
        colour = colours.get(kit_role)
        if isinstance(colour, str) and _HEX.fullmatch(colour) and colour.lower() != STOCK_KIT_COLORS[kit_role]:
            palette[look_role] = colour.lower()
            taken[look_role] = kit_role
    kit_fonts = kit.get("fonts") if isinstance(kit.get("fonts"), dict) else {}
    for kit_role in ("heading", "body"):  # "caption" shares the body role; the body font comes from "body".
        family = str((kit_fonts.get(kit_role) or {}).get("family", "")).strip()
        look_role = BRAND_FONTS[kit_role]
        if family and family != fonts.STOCK_FAMILY:
            types[look_role] = replace(types[look_role], family=family)
            taken[f"font:{look_role}"] = kit_role
    if not taken:
        return base
    return replace(base, palette=palette, type=types, brand=taken)


# ----------------------------------------------------------------------------- fonts and text
def _qt_has(family: str) -> bool:
    try:
        from PySide6.QtGui import QFontDatabase, QGuiApplication
    except ImportError:
        return False
    return QGuiApplication.instance() is not None and QFontDatabase.hasFamily(family)


def available(family: str) -> bool:
    """Whether ``family`` can be drawn here: Cutroom ships it (resources/fonts) or Qt lists it."""
    return fonts.is_bundled(family) or _qt_has(family)


def is_urdu_or_arabic(text: str) -> bool:
    return bool(_ARABIC_SCRIPT.search(str(text or "")))


def role_for(text: str, role: str) -> str:
    """The text role that really draws ``text``: Urdu and Arabic words take the urdu role (the script accent and
    the wide section font are Latin only)."""
    if role not in TYPE_ROLES:
        raise ValueError(f"The text role is one of {', '.join(TYPE_ROLES)}.")
    return "urdu" if is_urdu_or_arabic(text) else role


def family(name, role: str, text: str = "") -> str:
    """The font of ``role`` for ``text``: the role's own font when it can be drawn here, else its fallback."""
    item = look(name)
    chosen = item.type[role_for(text, role)]
    return chosen.family if available(chosen.family) else chosen.fallback


def text_graphic(name, role: str, text: str, box, *, color: str = "text", frame: tuple = (1920, 1080),
                 size: float | None = None, alignment: str = "center") -> dict:
    """A text graphic (plain data for effects.graphic_from_dict / graphic.add) in the look's ``role``: font, size
    (a share of the frame's shorter side unless ``size`` px is given), capitals, spacing, and ``color`` (a palette
    role or #rrggbb). Urdu gets the urdu role and a stroke of its own colour; ``box`` is (x, y, w, h) in pixels."""
    item = look(name)
    used = role_for(text, role)
    spec = item.type[used]
    px = float(size) if size is not None else spec.size * min(frame)
    words = text.upper() if spec.caps and not is_urdu_or_arabic(text) else text
    colour = _colour(item, color)
    stroke = round(max(2.0, px / 40), 1) if used == "urdu" else 0.0
    chosen = family(item, used, text)
    # A heavy display font (Anton, Krona One) is bold by itself; its stand-in is set bold to keep the weight.
    bold = spec.bold or (chosen != spec.family and used in ("headline", "section"))
    x, y, w, h = box
    return {"kind": "text", "text": words, "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
            "height": round(h, 1), "color": colour, "font_family": chosen, "font_size": round(px, 1),
            "bold": bold, "italic": spec.italic or (chosen != spec.family and used == "script"),
            "letter_spacing": round(spec.tracking * px, 1),
            "alignment": alignment, "stroke_width": stroke, "stroke_color": colour if stroke else "#000000"}


def _colour(item: Look, value: str) -> str:
    if value in item.palette:
        return item.palette[value]
    if isinstance(value, str) and _HEX.fullmatch(value):
        return value.lower()
    raise ValueError(f"A colour is a palette role ({', '.join(PALETTE_ROLES)}) or #rrggbb.")


def luminance(colour: str) -> float:
    """The relative luminance of #rrggbb (WCAG)."""
    channels = []
    for index in (1, 3, 5):
        value = int(colour[index:index + 2], 16) / 255
        channels.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(first: str, second: str) -> float:
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def on(name, background: str) -> str:
    """The word colour that reads best on ``background`` (a palette role or #rrggbb): the look's ink or its white."""
    item = look(name)
    ground = _colour(item, background)
    ink, white = item.palette["ink"], item.palette["text"]
    return ink if contrast(ink, ground) >= contrast(white, ground) else white


# ----------------------------------------------------------------------------- shapes
def unit(frame) -> float:
    return float(min(frame))


def card(name, box, *, color: str = "paper", frame: tuple = (1920, 1080)) -> dict:
    """A card: a filled rounded rectangle path (plain graphic data) with the look's corner radius."""
    item = look(name)
    x, y, w, h = box
    radius = max(1.0, min(item.shapes["card_radius"] * unit(frame), w / 2, h / 2))
    return {"kind": "path", "text": "", "x": round(x, 1), "y": round(y, 1), "width": round(w, 1),
            "height": round(h, 1), "color": _colour(item, color), "path_points": rounded_nodes(w, h, radius),
            "path_closed": True}


def rounded_nodes(width: float, height: float, radius: float) -> list[list[float]]:
    """The nodes [x, y, in_x, in_y, out_x, out_y] (fractions of the box) of a rounded rectangle."""
    w, h = float(width), float(height)
    r = max(0.0, min(radius, w / 2, h / 2))
    k = 0.5523 * r
    points = []

    def node(px, py, ix, iy, ox, oy):
        points.append([round(value, 5) for value in (px / w, py / h, ix / w, iy / h, ox / w, oy / h)])
    node(r, 0, r - k, 0, r, 0)
    node(w - r, 0, w - r, 0, w - r + k, 0)
    node(w, r, w, r - k, w, r)
    node(w, h - r, w, h - r, w, h - r + k)
    node(w - r, h, w - r + k, h, w - r, h)
    node(r, h, r, h, r - k, h)
    node(0, h - r, 0, h - r + k, 0, h - r)
    node(0, r, 0, r, 0, r - k)
    return points


def shadow(name, frame: tuple = (1920, 1080)) -> dict:
    """The soft card shadow as drop_shadow effect parameters (effects.EFFECT_SPECS["drop_shadow"])."""
    item = look(name)
    return {"distance": round(min(400.0, item.shapes["shadow_distance"] * unit(frame)), 1),
            "angle": float(item.shapes["shadow_angle"]), "blur": float(min(60.0, item.shapes["shadow_blur"])),
            "opacity": float(item.shapes["shadow_opacity"])}


def line(name, box, *, color: str = "line", frame: tuple = (1920, 1080)) -> dict:
    """A thin line (a filled rectangle as tall as the look's line weight) starting at (x, y) of ``box``, as wide
    as its width; it draws on with effect.draw_on and the "line_draw" timing."""
    item = look(name)
    x, y, w, _h = box
    weight = max(2.0, item.shapes["line_weight"] * unit(frame))
    return {"kind": "rectangle", "text": "", "x": round(x, 1), "y": round(y - weight / 2, 1), "width": round(w, 1),
            "height": round(weight, 1), "color": _colour(item, color)}


def marker_box(name, word_box, *, color: str = "pink", frame: tuple = (1920, 1080)) -> dict:
    """The marker highlight behind a word: a flat box a little larger than the word, lower than its full line (as
    a marker pen draws). Show it at the look's marker_opacity (a Transform's opacity)."""
    item = look(name)
    x, y, w, h = word_box
    pad = item.shapes["marker_pad"] * h
    top = y + 0.18 * h
    return {"kind": "rectangle", "text": "", "x": round(x - pad, 1), "y": round(top, 1),
            "width": round(w + 2 * pad, 1), "height": round(h * 0.72, 1), "color": _colour(item, color)}


def ellipse_nodes(seed: int = 1, *, turns: float = 1.12, wobble: float = 0.035, count: int = 9,
                  aspect: float = 2.0, tilt: float = -5.0) -> list[list[float]]:
    """An open hand-drawn ellipse as path nodes (fractions of its box): a little more than one turn, starting at the
    upper left, the radius wobbling a little, the end passing outside its start and the ring tilted ``tilt``
    degrees on a box ``aspect`` times as wide as tall - as a pen circles a word. The same seed gives the same ring."""
    rng = random.Random(int(seed))
    start = math.radians(200.0)
    span = 2 * math.pi * turns
    steps = max(4, int(count))
    step = span / steps
    handle = 4 / 3 * math.tan(step / 4)
    turn = math.radians(float(tilt))
    cos_t, sin_t = math.cos(turn), math.sin(turn)
    wide = max(0.05, float(aspect))

    def tilted(fx: float, fy: float) -> tuple[float, float]:
        """A point (fractions of the box) turned about the box's centre in true pixels (the box is ``wide`` : 1)."""
        dx, dy = (fx - 0.5) * wide, fy - 0.5
        return 0.5 + (dx * cos_t - dy * sin_t) / wide, 0.5 + dx * sin_t + dy * cos_t
    nodes = []
    for index in range(steps + 1):
        angle = start + index * step
        # The pen drifts outward over the turn, so the end overshoots outside the start; the ring stays inside its
        # box when it is tilted.
        reach = (0.9 + 0.1 * index / steps + rng.uniform(-wobble, wobble)) * 0.95
        rx, ry = 0.5 * reach, 0.5 * reach
        px, py = 0.5 + rx * math.cos(angle), 0.5 + ry * math.sin(angle)
        tx, ty = -rx * math.sin(angle), ry * math.cos(angle)  # The tangent (the direction of drawing).
        point = tilted(px, py)
        before = tilted(px - handle * tx, py - handle * ty)
        after = tilted(px + handle * tx, py + handle * ty)
        nodes.append([round(value, 5) for value in (*point, *before, *after)])
    return nodes


def hand_ellipse(name, word_box, *, color: str = "ring", seed: int = 1, frame: tuple = (1920, 1080)) -> dict:
    """The hand-drawn ring around a word (an open stroked path, no fill), a little wider and taller than the word;
    it draws on clockwise with effect.draw_on and the "ellipse" timing."""
    item = look(name)
    x, y, w, h = word_box
    pad_x = item.shapes["ring_pad"] * w
    pad_y = item.shapes["ring_pad"] * h * 1.4
    weight = max(2.0, item.shapes["ring_weight"] * unit(frame))
    colour = _colour(item, color)
    box_w, box_h = w + 2 * pad_x, h + 2 * pad_y
    return {"kind": "path", "text": "", "x": round(x - pad_x, 1), "y": round(y - pad_y, 1),
            "width": round(box_w, 1), "height": round(box_h, 1), "color": colour,
            "fill_enabled": False, "stroke_width": round(weight, 1), "stroke_color": colour,
            "path_points": ellipse_nodes(seed, aspect=box_w / max(1.0, box_h), tilt=item.shapes["ring_tilt"]),
            "path_closed": False}


# ----------------------------------------------------------------------------- motion
def timing(name, role: str) -> Timing:
    item = look(name)
    if role not in item.timing:
        raise ValueError(f"The motion role is one of {', '.join(TIMING_ROLES)}.")
    return item.timing[role]


def stagger(name, count: int, *, order: str = "forward") -> list[int]:
    """The start offsets (ms) of ``count`` parts that come in one after another (the look's stagger step)."""
    return easing.stagger_offsets(count, look(name).stagger_ms, order=order)


def spring_keys(name, from_value: float, to_value: float, *, start_ms: int, fps) -> list[tuple[int, float]]:
    """A card that rises and settles: the look's spring on the frame grid (easing.spring_keys)."""
    stiffness, damping, mass = look(name).spring
    return easing.spring_keys(from_value, to_value, start_ms=start_ms, fps=fps, stiffness=stiffness,
                              damping=damping, mass=mass)


# ----------------------------------------------------------------------------- templates and titles
def as_brand_kit(name) -> dict:
    """The look as a complete Brand Kit (brand_kit.validate accepts it), for code that styles through a kit:
    template_format.bind_brand_kit, brand_kit.style_composition."""
    item = look(name)
    colours = {kit_role: item.palette[look_role] for kit_role, look_role in BRAND_COLORS.items()}
    kit_fonts = {kit_role: {"family": family(item, look_role), "file": "", "licence": "SIL Open Font License 1.1"}
                 for kit_role, look_role in BRAND_FONTS.items()}
    import brand_kit
    return {"format": brand_kit.FORMAT, "version": item.version, "id": f"look-{item.key}", "name": item.name,
            "colors": colours, "fonts": kit_fonts, "logos": {role: None for role in brand_kit.LOGO_ROLES},
            "intro": {aspect: None for aspect in brand_kit.ASPECTS}, "outro": {aspect: None for aspect in brand_kit.ASPECTS},
            "watermark": {"logo": "primary", "on_shorts": True, **deepcopy(brand_kit.WATERMARK_DEFAULTS)},
            "styles": deepcopy(brand_kit.STYLE_DEFAULTS), "updated": ""}


def _font_value(item: Look, parameter: dict) -> str | None:
    role, default = parameter.get("brand_role"), str(parameter.get("default", ""))
    if default in NASTALIQ:
        return family(item, "urdu", "اردو")  # Urdu words keep a Nastaliq: the look's own.
    if default in ARABIC or role not in BRAND_FONTS:
        return None  # Arabic (and the Quran font) is never replaced by a Latin headline.
    return family(item, BRAND_FONTS[role])


def template_values(template: dict, name) -> dict:
    """The values a look gives a template: every colour and font parameter with a Brand Kit role (template format
    version 2) from the look's matching role; Urdu font parameters get the look's Nastaliq, Arabic ones are kept."""
    item = look(name)
    values = {}
    for parameter in template.get("parameters", []):
        role, kind = parameter.get("brand_role"), parameter.get("kind")
        if not role:
            continue
        if kind == "color" and role in BRAND_COLORS:
            values[parameter["key"]] = item.palette[BRAND_COLORS[role]]
        elif kind == "font":
            chosen = _font_value(item, parameter)
            if chosen:
                values[parameter["key"]] = chosen
    return values


def styled_template(template: dict, name) -> dict:
    """A generated template in the look: its brand-role parameters' defaults from the look (template_values), a new
    id (the same data in another look is another library entry), the look named in its generator record and its
    name. Validated (template_format.validate)."""
    from chart_generator import digest_id
    from template_format import validate
    item = look(name)
    styled = deepcopy(template)
    values = template_values(styled, item)
    for parameter in styled.get("parameters", []):
        if parameter.get("key") in values:
            parameter["default"] = values[parameter["key"]]
    generator = styled.get("generator") if isinstance(styled.get("generator"), dict) else {}
    if generator.get("kind") == "kinetic":
        _measure_words(styled, values)
    styled["id"] = digest_id(template["id"], item.key, item.version, sorted(values.items()))
    styled["name"] = f"{template['name']} - {item.name}"[:80]
    if isinstance(styled.get("generator"), dict):
        styled["generator"]["look"] = item.key
    return validate(styled)


def _measure_words(template: dict, values: dict) -> None:
    """Kinetic type's word boxes measured again in the look's font (template_format measures them only when a value
    differs from the default, and the look's font becomes the default)."""
    from composition_data import checked_project
    from kinetic_type import relayout
    child = checked_project(template["composition"])
    for parameter in template.get("parameters", []):
        if parameter.get("kind") != "font" or parameter.get("key") not in values:
            continue
        layers = {target["layer"] for target in parameter.get("targets", [])}
        for source in child.sources:
            if source.name in layers and source.graphic is not None:
                source.graphic.font_family = values[parameter["key"]]
    relayout(child)
    template["composition"] = child.to_dict()


def polish_palette(name) -> dict:
    """The look for the Polish recipe's layouts (polish_recipe.build_steps ``look``): the band, the words on it, the
    line and stars under them, the label box and its bar, the sparkles, and the Latin font (Urdu keeps Gulzar)."""
    item = look(name)
    p = item.palette
    latin = family(item, "headline")
    return {"band": p["navy"], "band_edge": p["navy_soft"], "band_opacity": 0.9, "words": p["paper"],
            "words_deep": "", "urdu_words": p["paper"], "urdu_words_deep": "", "rule": p["accent"],
            "rule_deep": "", "star": p["accent"], "star_deep": "", "label_box": p["cream"], "label_box_deep": "",
            "label_ink": p["ink"], "label_bar": p["accent"], "sparkle": p["paper"], "sparkle_light": p["pink"],
            "latin_font": latin, "latin_bold": latin != item.type["headline"].family or item.type["headline"].bold,
            "latin_scale": 0.8 if latin == item.type["headline"].family else 0.72}


# A starter / motion title's card colour and the word colour on it, per starter style (motion_templates).
TITLE_CARDS = {"Lower Third": "cream", "Quote Card": "navy", "Vertical Caption": "navy"}


def style_title(payload: dict, name, card_color: str = "cream", *, frame: tuple | None = None) -> dict:
    """A motion title payload ({"project": ...}: a starter title, a saved motion title) in the look: its card (a
    filled shape named "Card") in ``card_color`` with the look's soft shadow, its words in the colour that reads on
    that card and in the headline font (Urdu in the look's Nastaliq, Arabic kept). Returns a new payload."""
    from effects import new_effect
    item = look(name)
    data = deepcopy(payload["project"])
    size = frame or (int(data.get("width", 1920)), int(data.get("height", 1080)))
    ground = _colour(item, card_color)
    word_colour = on(item, ground)
    cards = set()
    for source in data.get("sources", []):
        graphic = source.get("graphic")
        if not isinstance(graphic, dict):
            continue
        if graphic.get("kind", "text") == "text":
            text = str(graphic.get("text", ""))
            if str(graphic.get("font_family", "")) in ARABIC:
                continue
            graphic["font_family"] = family(item, "headline", text)
            graphic["color"] = word_colour
            graphic["bold"] = item.type[role_for(text, "headline")].bold
        elif source.get("name") == "Card" and graphic.get("fill_enabled", True):
            graphic["color"] = ground
            cards.add(source.get("id"))
    params = shadow(item, size)
    for clip in data.get("clips", []):
        if clip.get("source_id") in cards and not any(e.get("kind") == "drop_shadow" for e in clip.get("effects", [])):
            effect = new_effect("drop_shadow")
            effect.params.update(params)
            clip.setdefault("effects", []).append(asdict(effect))
    return {"project": data}


__all__ = ["BRAND_COLORS", "BRAND_FONTS", "CLEAN_CARDS", "DEFAULT_LOOK", "LOOKS", "LOOK_VERSION", "Look",
           "PALETTE_ROLES", "TAUGHT", "TIMING_ROLES", "TITLE_CARDS", "TYPE_ROLES", "Timing", "TypeRole", "as_brand_kit",
           "available", "card", "check", "contrast", "ellipse_nodes", "family", "hand_ellipse", "line", "look",
           "luminance", "marker_box", "measured_palette", "names", "on", "register", "resolve", "role_for",
           "rounded_nodes", "shadow", "spring_keys",
           "stagger", "style_title", "styled_template", "template_values", "text_graphic", "timing"]
