"""The caption style library (the owner, 18 Nov 2026: "caption options are very few and very basic, they need
improving").

A caption style is DATA in one place (STYLES): the panel, the command layer (captions.apply_style, captions.styles)
and the Auto Edit compiler all read it by its id. The looks follow the professional rule book
(knowledge/training/rulebook.json, the 55 professional Shorts): 1-4 words a card at chest height, one key word 2-3x
bigger in the accent colour or an italic serif, about every 4-6 seconds, pop or fade in 80-150 ms, the spoken word
lit, a stroke, a soft shadow or a box - and never at the very bottom (the platform's buttons).

Every style works for Urdu (right to left, Noto Nastaliq Urdu, a little bigger because Nastaliq letters are
smaller at the same size) and English. A style says:

  font / urdu_font      the families (Cutroom's own fonts, fonts.py)
  size                  the letters' size as a share of the frame's height (a vertical video; a landscape one 1.15x)
  urdu_scale            Urdu letters that much bigger
  bold, italic, all_caps, color
  stroke, stroke_color  the outline as a share of the letters' size, drawn around the letters (stroke_outside)
  box                   None or {"style": "lines" / "words" / "", "color", "opacity"}: a rounded box per line / word
  shadow                None or {"color", "blur", "dx", "dy", "opacity"} (sizes as shares of the letters' size)
  highlight             None or {"color", "style": "" / "box", "animation": "" / "pop"}: the spoken word lit
  emphasis              None or {"color", "font": "" / "serif", "scale", "gradient", "every_ms"}: one key word
  words                 words a card (1-6; 0 keeps the lines as they are)
  position              chest / lower / middle / upper
  enter, enter_ms       pop / fade / rise / typewriter / none, and how long
  exit, exit_ms         fade / none

The owner can change a style's main options (OPTIONS) without making a new style: font, size, colours, outline,
shadow, box, place, words a card, animation in / out, spoken-word colour, capitals, key-word colour.

Commands (attached to the Editor by attach(); command_catalog lists them):
  captions.apply_style  Editor.apply_caption_style(style, clip_ids=None, track_id="", options=None) - ONE undo
  captions.styles       Editor.caption_styles() - the ids, names and one line each (nothing changes)

For the compiler: ``payload(style_id, project)`` is a captions.insert_template payload in the style's look, and a
captions.apply_style step after it splits the lines into word cards, marks the key words and adds the motion.
``style_for_words(words)`` picks a style id from the owner's own words ("bold", "calm bayan", "karaoke", ...).
"""

from __future__ import annotations

from copy import deepcopy
import math
import re

import fonts

STOCK = fonts.STOCK_FAMILY
SANS = fonts.ENGLISH_FONT
# The English words of every caption style that names no font of its own: the heavy, clean sans of the trending
# Shorts (the owner's 4/10 of 2 Dec 2026 named "the captions' appearance"; Noto Sans looked plain beside his
# training batch). Urdu words keep their Nastaliq (urdu_font).
CAPTION = fonts.CAPTION_FONT
NASTALIQ = fonts.URDU_FONT
POSITIONS = ("chest", "lower", "middle", "upper")
ENTERS = ("pop", "fade", "rise", "typewriter", "none")
EXITS = ("fade", "none")
BOXES = ("none", "lines", "words", "full")
# Where a caption's middle sits, as a share of the frame's height (vertical / landscape). Vertical: chest height
# (the rule book: 55-65 % down), never in the bottom fifth (the platform's buttons).
PLACES = {"vertical": {"upper": 0.24, "middle": 0.45, "chest": 0.60, "lower": 0.69},
          "landscape": {"upper": 0.16, "middle": 0.50, "chest": 0.80, "lower": 0.86}}
SIDE_MARGIN = {"vertical": 0.12, "landscape": 0.10}
LANDSCAPE_SIZE = 1.15
KEY_WORD_EVERY_MS = 4000   # One key word about every 4-6 s (rule book keyword_colour), not on every card.
MIN_CARD_MS = 700          # A word card shorter than this joins its neighbour (the rule "Caption duration": 0.7 s).
PUNCTUATION_END = ".,!?;:،۔؟"
DEFAULT_STYLE = "word_pop"

_BASE = {"font": CAPTION, "urdu_font": NASTALIQ, "size": 0.045, "urdu_scale": 1.15, "bold": True, "italic": False,
         "all_caps": False, "color": "#ffffff", "stroke": 0.0, "stroke_color": "#000000", "box": None,
         "shadow": {"color": "#000000", "blur": 0.30, "dx": 0.0, "dy": 0.05, "opacity": 0.6},
         "highlight": None, "emphasis": None, "words": 3, "position": "chest", "enter": "pop", "enter_ms": 120,
         "exit": "none", "exit_ms": 0}


def _style(style_id: str, name: str, summary: str, tags: str, **look) -> dict:
    unknown = set(look) - set(_BASE)
    if unknown:
        raise ValueError(f"Unknown caption style keys: {sorted(unknown)}")
    return {"id": style_id, "name": name, "summary": summary, "tags": tuple(tags.split()), **deepcopy(_BASE), **look}


