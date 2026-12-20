"""Teach a Style: the owner describes a style in his own words and Cutroom breaks it down, shows what it understood,
lets him correct any line and saves it as HIS named style (OWNER_REQUESTS 101-103, 15 November 2026: "If I want to
explain a style myself, it should break it down and understand what I am saying, which tool will do it, and then the
rest of the processing follows according to it").

How professional tools do it, and so Cutroom (research r6 section 1, r5 Part 3): a style is a NAMED PRESET that steers
every choice of an edit (Captions.ai's styles, Submagic's templates, CapCut's template packages); the model never
invents an edit, it places the preset's moves. So a taught style is always complete: what the owner said decides its
parts, and every part he did not speak about keeps the value of the base style it starts from (a BRAIN playbook:
Calm Bayan, Reminder Short, Warm Family, Motion-Graphics Edit, Quiet Reflection), marked "base style". Budgets are
ceilings, not targets (r5 Pass 3).

1. Break it down (``teach``). The words (English, Roman Urdu or Urdu) are cut into short parts at commas, "and",
   "with", "aur" ... Each part is read by RULES first (COMPONENTS: pace, hook, captions, graphics, look, colour,
   framing, transitions, sound, B-roll, structure, restrictions). Only the parts no rule read go to the local model
   (Ollama qwen3.5:4b or Cutroom's own), and only as a CLOSED question (``model_request``: every answer is one of the
   offered values; a free "why" comes first - reason free, constrain late). The model never changes what the rules
   read, and it never names a tool: the tools come from Cutroom's own map (TOOLS) of commands that exist in the
   command catalog, then the tools helper KNOW's glossary names for the same editing words (brain_knowledge
   .glossary, KNOW_CONCEPTS; only registered commands are shown, at most MAX_TOOLS). A wish no tool can make
   is listed as "not possible yet" (NOT_YET, or the model quoting the owner's words) and written to the style
   folder's wishes.md for the coordinator.
   A reference: a style Learn measured (style_profiles: cuts, shot lengths, tools) gives the pace and transitions
   the words did not give; the owner's words win (P08). Example frames are measured on this PC
   (style_profiles.measure_picture: colours, warmth, brightness); they go to a seeing model only when the video's
   Local / Paid / Mixed mode routes the "vision" task to that model's side (ai_budget.routed_side).
2. Show and correct (``rows``, ``correct``). A table "What I understood / Tool / Value / How sure"; any line can be
   corrected in his own words (read again by the rules, then the model) or set directly (``set_value``).
3. Save (``TaughtStyles.save``). His named style, versioned in <data>/styles/: <slug>/v<n>.json (the breakdown,
   the playbook variant, the look and the Style DNA numbers), playbooks/<id>.json (the active version's playbook in
   BRAIN's format, checked by edit_compile.load_playbook, so ``edit_compile.playbooks(<data>/styles/playbooks)``
   offers it) and index.json. A save never changes an earlier version (P10). With the Learn store it also becomes a
   version of the style profile of the same name (its Style DNA, the owner's words as its notes), so Auto Edit can
   follow it and the Learn panel lists it. ``match`` finds a taught style named in an instruction line and
   ``quick_choices`` lists them for the Brain's quick choices.

Professional practice where it differs from the plain words (said in the line's note, never silently):
  * "a change every second": professionals count every visible change (a cut, a card moving, words coming in). On
    speech they keep CUTS at least about 1.9 s apart (r5 P1: the 84th percentile of high-performing talking-head
    videos), so the change rate goes to the playbook's visual-change budget and the Style DNA pace uses at least
    MIN_SPEECH_CUT_MS.
  * text behind the person (owner's decision 67, 16 Nov, from the training batch): in a motion style up to
    TEXT_BEHIND_PER_MIN times a minute, only on key moments (the hook headline, a number, a key word), at least
    TEXT_BEHIND_GAP_MS apart, never over recitation; a calm, Bayan or reminder style keeps it once, on the title
    (r5 C6: more looks like a gimmick there).
  * one accent colour (r5 Pass 3 rule 1): a second accent colour is noted, not used.
  * sound accents: soft only, about one per 15 s at most, never on a verse, hadith or dua (r5 S6).
  * music: the owner's rule (docs/DECISIONS.md R15, Q14, 27, 60) - no ordinary music; a nasheed (voice only) or
    natural sound instead. Recitation is always protected (no cut, speed change, music or graphic over it).

Commands: style.teach (the breakdown as data; the project does not change) and style.save (owner-only: it writes
his style library). ``attach(Editor)`` adds them with ``Editor.style_teacher_folder`` (the styles folder; None: the
data folder's "styles") and ``Editor.style_teacher_model`` (a provider for the closed question; None: rules only).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

FORMAT = "cutroom-taught-style"
VERSION = 1
INDEX_FORMAT = "cutroom-taught-styles"
MAX_VERSIONS = 50
MAX_WORDS = 4000              # The description's length that is read (longer text is cut).
MIN_SPEECH_CUT_MS = 1900      # r5 P1: on speech, cuts no closer than this on average.
MODEL_CONFIDENCE = 0.6        # A value the model chose is "fairly sure" at most.
TEXT_BEHIND_PER_MIN = 3       # Decision 67: text behind the speaker at most 3 times a minute in a motion style ...
TEXT_BEHIND_GAP_MS = 8000     # ... at least 8 s apart, on key moments, never over recitation.
TEXT_BEHIND_ONCE = ("calm_bayan", "quiet_reflection", "reminder_short", "warm_family")  # ... these: once, on the title
STYLE_TASK = "style"          # The AI task (style_profiles.STYLE_TASK): Local and Mixed read words on this PC.

COMPONENTS = ("pace", "hook", "captions", "graphics", "text", "look", "colour", "framing", "transitions", "sound",
              "broll", "structure", "restrictions")
ADDED_LATER = ("text",)       # Parts a breakdown saved before them does not have (they keep the base value).
LABELS = {"pace": "Pace", "hook": "Hook", "captions": "Captions", "graphics": "Text and motion graphics",
          "text": "Text place, size and timing", "look": "Graphics look (colours and fonts)",
          "colour": "Colour of the footage", "framing": "Zooms",
          "transitions": "Transitions", "sound": "Sound", "broll": "B-roll", "structure": "Structure",
          "restrictions": "Things to avoid"}
GRAPHIC_KINDS = ("title", "key_words", "icons", "cards", "lower_third", "text_behind", "counters", "charts", "maps",
                 "callouts", "lines", "sparkles", "light_sweep")
GRAPHIC_WORDS = {"title": "a title", "key_words": "key words on screen", "icons": "icons", "cards": "card scenes",
                 "lower_third": "a name tag (lower third)", "text_behind": "text behind the person",
                 "counters": "counting numbers", "charts": "charts", "maps": "maps",
                 "callouts": "arrows and rings", "lines": "lines that draw on", "sparkles": "sparkles",
                 "light_sweep": "a light sweep"}
FONT_KINDS = ("condensed", "sans", "serif", "script", "wide", "nastaliq")
FONT_FAMILIES = {"condensed": "Anton", "sans": "Noto Sans", "serif": "Amiri", "script": "Mr Dafoe",
                 "wide": "Krona One", "nastaliq": "Gulzar"}
FONT_WORDS = {"condensed": "bold condensed", "sans": "clean sans", "serif": "serif", "script": "handwritten script",
              "wide": "wide capitals", "nastaliq": "Urdu Nastaliq", "none": "none"}
GRADES = ("natural", "warm", "cool", "vivid", "moody", "black_white")
RESTRICTIONS = ("no_music", "no_zoom", "no_broll", "no_captions", "no_graphics", "no_sound_effects",
                "no_transitions", "off_faces")
RESTRICTION_WORDS = {"no_music": "no music", "no_zoom": "no zooms", "no_broll": "no B-roll",
                     "no_captions": "no captions", "no_graphics": "no graphics",
                     "no_sound_effects": "no sound effects", "no_transitions": "no transitions",
                     "off_faces": "nothing over faces"}
ALWAYS = ("Always (your rules): recitation is never cut, sped up or covered by music or graphics; no ordinary music "
          "(a nasheed or natural sound instead); Quran text only from verified sources.")
# Colour names the rules and the model may use (never a free colour), as #rrggbb.
COLOURS = {"teal": "#106276", "dark teal": "#0b4a5a", "light teal": "#5fa9b8", "turquoise": "#1aa6a6",
           "red": "#e3262b", "dark red": "#9e1b1f", "maroon": "#6d1a24", "pink": "#f29a9f", "orange": "#f07a1a",
           "yellow": "#ffd400", "gold": "#e9b31f", "cream": "#fdf7e9", "white": "#ffffff", "off white": "#f4f1ea",
           "black": "#101214", "grey": "#808487", "navy": "#0d2232", "blue": "#1f6feb", "dark blue": "#123a6b",
           "light blue": "#8cc7f0", "green": "#1f9d55", "dark green": "#0f5132", "light green": "#9ed9a5",
           "purple": "#6b3fa0", "brown": "#7a4b2a", "beige": "#e8dcc4"}
_COLOUR_ALIASES = {  # Other words (English, Roman Urdu, Urdu) for the names above.
    "laal": "red", "lal": "red", "surkh": "red", "لال": "red", "سرخ": "red", "gulabi": "pink", "گلابی": "pink",
    "narangi": "orange", "نارنجی": "orange", "peela": "yellow", "peeli": "yellow", "پیلا": "yellow", "پیلی": "yellow",
    "sunehra": "gold", "sunehri": "gold", "سنہرا": "gold", "سنہری": "gold", "golden": "gold", "safed": "white",
    "سفید": "white", "kala": "black", "kaala": "black", "siyah": "black", "کالا": "black", "سیاہ": "black",
    "gray": "grey", "surmai": "grey", "سرمئی": "grey", "neela": "blue", "neeli": "blue", "نیلا": "blue",
    "نیلی": "blue", "hara": "green", "sabz": "green", "ہرا": "green", "سبز": "green", "jamni": "purple",
    "جامنی": "purple", "bhoora": "brown", "بھورا": "brown", "feroza": "turquoise", "فیروزی": "turquoise",
    "off-white": "off white", "ivory": "cream", "navy blue": "navy", "crimson": "red", "scarlet": "red",
    "cyan": "turquoise", "aqua": "turquoise"}
_DARK = r"dark|deep|gehra|gehri|گہرا|گہری"
_LIGHT = r"light|pale|soft|halka|halki|ہلکا|ہلکی"
_NUMBER_WORDS = {"a": 1.0, "an": 1.0, "one": 1.0, "ek": 1.0, "two": 2.0, "do": 2.0, "three": 3.0, "teen": 3.0,
                 "four": 4.0, "char": 4.0, "chaar": 4.0, "five": 5.0, "paanch": 5.0, "half a": 0.5, "half": 0.5,
                 "aadha": 0.5, "aadhe": 0.5}
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# The closed schema of every component: field -> ("int", low, high) | ("choice", values) | ("list", values) |
# ("bool",) | ("colour",). The model's question offers exactly these values (colours by name).
SPECS = {
    "pace": {"change_ms": ("int", 300, 60000)},
    "hook": {"kind": ("choice", ("none", "best_moment", "question", "bold_claim", "title_text")),
             "seconds": ("int", 1, 10)},
    "captions": {"style": ("choice", ("none", "sentence", "phrase", "word", "kinetic")),
                 "language": ("choice", ("auto", "ur", "en", "ar", "ur_en")),
                 "size": ("choice", ("small", "medium", "large")),
                 "position": ("choice", ("lower", "middle", "upper")), "accent_word": ("bool",)},
    "graphics": {"kinds": ("list", GRAPHIC_KINDS), "density": ("choice", ("none", "light", "medium", "heavy"))},
    # Where the graphics' words sit and how big; per_min and hold_ms 0: the density and the base style decide.
    "text": {"position": ("choice", ("auto", "top", "middle", "bottom")),
             "side": ("choice", ("auto", "left", "centre", "right")),
             "size": ("choice", ("auto", "small", "medium", "large")),
             "per_min": ("int", 0, 60), "hold_ms": ("int", 0, 20000)},
    "look": {"base": ("choice", ("clean_cards", "")), "stage": ("colour",), "paper": ("colour",),
             "accent": ("colour",), "headline_colour": ("colour",), "headline_font": ("choice", FONT_KINDS),
             "accent_font": ("choice", FONT_KINDS + ("none",))},
    "colour": {"grade": ("choice", GRADES)},
    "framing": {"zoom_percent": ("int", 0, 30), "per_min": ("int", 0, 12), "push_in": ("bool",)},
    "transitions": {"kind": ("choice", ("cut", "soft", "punchy", "card_wipe", "slide"))},
    "sound": {"bed": ("choice", ("none", "nasheed", "natural")), "effects": ("choice", ("none", "soft"))},
    "broll": {"share": ("int", 0, 50)},
    "structure": {"platform": ("choice", ("any", "shorts", "youtube_long")), "length_s": ("int", 0, 7200),
                  "order": ("choice", ("as_is", "hook_first"))},
    "restrictions": {"items": ("list", RESTRICTIONS)},
}
OFF = {"hook": {"kind": "none"}, "captions": {"style": "none"}, "graphics": {"kinds": [], "density": "none"},
       "framing": {"zoom_percent": 0, "per_min": 0, "push_in": False}, "transitions": {"kind": "cut"},
       "sound": {"bed": "none", "effects": "none"}, "broll": {"share": 0}, "restrictions": {"items": []},
       "colour": {"grade": "natural"}, "structure": {"platform": "any", "length_s": 0, "order": "as_is"}}
# Cutroom's own map: the commands that make each component (only ids the command catalog has are shown).
TOOLS = {
    "pace": ("timeline.extract_many", "timeline.remove_pauses", "clip.split", "keyframe.motion_preset"),
    "hook": ("media.set_range", "clip.insert", "title.insert_motion", "kinetic.insert"),
    "captions": ("captions.add", "captions.restyle", "captions.emphasise", "captions.insert_template"),
    "text": ("title.insert_motion", "kinetic.insert", "template.values"),
    "look": ("title.insert_motion", "kinetic.insert", "template.values", "brand.apply"),
    "colour": ("effect.color_match", "effect.apply_preset", "effect.add"),
    "framing": ("keyframe.motion_preset", "clip.transform", "clip.reframe"),
    "transitions": ("transition.add", "transition.apply_template"),
    "sound": ("audio.background_nasheed", "audio.fit_nasheed", "audio.room_tone", "audio.normalize_loudness"),
    "broll": ("broll.propose", "broll.apply", "media.search_semantic"),
    "structure": ("sequence.add", "clip.reframe", "timeline.extract_many", "chapters.make"),
    "restrictions": ("media.protect_ranges", "rule.create"),
}
GRAPHIC_TOOLS = {"title": ("title.insert_motion",), "key_words": ("kinetic.insert", "captions.emphasise"),
                 "icons": ("motion.assets_search", "motion.asset_fetch"),
                 "cards": ("engine.render_layer", "title.insert_motion"), "lower_third": ("title.insert_motion",),
                 "text_behind": ("title.behind_subject",), "counters": ("counter.insert",),
                 "charts": ("chart.insert",), "maps": ("map.insert",), "callouts": ("callout.insert",),
                 "lines": ("effect.draw_on",), "sparkles": ("motion.assets_search",),
                 "light_sweep": ("motion.assets_search",)}
CAPTION_TOOLS = {"ur_en": ("captions.translate",), "en": ("captions.translate",)}
SOUND_TOOLS = {"soft": ("motion.assets_search",)}
# Wishes no Cutroom tool can make yet: (pattern, why). Plain words for the owner.
NOT_YET = (
    (r"\b3[\s-]?d\b|three[\s-]?d(imensional)?", "3D objects and 3D camera moves: Cutroom draws flat (2D) graphics."),
    (r"\bavatars?\b|ai\s+(presenter|person|anchor)|deep\s*fake|face[\s-]?swap",
     "A made-up person or a changed face: Cutroom does not make people."),
    (r"lip[\s-]?sync", "Lip sync: Cutroom cannot move a mouth to new words."),
    (r"voice\s+clon\w*|clon\w*\s+(my|his|her|the)\s+voice", "A copied voice: Cutroom does not copy voices."),
    (r"(generate|make|create)\s+(an?\s+)?(ai\s+)?(video|clip|animation)s?\s+(from|with|by)\s+ai|text[\s-]+to[\s-]+"
     r"video|ai\s+video", "A video made by AI: Cutroom makes pictures with AI, not video."),
    (r"beat[\s-]?sync|on\s+the\s+beat|to\s+the\s+beat|music\s+beats?",
     "Cuts on music beats: your videos use no ordinary music, so there is no beat to cut to."),
)
_FILLER_WORDS = {"i", "want", "it", "like", "this", "that", "the", "a", "an", "please", "make", "my", "video",
                 "style", "in", "of", "to", "be", "should", "with", "and", "is", "look", "looks", "very", "so",
                 "mujhe", "chahiye", "aisa", "jaisa", "yeh", "ye", "wo", "hai", "ho", "ka", "ki", "ke", "mein",
                 "میں", "یہ", "ہے", "کی", "کا", "کے", "اور", "چاہیے"}


class TeachError(ValueError):
    pass


@dataclass
class Component:
    """One part of the style: its value (SPECS fields), how sure Cutroom is (0-1), where the value came from, the
    owner's words it came from, a note in plain words (a professional caution, a rule), and its tools."""
    key: str
    value: dict
    confidence: float
    source: str                   # "your words", "the model", "reference video", "reference pictures", "base style",
    words: str = ""               # "your correction"
    note: str = ""
    tools: list = field(default_factory=list)