STYLES: dict[str, dict] = {style["id"]: style for style in (
    _style("word_pop", "Word Pop", "3 words a card, white bold with a soft shadow, one key word big in amber; pops in.",
           "shorts pop word bold default energetic modern amber",
           emphasis={"color": "#ff9a1f", "font": "", "scale": 1.7, "gradient": "", "glow": 0.35,
                     "every_ms": KEY_WORD_EVERY_MS}),
    _style("karaoke", "Karaoke Highlight", "4 words a line, white bold with an outline; the spoken word turns yellow.",
           "karaoke highlight spoken word yellow follow lyrics nasheed outline",
           words=4, stroke=0.07, shadow={"color": "#000000", "blur": 0.2, "dx": 0.0, "dy": 0.04, "opacity": 0.5},
           highlight={"color": "#ffd54a", "style": "", "animation": ""}, enter="fade", enter_ms=100),
    _style("active_box", "Active Word Box", "3 words a card; the spoken word sits on a violet box that pops.",
           "box active word highlight pill modern submagic violet pop",
           highlight={"color": "#7c4dff", "style": "box", "animation": "pop"}, enter="fade", enter_ms=80),
    _style("bold_caps", "Bold Caps", "2 words a card in heavy capitals with a thick outline; the spoken word yellow.",
           "bold caps capital hormozi loud strong outline energetic heavy business",
           font="Anton", size=0.058, all_caps=True, stroke=0.09,
           shadow={"color": "#000000", "blur": 0.12, "dx": 0.0, "dy": 0.08, "opacity": 0.85},
           highlight={"color": "#ffe14d", "style": "", "animation": ""}, words=2, enter="fade", enter_ms=60),
    _style("clean_nastaliq", "Clean Nastaliq", "Urdu in Noto Nastaliq, white with a soft wide shadow, 5 words; fades.",
           "urdu nastaliq clean soft shadow simple bayan elegant",
           font=SANS, bold=False, size=0.046, urdu_scale=1.2, words=5,
           shadow={"color": "#000000", "blur": 0.45, "dx": 0.0, "dy": 0.04, "opacity": 0.75},
           enter="fade", enter_ms=150, exit="fade", exit_ms=120),
    _style("urdu_english", "Urdu over English", "Two languages: the Urdu line big on top, the English line under it.",
           "bilingual two languages urdu english translation both stacked",
           bold=False, size=0.044, urdu_scale=1.2, words=0, color="#ffffff",
           shadow={"color": "#000000", "blur": 0.4, "dx": 0.0, "dy": 0.04, "opacity": 0.75},
           enter="fade", enter_ms=200, exit="fade", exit_ms=150),
    _style("calm_bayan", "Calm Bayan", "Quiet cream lines, no colours or pops; slow fades for a talk or a bayan.",
           "calm bayan talk lecture quiet minimal islamic soft slow cream",
           bold=False, size=0.038, color="#f6efe0", words=0, position="lower",
           shadow={"color": "#000000", "blur": 0.35, "dx": 0.0, "dy": 0.04, "opacity": 0.7},
           enter="fade", enter_ms=300, exit="fade", exit_ms=250),
    _style("neon_glow", "Neon Glow", "2 words a card in wide capitals with a cyan glow; the key word cyan.",
           "neon glow cyan night tech gaming futuristic bright",
           font="Krona One", size=0.042, all_caps=True, bold=False, words=2,
           shadow={"color": "#22e4ff", "blur": 0.45, "dx": 0.0, "dy": 0.0, "opacity": 1.0},
           emphasis={"color": "#22e4ff", "font": "", "scale": 1.3, "gradient": "", "glow": 0.3,
                     "every_ms": KEY_WORD_EVERY_MS}),
    _style("serif_accent", "Serif Key Word", "Small white words; one key word big in a cream italic serif; rises in.",
           "serif italic elegant key word cream premium story b1v03 classy",
           size=0.040, words=3,
           emphasis={"color": "#f4e4c1", "font": "serif", "scale": 2.2, "gradient": "", "every_ms": KEY_WORD_EVERY_MS},
           enter="rise", enter_ms=160),
    _style("boxed_line", "Boxed Line", "One line on a rounded dark box, easy to read on busy footage.",
           "box boxed background dark readable busy subtitle line",
           bold=False, size=0.040, words=6, box={"style": "lines", "color": "#101010", "opacity": 0.72},
           shadow=None, enter="fade", enter_ms=120, exit="fade", exit_ms=100),
    _style("gradient_word", "Gradient Key Word", "3 words a card; one key word big with an amber to pink gradient.",
           "gradient colourful key word pink amber vibrant",
           emphasis={"color": "#ffb000", "font": "", "scale": 1.8, "gradient": "#ff3d7f",
                     "every_ms": KEY_WORD_EVERY_MS}),
    _style("typewriter", "Typewriter", "The letters type in on a dark box, 5 words a card.",
           "typewriter typing type letters reveal box story",
           bold=False, size=0.040, color="#f3ead7", words=5, box={"style": "lines", "color": "#000000",
                                                                   "opacity": 0.6},
           shadow=None, enter="typewriter", enter_ms=600),
    _style("word_chips", "Word Chips", "Every word on a white chip; the spoken word's chip turns amber.",
           "chips box words white modern clean pill highlight",
           color="#111111", words=3, box={"style": "words", "color": "#ffffff", "opacity": 0.95}, shadow=None,
           highlight={"color": "#ffb21e", "style": "box", "animation": ""}, enter="fade", enter_ms=80),
    _style("gold_caps", "Gold Key Phrase", "Small white capitals; the key word huge in gold heavy capitals that glow.",
           "gold caps key phrase glow heavy big word luxury real estate premium",
           size=0.034, all_caps=True, words=3,
           emphasis={"color": "#ffc229", "font": "Anton", "scale": 2.4, "gradient": "", "glow": 0.3,
                     "every_ms": KEY_WORD_EVERY_MS}),
    _style("clean_white", "Clean White", "4 words a card, plain white with a light shadow; quiet and safe.",
           "clean white simple plain minimal safe default",
           words=4, enter="fade", enter_ms=80),
)}

# The options the owner may change on any style (the panel's Style options and captions.apply_style's options).
OPTIONS = {
    "font": "a font family (Cutroom's own fonts or an installed one); Urdu words keep a Nastaliq",
    "urdu_font": "the Urdu font: Noto Nastaliq Urdu or Gulzar",
    "size": "letter size as a share of the frame's height, 0.02 to 0.12",
    "color": "the letters' colour #rrggbb",
    "stroke": "outline width as a share of the letter size, 0 to 0.2 (0 = none)",
    "stroke_color": "outline colour #rrggbb",
    "shadow": "true / false: the soft shadow",
    "box": "none, lines (a box per line), words (a box per word) or full (the whole caption box)",
    "box_color": "box colour #rrggbb",
    "position": "chest, lower, middle or upper",
    "words": "words a card, 1 to 6 (0 keeps the lines)",
    "enter": "pop, fade, rise, typewriter or none",
    "exit": "fade or none",
    "highlight": "true / false: light the spoken word",
    "highlight_color": "the spoken word's colour #rrggbb",
    "all_caps": "true / false: capital letters (English)",
    "accent": "the key word's colour #rrggbb",
    "key_words": "true / false: one big key word about every 4 seconds",
}
_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


def style_ids() -> list[str]:
    return list(STYLES)


def get(style_id: str) -> dict:
    """A copy of the style ``style_id``; refused with the list of ids for an unknown one."""
    if style_id not in STYLES:
        raise ValueError(f"Unknown caption style \"{style_id}\". Choose one of: {', '.join(STYLES)}.")
    return deepcopy(STYLES[style_id])


def describe() -> list[dict]:
    """[{id, name, summary}] of every style, in the library's order (captions.styles)."""
    return [{"id": style["id"], "name": style["name"], "summary": style["summary"]} for style in STYLES.values()]


def _flag(value, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"The option {name} is true or false.")
    return value


def _colour(value, name: str) -> str:
    if not isinstance(value, str) or not _COLOUR.fullmatch(value):
        raise ValueError(f"The option {name} is a colour like #ffd54a.")
    return value.lower()


def _share(value, name: str, low: float, high: float) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"The option {name} is a number from {low:g} to {high:g}.")
    return float(value)


def resolve(style_id: str, options: dict | None = None) -> dict:
    """The style with the owner's ``options`` (OPTIONS) applied; every option checked."""
    spec = get(style_id)
    options = dict(options or {})
    unknown = set(options) - set(OPTIONS)
    if unknown:
        raise ValueError(f"Unknown caption style option(s): {', '.join(sorted(unknown))}. "
                         f"The options are: {', '.join(OPTIONS)}.")
    for name, value in options.items():
        if name in ("font", "urdu_font"):
            if not isinstance(value, str) or not value.strip() or len(value) > 100 or "\0" in value:
                raise ValueError(f"The option {name} is a font name.")
            spec[name] = value.strip()
        elif name == "size":
            spec["size"] = _share(value, name, 0.02, 0.12)
        elif name in ("color", "stroke_color"):
            spec[name] = _colour(value, name)
        elif name == "stroke":
            spec["stroke"] = _share(value, name, 0.0, 0.2)
        elif name == "shadow":
            if not _flag(value, name):
                spec["shadow"] = None
            elif spec["shadow"] is None:
                spec["shadow"] = deepcopy(_BASE["shadow"])
        elif name == "box":
            if value not in BOXES:
                raise ValueError(f"The option box is one of: {', '.join(BOXES)}.")
            if value == "none":
                spec["box"] = None
            else:
                box = spec["box"] or {"color": "#101010", "opacity": 0.72}
                spec["box"] = {**box, "style": "" if value == "full" else value}
        elif name == "box_color":
            spec["box"] = {**(spec["box"] or {"style": "lines", "opacity": 0.72}), "color": _colour(value, name)}
        elif name == "position":
            if value not in POSITIONS:
                raise ValueError(f"The option position is one of: {', '.join(POSITIONS)}.")
            spec["position"] = value
        elif name == "words":
            if type(value) is not int or not 0 <= value <= 6:
                raise ValueError("The option words is a whole number from 0 (keep the lines) to 6.")
            spec["words"] = value
        elif name == "enter":
            if value not in ENTERS:
                raise ValueError(f"The option enter is one of: {', '.join(ENTERS)}.")
            spec["enter"] = value
            spec["enter_ms"] = spec["enter_ms"] or (600 if value == "typewriter" else 120)
        elif name == "exit":
            if value not in EXITS:
                raise ValueError(f"The option exit is one of: {', '.join(EXITS)}.")
            spec["exit"] = value
            spec["exit_ms"] = spec["exit_ms"] or 120
        elif name == "highlight":
            if not _flag(value, name):
                spec["highlight"] = None
            elif spec["highlight"] is None:
                spec["highlight"] = {"color": "#ffd54a", "style": "", "animation": ""}
        elif name == "highlight_color":
            spec["highlight"] = {**(spec["highlight"] or {"style": "", "animation": ""}),
                                 "color": _colour(value, name)}
        elif name == "all_caps":
            spec["all_caps"] = _flag(value, name)
        elif name == "accent":
            spec["emphasis"] = {**(spec["emphasis"] or {"font": "", "scale": 1.7, "gradient": "",
                                                        "every_ms": KEY_WORD_EVERY_MS}),
                                "color": _colour(value, name)}
        elif name == "key_words":
            if not _flag(value, name):
                spec["emphasis"] = None
            elif spec["emphasis"] is None:
                spec["emphasis"] = {"color": "#ffb21e", "font": "", "scale": 1.7, "gradient": "",
                                    "every_ms": KEY_WORD_EVERY_MS}
    return spec


# ----------------------------------------------------------------------------- the look of one caption
def _shape(project) -> str:
    return "vertical" if project.height > project.width else "landscape"


def _script(text: str) -> str:
    """"ur" (Urdu), "ar" (other Arabic-script words only) or "en"."""
    if fonts.is_urdu(text):
        return "ur"
    from caption_restyle import _ARABIC_LETTER
    if _ARABIC_LETTER.search(text) and not re.search(r"[A-Za-z]", text):
        return "ar"
    return "en"


def letter_size(spec: dict, project, text: str = "") -> float:
    """The letters' pixel size of a caption with ``text`` in ``spec`` on ``project``'s frame."""
    size = float(spec["size"]) * float(project.height)
    if _shape(project) == "landscape":
        size *= LANDSCAPE_SIZE
    if _script(text) in ("ur", "ar"):
        size *= float(spec["urdu_scale"])
    return round(size, 1)


def caption_box(spec: dict, project, text: str = "", place: str | None = None) -> tuple[float, float, float, float]:
    """(x, y, width, height) of a caption's box: centred sideways inside the margins, its middle at the style's
    place (``place`` overrides it), tall enough for two lines (two and a half for Urdu's tall letters and a big key
    word), and never into the bottom fifth of a vertical video."""
    shape = _shape(project)
    width, height = float(project.width), float(project.height)
    size = letter_size(spec, project, text)
    scale = float((spec.get("emphasis") or {}).get("scale", 1.0) or 1.0)
    lines = 2.9 if _script(text) in ("ur", "ar") else 2.4
    box_h = min(height * 0.4, size * (lines + max(0.0, scale - 1.0)))
    margin = SIDE_MARGIN[shape]
    middle = PLACES[shape][place or spec["position"]] * height
    top = middle - box_h / 2
    if shape == "vertical":
        top = min(top, 0.78 * height - box_h)  # Above the platform's buttons.
    top = max(0.04 * height, top)
    return round(margin * width, 1), round(top, 1), round((1 - 2 * margin) * width, 1), round(box_h, 1)


def style_graphic(spec: dict, project, text: str, base=None):
    """The Graphic of one caption with ``text`` in ``spec`` (``base``: the caption's current graphic, whose words,
    word times and key-word marks are kept)."""
    from effects import Graphic
    script = _script(text)
    size = letter_size(spec, project, text)
    x, y, w, h = caption_box(spec, project, text)
    family = spec["urdu_font"] if script == "ur" else fonts.ARABIC_FONT if script == "ar" else spec["font"]
    graphic = Graphic(kind="text", text=text, x=x, y=y, width=w, height=h, font_family=family, font_size=size,
                      bold=bool(spec["bold"]), italic=bool(spec["italic"]), alignment="center", color=spec["color"],
                      all_caps=bool(spec["all_caps"]) and script == "en")
    if spec["stroke"]:
        graphic.stroke_width = round(max(1.0, float(spec["stroke"]) * size), 1)
        graphic.stroke_color = spec["stroke_color"]
        graphic.stroke_outside = True
    box = spec.get("box")
    if box:
        graphic.background = box["color"]
        graphic.box_style = box.get("style", "lines")
        graphic.box_opacity = float(box.get("opacity", 1.0))
    shadow = spec.get("shadow")
    if shadow:
        graphic.shadow_color = shadow["color"]
        graphic.shadow_blur = round(float(shadow["blur"]) * size, 1)
        graphic.shadow_dx = round(float(shadow["dx"]) * size, 1)
        graphic.shadow_dy = round(float(shadow["dy"]) * size, 1)
        graphic.shadow_opacity = float(shadow["opacity"])
    light = spec.get("highlight")
    if light:
        graphic.highlight_color = light["color"]
        graphic.highlight_style = light.get("style", "")
        graphic.highlight_animation = light.get("animation", "")
    accent = spec.get("emphasis")
    if accent:
        graphic.emphasis_color = accent["color"]
        chosen = accent.get("font", "")
        graphic.emphasis_font = fonts.SERIF_ACCENT_FONT if chosen == "serif" else chosen
        graphic.emphasis_scale = float(accent.get("scale", 1.0))
        graphic.emphasis_gradient = accent.get("gradient", "")
        graphic.emphasis_glow = round(float(accent.get("glow", 0.0)) * size, 1)
    graphic.caption_style = spec["id"]
    balance_lines(graphic)
    _fit_height(graphic, project, y + h / 2)
    if base is not None:
        graphic.word_times = deepcopy(base.word_times)
        graphic.emphasis_words = list(base.emphasis_words) if accent else []
        fit_words_in(graphic, project)
    return graphic


def _fit_height(graphic, project, middle: float) -> None:
    """Make the caption's box tall enough for all its lines (a long line wraps; a cut-off line was one of the
    things that "did not work"), keeping its middle where the style puts it and above a vertical video's buttons.
    The laid-out text decides when Qt is running; otherwise the letters are counted."""
    needed = _needed_height(graphic)
    if needed <= graphic.height:
        return
    height = float(project.height)
    graphic.height = round(min(height * 0.6, needed), 1)
    top = middle - graphic.height / 2
    if project.height > project.width:
        top = min(top, BUTTONS_LINE * height - graphic.height)
    graphic.y = round(max(0.03 * height, top), 1)


BUTTONS_LINE = 0.78     # A vertical video's caption box ends above this share of its height (the platform buttons).
KEPT_SMALLEST = 0.6     # A caption kept at its own place may shrink to this share of its font to fit under it.