@dataclass
class Breakdown:
    description: str
    base: str                     # The BRAIN playbook it starts from (edit_brief.STYLE_IDS).
    components: dict              # key -> Component
    not_possible: list = field(default_factory=list)   # [{"words", "why"}]
    unread: list = field(default_factory=list)         # Parts of the words nobody understood.
    notes: list = field(default_factory=list)          # About the model, the frames, the reference.
    measured: dict = field(default_factory=dict)       # The style measured in reference videos (style_references)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["components"] = {key: asdict(item) for key, item in self.components.items()}
        data["format"] = FORMAT
        return data

    @classmethod
    def from_dict(cls, data) -> "Breakdown":
        """A breakdown from its data (a command argument, a saved version), every value checked."""
        if isinstance(data, Breakdown):
            return data
        if not isinstance(data, dict) or not isinstance(data.get("components"), dict):
            raise TeachError("This is not a style breakdown. Break the description down first (style.teach).")
        base = str(data.get("base") or "")
        if base not in _base_ids():
            raise TeachError(f"Unknown base style: {base!r}.")
        components = {}
        for key in COMPONENTS:
            item = data["components"].get(key)
            if item is None and key in ADDED_LATER:  # A breakdown saved before this part existed: the base value.
                item = {"value": {}, "confidence": 0.3, "source": "base style"}
            if not isinstance(item, dict):
                raise TeachError(f"The breakdown has no line for {LABELS[key]}.")
            value = clean_value(key, item.get("value"))
            confidence = item.get("confidence", 0.0)
            if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
                confidence = 0.0
            components[key] = Component(key, value, round(min(1.0, max(0.0, float(confidence))), 2),
                                        str(item.get("source", ""))[:40], str(item.get("words", ""))[:300],
                                        str(item.get("note", ""))[:600], [])
            components[key].tools = tools_for(key, value)
        not_possible = [{"words": str(entry.get("words", ""))[:200], "why": str(entry.get("why", ""))[:200]}
                        for entry in data.get("not_possible") or () if isinstance(entry, dict)]
        measured = data.get("measured") if isinstance(data.get("measured"), dict) else {}
        return cls(str(data.get("description", ""))[:MAX_WORDS], base, components, not_possible,
                   [str(part)[:200] for part in data.get("unread") or ()][:40],
                   [str(note)[:300] for note in data.get("notes") or ()][:20], deepcopy(measured))


# ----------------------------------------------------------------------------- values
def clean_value(key: str, value) -> dict:
    """``value`` checked against SPECS[key]: unknown fields refused, missing ones from the defaults, every value in
    range. Raises TeachError in plain words."""
    if key not in SPECS:
        raise TeachError(f"Unknown part of a style: {key!r}.")
    if not isinstance(value, dict):
        raise TeachError(f"{LABELS[key]}: the value must be a set of named settings.")
    unknown = sorted(set(value) - set(SPECS[key]))
    if unknown:
        raise TeachError(f"{LABELS[key]} does not know: {', '.join(unknown)}.")
    clean = dict(_DEFAULT_VALUES[key])
    for name, item in value.items():
        clean[name] = _check_field(key, name, item)
    return clean