def _needed_height(graphic) -> float:
    """The box height all the caption's lines need: the laid-out text when Qt is running, else the letters counted."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is not None:
        from graphics_renderer import text_document
        document, _top = text_document(graphic)
        needed = document.size().height()
    else:
        per_line = max(1, int(graphic.width / (0.55 * graphic.font_size)))
        needed = math.ceil(len(graphic.text) / per_line) * graphic.font_size * 1.45
    return needed + 0.3 * graphic.font_size


def keep_place(graphic, project, place_y: float) -> None:
    """A caption placed on its own (moved off a face) keeps its height - and its box still ends above a vertical
    video's buttons: its font shrinks (to KEPT_SMALLEST) until it fits the room under its place, and only then is it
    moved up. The proof run of 1 Dec 2026: a Clean Nastaliq box of a line moved off the face grew to 562 px, reached
    the buttons, and the rule refused the style for EVERY caption; moving it up first would put it on the face."""
    height = float(project.height)
    floor = BUTTONS_LINE * height if project.height > project.width else height
    top = max(0.0, float(place_y))
    smallest = graphic.font_size * KEPT_SMALLEST
    while top + graphic.height > floor and graphic.font_size * 0.9 >= smallest:
        scale = 0.9
        graphic.font_size = round(graphic.font_size * scale, 2)
        if graphic.stroke_width:
            graphic.stroke_width = round(max(1.0, graphic.stroke_width * scale), 1)
        graphic.height = round(min(height * 0.6, _needed_height(graphic)), 1)
    graphic.y = round(min(top, max(0.0, floor - graphic.height)), 1)


# ----------------------------------------------------------------------------- the lines of one caption
def _lines(graphic) -> list[str]:
    """The caption's lines as they are drawn (graphics_renderer.text_document: the font, the box's width, a big key
    word on its own line). Needs Qt running."""
    from graphics_renderer import text_document
    document, _top = text_document(graphic)
    document.size()  # Lays the text out.
    found = []
    block = document.begin()
    while block.isValid():
        layout, text = block.layout(), block.text()
        for number in range(layout.lineCount()):
            line = layout.lineAt(number)
            found.append(text[line.textStart():line.textStart() + line.textLength()])
        block = block.next()
    return found


def orphan(graphic) -> bool:
    """Whether the caption, as drawn, leaves one word alone on its last line (the owner's proof, 20 Nov 2026:
    "... کہ / اے", "... میں / جا"). A big key word on its own line is the style's design, not an orphan."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None or len(graphic.text.split()) < 3:
        return False
    from graphics_renderer import laid_out_text
    if laid_out_text(graphic) != graphic.text:
        return False
    lines = [line for line in _lines(graphic) if line.split()]
    return len(lines) >= 2 and len(lines[-1].split()) == 1


def _widest(graphic) -> float:
    """The width of the caption's widest drawn line (a word longer than the box overflows it). Needs Qt."""
    from graphics_renderer import text_document
    document, _top = text_document(graphic)
    document.size()
    widest = 0.0
    block = document.begin()
    while block.isValid():
        layout = block.layout()
        for number in range(layout.lineCount()):
            widest = max(widest, layout.lineAt(number).naturalTextWidth())
        block = block.next()
    return widest


def fit_words_in(graphic, project) -> None:
    """Every word inside the caption's box (proof run 4, 2 Dec 2026: the big key word "clients" was marked after its
    box had been balanced narrow, and the frame cut it): a word wider than the box widens it, centred, up to the
    frame's side margins; still too wide, the key word is drawn smaller (never under KEY_WORD_LEAST_SCALE), then the
    letters (to KEPT_SMALLEST of their size). Needs Qt."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None or _widest(graphic) <= graphic.width + 1.0:
        return
    margin = SIDE_MARGIN[_shape(project)] * project.width
    room = project.width - 2 * margin
    centre = float(graphic.x) + float(graphic.width) / 2
    graphic.width = round(min(room, _widest(graphic) + 2.0), 1)
    graphic.x = round(min(max(margin, centre - graphic.width / 2), project.width - margin - graphic.width), 1)
    while _widest(graphic) > graphic.width + 1.0 and graphic.emphasis_words \
            and graphic.emphasis_scale > KEY_WORD_LEAST_SCALE:
        graphic.emphasis_scale = round(max(KEY_WORD_LEAST_SCALE, graphic.emphasis_scale * 0.9), 2)
    smallest = float(graphic.font_size) * KEPT_SMALLEST
    while _widest(graphic) > graphic.width + 1.0 and graphic.font_size * 0.92 >= smallest:
        graphic.font_size = round(graphic.font_size * 0.92, 1)
    _fit_height(graphic, project, float(graphic.y) + float(graphic.height) / 2)


def refit_box(graphic, project) -> None:
    """A caption that took another caption's look (captions.restyle copies the model's box too) fitted again to its
    OWN words: every word inside, the box tall enough for all its lines, its middle kept, above a Short's buttons.
    Proof run 4 (2 Dec 2026): the review restyled every Urdu caption like a one-line one (a 307 px box); the
    second line of "آج میں ایک بہت عجیب" (530 px of text) was cut to "عج"."""
    middle = float(graphic.y) + float(graphic.height) / 2
    fit_words_in(graphic, project)
    _fit_height(graphic, project, middle)


def balance_lines(graphic) -> None:
    """A caption that leaves one word alone on its last line gets the narrowest box (centred where it was) that
    still holds it in as many lines - the lines then share the words evenly ("... کہ / اے" becomes two lines of
    three words), as a typesetter balances a heading. The words and their times never change, so names, honorifics
    and the spoken-word highlight are as before."""
    if not orphan(graphic):
        return
    width, x = float(graphic.width), float(graphic.x)
    count = len([line for line in _lines(graphic) if line.split()])

    def holds() -> bool:
        # As many lines, and no word wider than the box: a long word (or a big key word) never breaks, so Qt lays
        # it past the box's edge and the frame cuts it (proof run 4, 2 Dec 2026: "seriously" and "clients" cut).
        return len([line for line in _lines(graphic) if line.split()]) <= count and _widest(graphic) <= graphic.width
    low, high = width * 0.4, width
    for _step in range(12):
        middle = (low + high) / 2
        graphic.width = middle
        if holds():
            high = middle
        else:
            low = middle
    graphic.width = round(min(width, high + 1.0), 1)
    if orphan(graphic) or not holds():
        graphic.width = width  # No better split: as it was.
        return
    graphic.x = round(x + (width - graphic.width) / 2, 1)


KEY_WORD_LEAST_SCALE = 1.2  # A key word made smaller to keep its caption off the face is never smaller than this.

# ONE line a caption card (the owner on proof run 4, 2 Dec 2026: "almost all captions come in 2 lines" - a 3-word
# card wrapped, and a big key word took a line of its own, so 2-3 lines stood over his chest).
ONE_LINE_KEY_SCALE = 1.35   # A key word in a card of several words stays in the line (graphics_renderer.OWN_LINE_SCALE
ONE_LINE_LEAST_SCALE = 1.1  # ... is 1.5); made smaller down to this one before the line may break.
ONE_LINE_SMALLEST = 0.8     # A card of one word too wide for the line: its letters shrink to this share, no less.
SPLIT_SHORTEST_MS = 250     # A wrapping card splits in two only when both halves show at least this long.


def drawn_lines(graphic) -> int:
    """How many lines the caption takes as drawn (1 without Qt: nothing can be measured)."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return 1
    return len([line for line in _lines(graphic) if line.split()])


def _halves(start: int, end: int, text: str, own: list) -> list[tuple]:
    """A card's two halves in time, split between words where the letters are most even: [(start, end, text,
    word times)] in caption time (the word times of each half from its own start); [] when a half would show
    shorter than SPLIT_SHORTEST_MS or the card has one word."""
    words = text.split()
    if len(words) < 2:
        return []
    total = sum(len(word) for word in words)
    best = min(range(1, len(words)), key=lambda cut: abs(sum(len(word) for word in words[:cut]) * 2 - total))
    if own and len(own) == len(words):
        at = start + int(own[best][0])
    else:
        at = start + int((end - start) * sum(len(word) + 1 for word in words[:best]) / max(1, total + len(words)))
    if at - start < SPLIT_SHORTEST_MS or end - at < SPLIT_SHORTEST_MS:
        return []
    first = [list(item) for item in own[:best]] if own else []
    second = [[max(0, int(low) - (at - start)), max(0, int(high) - (at - start))] for low, high in own[best:]] \
        if own else []
    return [(start, at, " ".join(words[:best]), first), (at, end, " ".join(words[best:]), second)]


def one_line_cards(pieces: list, make) -> list:
    """The cards with each one that wraps (``make(text)``: its graphic) split in two in time between its words,
    again until every card is one line or cannot split (a half would show under SPLIT_SHORTEST_MS)."""
    done, queue = [], list(pieces)
    while queue:
        piece = queue.pop(0)
        halves = _halves(*piece) if drawn_lines(make(piece[2])) > 1 else []
        if halves:
            queue[:0] = halves
        else:
            done.append(piece)
    return done


def keep_one_line(graphic) -> None:
    """A card that wraps once its key word is marked stays one line: the key word stays in the line
    (ONE_LINE_KEY_SCALE) and gets smaller down to ONE_LINE_LEAST_SCALE, then the letters down to ONE_LINE_SMALLEST
    of their size; one that still wraps keeps that look (fit_words_in and balance_lines then lay it out)."""
    if drawn_lines(graphic) <= 1:
        return
    if graphic.emphasis_words and graphic.emphasis_scale > ONE_LINE_KEY_SCALE:
        graphic.emphasis_scale = ONE_LINE_KEY_SCALE
    while drawn_lines(graphic) > 1 and graphic.emphasis_words and graphic.emphasis_scale > ONE_LINE_LEAST_SCALE:
        graphic.emphasis_scale = round(max(ONE_LINE_LEAST_SCALE, graphic.emphasis_scale * 0.92), 2)
    size = float(graphic.font_size)
    while drawn_lines(graphic) > 1 and graphic.font_size * 0.94 >= size * ONE_LINE_SMALLEST:
        graphic.font_size = round(graphic.font_size * 0.94, 1)
    if drawn_lines(graphic) > 1:
        graphic.font_size = size  # It cannot be one line: its own size, laid out on two.


def text_edges(graphic) -> tuple[float, float]:
    """(top, bottom) of the caption's drawn text on the frame (the text sits in the middle of its box). Needs Qt."""
    from graphics_renderer import text_document
    document, top = text_document(graphic)
    return graphic.y + top, graphic.y + top + document.size().height()


def keep_off_face(graphic, project, plain: tuple[float, float]) -> None:
    """A caption whose key word grew (a bigger word, on its own line) keeps the edge of its text nearer the face
    where the plain caption had it (``plain``: its text's (top, bottom) without the key word): below the frame's
    middle the first line stays and the box grows down, above it the last line stays and it grows up - never round
    its middle onto his mouth and beard (the owner's proof, 20 Nov 2026: IMG_7188's "VIDEO / EDITOR / MAKE"). On a
    vertical video it stays above the platform's buttons: the key word gets smaller first (to KEY_WORD_LEAST_SCALE),
    and only then does the box move toward the face."""
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is None:
        return
    from graphics_renderer import text_document
    height = float(project.height)
    floor = 0.78 * height if project.height > project.width else 0.97 * height
    ceiling = 0.03 * height
    below = (plain[0] + plain[1]) / 2 >= height / 2
    pad = 0.15 * graphic.font_size

    def needed() -> float:
        document, _top = text_document(graphic)
        return document.size().height() + 2 * pad

    size = needed()
    if below:
        while plain[0] - pad + size > floor and graphic.emphasis_scale > KEY_WORD_LEAST_SCALE:
            graphic.emphasis_scale = round(max(KEY_WORD_LEAST_SCALE, graphic.emphasis_scale * 0.9), 2)
            size = needed()
        top = min(plain[0] - pad, floor - size)
    else:
        while plain[1] + pad - size < ceiling and graphic.emphasis_scale > KEY_WORD_LEAST_SCALE:
            graphic.emphasis_scale = round(max(KEY_WORD_LEAST_SCALE, graphic.emphasis_scale * 0.9), 2)
            size = needed()
        top = max(plain[1] + pad - size, ceiling)
    graphic.height = round(min(height * 0.6, size), 1)
    graphic.y = round(max(ceiling, top), 1)


def payload(style_id: str, project, options: dict | None = None) -> dict:
    """A captions.insert_template payload ({"graphic", "effects"}) in the style's look for ``project``'s frame. The
    word cards, key words and motion come from a captions.apply_style step after it."""
    from dataclasses import asdict
    spec = resolve(style_id, options)
    graphic = style_graphic(spec, project, "Caption")
    graphic.text = "Caption"
    return {"graphic": asdict(graphic), "effects": []}


# ----------------------------------------------------------------------------- word cards
def _groups(words: list[str], size: int) -> list[list[int]]:
    """Word positions split into cards of at most ``size`` words: as even as possible, a card ends after a word
    with a full stop or a comma when it can, and no single word is left alone at the end."""
    count = len(words)
    if size <= 0 or count <= size:
        return [list(range(count))]
    cards, current = [], []
    target = math.ceil(count / math.ceil(count / size))
    for index, word in enumerate(words):
        current.append(index)
        left = count - index - 1
        ends = word[-1:] in PUNCTUATION_END and len(current) >= 2
        if len(current) >= target or (ends and left != 1) or len(current) >= size:
            if left == 1 and len(current) < size:
                continue  # Take the last word along rather than leaving it alone.
            cards.append(current)
            current = []
    if current:
        if len(current) == 1 and cards and len(cards[-1]) < size + 1:
            cards[-1].extend(current)
        else:
            cards.append(current)
    return cards


CUT_GAP_FRAMES = 2   # The rule "Captions and shot changes": a caption ending at a cut ends 2 frames before it ...
CUT_REACH_FRAMES = 6  # ... and this many frames after a cut still counts as "at the cut" (rules_engine's check).


def clear_of_cuts(starts: list[int], duration_ms: int, cuts, frame_ms: float) -> list[int]:
    """The card starts (caption time; the first is 0) with each change of card that falls a frame or two from a
    hard picture cut (``cuts``, caption time) moved to CUT_GAP_FRAMES before it - or, when the card before would
    then be shorter than MIN_CARD_MS, just past the cut's reach - so a card never ends 2 frames into a new shot
    (20 Nov 2026: IMG_7233's caption style was refused whole for it). A change no place fits stays."""
    starts = list(starts)
    gap, reach = CUT_GAP_FRAMES * frame_ms, CUT_REACH_FRAMES * frame_ms
    for number in range(1, len(starts)):
        change = starts[number]
        cut = next((cut for cut in cuts if cut - gap < change <= cut + reach
                    and not cut - gap - frame_ms / 2 <= change <= cut - gap + frame_ms / 2), None)
        if cut is None:
            continue
        low = starts[number - 1] + MIN_CARD_MS
        high = (starts[number + 1] if number + 1 < len(starts) else duration_ms) - MIN_CARD_MS
        for place in (int(round(cut - gap)), int(math.floor(cut + reach)) + 1):
            if low <= place <= high:
                starts[number] = place
                break
    return starts