def _check_field(key: str, name: str, item):
    spec = SPECS[key][name]
    label = f"{LABELS[key]} ({name.replace('_', ' ')})"
    if spec[0] == "int":
        if isinstance(item, bool) or not isinstance(item, (int, float)) or item != item:
            raise TeachError(f"{label} must be a number.")
        if not spec[1] <= item <= spec[2]:
            raise TeachError(f"{label} must be between {spec[1]} and {spec[2]}.")
        return int(round(item))
    if spec[0] == "choice":
        if item not in spec[1]:
            raise TeachError(f"{label} must be one of: {', '.join(value or 'none' for value in spec[1])}.")
        return item
    if spec[0] == "list":
        if not isinstance(item, (list, tuple)) or any(entry not in spec[1] for entry in item):
            raise TeachError(f"{label} may hold only: {', '.join(spec[1])}.")
        return [entry for entry in spec[1] if entry in item]
    if spec[0] == "bool":
        if not isinstance(item, bool):
            raise TeachError(f"{label} must be on or off.")
        return item
    if item in ("", None):
        return ""
    if not isinstance(item, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", item):
        raise TeachError(f"{label} must be a colour like #106276.")
    return item.lower()


_DEFAULT_VALUES = {
    "pace": {"change_ms": 3000}, "hook": {"kind": "best_moment", "seconds": 3},
    "captions": {"style": "phrase", "language": "auto", "size": "medium", "position": "lower", "accent_word": True},
    "graphics": {"kinds": [], "density": "light"},
    "text": {"position": "auto", "side": "auto", "size": "auto", "per_min": 0, "hold_ms": 0},
    "look": {"base": "clean_cards", "stage": "", "paper": "", "accent": "", "headline_colour": "",
             "headline_font": "condensed", "accent_font": "none"},
    "colour": {"grade": "natural"}, "framing": {"zoom_percent": 8, "per_min": 2, "push_in": False},
    "transitions": {"kind": "cut"}, "sound": {"bed": "none", "effects": "none"}, "broll": {"share": 0},
    "structure": {"platform": "any", "length_s": 0, "order": "as_is"}, "restrictions": {"items": []},
}


def colour_hex(name: str) -> str:
    """#rrggbb of a colour name (COLOURS, its aliases, "dark ..." / "light ..."); "" when unknown."""
    words = " ".join(str(name or "").casefold().replace("-", " ").split())
    words = _COLOUR_ALIASES.get(words, words)
    if words in COLOURS:
        return COLOURS[words]
    match = re.fullmatch(rf"({_DARK}|{_LIGHT})\s+(.+)", words)
    if not match:
        return ""
    base = COLOURS.get(_COLOUR_ALIASES.get(match.group(2), match.group(2)))
    if not base:
        return ""
    channels = [int(base[index:index + 2], 16) for index in (1, 3, 5)]
    if re.fullmatch(_DARK, match.group(1)):
        channels = [round(value * 0.65) for value in channels]
    else:
        channels = [round(value + (255 - value) * 0.45) for value in channels]
    return "#" + "".join(f"{value:02x}" for value in channels)


def colour_name(colour: str) -> str:
    """The nearest colour name of a #rrggbb colour (for the table and the model's question)."""
    if not colour:
        return ""
    for name, value in COLOURS.items():
        if value == colour.lower():
            return name
    red, green, blue = (int(colour[index:index + 2], 16) for index in (1, 3, 5))
    return min(COLOURS, key=lambda name: sum((int(COLOURS[name][i:i + 2], 16) - part) ** 2
                                             for i, part in zip((1, 3, 5), (red, green, blue))))


# ----------------------------------------------------------------------------- tools
def _registry() -> dict:
    import command_layer
    if not command_layer.REGISTRY:
        import command_catalog
        command_catalog.install_commands()
    return command_layer.REGISTRY


# The editing words of KNOW's glossary (knowledge/glossary.json, brain_knowledge.glossary) each part speaks about.
KNOW_CONCEPTS = {"pace": ("pacing",), "hook": ("hook",), "captions": ("captions",), "colour": ("color_grade",),
                 "framing": ("punch_in",), "transitions": ("transitions",), "broll": ("broll",)}
KNOW_GRAPHICS = {"cards": "card_scene", "text_behind": "text_behind_subject", "icons": "icon_pop",
                 "key_words": "kinetic_text", "lower_third": "lower_third", "counters": "counter", "charts": "chart",
                 "maps": "map", "callouts": "callout", "light_sweep": "light_leak"}
MAX_TOOLS = 6


def _know_concepts(key: str, value: dict) -> list[str]:
    if key == "graphics":
        found = [KNOW_GRAPHICS[kind] for kind in value.get("kinds", ()) if kind in KNOW_GRAPHICS]
        return found + (["motion_graphics"] if value.get("density") == "heavy" else [])
    if key == "captions":
        return [] if value.get("style") == "none" else ["captions"] + (
            ["word_captions"] if value.get("style") in ("word", "kinetic") else [])
    if key == "sound":
        return ["nasheed"] if value.get("bed") == "nasheed" else []
    if key == "structure":
        return {"shorts": ["short_video"], "youtube_long": ["long_video"]}.get(value.get("platform"), [])
    return list(KNOW_CONCEPTS.get(key, ()))


def _know_tools(key: str, value: dict) -> list[str]:
    """The tools helper KNOW's glossary (brain_knowledge.py) names for the editing words of this part, when it is
    there; [] otherwise (Cutroom's own map TOOLS still gives the tools)."""
    try:
        import brain_knowledge
        concepts = {concept["id"]: concept for concept in brain_knowledge.glossary()["concepts"]}
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return [tool for concept in _know_concepts(key, value) for tool in concepts.get(concept, {}).get("tools", ())
            if isinstance(tool, str)]


def tools_for(key: str, value: dict) -> list[str]:
    """The command ids that make a component with this value - only ids the command catalog has (Cutroom never
    shows a tool it does not have)."""
    ids = list(TOOLS.get(key, ()))
    if key == "graphics":
        ids = [tool for kind in value.get("kinds", ()) for tool in GRAPHIC_TOOLS.get(kind, ())]
        if not ids and value.get("density") not in ("none", None):
            ids = ["title.insert_motion", "kinetic.insert"]
    elif key == "captions":
        if value.get("style") == "none":
            ids = []
        ids += list(CAPTION_TOOLS.get(value.get("language", ""), ()))
    elif key == "sound":
        ids = [] if value.get("bed") == "none" else list(ids)
        ids = (ids or ["audio.room_tone", "audio.normalize_loudness"]) + list(SOUND_TOOLS.get(value.get("effects"),
                                                                                              ()))
    elif key == "framing" and not value.get("per_min") and not value.get("push_in"):
        ids = []
    elif key == "broll" and not value.get("share"):
        ids = []
    elif key == "transitions" and value.get("kind") == "cut":
        ids = []
    if key in ("framing", "broll", "transitions") and not ids:
        return []  # Turned off: no tool, whatever the glossary says about the word.
    ids += _know_tools(key, value)
    registry = _registry()
    seen = []
    for command_id in ids:
        if command_id in registry and command_id not in seen:
            seen.append(command_id)
    return seen[:MAX_TOOLS]


def tool_words(command_ids) -> str:
    """The tools in plain words: each command's title from the catalog."""
    registry = _registry()
    return ", ".join(registry[command_id].title for command_id in command_ids if command_id in registry) or "-"


# ----------------------------------------------------------------------------- reading the words (rules)
@dataclass
class _Found:
    values: dict = field(default_factory=dict)     # key -> {field: value}
    sure: dict = field(default_factory=dict)       # key -> confidence
    words: dict = field(default_factory=dict)      # key -> [words]
    notes: dict = field(default_factory=dict)      # key -> [notes]
    not_possible: list = field(default_factory=list)
    field_sure: dict = field(default_factory=dict)  # (key, field) -> confidence

    def set(self, key, name, value, confidence, words, note=""):
        fields = self.values.setdefault(key, {})
        if name in fields and self.field_sure.get((key, name), 0.0) >= confidence:
            return  # The first value read wins, unless a later one is surer ("har 2 second" over "tez").
        fields[name] = value
        self.field_sure[(key, name)] = confidence
        self.sure[key] = max(self.sure.get(key, 0.0), confidence)
        if words and words not in self.words.setdefault(key, []):
            self.words[key].append(words)
        if note:
            self.note(key, note)

    def note(self, key, note):
        if note not in self.notes.setdefault(key, []):
            self.notes[key].append(note)

    def add_kind(self, kind, confidence, words, note=""):
        kinds = self.values.setdefault("graphics", {}).setdefault("kinds", [])
        if kind not in kinds:
            kinds.append(kind)
        self.sure["graphics"] = max(self.sure.get("graphics", 0.0), confidence)
        if words not in self.words.setdefault("graphics", []):
            self.words["graphics"].append(words)
        if note:
            self.note("graphics", note)

    def restrict(self, item, words):
        items = self.values.setdefault("restrictions", {}).setdefault("items", [])
        if item not in items:
            items.append(item)
        self.sure["restrictions"] = 0.9
        if words not in self.words.setdefault("restrictions", []):
            self.words["restrictions"].append(words)


def _number(text: str | None) -> float | None:
    if text is None:
        return 1.0
    text = " ".join(text.casefold().split())
    if text in _NUMBER_WORDS:
        return _NUMBER_WORDS[text]
    try:
        return float(text)
    except ValueError:
        return None


_N = r"\d+(?:\.\d+)?|half\s+a|an?|one|two|three|four|five|ek|do|teen|chaa?r|paanch|aadh[ae]"
_SECOND = r"seconds?|secs?|s\b|سیکنڈ"
_PACE_EVERY = re.compile(rf"(?:every|each|har|ہر)\s+(?P<n>{_N})?\s*(?P<u>{_SECOND}|minutes?|mins?|منٹ)")
_PACE_COUNT = re.compile(r"(?P<n>\d+)\s*(?:cuts?|changes?|shots?)\s*(?:per|a|each|in\s+a|har)\s*minute")
_LENGTH = re.compile(rf"(?P<n>\d+(?:\.\d+)?)[\s-]*(?P<u>{_SECOND}|minutes?|mins?|منٹ)[\s-]*(?:long|video|short|"
                     r"clip|reel|total|max|at\s+most)|(?:under|at\s+most|max(?:imum)?|length\s+of)\s+"
                     rf"(?P<n2>\d+(?:\.\d+)?)\s*(?P<u2>{_SECOND}|minutes?|mins?)")
_HOOK_SECONDS = re.compile(rf"first\s+(?P<n>{_N})\s*(?:{_SECOND})")


def _ms(number: float, unit: str) -> int:
    return int(round(number * (60000 if unit.startswith(("min", "منٹ")) else 1000)))


def _rule_pace(clause, found):
    match = _PACE_EVERY.search(clause)
    if match and not re.search(r"\b(zoom|punch)", clause):
        number = _number(match.group("n"))
        if number:
            change = max(300, min(60000, _ms(number, match.group("u"))))
            found.set("pace", "change_ms", change, 0.95, match.group(0))
            return True
    match = _PACE_COUNT.search(clause)
    if match and int(match.group("n")):
        found.set("pace", "change_ms", max(300, min(60000, round(60000 / int(match.group("n"))))), 0.95,
                  match.group(0))
        return True
    if re.search(r"\b(fast|quick|rapid|snappy|tez|تیز)\b.{0,12}\b(pace|paced|cuts?|editing|edit)\b|\bfast[\s-]paced\b",
                 clause):
        found.set("pace", "change_ms", 1500, 0.7, clause)
        return True
    if re.search(r"\b(slow|calm|relaxed|aram|aaram|آرام|آہستہ)\b.{0,12}\b(pace|paced|cuts?|editing|edit)\b|"
                 r"let\s+(the\s+)?shots?\s+breathe", clause):
        found.set("pace", "change_ms", 6000, 0.7, clause)
        return True
    return False


def _rule_hook(clause, found):
    read = False
    if re.search(r"\bno\s+hook\b|\bbina\s+hook\b", clause):
        found.set("hook", "kind", "none", 0.9, clause)
        return True
    match = _HOOK_SECONDS.search(clause)
    if match and _number(match.group("n")):
        found.set("hook", "seconds", max(1, min(10, round(_number(match.group("n"))))), 0.9, match.group(0))
        read = True
    if re.search(r"\b(start|open|begin)s?\s+with\s+a\s+question|\bquestion\s+(first|at\s+the\s+start)", clause):
        found.set("hook", "kind", "question", 0.9, clause)
        read = True
    elif re.search(r"\b(start|open|begin)s?\s+with\s+(a\s+)?(bold|strong|big)\s+(claim|line|statement)", clause):
        found.set("hook", "kind", "bold_claim", 0.9, clause)
        read = True
    elif re.search(r"\btitle\s+(at|in)\s+the\s+(start|beginning)|\b(start|open)s?\s+with\s+(a\s+)?title", clause):
        found.set("hook", "kind", "title_text", 0.9, clause)
        read = True
    elif re.search(r"\bhook\b|\b(best|strongest)\s+(part|moment|line)\s+first\b|\bcold\s+open", clause):
        found.set("hook", "kind", "best_moment", 0.85, clause)
        read = True
    if re.search(r"\b(best|strongest)\s+(part|moment|line)\s+first\b|\bcold\s+open|\bhook\s+first", clause):
        found.set("structure", "order", "hook_first", 0.9, clause)
        read = True
    return read


def _rule_captions(clause, found):
    if not re.search(r"\b(captions?|subtitles?|subs|text\s+on\s+screen|کیپشن|سب\s*ٹائٹل)", clause) and \
            not re.search(r"word[\s-]+by[\s-]+word|one\s+word\s+at\s+a\s+time|karaoke", clause):
        return False
    words = clause
    if re.search(r"\b(no|without|bina|بغیر)\s+(captions?|subtitles?|subs)|(captions?|subtitles?)\s+(nahi|نہیں)",
                 clause):
        found.set("captions", "style", "none", 0.95, words)
        found.restrict("no_captions", words)
        return True
    for pattern, style in ((r"word[\s-]+by[\s-]+word|one\s+word\s+at\s+a\s+time|karaoke|single\s+words?", "word"),
                           (r"kinetic|animated|moving|pop(ping)?\b", "kinetic"),
                           (r"short\s+phrases?|phrases?|(two|three|2|3)[\s-]+words?", "phrase"),
                           (r"full\s+sentences?|sentences?|whole\s+lines?|two\s+lines", "sentence")):
        if re.search(pattern, clause):
            found.set("captions", "style", style, 0.9, words)
            break
    for pattern, language in ((r"(urdu|english)\s*(\+|and|aur|&|اور)\s*(urdu|english)|both\s+languages|bilingual",
                               "ur_en"), (r"\burdu\b|اردو", "ur"), (r"\benglish\b|انگریزی", "en"),
                              (r"\barabic\b|عربی", "ar")):
        if re.search(pattern, clause):
            found.set("captions", "language", language, 0.9, words)
            break
    for pattern, size in ((r"\b(big|large|huge|bold|bari|bade|بڑ[ےا])\b", "large"),
                          (r"\b(small|tiny|chhot[ae]|چھوٹ[ےا])\b", "small"), (r"\bmedium\b", "medium")):
        if re.search(pattern, clause):
            found.set("captions", "size", size, 0.85, words)
            break
    for pattern, position in ((r"\b(top|upper|oopar|اوپر)\b", "upper"), (r"\b(middle|centre|center|beech)\b",
                                                                          "middle"),
                              (r"\b(bottom|lower|neeche|نیچے)\b", "lower")):
        if re.search(pattern, clause):
            found.set("captions", "position", position, 0.9, words)
            break
    if re.search(r"highlight|accent|key\s*words?\s+in|colou?red\s+word|one\s+word\s+in", clause):
        found.set("captions", "accent_word", True, 0.85, words)
    found.set("captions", "style", "phrase", 0.6, words)  # Captions asked for, no style named: phrases (r5 K3).
    return True


_GRAPHIC_RULES = (
    (r"\bcards?\b|کارڈ|\bposters?\b|\bpanels?\b", "cards"),
    (r"(text|words?|title|type)\s+behind\s+(the\s+)?(person|subject|speaker|people|man|woman|him|her)|"
     r"behind\s+the\s+(person|subject|speaker)|peeche\s+(text|likh\w*)|پیچھے", "text_behind"),
    (r"\bicons?\b|آئیکن|\bemoji", "icons"),
    (r"kinetic\s+(type|text|words|typography)|key\s*words?\s+(on\s+screen|pop|appear)|words?\s+(pop|appear|come\s+in)|"
     r"\bbig\s+words\b", "key_words"),
    (r"lower\s+thirds?|name\s+(tag|strip|bar)|naam\s+ki\s+patti", "lower_third"),
    (r"\btitles?\b|\bheading\b|عنوان", "title"),
    (r"\bcounters?\b|count(ing)?\s+up|numbers?\s+(count|roll)", "counters"),
    (r"\bcharts?\b|\bgraphs?\b|\bbars?\b", "charts"),
    (r"\bmaps?\b|naqsh[ae]|نقشہ", "maps"),
    (r"\barrows?\b|\bcallouts?\b|\brings?\b|circle\s+around|\bdials?\b", "callouts"),
    (r"lines?\s+(that\s+)?draw|draw[\s-]+on|underlines?|hand[\s-]?drawn", "lines"),
    (r"sparkl\w*|particles?|glitter|chamak", "sparkles"),
    (r"light\s+sweeps?|\bshine\b|\bglint\b|light\s+leaks?", "light_sweep"),
)
_GRAPHIC_NOTES = {
    "light_sweep": "A light sweep: once, on the title or the closing card; never on Quran text.",
    "sparkles": "Sparkles: on the payoff moment only.",
}


def _rule_graphics(clause, found):
    read = False
    if re.search(r"\b(no|without|bina|بغیر)\s+(graphics?|animations?|motion\s+graphics|text)\b|graphics?\s+(nahi|"
                 r"نہیں)", clause):
        found.set("graphics", "density", "none", 0.95, clause)
        found.restrict("no_graphics", clause)
        return True
    for pattern, kind in _GRAPHIC_RULES:
        if re.search(pattern, clause):
            found.add_kind(kind, 0.9, clause, _GRAPHIC_NOTES.get(kind, ""))
            read = True
    graphic_words = re.search(r"graphics?|animation\w*|motion|icons?|cards?|text|گرافک|اینیمیشن", clause)
    if re.search(r"\b(heavy|lots\s+of|a\s+lot\s+of|many|full\s+of|bohat|bahut|zyada|زیادہ|بہت)\b", clause) and \
            graphic_words:
        found.set("graphics", "density", "heavy", 0.9, clause)
        read = True
    elif re.search(r"\b(light|few|little|minimal|subtle|thod[aei]|kam|کم|تھوڑ)\b", clause) and graphic_words:
        found.set("graphics", "density", "light", 0.9, clause)
        read = True
    elif re.search(r"motion[\s-]*graphics?|animat\w*|موشن\s*گرافک\w*|اینیمیشن", clause):
        found.set("graphics", "density", "heavy", 0.75, clause)
        read = True
    return read


_FONT_RULES = ((r"condensed|narrow|\btall\b|anton|bebas|impact", "condensed"),
               (r"script|handwrit\w*|hand[\s-]written|cursive|signature|calligraph\w*", "script"),
               (r"\bwide\b|extended|spaced\s+out", "wide"), (r"\bserif\b", "serif"),
               (r"sans|clean\s+(type|font)|simple\s+(type|font)|modern\s+(type|font)", "sans"),
               (r"nastaliq|نستعلیق", "nastaliq"))


def _colour_mentions(clause):
    names = sorted(set(COLOURS) | set(_COLOUR_ALIASES), key=len, reverse=True)
    pattern = re.compile(rf"(?:\b(?:{_DARK}|{_LIGHT})\s+)?(?<!\w)(?:{'|'.join(re.escape(n) for n in names)})(?!\w)")
    return list(pattern.finditer(clause))


def _rule_look(clause, found):
    read = False
    if re.search(r"clean\s+cards?|card\s+look|poster\s+look", clause):
        found.set("look", "base", "clean_cards", 0.9, clause)
        read = True
    is_type = re.search(r"\b(type|font|typography|text|letters?|words?|headline|title|likhai|لکھائی|فونٹ)\b", clause)
    for pattern, kind in _FONT_RULES:
        if re.search(pattern, clause) and (is_type or kind in ("script", "nastaliq") or "accent" in clause):
            note = "The handwritten script font is for English words only; Urdu words stay in Nastaliq." \
                if kind == "script" else ""
            if kind == "script" or (("accent" in clause) and not is_type):
                found.set("look", "accent_font", kind, 0.9, clause, note)
            else:
                found.set("look", "headline_font", kind, 0.9, clause, note)
            read = True
    for match in _colour_mentions(clause):
        hex_value = colour_hex(match.group(0))
        if not hex_value:
            continue
        after = clause[match.end():match.end() + 40]
        before = clause[max(0, match.start() - 12):match.start()]
        if re.search(r"^\W*(\w+\s+){0,2}(accent|highlight|marker|pop)", after):
            role, sure = "accent", 0.9
        elif re.search(r"^\W*(\w+\s+){0,1}(background|backdrop|stage|bg|screen|پس\s*منظر)", after) or \
                re.search(r"\b(on|over|against|par|پر)\s+$", before):
            role, sure = "stage", 0.9
        elif re.search(r"^\W*(\w+\s+){0,1}(cards?|paper|box(es)?|panels?)", after):
            role, sure = "paper", 0.9
        elif re.search(r"^\W*(\w+\s+){0,2}(text|type|font|words?|title|headline|letters?)", after):
            role, sure = "headline_colour", 0.9
        else:  # No role word: the first such colour is the accent, the next the background.
            role = "accent" if "accent" not in found.values.get("look", {}) else "stage"
            sure = 0.6
        if role == "accent" and found.values.get("look", {}).get("accent") not in (None, hex_value):
            found.note("look", f"Professional editors use one accent colour; Cutroom keeps the first one and not "
                               f"{match.group(0)}.")
            read = True
            continue
        found.set("look", role, hex_value, sure, clause)
        read = True
    return read


def _rule_colour(clause, found):
    for pattern, grade in ((r"black\s+(and|&|-and-)\s+white|black-and-white|\bb\s*&\s*w\b|monochrome", "black_white"),
                           (r"\bwarm\w*\s+(look|colou?rs?|tones?|grade|light)|garm\s+rang", "warm"),
                           (r"\b(cool|cold)\s+(look|colou?rs?|tones?|grade)|blue\s+tint", "cool"),
                           (r"\b(vivid|vibrant|colou?rful|saturated|punchy\s+colou?rs?)\b", "vivid"),
                           (r"\b(moody|cinematic|film\s+look|dark\s+(look|grade|mood))\b", "moody"),
                           (r"\bnatural\s+(look|colou?rs?|tones?)|real\s+colou?rs?|as\s+it\s+is", "natural")):
        if re.search(pattern, clause):
            note = "Professional editors keep one grade for the whole video and skin tones natural." \
                if grade in ("moody", "vivid") else ""
            found.set("colour", "grade", grade, 0.9, clause, note)
            return True
    return False


def _rule_framing(clause, found):
    if not re.search(r"zoom\w*|punch[\s-]?ins?|push[\s-]?ins?", clause):
        return False
    if re.search(r"\b(no|without|bina)\s+(zoom\w*|punch)", clause):
        for name, value in OFF["framing"].items():
            found.set("framing", name, value, 0.95, clause)
        found.restrict("no_zoom", clause)
        return True
    match = re.search(r"(\d+)\s*%", clause)
    if match:
        percent = int(match.group(1))
        percent = percent - 100 if percent > 100 else percent
        found.set("framing", "zoom_percent", max(0, min(30, percent)), 0.9, match.group(0))
    match = re.search(r"(\d+)\s*(?:zooms?|punch[\s-]?ins?)\s*(?:per|a|each|in\s+a|har)\s*minute", clause)
    if match:
        found.set("framing", "per_min", max(0, min(12, int(match.group(1)))), 0.9, match.group(0))
    if re.search(r"slow\s+(zoom|push)|push[\s-]?ins?|ken\s+burns|gentle\s+zoom", clause):
        found.set("framing", "push_in", True, 0.9, clause)
        if not re.search(r"punch|\d+\s*%", clause):
            return True
    found.set("framing", "per_min", 4, 0.6, clause)
    found.set("framing", "zoom_percent", 10, 0.6, clause)
    return True


def _rule_transitions(clause, found):
    for pattern, kind in ((r"\bno\s+transitions?|straight\s+cuts?|only\s+cuts|hard\s+cuts?|just\s+cuts", "cut"),
                          (r"card\s+wipes?|\bwipes?\b", "card_wipe"),
                          (r"\bslid\w*|carousel", "slide"),
                          (r"whip\w*|swipe\w*|fast\s+transitions?|punchy\s+transitions?|zoom\s+transitions?",
                           "punchy"),
                          (r"dissolv\w*|cross[\s-]?fades?|\bfades?\b|soft\s+transitions?|smooth\s+transitions?",
                           "soft")):
        if re.search(pattern, clause):
            note = ("Cards that slide count as changes on screen; on speech the cuts stay clean." if kind == "slide"
                    else "")
            found.set("transitions", "kind", kind, 0.9, clause, note)
            if kind == "cut" and re.search(r"no\s+transitions?", clause):
                found.restrict("no_transitions", clause)
            return True
    return False


def _rule_sound(clause, found):
    read = False
    if re.search(r"nasheed|nashid|نشید|نعت|naat", clause):
        found.set("sound", "bed", "nasheed", 0.95, clause)
        read = True
    if re.search(r"natural\s+sounds?|nature\s+sounds?|ambient|real\s+sounds?|room\s+sound", clause):
        found.set("sound", "bed", "natural", 0.95, clause)
        read = True
    if re.search(r"\b(no|without|bina|بغیر)\s+(music|gaana|songs?|موسیقی)", clause):
        found.set("sound", "bed", "none", 0.95, clause)
        found.restrict("no_music", clause)
        return True
    if re.search(r"\bmusic\b|\bsongs?\b|gaana|gaane|موسیقی|گانا|\bbeats?\b", clause) and not read:
        found.set("sound", "bed", "none", 0.95, clause, "No ordinary music on your videos (your rule). A nasheed "
                  "(voice only) or natural sound can be used instead: correct this line to choose one.")
        found.restrict("no_music", clause)
        read = True
    if re.search(r"\b(no|without|bina)\s+(sound\s+effects?|sfx|whoosh\w*)", clause):
        found.set("sound", "effects", "none", 0.95, clause)
        found.restrict("no_sound_effects", clause)
        return True
    if re.search(r"sound\s+effects?|\bsfx\b|whoosh\w*|\bpops?\s+sounds?|clicks?\b|swoosh", clause):
        found.set("sound", "effects", "soft", 0.85, clause, "Sound accents stay soft, about one in 15 s at most, and "
                  "never on a verse, a hadith or a dua (professional practice and your rules).")
        read = True
    return read


def _rule_broll(clause, found):
    if not re.search(r"b[\s-]?roll|stock\s+(footage|video|clips?)|cutaways?", clause):
        return False
    if re.search(r"\b(no|without|bina)\s+(b[\s-]?roll|stock|cutaways?)", clause):
        found.set("broll", "share", 0, 0.95, clause)
        found.restrict("no_broll", clause)
        return True
    match = re.search(r"(\d+)\s*%", clause)
    share = max(0, min(50, int(match.group(1)))) if match else 20
    found.set("broll", "share", share, 0.9 if match else 0.65, clause)
    return True


def _rule_structure(clause, found):
    read = False
    if re.search(r"\b(shorts?|reels?|tik\s*tok|vertical|9\s*:\s*16)\b|شارٹ|ریل", clause):
        found.set("structure", "platform", "shorts", 0.9, clause)
        read = True
    elif re.search(r"\b(youtube|landscape|16\s*:\s*9|long\s+video|horizontal)\b|یوٹیوب", clause):
        found.set("structure", "platform", "youtube_long", 0.9, clause)
        read = True
    match = _LENGTH.search(clause)
    if match:
        number, unit = (match.group("n"), match.group("u")) if match.group("n") else (match.group("n2"),
                                                                                       match.group("u2"))
        found.set("structure", "length_s", max(0, min(7200, round(_ms(float(number), unit) / 1000))), 0.9,
                  match.group(0))
        read = True
    return read


_TEXT_WORDS = r"\b(text|words?|titles?|graphics?|cards?|headlines?|likhai)\b|لکھائی"
_TEXT_COUNT = re.compile(r"(?P<n>\d+)\s*(?:graphics?|cards?|titles?|texts?)\s*(?:per|a|each|in\s+a|har)\s*minute")
_TEXT_HOLD = re.compile(rf"(?:stays?|holds?|lasts?|on\s+screen\s+for|for)\s+(?:about\s+)?(?P<n>{_N})\s*"
                        rf"(?P<u>{_SECOND})")


def _rule_text(clause, found):
    """Where the graphics' words sit, how big they are, how many a minute and how long each stays ("text at the
    top", "big titles on the left", "20 cards a minute", "each title stays 2 seconds"). Captions have their own
    rule."""
    if not re.search(_TEXT_WORDS, clause) or re.search(r"\b(captions?|subtitles?|subs)\b|text\s+on\s+screen|"
                                                       r"behind", clause):
        return False
    read = False
    for pattern, position in ((r"\b(at|on|in)\s+the\s+(top|upper\s+part)\b|\boopar\b|اوپر", "top"),
                              (r"\b(at|in)\s+the\s+(middle|centre|center)\b|\bbeech\s+mein\b", "middle"),
                              (r"\b(at|on|in)\s+the\s+(bottom|lower\s+part)\b|\bneeche\b|نیچے", "bottom")):
        if re.search(pattern, clause):
            found.set("text", "position", position, 0.9, clause)
            read = True
            break
    for pattern, side in ((r"\b(on|at)\s+the\s+left\b|\bleft\s+side\b", "left"),
                          (r"\b(on|at)\s+the\s+right\b|\bright\s+side\b", "right")):
        if re.search(pattern, clause):
            found.set("text", "side", side, 0.9, clause)
            read = True
            break
    for pattern, size in ((r"\b(big|large|huge|bari|bade)\b", "large"), (r"\b(small|tiny|chhot[ae])\b", "small")):
        if re.search(pattern, clause) and read:  # Only with a place: "big words" alone is a kind of graphic.
            found.set("text", "size", size, 0.85, clause)
            break
    match = _TEXT_COUNT.search(clause)
    if match:
        found.set("text", "per_min", max(0, min(60, int(match.group("n")))), 0.9, match.group(0))
        read = True
    match = _TEXT_HOLD.search(clause)
    if match and _number(match.group("n")) is not None:
        found.set("text", "hold_ms", max(0, min(20000, _ms(_number(match.group("n")), match.group("u")))), 0.9,
                  match.group(0))
        read = True
    return read


def _rule_restrictions(clause, found):
    if re.search(r"(nothing|no\s+text|no\s+graphics?|never)\s+(over|on)\s+(the\s+)?faces?|off\s+(the\s+)?faces?|"
                 r"don'?t\s+cover\s+(the\s+)?faces?", clause):
        found.restrict("off_faces", clause)
        return True
    return False


def _rule_not_yet(clause, found):
    for pattern, why in NOT_YET:
        if re.search(pattern, clause):
            found.not_possible.append({"words": clause, "why": why})
            return True
    return False


def _rule_base(clause, found):
    """A base style or a kind of video named ("calm bayan", "family", "motion graphics"): edit_brief's own rules
    read it (choose_base uses it)."""
    import edit_brief
    instruction = edit_brief.parse_instruction(clause)
    return bool(instruction.style or instruction.kind)


RULES = (_rule_not_yet, _rule_base, _rule_pace, _rule_hook, _rule_captions, _rule_graphics, _rule_look, _rule_colour,
         _rule_framing, _rule_transitions, _rule_sound, _rule_broll, _rule_structure, _rule_restrictions, _rule_text)


def clauses(text: str) -> list[str]:
    """The description cut into short parts (commas, full stops, "and", "with", "aur", "اور", "ke saath"), in
    lower case with Urdu digits as 0-9. Pairs that belong together ("black and white", "Urdu and English") stay."""
    plain = " ".join(str(text or "").translate(_URDU_DIGITS).casefold().split())[:MAX_WORDS]
    plain = re.sub(r"black\s+(and|&)\s+white", "black-and-white", plain)
    plain = re.sub(r"(urdu|english|arabic)\s+(and|aur|&|اور)\s+(urdu|english|arabic)", r"\1+\3", plain)
    parts = re.split(r"[,;!?\n،۔؛]+|\.(?!\d)|\s+(?:and|with|plus|aur|اور|ke\s+sa+th|کے\s+ساتھ|also|then)\s+", plain)
    return [part.strip(" -:") for part in parts if part and part.strip(" -:")]


def _meaningful(clause: str) -> bool:
    return any(word not in _FILLER_WORDS and len(word) > 1 for word in re.findall(r"\w+", clause))


def read_words(text: str) -> tuple[_Found, list[str]]:
    """(what the rules read, the parts no rule read)."""
    found, unread = _Found(), []
    for clause in clauses(text):
        hits = [rule(clause, found) for rule in RULES]
        if not any(hits) and _meaningful(clause):
            unread.append(clause)
    return found, unread


# ----------------------------------------------------------------------------- the base style and defaults
def _base_ids() -> tuple:
    import edit_brief
    return edit_brief.STYLE_IDS


def choose_base(text: str, found: _Found) -> str:
    """The BRAIN playbook the style starts from: what edit_brief reads in the words (its rules), else heavy graphics
    or cards -> Motion-Graphics Edit."""
    import edit_brief
    instruction = edit_brief.parse_instruction(text)
    graphics = found.values.get("graphics", {})
    if graphics.get("kinds") or graphics.get("density") in ("heavy", "medium") or \
            found.values.get("look", {}).get("base") == "clean_cards":
        if instruction.style not in ("calm_bayan", "quiet_reflection"):
            return "motion_graphics"
    kind = instruction.kind
    if kind == "bayan":
        kind = "bayan_short" if instruction.platform == "shorts" or \
            found.values.get("structure", {}).get("platform") == "shorts" else "bayan_long"
    return edit_brief.choose_style(kind, instruction)


def load_base(base: str) -> dict:
    import edit_compile
    return edit_compile.load_playbook(base)


def base_values(base: str) -> dict:
    """Every component's value from the base playbook (what a part he did not speak about keeps)."""
    playbook = load_base(base)
    budgets, moves = playbook.get("budgets", {}), playbook.get("moves", [])
    values = deepcopy(_DEFAULT_VALUES)
    changes = budgets.get("visual_changes_per_min") or 20
    values["pace"]["change_ms"] = max(300, min(60000, round(60000 / changes)))
    kinds = [kind for move, kind in (("title", "title"), ("emphasis_word", "key_words"), ("icon_accent", "icons"),
                                     ("card_scene", "cards"), ("lower_third", "lower_third"),
                                     ("sparkles", "sparkles"), ("light_sweep", "light_sweep")) if move in moves]
    graphics = budgets.get("graphics_per_min", 0)
    values["graphics"] = {"kinds": [kind for kind in GRAPHIC_KINDS if kind in kinds],
                          "density": "none" if not kinds else "heavy" if graphics >= 12 else "medium"
                          if graphics >= 6 else "light"}
    values["framing"]["per_min"] = int(min(12, budgets.get("punch_ins_per_min", 2)))
    values["framing"]["push_in"] = "slow_push" in moves
    values["hook"]["kind"] = "best_moment" if "hook_first" in moves or playbook.get("defaults", {}).get("hook") \
        else "none"
    values["structure"]["order"] = "hook_first" if "hook_first" in moves else "as_is"
    values["sound"]["bed"] = "nasheed" if "nasheed_bed" in moves else "none"
    values["sound"]["effects"] = "soft" if budgets.get("sound_accents_per_min") else "none"
    values["broll"]["share"] = 20 if "broll" in moves else 0
    look = playbook.get("look", {}).get("motion_look", "")
    values["look"]["base"] = look if look in SPECS["look"]["base"][1] else ""
    if base in ("calm_bayan", "quiet_reflection"):
        values["captions"]["style"] = "sentence"
        values["captions"]["accent_word"] = False
    return values


# ----------------------------------------------------------------------------- the model (closed question)
def _field_schema(spec) -> dict:
    if spec[0] == "int":
        return {"type": "integer", "minimum": spec[1], "maximum": spec[2]}
    if spec[0] == "choice":
        return {"type": "string", "enum": list(spec[1])}
    if spec[0] == "list":
        return {"type": "array", "items": {"type": "string", "enum": list(spec[1])}, "uniqueItems": True}
    if spec[0] == "bool":
        return {"type": "boolean"}
    return {"type": "string", "enum": sorted(COLOURS)}


def _field_words(spec) -> str:
    if spec[0] == "int":
        return f"a whole number {spec[1]}-{spec[2]}"
    if spec[0] in ("choice", "list"):
        return ("one of " if spec[0] == "choice" else "any of ") + ", ".join(value or '""' for value in spec[1])
    if spec[0] == "bool":
        return "true or false"
    return "a colour name: " + ", ".join(sorted(COLOURS))


SYSTEM = ("You help a video editor write down an editing style. Cutroom has already read part of his words. For the "
          "parts it could not read, choose values ONLY from the lists offered; leave out every part the words do not "
          "speak about. You never name a tool. A wish no listed value can express goes into not_possible, quoting "
          "his words exactly. First write a short 'why', then the values.")


def model_request(description: str, unread, found: _Found | None = None, *, only=None) -> tuple[str, str, dict]:
    """(system, prompt, schema): the closed question about the parts no rule read. ``only`` limits it to some
    components (a correction). Only the owner's words leave the PC - never a measurement."""
    keys = [key for key in COMPONENTS if only is None or key in only]
    properties, lines = {}, []
    for key in keys:
        fields = {name: _field_schema(spec) for name, spec in SPECS[key].items()}
        properties[key] = {"type": "object", "properties": fields, "additionalProperties": False}
        lines.append(f"- {key} ({LABELS[key]}): " + "; ".join(f"{name}: {_field_words(spec)}"
                                                               for name, spec in SPECS[key].items()))
    schema = {"type": "object", "properties": {
        "why": {"type": "string", "maxLength": 600},
        "components": {"type": "object", "properties": properties, "additionalProperties": False},
        "not_possible": {"type": "array", "maxItems": 8, "items": {
            "type": "object", "properties": {"words": {"type": "string", "maxLength": 200},
                                             "why": {"type": "string", "maxLength": 200}},
            "required": ["words", "why"], "additionalProperties": False}}},
        "required": ["why", "components"], "additionalProperties": False}
    known = ""
    if found is not None and found.values:
        known = "\nAlready read (do not change): " + json.dumps(found.values, ensure_ascii=False)[:1500]
    prompt = ("Parts of a style and their values:\n" + "\n".join(lines) + "\nPace change_ms: how often something "
              "changes on screen, in milliseconds.\n\nHis whole description:\n" + (description or "").strip()[:2000]
              + known + "\n\nThe parts to read now:\n" + "\n".join(f"- {part}" for part in unread)[:2000])
    return SYSTEM, prompt, schema


def read_answer(answer, found: _Found, description: str, *, source_sure: float = MODEL_CONFIDENCE,
                only=None) -> list[str]:
    """Put the model's answer into ``found``: only offered values, never over what the rules read; a "not
    possible" wish only when it quotes the description. Returns the components it filled."""
    filled = []
    components = answer.get("components") if isinstance(answer, dict) else None
    for key, fields in (components or {}).items() if isinstance(components, dict) else ():
        if key not in SPECS or not isinstance(fields, dict) or (only is not None and key not in only):
            continue
        for name, value in fields.items():
            if name not in SPECS[key]:
                continue
            if SPECS[key][name][0] == "colour":
                value = colour_hex(value) if isinstance(value, str) else None
                if not value:
                    continue
            try:
                value = _check_field(key, name, value)
            except TeachError:
                continue
            if key == "graphics" and name == "kinds":
                for kind in value:
                    found.add_kind(kind, source_sure, "(read by the model)")
                if value and key not in filled:
                    filled.append(key)
                continue
            if name in found.values.get(key, {}):
                continue
            found.set(key, name, value, source_sure, "")
            if key not in filled:
                filled.append(key)
    plain = " ".join((description or "").casefold().split())
    for entry in answer.get("not_possible") or () if isinstance(answer, dict) else ():
        if not isinstance(entry, dict):
            continue
        words = " ".join(str(entry.get("words", "")).casefold().split())[:200]
        if len(words) >= 3 and words in plain and all(item["words"] != words for item in found.not_possible):
            found.not_possible.append({"words": words, "why": str(entry.get("why", ""))[:200] or
                                       "No Cutroom tool can make this yet."})
    return filled


def _ask(model, request, *, images=None, cancel_event=None) -> dict:
    system, prompt, schema = request
    kwargs = {"name": "style"}
    if images:
        kwargs["images"] = list(images)
    if cancel_event is not None:
        kwargs["cancel_event"] = cancel_event
    try:
        return model.complete_json(system, prompt, schema, **kwargs)
    except TypeError:
        kwargs.pop("cancel_event", None)
        return model.complete_json(system, prompt, schema, **kwargs)


# ----------------------------------------------------------------------------- frames and a reference
def frames_allowed(mode: str, vision_side: str) -> bool:
    """Whether example frames may go to a seeing model on ``vision_side`` ("local" / "paid") for a video in ``mode``
    (Local / Paid / Mixed: ai_budget.routed_side of the "vision" task)."""
    from ai_budget import routed_side
    return routed_side("vision", mode if mode in ("local", "paid", "mixed") else "local") == vision_side


FRAMES_SYSTEM = ("You look at frames of a reference video and say which kinds of graphics you see and the kind of "
                 "font of the big words. Choose only from the values offered; leave out what you do not see.")


def frames_request() -> tuple[str, str, dict]:
    graphics = SPECS["graphics"]["kinds"]
    schema = {"type": "object", "properties": {
        "why": {"type": "string", "maxLength": 400},
        "components": {"type": "object", "additionalProperties": False, "properties": {
            "graphics": {"type": "object", "additionalProperties": False,
                         "properties": {"kinds": _field_schema(graphics)}},
            "look": {"type": "object", "additionalProperties": False,
                     "properties": {"headline_font": _field_schema(SPECS["look"]["headline_font"]),
                                    "accent_font": _field_schema(SPECS["look"]["accent_font"])}}}}},
        "required": ["why", "components"], "additionalProperties": False}
    prompt = ("Kinds of graphics: " + ", ".join(GRAPHIC_KINDS) + ".\nFont kinds: " + ", ".join(FONT_KINDS)
              + ".\nWhich do these frames show?")
    return FRAMES_SYSTEM, prompt, schema


def _measure_frames(frames, found: _Found, notes: list) -> None:
    """The frames' colours and grade, measured on this PC (no model): the main colour as the stage and the warmth
    as the grade, where the words did not say them."""
    from style_profiles import combine_looks, measure_picture
    looks = []
    for path in list(frames or ())[:8]:
        try:
            looks.append(measure_picture(path))
        except (OSError, ValueError):
            notes.append(f"A frame could not be read: {Path(str(path)).name}.")
    if not looks:
        return
    look = combine_looks(looks)
    palette = look.get("palette") or []
    if palette:
        found.set("look", "stage", palette[0]["color"].lower(), 0.5, "")
        found.words.setdefault("look", []).append("(the frames' main colour)")
    grade = ("black_white" if look["saturation"] < 6 else "warm" if look["warmth"] > 8 else "cool"
             if look["warmth"] < -8 else "vivid" if look["saturation"] > 50 else "natural")
    found.set("colour", "grade", grade, 0.5, "(measured in the frames)")
    notes.append(f"Measured {len(looks)} frame{'s' if len(looks) != 1 else ''} on this PC (colours and warmth).")


def _use_reference(reference: dict, found: _Found, notes: list) -> list[str]:
    """A style Learn measured: the pace (its median shot) and the transitions where the words did not say them."""
    used = []
    median = ((reference or {}).get("shots") or {}).get("median_ms")
    if isinstance(median, (int, float)) and median > 0:
        if "change_ms" in found.values.get("pace", {}):
            notes.append(f"The reference cuts about every {median / 1000:.1f} s; your words decide the pace.")
        else:
            found.set("pace", "change_ms", int(max(300, min(60000, round(median)))), 0.8, "")
            used.append("pace")
    usage = (reference or {}).get("usage") or {}
    share = usage.get("transitions_per_cut")
    if isinstance(share, (int, float)) and "kind" not in found.values.get("transitions", {}):
        found.set("transitions", "kind", "soft" if share >= 0.3 else "cut", 0.8, "")
        used.append("transitions")
    return used


def _use_measured(measured: dict, found: _Found, notes: list) -> list[str]:
    """A style measured in reference videos (style_references.values): every value the owner's words (and the model
    reading them) did not set. Returns the parts that came from the references alone."""
    import style_references
    values, sure, why = style_references.values(measured)
    before = {key for key, fields in found.values.items() if fields}
    count = int((measured or {}).get("videos") or 1)
    videos = f"{count} reference video{'s' if count != 1 else ''}"
    words = f"(measured in {videos})"
    used = []
    for key, fields in values.items():
        if key not in SPECS:
            continue
        added = False
        for name, value in fields.items():
            if key == "graphics" and name == "kinds":
                if not found.values.get("graphics", {}).get("kinds"):
                    for kind in value:
                        found.add_kind(kind, sure.get(key, 0.6), words)
                    added = added or bool(value)
                continue
            if name in found.values.get(key, {}):
                continue
            try:
                value = _check_field(key, name, value)
            except TeachError:
                continue
            found.set(key, name, value, sure.get(key, 0.6), words)
            added = True
        if added and why.get(key):
            found.note(key, why[key])
        if added and key not in before:
            used.append(key)
    taken = sorted(key for key in values if key in before)
    notes.append(f"Measured in {videos} on this PC; your words decide "
                 + (", ".join(LABELS[key].lower() for key in taken) if taken else "nothing yet") + ".")
    return used


# ----------------------------------------------------------------------------- teach, correct
def teach(description: str, *, reference: dict | None = None, frames=(), model=None, vision=None,
          mode: str = "local", vision_side: str = "local", cancel_event=None,
          measured: dict | None = None) -> Breakdown:
    """The owner's description broken into COMPONENTS: rules first; the parts no rule read go to ``model`` (a
    provider with complete_json; None: rules only) as one closed question; ``reference`` (a measured style profile)
    fills the pace and transitions the words did not give; ``frames`` (picture paths) are measured on this PC and go
    to ``vision`` only when the video's ``mode`` routes vision to ``vision_side``. ``measured`` (a style measured in
    reference videos, style_references.pool; a reference profile that carries one under "reference_style" gives
    it too) fills every part the words did not speak about. Every other part keeps the base style's value. A model
    that fails leaves the rules' reading (a note says so)."""
    text = " ".join(str(description or "").split())
    if measured is None and isinstance((reference or {}).get("reference_style"), dict):
        measured, reference = reference["reference_style"], None
    if not text and not reference and not frames and not measured:
        raise TeachError("Describe the style in your own words first (English, Roman Urdu or Urdu).")
    found, unread = read_words(text)
    notes: list[str] = []
    from_reference = _use_reference(reference, found, notes) if reference else []
    from_model: list[str] = []
    if unread and model is not None:
        try:
            answer = _ask(model, model_request(text, unread, found), cancel_event=cancel_event)
            from_model = read_answer(answer, found, text)
            notes.append("The local model read the parts the rules could not." if from_model or found.not_possible
                         else "The model did not find more in your words.")
            unread = [part for part in unread if not any(part in item["words"] or item["words"] in part
                                                         for item in found.not_possible)]
            if from_model:
                unread = []
        except Exception as error:  # noqa: BLE001 - any provider failure: the rules' reading stands.
            notes.append(f"The model could not read the rest ({str(error)[:120]}); the rules' reading is shown.")
    elif unread:
        notes.append("No AI model was used: Cutroom read your words with its rules. Correct a line, or write the "
                     "parts it did not understand in other words.")
    from_frames: list[str] = []
    if frames:
        _measure_frames(frames, found, notes)
        if vision is not None:
            if not frames_allowed(mode, vision_side):
                notes.append("The frames stayed on this PC: this video's AI mode does not send pictures there.")
            elif not getattr(vision, "supports_images", True):
                notes.append("The chosen model cannot see pictures; only the measured colours were used.")
            else:
                try:
                    answer = _ask(vision, frames_request(), images=list(frames)[:8], cancel_event=cancel_event)
                    from_frames = read_answer(answer, found, text, source_sure=0.55,
                                              only=("graphics", "look"))
                    notes.append("A seeing model looked at the frames.")
                except Exception as error:  # noqa: BLE001 - the frames are optional.
                    notes.append(f"The seeing model could not look at the frames ({str(error)[:120]}).")
    from_measured = _use_measured(measured, found, notes) if measured else []
    base = choose_base(text, found)
    defaults = base_values(base)
    components = {}
    for key in COMPONENTS:
        own = found.values.get(key, {})
        value = dict(defaults[key])
        value.update(own)
        if key == "graphics" and own.get("kinds") and "density" not in own:
            value["density"] = "medium" if defaults[key]["density"] in ("none", "light") else value["density"]
        if key == "graphics" and own.get("density") == "none":
            value["kinds"] = []
        if key == "look" and found.values.get("graphics", {}).get("kinds") and not value["base"]:
            value["base"] = "clean_cards"
        value = clean_value(key, value)
        if own:
            source = ("the model" if key in from_model and found.sure.get(key, 0) <= MODEL_CONFIDENCE
                      else "reference video" if key in from_reference or key in from_measured
                      else "reference pictures" if key in from_frames or found.sure.get(key) == 0.5
                      else "your words")
            confidence = found.sure.get(key, 0.5)
        else:
            source, confidence = "base style", 0.3
        component = Component(key, value, round(confidence, 2), source, "; ".join(found.words.get(key, []))[:300],
                              " ".join(found.notes.get(key, []))[:600])
        components[key] = component
    _professional_notes(components)
    if "text_behind" in components["graphics"].value["kinds"]:
        graphics = components["graphics"]
        graphics.note = (graphics.note + " " + text_behind_words(base)).strip()
    for component in components.values():
        component.tools = tools_for(component.key, component.value)
    return Breakdown(text, base, components, found.not_possible, unread, notes, deepcopy(measured or {}))


def _professional_notes(components: dict) -> None:
    """Notes where professional practice differs from the plain words (said, never done silently)."""
    pace = components["pace"]
    if pace.value["change_ms"] < MIN_SPEECH_CUT_MS and pace.source != "base style":
        extra = (f"Professionals count every change (a cut, a card moving, words coming in). On speech they keep "
                 f"cuts at least about {MIN_SPEECH_CUT_MS / 1000:.1f} s apart, so the other changes are graphics.")
        pace.note = (pace.note + " " + extra).strip()
    restrictions = components["restrictions"]
    restrictions.note = (restrictions.note + " " + ALWAYS).strip()


def text_behind_rule(base: str) -> dict:
    """How text behind the speaker is used in a style starting from ``base`` (owner's decision 67): a motion style
    up to TEXT_BEHIND_PER_MIN times a minute on key moments, TEXT_BEHIND_GAP_MS apart; a calm, Bayan, reminder or
    family style once, on the title. Never over recitation."""
    if base in TEXT_BEHIND_ONCE:
        return {"where": "title", "per_min": 0, "once": True, "min_gap_ms": 0, "never_on_protected": True}
    return {"where": "key_moments", "per_min": TEXT_BEHIND_PER_MIN, "once": False,
            "min_gap_ms": TEXT_BEHIND_GAP_MS, "never_on_protected": True}


def text_behind_words(base: str) -> str:
    """Decision 67 in plain words for the table's note."""
    if text_behind_rule(base)["once"]:
        return ("Text behind the person: once per video, on the title (a calm style; more looks like a gimmick). "
                "Never over recitation.")
    return (f"Text behind the person: up to {TEXT_BEHIND_PER_MIN} times a minute, only on key moments (the hook "
            f"headline, a number, a key word), at least {TEXT_BEHIND_GAP_MS // 1000} s apart, never over "
            "recitation.")


def correct(breakdown, key: str, words: str, *, model=None) -> Breakdown:
    """The owner's correction of one line, in his own words: read by the rules (only that line's values are taken),
    else by ``model`` asked about that line alone. "none" / "no" / "off" / "nahi" turns the line off. Raises
    TeachError when nothing could be read."""
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else deepcopy(breakdown)
    if key not in COMPONENTS:
        raise TeachError(f"Unknown line: {key!r}.")
    text = " ".join(str(words or "").split())
    if not text:
        raise TeachError("Write how this line should be.")
    current = breakdown.components[key]
    if re.fullmatch(r"(none|no|off|nothing|remove|nahi|nahin|kuch\s+nahi|نہیں|کچھ\s+نہیں)\.?", text.casefold()):
        if key not in OFF:
            raise TeachError(f"{LABELS[key]} cannot be turned off.")
        value = clean_value(key, dict(current.value, **OFF[key]))
    else:
        found, unread = read_words(text)
        own = found.values.get(key, {})
        if not own and key == "look" and found.values.get("look"):
            own = found.values["look"]
        if not own and model is not None:
            try:
                answer = _ask(model, model_request(text, [text], None, only=(key,)))
                read_answer(answer, found, text, only=(key,))
                own = found.values.get(key, {})
            except Exception:  # noqa: BLE001 - the correction is then not understood.
                own = {}
        if not own:
            raise TeachError(f"Cutroom did not understand these words for {LABELS[key]}. Try other words, for "
                             f"example {EXAMPLES.get(key, 'none')!r}.")
        value = dict(current.value)
        if key == "graphics" and "kinds" in own:
            value["kinds"] = []
        value.update(own)
        value = clean_value(key, value)
    current.value, current.confidence, current.source, current.words = value, 1.0, "your correction", text[:300]
    current.note = ALWAYS if key == "restrictions" else ""
    current.tools = tools_for(key, value)
    return breakdown


EXAMPLES = {"pace": "a change every 2 seconds", "hook": "start with a question", "captions": "big Urdu captions "
            "word by word", "graphics": "icons and key words, heavy", "look": "cream cards on navy with a gold accent",
            "colour": "warm look", "framing": "slow push-ins", "transitions": "soft fades", "sound": "a soft nasheed",
            "broll": "20 % b-roll", "structure": "a 60 second Short", "restrictions": "nothing over faces",
            "text": "titles at the top that stay 2 seconds"}


def set_value(breakdown, key: str, values: dict) -> Breakdown:
    """A line set directly ({field: value}, checked against SPECS): the command's corrections."""
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else deepcopy(breakdown)
    if key not in COMPONENTS:
        raise TeachError(f"Unknown line: {key!r}.")
    if not isinstance(values, dict):
        raise TeachError(f"{LABELS[key]}: give the settings by name.")
    current = breakdown.components[key]
    values = dict(values)
    for name in [name for name in values if SPECS[key].get(name, ("",))[0] == "colour"]:
        if isinstance(values[name], str) and not values[name].startswith("#"):
            values[name] = colour_hex(values[name]) or values[name]
    current.value = clean_value(key, dict(current.value, **values))
    current.confidence, current.source = 1.0, "your correction"
    current.tools = tools_for(key, current.value)
    return breakdown


# ----------------------------------------------------------------------------- showing it back
def value_words(key: str, value: dict) -> str:
    """A component's value in short plain words."""
    if key == "pace":
        seconds = value["change_ms"] / 1000
        return f"a change every {seconds:g} s (about {60 / seconds:.0f} a minute)"
    if key == "hook":
        if value["kind"] == "none":
            return "no special hook"
        kinds = {"best_moment": "the strongest moment first", "question": "a question", "bold_claim": "a bold line",
                 "title_text": "a title"}
        return f"{kinds[value['kind']]} in the first {value['seconds']} s"
    if key == "captions":
        if value["style"] == "none":
            return "no captions"
        styles = {"sentence": "full sentences", "phrase": "short phrases", "word": "word by word",
                  "kinetic": "animated phrases"}
        languages = {"auto": "the video's language", "ur": "Urdu", "en": "English", "ar": "Arabic",
                     "ur_en": "Urdu and English"}
        return (f"{styles[value['style']]}, {languages[value['language']]}, {value['size']}, at the "
                f"{value['position']} part" + (", one accent word" if value["accent_word"] else ""))
    if key == "graphics":
        if value["density"] == "none":
            return "no graphics"
        kinds = ", ".join(GRAPHIC_WORDS[kind] for kind in value["kinds"]) or "titles and key words"
        return f"{kinds} ({value['density']})"
    if key == "text":
        parts = []
        if value["position"] != "auto" or value["side"] != "auto":
            place = [word for word in (value["position"], value["side"]) if word != "auto"]
            parts.append("at the " + ", ".join(place))
        if value["size"] != "auto":
            parts.append(f"{value['size']} letters")
        if value["per_min"]:
            parts.append(f"about {value['per_min']} a minute")
        if value["hold_ms"]:
            parts.append(f"each on screen about {value['hold_ms'] / 1000:g} s")
        return ", ".join(parts) if parts else "where the style places them, for its usual time"
    if key == "look":
        parts = []
        for name, words in (("stage", "background"), ("paper", "cards"), ("accent", "accent"),
                            ("headline_colour", "headline")):
            if value[name]:
                parts.append(f"{words} {colour_name(value[name])} ({value[name]})")
        parts.append(f"{FONT_WORDS[value['headline_font']]} headline")
        if value["accent_font"] != "none":
            parts.append(f"{FONT_WORDS[value['accent_font']]} accent words")
        if value["base"]:
            parts.append("Clean Cards look")
        return ", ".join(parts)
    if key == "colour":
        return {"natural": "natural colours", "warm": "warm", "cool": "cool", "vivid": "strong colours",
                "moody": "moody, darker", "black_white": "black and white"}[value["grade"]]
    if key == "framing":
        if not value["per_min"] and not value["push_in"]:
            return "no zooms"
        words = f"punch-ins of {value['zoom_percent']} %, {value['per_min']} a minute" if value["per_min"] else ""
        return ", ".join(part for part in (words, "slow push-ins" if value["push_in"] else "") if part)
    if key == "transitions":
        return {"cut": "clean cuts", "soft": "soft fades", "punchy": "quick moves", "card_wipe": "card wipes",
                "slide": "sliding cards"}[value["kind"]]
    if key == "sound":
        bed = {"none": "the voice and natural sound only", "nasheed": "a soft nasheed under speech",
               "natural": "natural sound"}[value["bed"]]
        return bed + (", soft sound accents" if value["effects"] == "soft" else "")
    if key == "broll":
        return f"B-roll over about {value['share']} %" if value["share"] else "no B-roll"
    if key == "structure":
        platform = {"any": "any shape", "shorts": "Shorts (vertical)", "youtube_long": "YouTube (landscape)"}
        parts = [platform[value["platform"]]]
        if value["length_s"]:
            parts.append(f"about {value['length_s']} s long")
        parts.append("the strongest moment first" if value["order"] == "hook_first" else "in the video's order")
        return ", ".join(parts)
    items = [RESTRICTION_WORDS[item] for item in value["items"]]
    return ", ".join(items) if items else "only your fixed rules"


def sure_words(component: Component) -> str:
    if component.source == "base style":
        return "base style (you did not say)"
    if component.source == "your correction":
        return "your correction"
    if component.confidence >= 0.85:
        return "sure"
    return "fairly sure" if component.confidence >= MODEL_CONFIDENCE else "a guess"


def rows(breakdown) -> list[dict]:
    """The table shown back: one row per component - "What I understood" (the part and his words), "Tool", "Value",
    "How sure" and the note."""
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else breakdown
    found = []
    for key in COMPONENTS:
        component = breakdown.components[key]
        understood = LABELS[key] + (f': "{component.words}"' if component.words else "")
        found.append({"key": key, "understood": understood, "tool": tool_words(component.tools),
                      "value": value_words(key, component.value), "sure": sure_words(component),
                      "note": component.note, "source": component.source})
    return found


def summary(breakdown) -> str:
    """The breakdown in plain lines (the command's result text, the report)."""
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else breakdown
    lines = [f"Starts from: {base_title(breakdown.base)}."]
    for row in rows(breakdown):
        lines.append(f"- {row['understood']} -> {row['value']} [{row['tool']}] ({row['sure']})")
    for entry in breakdown.not_possible:
        lines.append(f"- Not possible yet: \"{entry['words']}\" - {entry['why']}")
    for part in breakdown.unread:
        lines.append(f"- Not understood: \"{part}\"")
    return "\n".join(lines)


def base_title(base: str) -> str:
    import edit_brief
    return edit_brief.STYLE_TITLES.get(base, base)


# ----------------------------------------------------------------------------- what is saved
def slug(name: str) -> str:
    """A file-safe id for a style name: Latin letters and digits, else a short hash (an Urdu name)."""
    text = re.sub(r"[^a-z0-9]+", "_", str(name).casefold()).strip("_")[:40]
    if len(text) < 2:
        text = "style_" + hashlib.sha1(str(name).encode("utf-8")).hexdigest()[:8]
    return text


def playbook_id(name: str) -> str:
    return f"taught_{slug(name)}"


def build_dna(breakdown) -> dict:
    """The Style DNA numbers of the style (style_dna.FIELDS)."""
    from style_dna import pace_for_shot, validate
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else breakdown
    value = {key: item.value for key, item in breakdown.components.items()}
    captions, framing, sound = value["captions"], value["framing"], value["sound"]
    pace = pace_for_shot(max(value["pace"]["change_ms"], MIN_SPEECH_CUT_MS))
    shot = ((breakdown.measured or {}).get("shots") or {}).get("median_ms")
    if breakdown.components["pace"].source == "reference video" and isinstance(shot, (int, float)) and shot > 0:
        pace = pace_for_shot(float(shot))  # The references' own typical shot (no words changed the pace).
    dna = {"pace": pace,
           "words_per_line": {"word": 1, "kinetic": 2, "phrase": 3, "sentence": 7, "none": 4}[captions["style"]],
           "caption_position": captions["position"], "zoom_percent": framing["zoom_percent"] if framing["per_min"]
           else 0, "zooms_per_minute": framing["per_min"], "broll_share": value["broll"]["share"],
           "music_level": {"nasheed": 100, "natural": 50, "none": 0}[sound["bed"]],
           "ducking": sound["bed"] != "none",
           "transitions": {"cut": "cut", "soft": "soft"}.get(value["transitions"]["kind"], "punchy"),
           "hook": value["hook"]["kind"] != "none"}
    return validate(dna)


def build_look(breakdown) -> dict:
    """The look as data: the motion look it starts from and the colours and fonts the owner chose."""
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else breakdown
    value = breakdown.components["look"].value
    palette = {}
    for name, role in (("stage", "stage"), ("paper", "paper"), ("accent", "accent"), ("headline_colour", "headline")):
        if value[name]:
            palette[role] = value[name]
    if "stage" in palette:
        palette["stage_deep"] = _darker(palette["stage"])
    if "paper" in palette:
        palette["cream"] = palette["paper"]
    types = {"headline": FONT_FAMILIES[value["headline_font"]]}
    if value["accent_font"] != "none":
        types["script"] = FONT_FAMILIES[value["accent_font"]]
    data = {"base": value["base"] or "clean_cards", "palette": palette, "type": types}
    if breakdown.measured:
        # Measured in reference videos: every colour role from the stage, the card, the words and the accent
        # (a dark card is the band behind light words), the headline as big as the references' words.
        import motion_look
        data["palette"] = motion_look.measured_palette(stage=value["stage"], card=value["paper"],
                                                       text=value["headline_colour"], accent=value["accent"],
                                                       base=data["base"])
        size = float((breakdown.measured.get("graphics") or {}).get("size") or 0)
        wanted = breakdown.components["text"].value["size"]
        if breakdown.components["text"].source == "reference video" and size > 0:
            # Capital letters are about 0.8 of the font's size in a bold display font.
            data["sizes"] = {"headline": round(min(0.2, max(0.03, size / 0.8)), 4)}
        elif wanted != "auto":
            data["sizes"] = {"headline": {"small": 0.07, "medium": 0.1, "large": 0.13}[wanted]}
    return data


def _darker(colour: str) -> str:
    return "#" + "".join(f"{round(int(colour[index:index + 2], 16) * 0.72):02x}" for index in (1, 3, 5))


def look_of(data: dict, name: str = ""):
    """A motion_look.Look from saved look data (checked by motion_look.check), for the generators' ``look``."""
    from dataclasses import replace
    import motion_look
    base = motion_look.look(data.get("base") or motion_look.DEFAULT_LOOK)
    palette = dict(base.palette)
    palette.update({role: colour for role, colour in (data.get("palette") or {}).items()
                    if role in motion_look.PALETTE_ROLES})
    types = dict(base.type)
    for role, family in (data.get("type") or {}).items():
        if role in types and isinstance(family, str) and family:
            types[role] = replace(types[role], family=family)
    for role, size in (data.get("sizes") or {}).items():  # A share of the frame's shorter side.
        if role in types and isinstance(size, (int, float)) and not isinstance(size, bool) and 0.01 <= size <= 0.4:
            types[role] = replace(types[role], size=float(size))
    key = playbook_id(name) if name else base.key
    return motion_look.check(replace(base, key=key, name=name or base.name, palette=palette, type=types))


def build_playbook(name: str, breakdown) -> dict:
    """The style as a playbook variant in BRAIN's format (edit_compile.load_playbook checks it): the base playbook
    with the owner's budgets, families, moves, look and wishes."""
    import edit_compile
    breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else breakdown
    value = {key: item.value for key, item in breakdown.components.items()}
    base = load_base(breakdown.base)
    book = deepcopy(base)
    book["id"] = playbook_id(name)
    book["title"] = str(name)[:80]
    book["best_for"] = ("Your own style: " + breakdown.description[:220]) if breakdown.description else \
        f"Your own style, from {base_title(breakdown.base)}."
    book["based_on"] = breakdown.base
    budgets = dict(base["budgets"])
    change_ms = value["pace"]["change_ms"]
    changes = max(1, round(60000 / change_ms))
    budgets["visual_changes_per_min"] = changes
    graphics = value["graphics"]
    density = graphics["density"]
    budgets["graphics_per_min"] = {"none": 0, "light": min(4, budgets["graphics_per_min"] or 4), "medium": 8,
                                   "heavy": max(budgets["graphics_per_min"], min(40, changes // 2))}[density]
    budgets["punch_ins_per_min"] = value["framing"]["per_min"]
    budgets["sound_accents_per_min"] = 4 if value["sound"]["effects"] == "soft" else 0
    budgets["min_gap_ms"] = max(300, min(int(budgets["min_gap_ms"]), change_ms // 2))
    budgets["max_quiet_ms"] = max(1000, min(int(budgets["max_quiet_ms"]), 2 * change_ms))
    text = value["text"]
    if text["per_min"] and density != "none":
        budgets["graphics_per_min"] = text["per_min"]
    measured = (breakdown.measured or {}).get("graphics") or {}
    if breakdown.components["text"].source == "reference video" and measured.get("per_min"):
        # The references' own spacing: the shortest usual gap between two graphics, and a quiet stretch a little
        # longer than their longest usual gap before something new comes in.
        budgets["min_gap_ms"] = int(max(200, min(5000, round(0.8 * (measured.get("gap_p10_ms") or 0)))))
        budgets["max_quiet_ms"] = int(max(1000, min(30000, (measured.get("gap_p90_ms") or 0) + 500)))
    book["budgets"] = budgets
    families = [family for family in base.get("families", edit_compile.FAMILIES)]
    wanted = {"cards": "cards" in graphics["kinds"], "icons": "icons" in graphics["kinds"],
              "overlays": density != "none", "framing": bool(value["framing"]["per_min"] or
                                                              value["framing"]["push_in"]),
              "broll": bool(value["broll"]["share"]), "captions": value["captions"]["style"] != "none",
              "transitions": value["transitions"]["kind"] != "cut" or "transitions" in families,
              "sound": value["sound"]["bed"] != "none" or value["sound"]["effects"] != "none"
              or "sound" in families}
    if density == "none":
        wanted["cards"] = wanted["icons"] = False
    families = [family for family in edit_compile.FAMILIES
                if (family in families and wanted.get(family, True)) or wanted.get(family) is True]
    book["families"] = families
    moves = list(base.get("moves", []))
    adds = {"card_scene": "cards" in graphics["kinds"], "icon_accent": "icons" in graphics["kinds"],
            "title": "title" in graphics["kinds"] or "text_behind" in graphics["kinds"],
            "emphasis_word": "key_words" in graphics["kinds"], "lower_third": "lower_third" in graphics["kinds"],
            "sparkles": "sparkles" in graphics["kinds"], "light_sweep": "light_sweep" in graphics["kinds"],
            "broll": bool(value["broll"]["share"]), "slow_push": value["framing"]["push_in"],
            "punch_in": bool(value["framing"]["per_min"]), "nasheed_bed": value["sound"]["bed"] == "nasheed",
            "sfx_accent": value["sound"]["effects"] == "soft",
            "hook_first": value["structure"]["order"] == "hook_first"}
    for move, add in adds.items():
        if add and move not in moves:
            moves.append(move)
        elif not add and move in moves and move not in ("title",):
            moves.remove(move)
    book["moves"] = [move for move in edit_compile.MOVES
                     if move in moves and edit_compile.OWN_FAMILIES.get(move) in families]
    defaults = dict(base.get("defaults") or {})
    defaults["hook"] = "none" if value["hook"]["kind"] == "none" else value["hook"]["kind"]
    book["defaults"] = defaults
    look = build_look(breakdown)
    book["look"] = dict(base.get("look") or {}, motion_look=look["base"], style=look)
    if text["hold_ms"]:  # How long each graphic stays (the title at least 1.5 s, so it can be read).
        hold = int(max(600, min(20000, text["hold_ms"])))
        timing = dict(book.get("timing") or {})
        timing.update({key: hold for key in ("emphasis_ms", "icon_ms", "lower_third_ms", "card_ms", "accent_ms")})
        timing["title_ms"] = max(1500, hold)
        book["timing"] = timing
    book["placement"] = dict(book.get("placement") or {}, text_zone=text["position"], text_side=text["side"],
                             text_size=text["size"])
    if breakdown.measured:
        book["reference"] = {"videos": int(breakdown.measured.get("videos") or 1),
                             "files": list(breakdown.measured.get("sources") or [])[:25],
                             "graphics_per_min": measured.get("per_min", 0), "hold_ms": measured.get("hold_ms", 0),
                             "shot_ms": ((breakdown.measured.get("shots") or {}).get("median_ms") or 0)}
    book["captions"] = value["captions"]
    book["colour"] = value["colour"]
    book["transitions"] = value["transitions"]
    book["sound"] = value["sound"]
    book["structure"] = value["structure"]
    book["restrictions"] = value["restrictions"]["items"]
    book["wishes"] = {"graphics": [kind for kind in graphics["kinds"] if kind not in
                                   ("title", "key_words", "icons", "cards", "lower_third", "sparkles", "light_sweep")],
                      "text_behind": text_behind_rule(breakdown.base)["where"]
                      if "text_behind" in graphics["kinds"] else ""}
    if "text_behind" in graphics["kinds"]:  # Decision 67: how often and where (BRAIN places it).
        book["text_behind"] = text_behind_rule(breakdown.base)
    book["timing"] = dict(book.get("timing") or base.get("timing") or {})
    return book


# ----------------------------------------------------------------------------- the library (data/styles)
def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".style.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


_BAD_NAME = '<>:"/\\|?*'


class TaughtStyles:
    """The owner's taught styles in ``folder`` (<data>/styles): index.json, <slug>/v<n>.json per version,
    playbooks/<id>.json (the active versions' playbooks), wishes.md (what is not possible yet)."""

    def __init__(self, folder):
        self.folder = Path(folder)

    @property
    def playbook_folder(self) -> Path:
        return self.folder / "playbooks"

    def _index(self) -> dict:
        try:
            data = json.loads((self.folder / "index.json").read_text(encoding="utf-8"))
            if data.get("format") == INDEX_FORMAT and isinstance(data.get("styles"), dict):
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"format": INDEX_FORMAT, "version": VERSION, "styles": {}}

    def names(self) -> list[str]:
        return sorted(self._index()["styles"], key=str.casefold)

    def versions(self, name: str) -> list[int]:
        entry = self._index()["styles"].get(name)
        return list(entry["versions"]) if entry else []

    def get(self, name: str, version: int | None = None) -> dict:
        """A saved version (the active one by default)."""
        entry = self._index()["styles"].get(name)
        if not entry:
            raise TeachError(f"There is no taught style named '{name}'.")
        number = entry["active"] if version is None else version
        if number not in entry["versions"]:
            raise TeachError(f"'{name}' has no version {number}.")
        return json.loads((self.folder / entry["slug"] / f"v{number}.json").read_text(encoding="utf-8"))

    def playbook(self, name: str) -> dict:
        """The active version's playbook, as edit_compile loads it, in the style's own motion look: the look is
        made findable under the playbook's id (motion_look.register: the owner's looks, never the shipped LOOKS)
        and named in the playbook's "motion_look", so the brain's graphics take its colours (a look that cannot be
        made keeps the base look)."""
        import edit_compile
        book = edit_compile.load_playbook(playbook_id(name), self.playbook_folder)
        try:
            import motion_look
            own = motion_look.register(self.look(name))
        except (OSError, ValueError, KeyError, TypeError):
            return book
        book["look"] = dict(book.get("look") or {}, motion_look=own.key)
        return book

    def look(self, name: str):
        return look_of(self.get(name)["look"], name)

    def activate(self, name: str, version: int) -> None:
        """Use an earlier version again (its playbook becomes the active one); nothing is deleted."""
        data = self._index()
        record = self.get(name, version)
        data["styles"][name]["active"] = version
        _write_json(self.playbook_folder / f"{playbook_id(name)}.json", record["playbook"])
        _write_json(self.folder / "index.json", data)

    def save(self, name: str, breakdown, *, profiles=None) -> dict:
        """Save ``breakdown`` as a NEW version of the style ``name`` (earlier versions stay, P10): the breakdown,
        the playbook variant, the look and the Style DNA; the playbook is checked by edit_compile. With ``profiles``
        (a StyleProfileStore) the Style DNA also becomes a version of the style profile of the same name, with the
        owner's words in its notes (they win, P08). Returns {"name", "version", "playbook", "path"}."""
        import edit_compile
        name = " ".join(str(name or "").split())
        if not name or len(name) > 80 or any(char in name for char in _BAD_NAME):
            raise TeachError("Name the style (1-80 characters, without these: " + " ".join(_BAD_NAME) + ").")
        breakdown = Breakdown.from_dict(breakdown) if not isinstance(breakdown, Breakdown) else breakdown
        data = self._index()
        entry = data["styles"].get(name) or {"slug": slug(name), "active": 0, "versions": []}
        taken = {other["slug"] for key, other in data["styles"].items() if key != name}
        if entry["slug"] in taken:
            raise TeachError(f"The name '{name}' is too close to another style's name. Choose another name.")
        number = (max(entry["versions"]) if entry["versions"] else 0) + 1
        playbook = build_playbook(name, breakdown)
        look = build_look(breakdown)
        look_of(look, name)  # A look motion_look cannot use is refused here, before anything is written.
        dna = build_dna(breakdown)
        record = {"format": FORMAT, "version": VERSION, "name": name, "number": number,
                  "created": datetime.now().isoformat(timespec="seconds"), "description": breakdown.description,
                  "breakdown": breakdown.to_dict(), "playbook": playbook, "look": look, "style_dna": dna}
        check_folder = self.folder / ".check"
        _write_json(check_folder / f"{playbook['id']}.json", playbook)
        try:
            edit_compile.load_playbook(playbook["id"], check_folder)
        except edit_compile.PlaybookError as error:
            raise TeachError(f"The style could not be made into a playbook: {error}") from error
        finally:
            (check_folder / f"{playbook['id']}.json").unlink(missing_ok=True)
        path = self.folder / entry["slug"] / f"v{number}.json"
        _write_json(path, record)
        _write_json(self.playbook_folder / f"{playbook['id']}.json", playbook)
        entry["versions"] = (entry["versions"] + [number])[-MAX_VERSIONS:]
        entry["active"] = number
        entry["updated"] = record["created"]
        data["styles"][name] = entry
        _write_json(self.folder / "index.json", data)
        if breakdown.not_possible:
            self.note_wishes(name, breakdown.not_possible)
        if profiles is not None:
            self._to_profiles(profiles, name, record)
        return {"name": name, "version": number, "playbook": playbook["id"], "path": str(path)}

    @staticmethod
    def _to_profiles(profiles, name: str, record: dict) -> None:
        try:
            profile = dict(profiles.active(name)["profile"])
        except ValueError:
            profile = {"kind": "taught", "source": "Teach a Style", "cuts_per_minute": 0.0,
                       "shots": {"count": 0}}
        profile["style_dna"] = record["style_dna"]
        profile["taught"] = {"version": record["number"], "playbook": record["playbook"]["id"]}
        measured = (record.get("breakdown") or {}).get("measured")
        if isinstance(measured, dict) and measured:
            profile["reference_style"] = measured  # Teach a Style can start from it again (its reference).
        note = (f"made into a playbook from {measured.get('videos', 1)} reference video(s) (version "
                f"{record['number']})" if isinstance(measured, dict) and measured
                else f"taught in your own words (version {record['number']})")
        profiles.learn(name, profile, note=note)
        notes = profiles.notes(name) or ""
        description = record["description"].strip()
        if description and description not in notes:
            profiles.set_notes(name, (notes.rstrip() + "\n\n" if notes.strip() else "") + description)

    def note_wishes(self, name: str, wishes) -> None:
        """What is not possible yet, for the coordinator (wishes.md, one row per wish)."""
        path = self.folder / "wishes.md"
        lines = [] if path.exists() else ["# Wishes no Cutroom tool can make yet (Teach a Style)", "",
                                          "| Date | Style | His words | Why not yet |", "|---|---|---|---|"]
        stamp = datetime.now().isoformat(timespec="minutes")
        for wish in wishes:
            cells = [stamp, name, wish.get("words", ""), wish.get("why", "")]
            lines.append("| " + " | ".join(str(cell).replace("|", "/").replace("\n", " ")[:200] for cell in cells)
                         + " |")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")

    def match(self, text: str) -> str | None:
        """The taught style an instruction line names ("edit it in My Clean Cards style"), longest name first."""
        plain = " ".join(str(text or "").casefold().split())
        for name in sorted(self.names(), key=len, reverse=True):
            words = " ".join(name.casefold().split())
            if re.search(rf"(?<!\w){re.escape(words)}(?!\w)", plain):
                return name
        return None

    def quick_choices(self) -> list[dict]:
        """[{"name", "playbook", "best_for"}] for the Brain's quick choices."""
        found = []
        for name in self.names():
            try:
                record = self.get(name)
            except (OSError, ValueError):
                continue
            found.append({"name": name, "playbook": record["playbook"]["id"],
                          "best_for": record["playbook"].get("best_for", "")})
        return found


# ----------------------------------------------------------------------------- the data folder and the commands
def data_dir() -> Path | None:
    """The open window's data folder (ai_local's install folder <data>/ai), else CUTROOM_DATA_DIR; None when
    unknown."""
    import sys
    ai_local = sys.modules.get("ai_local")
    folder = getattr(ai_local, "_FOLDER", None) if ai_local is not None else None
    if folder is not None:
        return Path(folder).parent
    configured = os.environ.get("CUTROOM_DATA_DIR")
    return Path(configured) if configured else None


def library_of(editor) -> TaughtStyles:
    own = getattr(editor, "style_teacher_folder", None)
    if own is not None:
        return TaughtStyles(own)
    folder = data_dir()
    if folder is None:
        store = getattr(editor, "template_store", None)
        root = getattr(store, "root", None)
        if root is not None and Path(root).name == "templates":
            folder = Path(root).parent
    if folder is None:
        raise TeachError("Cutroom does not know its data folder here, so the style cannot be saved.")
    return TaughtStyles(Path(folder) / "styles")


def style_teach(self, description: str, reference_style: str = "") -> dict:
    """style.teach: the owner's description broken into parts with values, tools and how sure; the project does
    not change."""
    reference = None
    if reference_style:
        from style_profiles import StyleProfileStore
        library = library_of(self)
        try:
            reference = StyleProfileStore(library.folder.parent / "style_profiles").active(reference_style)["profile"]
        except ValueError as error:
            raise TeachError(f"There is no Learn style named '{reference_style}'.") from error
    breakdown = teach(description, reference=reference, model=getattr(self, "style_teacher_model", None))
    data = breakdown.to_dict()
    data["summary"] = summary(breakdown)
    return data


def style_save(self, name: str, breakdown: dict, corrections: dict | None = None) -> dict:
    """style.save: a breakdown (from style.teach), with corrections ({part: {setting: value}}), saved as the
    owner's named style - a new version; the project does not change."""
    taught = Breakdown.from_dict(breakdown)
    for key, values in (corrections or {}).items():
        taught = set_value(taught, key, values)
    from style_profiles import StyleProfileStore
    library = library_of(self)
    return library.save(name, taught, profiles=StyleProfileStore(library.folder.parent / "style_profiles"))


METHODS = {"style_teach": style_teach, "style_save": style_save}


def attach(editor_class) -> None:
    """Give the Editor style.teach and style.save, with ``style_teacher_folder`` and ``style_teacher_model``."""
    for name in ("style_teacher_folder", "style_teacher_model"):
        if name not in editor_class.__dict__:
            setattr(editor_class, name, None)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


# ----------------------------------------------------------------------------- the window's models
def window_models(window) -> dict:
    """The models the Teach dialog may use for the open video, by its Local / Paid / Mixed mode: {"model",
    "vision", "vision_side", "mode", "note"}. Without a window, a mode or a model: rules only (no error)."""
    found = {"model": None, "vision": None, "vision_side": "local", "mode": "local", "note": ""}
    controller = getattr(window, "auto_edit", None)
    if controller is None:
        found["note"] = "Rules only (no AI model here)."
        return found
    try:
        from ai_providers import NO_MODEL, PROVIDERS
        video = controller.video_mode(ask=False)
        mode = video[0] if video else "local"
        found["mode"] = mode
        choice = controller.settings.routed_choice(STYLE_TASK, mode)
        if choice is not None and choice["provider"] != NO_MODEL:
            info = PROVIDERS[choice["provider"]]
            usable = True
            if choice["provider"] == "local":
                import ai_local
                usable = ai_local.installed() is not None
            if usable and info.leaves_pc:
                usable = controller._consent(choice["provider"])
                if usable:
                    controller._new_guard()
            if usable:
                found["model"] = controller._made(STYLE_TASK, choice)
        seeing = controller.settings.routed_choice("vision", mode)
        if seeing is not None and seeing["provider"] != NO_MODEL:
            info = PROVIDERS[seeing["provider"]]
            if not info.leaves_pc or controller._consent(seeing["provider"], "frames"):
                found["vision"] = controller._made("vision", seeing)
                found["vision_side"] = "paid" if info.leaves_pc else "local"
    except Exception as error:  # noqa: BLE001 - the dialog then reads by rules only.
        found["note"] = f"Rules only ({str(error)[:100]})."
        return found
    found["note"] = "Your words are read by rules first, then by the AI model for the rest." if found["model"] \
        else "Rules only (no AI model is set for this video)."
    return found


__all__ = ["Breakdown", "Component", "COMPONENTS", "LABELS", "SPECS", "TaughtStyles", "TeachError", "attach",
           "build_dna", "build_look", "build_playbook", "clauses", "correct", "look_of", "model_request",
           "read_answer", "rows", "set_value", "summary", "teach", "tools_for", "window_models"]