def cards(text: str, times: list, duration_ms: int, size: int, *, cuts=(), frame_ms: float = 1000 / 30
          ) -> list[tuple[int, int, str, list]]:
    """A caption (``text`` with ``times``: one [start, end] per word in caption time, or []) split into word cards:
    [(start_ms, end_ms, words, word times)] in caption time, end to end over ``duration_ms``. A card starts where
    its first word is spoken (the first at 0) and lasts until the next one; cards shorter than MIN_CARD_MS join the
    one before. Without word times the words share the time by their letters. ``cuts``: hard picture cuts inside the
    caption (caption time) - no card changes a frame or two from one (clear_of_cuts)."""
    words = text.split()
    if not words:
        return [(0, duration_ms, text, [])]
    if not times or len(times) != len(words):
        total = sum(len(word) + 1 for word in words)
        times, cursor = [], 0.0
        for word in words:
            span = duration_ms * (len(word) + 1) / total
            times.append([round(cursor), round(cursor + span)])
            cursor += span
        timed = False
    else:
        timed = True
    groups = _groups(words, size)
    starts = [0] + [max(0, min(duration_ms, int(times[group[0]][0]))) for group in groups[1:]]
    if cuts and len(starts) > 1:
        starts = clear_of_cuts(starts, duration_ms, sorted(cuts), frame_ms)
    made = []
    for number, group in enumerate(groups):
        start = starts[number]
        end = starts[number + 1] if number + 1 < len(groups) else duration_ms
        if made and (end - start < MIN_CARD_MS or start <= made[-1][0]):
            last = made.pop()
            group = last[3] + group
            start = last[0]
        made.append((start, end, " ".join(words[i] for i in group), group))
    if len(made) > 1 and made[-1][1] - made[-1][0] < MIN_CARD_MS:
        last = made.pop()
        previous = made.pop()
        made.append((previous[0], last[1], previous[2] + " " + last[2], previous[3] + last[3]))
    result = []
    for start, end, card_text, group in made:
        own = []
        if timed:
            previous = 0
            for index in group:
                first = max(previous, min(end - start, max(0, int(times[index][0]) - start)))
                last = max(first, min(end - start, int(times[index][1]) - start))
                own.append([first, last])
                previous = first
        result.append((start, end, card_text, own))
    return result


# ----------------------------------------------------------------------------- motion
def _is_style_motion(effect, clip) -> bool:
    """Whether ``effect`` is caption-style motion: a Fade, or a Transform whose only keys move opacity, size or
    height at the caption's start or end (a style's pop, rise or fade) with nothing else changed."""
    from effects import EFFECT_SPECS
    if effect.kind == "fade":
        return True
    if effect.kind != "transform":
        return False
    defaults = EFFECT_SPECS["transform"]["defaults"]
    if any(effect.params.get(name, value) != value for name, value in defaults.items()
           if name not in ("anchor_x", "anchor_y", "opacity", "scale", "y")):
        return False
    if set(effect.keyframes) - {"opacity", "scale", "y"} or not any(effect.keyframes.values()):
        return False
    first, last = clip.effect_offset_ms, clip.effect_offset_ms + clip.duration_ms
    return all(key.time_ms <= first + 700 or key.time_ms >= last - 700
               for keys in effect.keyframes.values() for key in keys)


def motion_effects(spec: dict, graphic, duration_ms: int, project) -> list:
    """The style's way in and out for a caption lasting ``duration_ms`` (effect clock from 0): a Fade for fades,
    a Transform for a pop (85 % -> 100 %, a small overshoot) or a rise (from 3 % of the height lower)."""
    from easing import preset_curve
    from effects import Keyframe, new_effect
    made = []
    enter, enter_ms = spec["enter"], int(spec["enter_ms"] or 0)
    exit_ms = int(spec["exit_ms"] or 0) if spec["exit"] == "fade" else 0
    enter_ms = max(0, min(enter_ms, duration_ms // 3))
    exit_ms = max(0, min(exit_ms, duration_ms // 3))
    fade_in = enter_ms if enter in ("fade", "rise", "pop") else 0
    if enter == "pop":
        fade_in = max(1, round(enter_ms * 0.6)) if enter_ms else 0
    if fade_in or exit_ms:
        fade = new_effect("fade")
        fade.params.update(in_ms=fade_in, out_ms=exit_ms, end_ms=duration_ms)
        made.append(fade)
    if enter in ("pop", "rise") and enter_ms >= 2:
        move = new_effect("transform")
        move.params["anchor_x"] = round(min(1.0, max(0.0, (graphic.x + graphic.width / 2) / project.width)), 4)
        move.params["anchor_y"] = round(min(1.0, max(0.0, (graphic.y + graphic.height / 2) / project.height)), 4)
        if enter == "pop":
            move.keyframes["scale"] = [Keyframe(0, 0.85, "cubic", preset_curve("Back-out")),
                                       Keyframe(enter_ms, 1.0)]
        else:
            move.keyframes["y"] = [Keyframe(0, round(0.03 * project.height, 1), "cubic", preset_curve("Enter")),
                                   Keyframe(enter_ms, 0.0)]
        made.append(move)
    return made


def _typewriter_speed(text: str, duration_ms: int, enter_ms: int) -> float:
    """Letters a second so the words are all typed within ``enter_ms`` (and within half the caption)."""
    letters = max(1, len(text))
    window = max(80, min(enter_ms or 600, duration_ms // 2))
    return round(min(200.0, max(1.0, letters * 1000 / window)), 2)


# ----------------------------------------------------------------------------- the command
def _protected(project, start: int, end: int) -> bool:
    from caption_translate import _protected_at
    return _protected_at(project, start, end)


def apply_caption_style(self, style: str, clip_ids: list | None = None, track_id: str = "",
                        options: dict | None = None) -> int:
    """captions.apply_style: give captions a style from the library (caption_styles.STYLES; ``options`` change
    its main settings, caption_styles.OPTIONS). Every caption on the Captions tracks, or only ``track_id``'s, or
    only ``clip_ids``. A style with word cards splits each caption into cards of that many words at the moments
    its words are spoken (word timings follow their words); one key word about every 4 seconds is marked when the
    style has key words (never over recitation, never names of Allah or stop words); the way in and out is set.
    Urdu captions get the style's Nastaliq, English ones its Latin font. A caption moved on its own (off a face)
    keeps its height. With "Urdu over English" and two caption tracks, the Urdu track sits on top and the other
    under it. ONE undo. Returns the number of captions after styling."""
    spec = resolve(style, options)

    def change(project) -> int:
        from caption_emphasis import pick_words, topic_counts, _glossary
        from caption_restyle import moved_alone
        from project import Clip, Source, _caption_name, new_id
        tracks = [track for track in self._caption_tracks(project)]
        if track_id:
            tracks = [track for track in tracks if track.id == track_id]
            if not tracks:
                raise ValueError("Choose a Captions track (a video track whose name starts with \"Captions\").")
        ids = {track.id for track in tracks}
        lanes: dict[str, list] = {}
        for clip in project.clips:
            if clip.track_id in ids and not clip.is_group:
                source = project.source(clip.source_id)
                if source.graphic is not None and source.graphic.kind == "text" and source.graphic.text.strip():
                    lanes.setdefault(clip.track_id, []).append(clip)
        if clip_ids is not None:
            if not isinstance(clip_ids, list) or not clip_ids or not all(isinstance(i, str) for i in clip_ids):
                raise ValueError("Give the captions as a list of clip ids, or none for every caption.")
            wanted = set(clip_ids)
            known = {clip.id for lane in lanes.values() for clip in lane}
            if wanted - known:
                raise ValueError("Choose captions: text clips with words on a Captions track.")
            lanes = {key: [clip for clip in lane if clip.id in wanted] for key, lane in lanes.items()}
            lanes = {key: lane for key, lane in lanes.items() if lane}
        if not lanes:
            raise ValueError("There are no captions to style yet. Make them first (Auto Captions, or Captions "
                             "from Transcript).")
        for lane in lanes.values():
            for clip in lane:
                self._unlocked(project, clip.track_id, clip)
        stacked = _stack_places(spec, project, lanes) if spec["id"] == "urdu_english" else {}
        import rules_engine
        frame = rules_engine._frame_ms(project)
        picture_cuts = rules_engine._cuts(project)  # Hard cuts only (a mix's edges are none).
        made: list[tuple] = []   # (clip, graphic, start) of every caption after styling
        for lane_id, lane in lanes.items():
            lane.sort(key=lambda clip: (clip.start_ms, clip.id))
            graphics = [project.source(clip.source_id).graphic for clip in lane]
            kept = dict(zip((clip.id for clip in lane), moved_alone(graphics, project.height)))
            for clip in lane:
                source = self._own_caption_source(project, clip)
                old = source.graphic
                times = self._caption_times(source)
                # Caption time is graphic time minus the clip's In (the word times are graphic time).
                local = [[start - clip.in_ms, end - clip.in_ms] for start, end in times] if times else []
                place_y = float(old.y) if kept.get(clip.id) else None
                lane_spec = stacked.get(lane_id, spec)
                inside = [cut - clip.start_ms for cut in picture_cuts if clip.start_ms < cut < clip.end_ms]
                pieces = cards(old.text, local, clip.duration_ms, int(lane_spec["words"]), cuts=inside,
                               frame_ms=frame)
                if int(lane_spec["words"]) > 0:  # Word cards: one line each.
                    pieces = one_line_cards(pieces, lambda words, own=lane_spec: style_graphic(own, project, words))
                old_marks = list(old.emphasis_words)
                for number, (start, end, text, own_times) in enumerate(pieces):
                    graphic = style_graphic(lane_spec, project, text)
                    graphic.word_times = own_times
                    graphic.emphasis_words = [word for word in old_marks if word in text.split()] \
                        if lane_spec.get("emphasis") else []
                    if lane_spec.get("place_y") is not None:
                        graphic.y = float(lane_spec["place_y"])
                    if place_y is not None:
                        keep_place(graphic, project, place_y)
                    if lane_spec["enter"] == "typewriter":
                        graphic.reveal_cps = _typewriter_speed(text, end - start, int(lane_spec["enter_ms"]))
                    if number == 0:
                        target, target_source = clip, source
                        target.duration_ms = end - start
                        # Keys of the caption's other effects keep their moments on a clock from 0.
                        for effect in target.effects:
                            for keys in effect.keyframes.values():
                                for key in keys:
                                    key.time_ms -= target.effect_offset_ms
                        target.effect_offset_ms = 0
                        target.in_ms = 0
                        target.effects = [effect for effect in target.effects
                                          if not _is_style_motion(effect, target)]
                        extra = [deepcopy(effect) for effect in target.effects]
                    else:
                        target_source = Source(new_id(), "", text[:80], "Graphic", end - start, True, False,
                                               project.width, project.height, graphic=graphic)
                        project.sources.append(target_source)
                        target = Clip(new_id(), target_source.id, clip.track_id, clip.start_ms + start, 0,
                                      end - start)
                        target.effects = deepcopy(extra)
                        for effect in target.effects:
                            effect.id = new_id()
                        project.clips.append(target)
                    if number == 0 and target_source.name in (old.text[:80], _caption_name(old.text)):
                        target_source.name = _caption_name(text)  # A name made from the words follows them.
                    target_source.graphic = graphic
                    target_source.duration_ms = max(target_source.duration_ms, end - start)
                    target.effects.extend(motion_effects(lane_spec, graphic, end - start, project))
                    made.append((target, graphic, lane_spec))
        from PySide6.QtGui import QGuiApplication
        laid_out = QGuiApplication.instance() is not None
        plain = {id(graphic): text_edges(graphic) for _clip, graphic, _spec in made} if laid_out else {}
        _mark_key_words(project, made, pick_words, topic_counts, _glossary())
        for _clip, graphic, own_spec in made:
            if int(own_spec["words"]) > 0 and laid_out:
                keep_one_line(graphic)
            if graphic.emphasis_words:  # A big key word on its own line needs the room - away from the face.
                balance_lines(graphic)
                fit_words_in(graphic, project)
                if laid_out:
                    keep_off_face(graphic, project, plain[id(graphic)])
                else:
                    _fit_height(graphic, project, graphic.y + graphic.height / 2)
        return len(made)

    return self._change(change)


def _stack_places(spec: dict, project, lanes: dict) -> dict:
    """"Urdu over English": the caption track with the most Urdu captions on top (its style), every other track
    right under it in smaller cream letters. {track id: its spec with "place_y"}; {} with one track."""
    if len(lanes) < 2:
        return {}
    def urdu_share(lane):
        texts = [project.source(clip.source_id).graphic.text for clip in lane]
        return sum(fonts.is_urdu(text) for text in texts) / max(1, len(texts))
    order = sorted(lanes, key=lambda key: -urdu_share(lanes[key]))
    top_spec = deepcopy(spec)
    top_text = "اردو"
    x, y, w, h = caption_box(top_spec, project, top_text)
    shift = 0.04 * project.height
    top_spec["place_y"] = round(max(0.04 * project.height, y - shift), 1)
    second = deepcopy(spec)
    second.update(size=round(float(spec["size"]) * 0.72, 4), color="#f3e6c8", bold=False)
    places = {order[0]: top_spec}
    _x, _y, _w, second_h = caption_box(second, project, "English")
    below = top_spec["place_y"] + h * 0.78
    if project.height > project.width:
        below = min(below, 0.78 * project.height - second_h)
    for key in order[1:]:
        own = deepcopy(second)
        own["place_y"] = round(below, 1)
        places[key] = own
    return places


def _mark_key_words(project, made, pick_words, topic_counts, glossary) -> None:
    """One key word about every ``every_ms`` (the style's emphasis) over the styled captions, in time order, never
    over recitation; captions of a style with no key words keep none."""
    with_words = [(clip, graphic, spec) for clip, graphic, spec in made if spec.get("emphasis")]
    for _clip, graphic, spec in made:
        if not spec.get("emphasis"):
            graphic.emphasis_words = []
    if not with_words:
        return
    topics = topic_counts(graphic.text for _clip, graphic, _spec in made)
    terms = glossary.topic_words() if glossary is not None else set()
    candidates = []
    for clip, graphic, spec in with_words:
        old = list(graphic.emphasis_words)
        graphic.emphasis_words = []
        if _protected(project, clip.start_ms, clip.end_ms):
            continue
        words = old[:1] or pick_words(graphic.text, topics=topics, glossary=glossary, count=1)
        if words:
            # Kept marks (the owner's or captions.emphasise's) first, then numbers, names, terms, topic words.
            score = 9.0 if old else key_word_score(words[0], graphic.text, topics, terms)
            candidates.append((score, clip.start_ms, graphic, words, int(spec["emphasis"].get("every_ms", 0) or 0)))
    chosen: list[int] = []
    for score, start, graphic, words, every in sorted(candidates, key=lambda item: (-item[0], item[1])):
        if all(abs(start - other) >= every for other in chosen):
            graphic.emphasis_words = words
            chosen.append(start)


def key_word_score(word: str, text: str, topics, terms) -> float:
    """How strong a key word is (caption_emphasis.pick_words' order): a number 5, a name 4, an Islamic term 3, a
    topic word 2 and a little more for each caption it is in, else 1; longer words a little more."""
    from caption_emphasis import DIGITS, NUMBER_WORDS, _fold
    key = _fold(word)
    words = str(text).split()
    position = words.index(word) if word in words else 0
    core = word.strip(".,;:!?\"'()[]{}«»“”‘’-–—…،؛؟۔")
    if DIGITS.search(word) or key in NUMBER_WORDS:
        score = 5.0
    elif core[:1].isupper() and position > 0 and core.isascii():
        score = 4.0
    elif key in terms:
        score = 3.0
    elif (topics or {}).get(key, 0) >= 2:
        score = 2.0 + 0.2 * min(topics[key], 5)
    else:
        score = 1.0
    return score + min(len(key), 12) / 20


def caption_styles(self) -> list[dict]:
    """captions.styles: the caption styles of the library, [{id, name, summary}]. Nothing changes."""
    return describe()


# ----------------------------------------------------------------------------- choosing by the owner's words
def style_for_words(words: str, default: str = DEFAULT_STYLE) -> str:
    """The style whose name or tags best match the owner's ``words`` ("bold caps", "calm bayan", "karaoke",
    "neon", "Urdu nastaliq"...); ``default`` when nothing matches."""
    asked = {word for word in re.findall(r"[\w']+", str(words or "").casefold()) if len(word) > 2}
    best, score = default, 0
    for style in STYLES.values():
        names = set(re.findall(r"[\w']+", style["name"].casefold())) | set(style["tags"]) | {style["id"]}
        found = len(asked & names) * 2 + sum(1 for word in asked for name in names if len(word) > 3
                                              and word != name and (word in name or name in word))
        if found > score:
            best, score = style["id"], found
    return best


# ----------------------------------------------------------------------------- previews
PREVIEW_BACKDROP = ((0.0, "#2b3440"), (0.55, "#5a4a3f"), (1.0, "#1c1f24"))  # Data: a warm talking-head frame.
PREVIEW_SPEAKER = "#3c4652"
PREVIEW_TEXT = {"en": ("This is the real secret", [[0, 300], [300, 600], [600, 900], [900, 1400], [1400, 2000]],
                       ["secret"]),
                "ur": ("یہ اصل راز ہے", [[0, 500], [500, 1000], [1000, 1500], [1500, 2000]], ["راز"])}


def preview_graphics(style_id: str, language: str = "en", width: int = 1080, height: int = 1920) -> list:
    """[(graphic, its spoken-word picture or None)] a preview of the style shows on a ``width`` x ``height`` frame:
    a word card with the key word marked (the first word lit when the style lights the spoken word). "Urdu over
    English" shows its two lines."""
    from graphics_renderer import highlight_graphic

    class _Frame:
        pass
    frame = _Frame()
    frame.width, frame.height = width, height
    spec = get(style_id)
    text, times, marks = PREVIEW_TEXT["ur" if language == "ur" else "en"]
    size = int(spec["words"]) or len(text.split())
    first = cards(text, times, 2000, size)[-1 if spec["emphasis"] else 0]
    graphic = style_graphic(spec, frame, first[2])
    graphic.word_times = first[3]
    graphic.emphasis_words = [word for word in marks if word in first[2].split()] if spec["emphasis"] else []
    if graphic.emphasis_words:
        _fit_height(graphic, frame, graphic.y + graphic.height / 2)
    shown = [(graphic, highlight_graphic(graphic) if graphic.highlight_color else None)]
    if spec["id"] == "urdu_english":
        top = style_graphic(spec, frame, PREVIEW_TEXT["ur"][0])
        second = deepcopy(spec)
        second.update(size=round(float(spec["size"]) * 0.72, 4), color="#f3e6c8", bold=False)
        under = style_graphic(second, frame, PREVIEW_TEXT["en"][0])
        under.y = round(top.y + top.height * 0.78, 1)
        shown = [(top, None), (under, None)]
    return shown


def preview_image(style_id: str, language: str = "en", width: int = 540, height: int = 960, backdrop: bool = True):
    """The style's preview picture (a QImage): a word card (the key word marked, the first word lit when the style
    lights the spoken word) on a dark-to-warm backdrop with a speaker's shape, like a talking-head frame."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
    from graphics_renderer import render_image, word_boxes
    shown = preview_graphics(style_id, language, width, height)
    canvas = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    if backdrop:
        gradient = QLinearGradient(0, 0, 0, height)
        for stop, colour in PREVIEW_BACKDROP:
            gradient.setColorAt(stop, QColor(colour))
        painter.fillRect(QRectF(0, 0, width, height), gradient)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(PREVIEW_SPEAKER))  # A speaker's shape, so the place on the frame can be judged.
        painter.drawEllipse(QRectF(width * 0.34, height * 0.16, width * 0.32, height * 0.2))
        painter.drawRoundedRect(QRectF(width * 0.18, height * 0.38, width * 0.64, height * 0.7), width * 0.2,
                                width * 0.2)
    for graphic, lit_graphic in shown:
        painter.drawImage(0, 0, render_image(graphic, width, height))
        boxes = word_boxes(graphic) if lit_graphic is not None else []
        if boxes:
            lit = render_image(lit_graphic, width, height)
            left, top, right, bottom = boxes[0]
            part = QRectF(left, top, right - left, bottom - top)
            painter.drawImage(part, lit, part)
    painter.end()
    return canvas


def render_preview(style_id: str, path, language: str = "en", width: int = 540, height: int = 960,
                   backdrop: bool = True):
    """The style's preview (preview_image) written to a PNG at ``path``. Returns the path."""
    from pathlib import Path
    destination = Path(path)
    if not preview_image(style_id, language, width, height, backdrop).save(str(destination), "PNG"):
        raise ValueError("The style preview could not be written.")
    return destination


METHODS = {"apply_caption_style": apply_caption_style, "caption_styles": caption_styles}


def attach(editor_class) -> None:
    """Give the Editor captions.apply_style and captions.styles."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["DEFAULT_STYLE", "OPTIONS", "PLACES", "POSITIONS", "STYLES", "apply_caption_style", "attach",
           "caption_box", "caption_styles", "cards", "describe", "get", "letter_size", "motion_effects", "payload",
           "preview_graphics", "preview_image", "render_preview", "resolve", "style_for_words", "style_graphic",
           "style_ids"]
