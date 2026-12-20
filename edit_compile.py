"""Playbooks and the move compiler: the decision part of Cutroom's edit brain (the owner's request 103 of 15 November
2026; research r5 the editor's playbook, r6 "reason free, constrain late", r12 the Islamic styles, r3 the effects).

  Playbooks   playbooks/<id>.json, data in our own words (load_playbook / playbooks): Calm Bayan, Reminder Short,
              Warm Family, Motion-Graphics Edit, Quiet Reflection. Each holds its beats, the MOVES it allows, budgets
              per minute (visual changes, overlays at once, graphics, punch-ins, sound accents, the smallest gap
              between graphics, the longest quiet stretch in a heavy edit), timings, placement rules and a
              rules-only default for every choice ("defaults"), plus a small phrase bank (title, label, closing line
              in Urdu and English) used when no model writes words.
  Choices     The model answers short closed questions using only the IDs the brief offers (choice_schema: which
              moment is the hook, which moments get emphasis, which icon tag fits, which key words) after a free
              "why" (reason free, constrain late). default_choices() answers every one by rules, so with no model -
              or a model that fails - the edit still comes out. read_choices() keeps only offered IDs.
  Compile     compile_plan() turns the moves into Cutroom's existing commands, in the playbook's order of passes
              (research r5 Pass 4): first the framing on the clips as they are (punch-ins, a slow push-in:
              effect.apply_preset Transform keys - a later cut keeps them with their pictures), then the structure
              (weak stretches out: timeline.extract_many; the hook first as a cold open: media.set_range +
              clip.insert at 0, the source's In / Out set back), then the graphics on the FINAL timing (polish_recipe's
              layouts as title.insert_motion: the title, key words, a label, a card, the closing line, sparkles on
              the payoff; a glowing icon). Graphics are anchored to the key moments (and their words), never on a
              protected range, one at a time with the playbook's gap, within the budget, in the safe area and off
              the faces (polish_recipe._place).
  Hard checks Never on a protected range (recitation, Arabic quotations): no cut, punch-in, cold open or graphic
              touches one; no sound accent and no music move on an Islamic video (the window adds a nasheed bed by
              its own rules: nasheeds.py); words pass polish_recipe.check_text (no Quran text, no religious claim);
              only media already on the timeline are reused (the Editor's content gate checks every applied step).
  Hooks       register_move(name, builder) lets another module build a move with its own command (the motion
              overlays and assets of helpers OVERLAY / ASSETS: "icon_accent", "card_scene", "light_sweep",
              "sfx_accent"): builder(project, slot, context) -> [auto_plan.Step]. Without one, Cutroom's own
              composition is used (icon, card) or the move is left out with a note (light sweep, sound accent).
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
import itertools
import json
import math
from types import SimpleNamespace
import re
from pathlib import Path

from auto_plan import Step

PLAYBOOK_DIR = Path(__file__).resolve().parent / "playbooks"
FORMAT = "cutroom-playbook"
MOVES = ("keep", "trim_weak", "hook_first", "punch_in", "slow_push", "title", "emphasis_word", "icon_accent",
         "lower_third", "card_scene", "light_sweep", "broll", "closing_line", "sparkles", "nasheed_bed", "sfx_accent",
         "accent", "word_pop", "bubble", "checklist", "chapter", "photo", "underline", "preset")
GRAPHIC_MOVES = ("title", "emphasis_word", "icon_accent", "lower_third", "card_scene", "closing_line")
BUDGETS = ("visual_changes_per_min", "overlays_at_once", "graphics_per_min", "punch_ins_per_min",
           "sound_accents_per_min", "min_gap_ms", "max_quiet_ms")
ICON_TAGS = ("heart", "home", "star", "sparkle", "moon", "sun", "book", "clock", "light", "leaf", "hands")
DEFAULT_ICONS = ("heart", "star", "home", "sparkle")
FACE_REACH_MS = 1200           # Faces this near a graphic's time count for its place.
MIN_GRAPHIC_MS = 1200          # A graphic stays at least this long (research r5 E8).
MIN_PUNCH_GAP_MS = 3000        # Punch-ins at least this far apart, never two in a row (r5 E4).
HANDLE_MS = 150                # The cut rule's handle beside a word (rules_engine cut_inside_word).
MIN_KEEP_SHARE = 0.7           # Weak stretches out only while this share of the video stays.
SYSTEM = ("You are a video editor's assistant. Cutroom has measured the video and lists its moments with IDs. "
          "Answer short questions by choosing only from the IDs and values offered; Cutroom builds the edit. Answer "
          "with one JSON object that follows the schema.")
_HOOKS: dict = {}


class PlaybookError(ValueError):
    pass


# ----------------------------------------------------------------------------- playbooks
def load_playbook(playbook_id: str, folder=None) -> dict:
    """One playbook, checked: its id, title, moves (each one of MOVES), budgets (each of BUDGETS a number) and
    timings. Raises PlaybookError with a plain sentence when the file is missing or wrong."""
    path = Path(folder or PLAYBOOK_DIR) / f"{playbook_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PlaybookError(f"The playbook '{playbook_id}' could not be read: {error}") from error
    if not isinstance(data, dict) or data.get("format") != FORMAT or data.get("id") != playbook_id:
        raise PlaybookError(f"{path.name} is not a Cutroom playbook for '{playbook_id}'.")
    unknown = [move for move in data.get("moves", []) if move not in MOVES]
    if unknown:
        raise PlaybookError(f"The playbook '{playbook_id}' names moves Cutroom does not know: {', '.join(unknown)}.")
    odd = [name for name in data.get("families", []) if name not in FAMILIES]
    if odd:
        raise PlaybookError(f"The playbook '{playbook_id}' names move families Cutroom does not know: "
                            f"{', '.join(odd)}.")
    budgets = data.get("budgets") or {}
    missing = [name for name in BUDGETS if not isinstance(budgets.get(name), (int, float))]
    if missing:
        raise PlaybookError(f"The playbook '{playbook_id}' has no budget for: {', '.join(missing)}.")
    for name in ("timing", "placement", "defaults", "look", "phrases"):
        data.setdefault(name, {})
    return data


def playbooks(folder=None) -> dict:
    """{id: playbook} of every playbook in the folder that loads."""
    found = {}
    for path in sorted(Path(folder or PLAYBOOK_DIR).glob("*.json")):
        try:
            found[path.stem] = load_playbook(path.stem, folder)
        except PlaybookError:
            continue
    return found


def register_move(name: str, builder) -> None:
    """Let another module build ``name`` (one of MOVES) with its own command: builder(project, slot, context) ->
    [Step]. None removes it."""
    if name not in MOVES:
        raise ValueError(f"'{name}' is not a move.")
    if builder is None:
        _HOOKS.pop(name, None)
    else:
        _HOOKS[name] = builder


# ----------------------------------------------------------------------------- every command, by move family
# The brain may use everything Cutroom can do (the owner, 15 November): the moves offered for a slot are Cutroom's
# own recipes (MOVES) plus every catalog command (command_layer.REGISTRY, minus auto_plan.NOT_FOR_MODELS and the
# low-level ones) in a family the playbook and the owner's words allow, whose required parameters Cutroom can fill
# from the slot (prefill). A command added later (the motion overlays, the asset library ...) is offered by its id
# prefix or its catalog goal tags, without a playbook change.
FAMILIES = ("structure", "framing", "captions", "overlays", "icons", "cards", "transitions", "look", "sound", "broll")
FAMILY_WORDS = {"structure": "cuts and order", "framing": "zoom and framing", "captions": "captions and text",
                "overlays": "motion graphics and titles", "icons": "icons and assets", "cards": "card scenes",
                "transitions": "transitions", "look": "colour and look", "sound": "sound, nasheed and effects",
                "broll": "B-roll"}
OWN_FAMILIES = {"keep": "structure", "trim_weak": "structure", "hook_first": "structure", "punch_in": "framing",
                "slow_push": "framing", "title": "overlays", "emphasis_word": "overlays", "lower_third": "overlays",
                "closing_line": "overlays", "sparkles": "overlays", "light_sweep": "overlays",
                "icon_accent": "icons", "card_scene": "cards", "broll": "broll", "nasheed_bed": "sound",
                "sfx_accent": "sound", "accent": "icons", "word_pop": "overlays", "bubble": "cards",
                "checklist": "cards", "chapter": "cards", "photo": "cards", "underline": "overlays",
                "preset": "overlays", "made": "overlays"}
FAMILY_PREFIXES = (  # Most specific first: a command id starting with one of these is in that family.
    ("icons", ("icon.", "overlay.icon", "motion.asset")),
    ("cards", ("card.", "overlay.card", "scene.")),
    ("overlays", ("overlay.", "title.", "graphic.add", "template.insert", "callout.", "counter.", "chart.", "map.",
                  "kinetic.", "sticker.", "lottie.")),
    ("captions", ("captions.", "caption.")),
    ("transitions", ("transition.",)),
    ("framing", ("clip.reframe", "clip.framing", "clip.transform", "keyframe.motion_preset", "effect.apply_preset",
                 "clip.speed_ramp")),
    ("look", ("effect.color_match", "effect.apply_package", "look.", "grade.")),
    ("sound", ("audio.", "sfx.", "nasheed.")),
    ("broll", ("broll.", "media.search_semantic", "media.generate")),
    ("structure", ("timeline.", "clip.split", "clip.remove", "clip.reorder", "clip.insert", "clip.trim",
                   "clip.ripple_trim", "clip.speed", "clip.freeze_frame")),
)
TAG_FAMILIES = {"graphics": "overlays", "captions": "captions", "motion": "framing", "color": "look",
                "audio": "sound", "cutting": "structure", "clean talk": "structure", "structure": "structure",
                "shorts": "structure", "documentary": "overlays"}
# Low-level editing a plan never needs as a move (they are parts of the recipes, or the owner's own tools).
LOW_LEVEL = ("track.", "layer.", "sequence.", "project.", "rule.", "memory.", "skill.", "text.", "composition.",
             "speakers.", "multicam.", "marker.", "media.add", "media.rename", "media.label", "media.move_to_bin",
             "media.relink", "media.set_range", "media.protect_ranges", "media.attach_transcript", "effect.add",
             "effect.remove", "effect.update", "effect.set_values", "effect.enable", "effect.move", "effect.paste",
             "effect.link_parameter", "effect.bake_expression", "effect.rebake", "effect.install_package",
             "effect.set_package_controls", "keyframe.set", "keyframe.remove", "keyframe.move", "keyframe.replace",
             "keyframe.clear_animation", "template.values", "template.list", "template.save", "template.delete",
             "clip.rename", "clip.enable", "clip.move", "clip.nudge", "clip.slip", "clip.slide", "clip.roll",
             "clip.paste", "clip.add", "clip.overwrite", "clip.conform_rate", "clip.replace_media",
             "clip.retime_media", "audio.unlink", "audio.link", "audio.add_bus", "audio.remove_bus",
             "audio.bus_state", "motion.assets_search", "source.", "graphic.update", "graphic.adjustment_layer",
             "effect.draw_on", "keyframe.")  # Parts of a recipe: on the footage they hide it (VALIDATE: black frames)
# What a key moment's slot may hold. Captions are not a slot move: the captions pass makes them from the transcript
# in the safe caption look (a model-chosen captions.add on a silent clip reached the button area, live test 15 Nov).
SLOT_FAMILIES = ("overlays", "icons", "cards", "framing")
_SLOT_TIME = ("start_ms", "at_ms", "time_ms", "position_ms")
_SLOT_TEXT = ("text", "label", "title", "words", "headline")
_SLOT_ICON = ("icon", "tag", "query", "keyword")


def command_family(command_id: str, goals=()) -> str:
    """The move family of a catalog command ("" when it is not a move)."""
    if any(command_id.startswith(prefix) for prefix in LOW_LEVEL):
        return ""
    for family, prefixes in FAMILY_PREFIXES:
        if any(command_id.startswith(prefix) for prefix in prefixes):
            return family
    return next((TAG_FAMILIES[tag] for tag in goals if tag in TAG_FAMILIES), "")


def catalog_moves(registry=None) -> dict:
    """{family: [CommandSpec]} of every catalog command a plan may use as a move (NOT_FOR_MODELS left out)."""
    import auto_plan
    import command_layer
    found: dict = {family: [] for family in FAMILIES}
    for command_id, spec in sorted((registry if registry is not None else command_layer.REGISTRY).items()):
        if command_id in auto_plan.NOT_FOR_MODELS:
            continue
        family = command_family(command_id, getattr(spec, "goals", ()))
        if family:
            found[family].append(spec)
    return found


def families_for(playbook, instruction=None) -> list[str]:
    """The families this edit may use: the playbook's own ("families"; every family when it names none), narrowed or
    widened by the owner's words - "simple" / no graphics: cuts, captions and sound only; heavy graphics: overlays,
    icons and card scenes join (within the playbook's budgets)."""
    allowed = [family for family in playbook.get("families", FAMILIES) if family in FAMILIES]
    graphics = getattr(instruction, "graphics", "") if instruction is not None else ""
    if graphics == "none":
        return [family for family in allowed if family in ("structure", "captions", "sound")]
    if graphics == "heavy":
        allowed += [family for family in ("overlays", "icons", "cards", "framing") if family not in allowed]
    return allowed


def _place_point(project, faces, start, end) -> tuple[float, float]:
    """A point beside the faces in the safe area (canvas pixels) for a command that asks for x and y."""
    import polish_recipe
    heads = polish_recipe._heads(faces or {}, start, end)
    width, height = 0.3 * project.width, 0.12 * project.height
    x, y, _covered = polish_recipe._place(project, width, height, "kinetic_words", heads)
    return round(x + width / 2, 1), round(y + height / 2, 1)


def prefill(spec, project, slot, *, faces=None) -> dict | None:
    """The command's arguments filled from the slot (its time, length, words, icon, the picture clip under it, a place
    off the faces); None when a required parameter cannot be filled (the command is then not offered)."""
    words = " ".join(text for text in slot.words.values() if text)
    clip = _picture_at(project, slot.start_ms)
    args = {}
    for param in getattr(spec, "params", ()):
        name, value = param.name, None
        if name in _SLOT_TIME:
            value = int(slot.start_ms)
        elif name == "end_ms":
            value = int(slot.end_ms)
        elif name in ("duration_ms", "length_ms", "hold_ms"):
            value = int(slot.end_ms - slot.start_ms)
        elif name in _SLOT_TEXT:
            value = words or None
        elif name in _SLOT_ICON:
            value = slot.icon or None
        elif name == "asset_id":  # The ready-made asset the model chose for this moment (motion_assets).
            value = slot.asset or None
        elif name == "clip_id" and clip is not None and param.required:  # Never guessed for an optional one.
            value = clip.id
        elif name == "clip_ids" and clip is not None and param.required:
            value = [clip.id]
        elif name in ("x", "y"):
            point = _place_point(project, faces, slot.start_ms, slot.end_ms)
            value = point[0] if name == "x" else point[1]
            maximum = getattr(param, "maximum", None)
            if maximum is not None and maximum <= 1.0:  # The command takes a share of the frame, not pixels.
                value = round(value / float(project.width if name == "x" else project.height), 4)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            low, high = getattr(param, "minimum", None), getattr(param, "maximum", None)
            if low is not None:
                value = max(low, value)
            if high is not None:
                value = min(high, value)
        if value is None:
            if param.required:
                return None
            continue
        if param.kind == "str" and not isinstance(value, str):
            continue
        args[name] = value
    return args


def slot_options(project, brief, playbook, families, moment, *, words=(), icon="", faces=None,
                 registry=None) -> list[str]:
    """The moves offered for one key moment, in order: Cutroom's own recipes the playbook allows, then every
    catalog command of an allowed slot family that prefill can fill for it (never on a protected moment)."""
    if _hits(moment.start_ms, moment.end_ms, brief.protected):
        return []
    allowed = [family for family in families if family in SLOT_FAMILIES]
    own = [move for move in ("icon_accent", "emphasis_word", "card_scene", "lower_third")
           if _uses(playbook, move) and OWN_FAMILIES[move] in allowed
           and (move != "emphasis_word" or words) and (move != "card_scene" or words)]
    probe = Slot("", moment.start_ms, max(moment.end_ms, moment.start_ms + 2000), moment.id,
                 {"": " ".join(words)} if words else {}, icon)
    commands = []
    for family in allowed:
        for spec in catalog_moves(registry).get(family, []):
            on_footage = any(param.required and param.name in ("clip_id", "clip_ids")
                             for param in getattr(spec, "params", ()))
            if on_footage and family != "framing":
                continue  # A graphic move never changes the footage clip itself (an effect on it hid the picture).
            if spec.id in ("title.insert_motion", OVERLAY):
                continue  # Offered as Cutroom's own moves (icon, accent, words), which place them properly.
            args = prefill(spec, project, probe, faces=faces)
            # Only a command that shows what this moment is about (its words, its icon, an asset): an empty map or
            # chart over a family moment is not a move (live test, 15 Nov: the model chose map.insert).
            if args is not None and any(name in args for name in (*_SLOT_TEXT, *_SLOT_ICON, "asset_id")):
                commands.append(spec.id)
    return list(dict.fromkeys(own + commands))


# The motion asset library (helper ASSETS: motion_assets.py): icons, accents, light leaks, sound effects ... The brain
# offers a short list of asset IDs per key moment, found by the moment's tags and words; brand assets and tonal
# ("borderline") sounds never come up (the library's own search leaves them out unless asked).
ASSET_CATEGORIES = {"icon_accent": "icon", "light_sweep": "light_leak", "sfx_accent": "sfx", "sparkles": "particles"}
ASSET_CHOICES = 4
_LIBRARY: list = []


def asset_library():
    """The shipped asset catalog for searching (no data folder, no network), loaded once; None without it."""
    if not _LIBRARY:
        try:
            import motion_assets
            _LIBRARY.append(motion_assets.MotionAssets(None, http=motion_assets.OfflineHttp()))
        except Exception:  # noqa: BLE001 - no library: Cutroom's own icons are drawn
            _LIBRARY.append(None)
    return _LIBRARY[0]


def asset_options(words, category: str = "icon", *, limit: int = ASSET_CHOICES, library=None) -> list[str]:
    """Asset IDs for the words in a category, best first (motion_assets' search; [] without a library)."""
    library = library if library is not None else asset_library()
    query = " ".join(str(word) for word in words if word)
    if library is None or not query:
        return []
    try:
        return [record["id"] for record in library.search(query, category=category, limit=limit)]
    except Exception as quiet_error:  # noqa: BLE001 - a search that fails offers nothing
        logging.getLogger("cutroom").warning(
            'The motion asset search failed; no ready-made icon is offered: %s', quiet_error)
        return []


def moment_assets(brief, families, *, library=None) -> dict:
    """{moment ID: [icon asset IDs]} for the key moments, by each moment's icon tags and key words (a picture
    moment without words: the playbook's own icons in turn); {} when icons are not an allowed family."""
    if "icons" not in families:
        return {}
    found = {}
    for index, moment_id in enumerate(brief.key_moments):
        moment = brief.moment(moment_id)
        if moment is None or _hits(moment.start_ms, moment.end_ms, brief.protected):
            continue
        words = moment.icons[:2] or moment.keywords[:1] or [DEFAULT_ICONS[index % len(DEFAULT_ICONS)]]
        options = asset_options(words, ASSET_CATEGORIES["icon_accent"], library=library)
        if options:
            found[moment_id] = options
    return found


def steer(playbook, families) -> dict:
    """The playbook with only the moves of the allowed families (the passes then use only those)."""
    allowed = set(families)
    steered = dict(playbook)
    steered["moves"] = [move for move in playbook.get("moves", ()) if OWN_FAMILIES.get(move) in allowed]
    steered["families"] = list(families)
    return steered


# The pace from his words (his basics, point 3, 18 Nov 2026: "calm minimal" and "viral" must differ measurably).
# The playbook gives the style's own pace; his words (else the design's energy) move it within safe limits: a calm
# edit keeps its breathing room, a fast one cuts every pause to a breath and moves the picture often. The cut rule's
# handle beside the words and the punch-ins' own spacing (MIN_PUNCH_GAP_MS) stay whatever the words say.
CALM_PAUSE_MAX_MS = 1000      # Calm: only pauses longer than 1 s are shortened ...
CALM_PAUSE_KEEP_MS = 700      # ... to 0.7 s, pauses inside a sentence stay ...
CALM_PUNCH_PER_MIN = 2        # ... and at most 2 punch-ins a minute, no "keep moving" punches.
FAST_PAUSE_MAX_MS = 350       # Fast: every pause over 0.35 s between sentences ...
FAST_PAUSE_KEEP_MS = 200      # ... becomes a 0.2 s breath ...
FAST_WORD_PAUSE_MS = 350      # ... and so do pauses inside a sentence ...
FAST_PUNCH_PER_MIN = 8        # ... with at least 8 punch-ins a minute (at most MAX_PUNCH_PER_MIN) ...
MAX_PUNCH_PER_MIN = 12
FAST_QUIET_MS = 2500          # ... and the picture never still longer than 2.5 s.
FAST_PUNCH_MS = 1600
FAST_PUNCH_TO = 1.12


def pace_energy(instruction) -> tuple[str, str]:
    """(energy, where it came from): his own words first ("calm", "viral", "tez"...), else the design's energy."""
    if instruction is None:
        return "", ""
    import edit_brief
    said = edit_brief.parse_instruction(str(getattr(instruction, "text", "") or "")).energy
    if said:
        return said, "your words"
    energy = str(getattr(instruction, "energy", "") or "")
    return (energy, "the edit's design") if energy else ("", "")


def paced(playbook, instruction) -> tuple[dict, str]:
    """(the playbook at the pace his words ask for, a plain note; "" when the style's own pace stays)."""
    energy, said_by = pace_energy(instruction)
    if energy not in ("calm", "high"):
        return playbook, ""
    timing = dict(playbook.get("timing") or {})
    budgets = dict(playbook.get("budgets") or {})
    look = dict(playbook.get("look") or {})
    moves = list(playbook.get("moves") or ())
    families = set(playbook.get("families") or FAMILIES)
    longest = int(timing.get("pause_max_ms", 0) or 0)
    keep = int(timing.get("pause_keep_ms", 0) or 0)
    punches = float(budgets.get("punch_ins_per_min", 0) or 0)
    if energy == "calm":
        if longest > 0:
            timing["pause_max_ms"] = max(longest, CALM_PAUSE_MAX_MS)
            timing["pause_keep_ms"] = max(keep, CALM_PAUSE_KEEP_MS)
        timing["word_pause_max_ms"] = 0
        budgets["punch_ins_per_min"] = min(punches, CALM_PUNCH_PER_MIN)
        budgets["max_quiet_ms"] = 0
        note = (f"The pace is calm ({said_by}): pauses up to {timing.get('pause_max_ms', 0) / 1000:g} s and the "
                "pauses inside a sentence are kept; at most "
                f"{budgets['punch_ins_per_min']:g} punch-in(s) a minute.")
    else:
        timing["pause_max_ms"] = min(longest, FAST_PAUSE_MAX_MS) if longest > 0 else FAST_PAUSE_MAX_MS
        timing["pause_keep_ms"] = min(keep, FAST_PAUSE_KEEP_MS) if keep > 0 else FAST_PAUSE_KEEP_MS
        between = int(timing.get("word_pause_max_ms", 0) or 0)
        timing["word_pause_max_ms"] = min(between, FAST_WORD_PAUSE_MS) if between > 0 else FAST_WORD_PAUSE_MS
        if "structure" in families and "trim_weak" not in moves:
            moves.append("trim_weak")
        if "framing" in families:
            if "punch_in" not in moves:
                moves.append("punch_in")
            look["punch_to"] = max(float(look.get("punch_to", 1.0) or 1.0), FAST_PUNCH_TO)
            timing["punch_ms"] = int(timing.get("punch_ms", 0) or 0) or FAST_PUNCH_MS
        budgets["punch_ins_per_min"] = min(MAX_PUNCH_PER_MIN, max(punches, FAST_PUNCH_PER_MIN))
        quiet = int(budgets.get("max_quiet_ms", 0) or 0)
        budgets["max_quiet_ms"] = min(quiet, FAST_QUIET_MS) if quiet > 0 else FAST_QUIET_MS
        note = (f"The pace is fast ({said_by}): every pause over {timing['pause_max_ms'] / 1000:g} s becomes a "
                f"{timing['pause_keep_ms'] / 1000:g} s breath, inside sentences too; up to "
                f"{budgets['punch_ins_per_min']:g} punch-ins a minute, the picture never still over "
                f"{budgets['max_quiet_ms'] / 1000:g} s.")
    return {**playbook, "timing": timing, "budgets": budgets, "look": look, "moves": moves}, note


def moment_options(project, brief, playbook, families, *, faces=None, registry=None) -> dict:
    """{moment ID: [move IDs]} for the key moments: what the model may choose for each."""
    found = {}
    for moment_id in brief.key_moments:
        moment = brief.moment(moment_id)
        if moment is None:
            continue
        icon = moment.icons[0] if moment.icons else ""
        options = slot_options(project, brief, playbook, families, moment, words=moment.keywords[:2], icon=icon,
                               faces=faces, registry=registry)
        if options:
            found[moment_id] = options
    return found


# ----------------------------------------------------------------------------- choices
@dataclass
class Choices:
    hook: str = ""
    emphasis: list = field(default_factory=list)       # Moment IDs, best first.
    icons: dict = field(default_factory=dict)          # {moment ID: icon tag}
    words: dict = field(default_factory=dict)          # {moment ID: [key words]}
    title: dict = field(default_factory=dict)          # {language: words}
    closing: dict = field(default_factory=dict)
    label: dict = field(default_factory=dict)
    moves: dict = field(default_factory=dict)          # {moment ID: move ID} the model chose from that moment's options
    assets: dict = field(default_factory=dict)         # {moment ID: motion asset ID} from that moment's short list
    message: str = ""
    why: str = ""
    by_model: list = field(default_factory=list)       # The choices the model made (the rest are the rules').

    def to_dict(self) -> dict:
        return asdict(self)


def offered_icons(brief) -> list[str]:
    found = [tag for item in brief.moments for tag in item.icons]
    return list(dict.fromkeys([*found, *ICON_TAGS]))


def offered_words(brief) -> list[str]:
    return list(dict.fromkeys(word for item in brief.moments for word in item.keywords))


def _uses(playbook, move: str) -> bool:
    return move in playbook.get("moves", ())


def _phrase(playbook, name: str, languages) -> dict:
    bank = (playbook.get("phrases") or {}).get(name) or {}
    return {code: bank[code] for code in languages if bank.get(code)}


def default_choices(brief, playbook, languages=("ur", "en")) -> Choices:
    """Every choice by the playbook's rules ("defaults"): the hook (the best moment, or the first), the emphasis
    moments (the key moments), an icon per emphasis moment (a tag its words suggest; for a picture video the
    playbook's own order), the key words of a talk, the phrase bank's title, label and closing line."""
    defaults = playbook.get("defaults") or {}
    by_time = sorted(brief.moments, key=lambda item: item.start_ms)
    if defaults.get("hook") == "first" and by_time:
        hook = by_time[0].id
    else:
        hook = brief.hook_candidates[0] if brief.hook_candidates else (by_time[0].id if by_time else "")
    emphasis = []
    if defaults.get("emphasis", "top_moments") != "none":
        ranked = {item.id: index for index, item in enumerate(brief.moments)}
        emphasis = sorted((moment_id for moment_id in brief.key_moments if moment_id != hook),
                          key=lambda moment_id: ranked.get(moment_id, 99))
    icons = {}
    if defaults.get("icon", "keyword") != "none":
        spare = iter(DEFAULT_ICONS * 4)
        for moment_id in emphasis:
            moment = brief.moment(moment_id)
            if moment is None:
                continue
            if moment.icons:
                icons[moment_id] = moment.icons[0]
            elif not moment.text:  # A picture moment: the playbook's own icons in turn.
                icons[moment_id] = next(spare)
    words = {moment_id: brief.moment(moment_id).keywords[:2] for moment_id in [hook, *emphasis]
             if brief.moment(moment_id) is not None and brief.moment(moment_id).keywords}
    label = _phrase(playbook, "label", languages)
    if not label and brief.talk_share >= 0.3 and brief.name.strip():
        label = {"": brief.name.strip()[:30]}  # A talk's lower third: the video's own name (checked when built).
    return Choices(hook=hook, emphasis=emphasis, icons=icons, words=words, title=_phrase(playbook, "title", languages),
                   closing=_phrase(playbook, "closing", languages), label=label, message=brief.message)


def choice_schema(brief, playbook, languages=("ur", "en"), options=None, assets=None) -> dict:
    """The closed questions: "why" first (free), then the hook and emphasis as moment IDs, icons as offered tags,
    key words from the offered words, a move per key moment from its offered options (``options``: moment_options),
    and - only when the playbook shows a title or closing line on a video with little talk - short words in the
    title languages (checked later by polish_recipe.check_text)."""
    ids = [item.id for item in brief.moments] or ["M1"]
    budget = graphics_budget(playbook, brief.duration_ms)
    properties = {"why": {"type": "string", "maxLength": 400},
                  "message": {"type": "string", "maxLength": 160},
                  "hook": {"type": "string", "enum": ids},
                  "emphasis": {"type": "array", "items": {"type": "string", "enum": ids}, "maxItems": max(1, budget)}}
    if _uses(playbook, "icon_accent"):
        properties["icons"] = {"type": "array", "maxItems": max(1, budget), "items": {
            "type": "object", "additionalProperties": False, "required": ["moment", "icon"],
            "properties": {"moment": {"type": "string", "enum": ids},
                           "icon": {"type": "string", "enum": offered_icons(brief)}}}}
    words = offered_words(brief)
    if words and (_uses(playbook, "emphasis_word") or _uses(playbook, "card_scene")):
        properties["words"] = {"type": "array", "maxItems": max(1, budget), "items": {
            "type": "object", "additionalProperties": False, "required": ["moment", "word"],
            "properties": {"moment": {"type": "string", "enum": ids}, "word": {"type": "string", "enum": words}}}}
    offered = list(dict.fromkeys(move for moves in (options or {}).values() for move in moves))
    if offered:
        properties["moves"] = {"type": "array", "maxItems": max(1, len(options)), "items": {
            "type": "object", "additionalProperties": False, "required": ["moment", "move"],
            "properties": {"moment": {"type": "string", "enum": list(options)},
                           "move": {"type": "string", "enum": offered}}}}
    offered_assets = list(dict.fromkeys(asset for ids in (assets or {}).values() for asset in ids))
    if offered_assets:
        properties["assets"] = {"type": "array", "maxItems": max(1, len(assets)), "items": {
            "type": "object", "additionalProperties": False, "required": ["moment", "asset"],
            "properties": {"moment": {"type": "string", "enum": list(assets)},
                           "asset": {"type": "string", "enum": offered_assets}}}}
    if brief.talk_share < 0.3:
        for name in ("title", "closing"):
            if _uses(playbook, "title" if name == "title" else "closing_line"):
                properties[name] = {"type": "object", "additionalProperties": False, "required": list(languages),
                                    "properties": {code: {"type": "string", "maxLength": 50} for code in languages}}
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def choice_request(brief, playbook, languages=("ur", "en"), *, pictures: int = 0, extra: str = "",
                   options=None, assets=None) -> str:
    """The questions in plain words, with the brief (its moments by ID)."""
    from polish_recipe import ALLOWED_WORDS, LANGUAGE_NAMES
    lines = [f"Style: {playbook['title']} - {playbook.get('best_for', '')}",
             "Moves this style may use: " + ", ".join(playbook.get("moves", ())) + ".", "", brief.text(), ""]
    if pictures:
        lines.append(f"The {pictures} pictures are frames of this video in time order.")
    lines += ["Answer:",
              "- why: first think in a few short sentences: what is the video about, which moment is strongest and "
              "why, where should emphasis go.",
              "- message: the one sentence the viewer should take away (plain, true to the video).",
              "- hook: the moment ID to open with (the strongest true moment).",
              f"- emphasis: up to {graphics_budget(playbook, brief.duration_ms)} moment IDs that deserve emphasis, "
              "best first. Leave the rest clean."]
    if _uses(playbook, "icon_accent"):
        lines.append("- icons: for a moment that names or shows a concrete thing, the icon tag that fits it. Never an "
                     "icon on a verse, a hadith, a dua or Allah's or the Prophet's name.")
    if "words" in choice_schema(brief, playbook, languages)["properties"]:
        lines.append("- words: the key word of a moment to show on screen (from its key words).")
    if options:
        lines.append("- moves: for an emphasis moment, the move that shows it best, ONLY from its own list:")
        lines += [f"  {moment_id}: {', '.join(moves)}" for moment_id, moves in options.items()]
        described = _move_lines([move for moves in options.values() for move in moves])
        if described:
            lines.append("  The moves: " + "; ".join(described))
    if assets:
        lines.append("- assets: for a moment that gets an icon, the ready-made icon that fits best, ONLY from its "
                     "list:")
        lines += [f"  {moment_id}: {', '.join(ids)}" for moment_id, ids in assets.items()]
    if brief.talk_share < 0.3 and (_uses(playbook, "title") or _uses(playbook, "closing_line")):
        names = " and ".join(LANGUAGE_NAMES.get(code, code) for code in languages)
        lines.append(f"- title and closing: 2-5 warm, simple words each in {names}, with the same meaning, about "
                     "what is seen. Never Quran text, a verse, a hadith or a religious claim; only these may name "
                     f"Allah: {ALLOWED_WORDS}. Never name a person.")
    if extra.strip():
        lines += ["", extra.strip()]
    return "\n".join(lines)


def read_choices(answer, brief, playbook, languages=("ur", "en"), options=None,
                 project=None, assets=None) -> tuple[Choices, list[str]]:
    """(the choices, the problems): the model's answer over the rules' defaults. An ID that was not offered, a tag,
    word or move not in that moment's list, and words that fail polish_recipe.check_text are left out (the default
    stays)."""
    from polish_recipe import check_text
    choices = default_choices(brief, playbook, languages)
    problems = []
    if not isinstance(answer, dict):
        return choices, ["the answer is not a JSON object"]
    ids = {item.id for item in brief.moments}
    choices.why = " ".join(str(answer.get("why") or "").split())[:400]
    message = " ".join(str(answer.get("message") or "").split())[:160]
    if message:
        choices.message = message
        choices.by_model.append("message")
    hook = answer.get("hook")
    if hook in ids:
        choices.hook = hook
        choices.by_model.append("hook")
    elif hook:
        problems.append(f"hook '{hook}' is not one of the moments")
    emphasis = [moment_id for moment_id in answer.get("emphasis") or [] if moment_id in ids]
    if emphasis:
        choices.emphasis = [moment_id for moment_id in dict.fromkeys(emphasis) if moment_id != choices.hook]
        choices.by_model.append("emphasis")
    tags = set(offered_icons(brief))
    icons = {item.get("moment"): item.get("icon") for item in answer.get("icons") or [] if isinstance(item, dict)
             and item.get("moment") in ids and item.get("icon") in tags}
    if icons:
        choices.icons = icons
        choices.by_model.append("icons")
    words = set(offered_words(brief))
    picked: dict = {}
    for item in answer.get("words") or []:
        if isinstance(item, dict) and item.get("moment") in ids and item.get("word") in words:
            picked.setdefault(item["moment"], []).append(item["word"])
    if picked:
        choices.words.update({key: value[:3] for key, value in picked.items()})
        choices.by_model.append("words")
    for item in answer.get("moves") or []:
        if not isinstance(item, dict):
            continue
        moment_id, move = item.get("moment"), item.get("move")
        if move in (options or {}).get(moment_id, ()):
            choices.moves[moment_id] = move
        elif move:
            problems.append(f"move '{move}' is not offered for {moment_id}")
    if choices.moves:
        choices.by_model.append("moves")
    for item in answer.get("assets") or []:
        if isinstance(item, dict) and item.get("asset") in (assets or {}).get(item.get("moment"), ()):
            choices.assets[item["moment"]] = item["asset"]
    if choices.assets:
        choices.by_model.append("assets")
    for name in ("title", "closing"):
        written = answer.get(name)
        if not isinstance(written, dict):
            continue
        kept = {}
        for code in languages:
            text = " ".join(str(written.get(code) or "").split())[:50]
            why = check_text(text, code) if text else "it is empty"
            if why:
                if text:
                    problems.append(f"{name} ({code}) \"{text}\": {why}")
                continue
            kept[code] = text
        if languages and languages[0] in kept:
            getattr(choices, name).clear()
            getattr(choices, name).update(kept)
            choices.by_model.append(name)
    return choices, problems


PLANNERS = ("choose", "outline")  # B: closed choices only; C: a free story outline first, then the closed choices.
OUTLINE_SYSTEM = ("You are a video editor. Read what Cutroom measured about the video and write the story of the "
                  "edit in a few short lines. Answer with one JSON object that follows the schema.")


def outline_request(brief, playbook) -> str:
    return "\n".join([f"Style: {playbook['title']} - {playbook.get('best_for', '')}", "", brief.text(), "",
                      "Write the edit's story outline in 3-6 short lines, by moment IDs: the hook (which moment and "
                      "why), the build, the payoff, the close. Name only moments from the list. No commands."])


def ask_outline(provider, brief, playbook, *, images=(), progress=None, cancel_event=None) -> str:
    """Planner C's first step: the story outline in free words ("" when the model fails)."""
    import auto_plan
    schema = {"type": "object", "additionalProperties": False, "required": ["outline"],
              "properties": {"outline": {"type": "string", "maxLength": 900}}}
    try:
        answer = auto_plan.ask(provider, OUTLINE_SYSTEM, outline_request(brief, playbook), schema, progress=progress,
                               cancel_event=cancel_event, what="the story outline", images=list(images or ()) or None)
    except Exception:  # noqa: BLE001 - the closed choices go on without an outline
        if cancel_event is not None and cancel_event.is_set():
            raise
        return ""
    return " ".join(str(answer.get("outline") or "").split())[:900] if isinstance(answer, dict) else ""


def ask_choices(provider, brief, playbook, languages=("ur", "en"), *, images=(), extra: str = "", progress=None,
                cancel_event=None, options=None, project=None, assets=None,
                planner: str = "choose") -> tuple[Choices, list[str], str]:
    """(choices, problems, request) from the model; the rules' defaults with the reason when the model fails or
    there is none. ``options``: {moment ID: [move IDs]} the model may choose from (moment_options). ``planner``
    (PLANNERS): "choose" asks the closed questions at once; "outline" asks for a free story outline first and gives
    it to the closed questions (one switch, for helper VALIDATE-M's comparison)."""
    if provider is not None and planner == "outline":
        outline = ask_outline(provider, brief, playbook, images=images, progress=progress, cancel_event=cancel_event)
        if outline:
            extra = "\n\n".join(part for part in (f"Your story outline: {outline}", extra) if part)
    request = choice_request(brief, playbook, languages, pictures=len(images or ()), extra=extra, options=options,
                             assets=assets)
    if provider is None:
        return default_choices(brief, playbook, languages), ["no model: the playbook's own choices"], request
    import auto_plan
    try:
        answer = auto_plan.ask(provider, SYSTEM, request, choice_schema(brief, playbook, languages, options, assets),
                               progress=progress, cancel_event=cancel_event, what="the choices",
                               images=list(images or ()) or None)
    except Exception as error:  # noqa: BLE001 - the playbook's defaults make the edit
        if cancel_event is not None and cancel_event.is_set():
            raise
        return (default_choices(brief, playbook, languages),
                [f"the model did not answer ({error}); the playbook's own choices were used"], request)
    choices, problems = read_choices(answer, brief, playbook, languages, options, project, assets)
    return choices, problems, request


_OWN_WORDS = {"icon_accent": "a glowing icon", "emphasis_word": "the key words popping in",
              "card_scene": "a card with the key words", "lower_third": "a label low on the picture"}


def _move_lines(moves) -> list[str]:
    """One short line per offered move: Cutroom's own words, else the command's "use when" line."""
    import command_layer
    lines = []
    for move in dict.fromkeys(moves):
        if move in _OWN_WORDS:
            lines.append(f"{move} = {_OWN_WORDS[move]}")
            continue
        spec = command_layer.REGISTRY.get(move)
        if spec is not None:
            lines.append(f"{move} = {spec.title}: {spec.use_when}"[:160])
    return lines


# ----------------------------------------------------------------------------- budgets and time
def graphics_budget(playbook, duration_ms: int) -> int:
    """Graphics (besides captions) the video may hold: the playbook's per-minute budget for its length, at least 1."""
    return max(1, round(float(playbook["budgets"]["graphics_per_min"]) * max(0, int(duration_ms)) / 60000))


def punch_budget(playbook, duration_ms: int) -> int:
    per_min = float(playbook["budgets"]["punch_ins_per_min"])
    return 0 if per_min <= 0 else max(1, math.floor(per_min * max(0, int(duration_ms)) / 60000))


@dataclass
class Slot:
    """One move placed on the final timeline."""
    move: str
    start_ms: int
    end_ms: int
    moment: str = ""
    words: dict = field(default_factory=dict)     # {language: words}
    icon: str = ""
    reason: str = ""
    asset: str = ""        # A motion asset ID (the model's pick from the moment's short list), for a move's builder.
    props: dict = field(default_factory=dict)  # A made animation's settings (move "made": asset = its composition).


@dataclass
class Compiled:
    steps: list
    notes: list
    slots: list
    removed: list           # [(start, end)] taken out of the original timeline.
    cold_open: tuple | None  # (source id, in, out, its timeline start before the edit) of the hook placed first.
    duration_ms: int        # The final length.
    groups: list = field(default_factory=list)  # [[step indexes]] applied all together or not at all.


def _merge(ranges) -> list[tuple[int, int]]:
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def remap(at_ms: int, removed, cold_ms: int = 0) -> int:
    """Where an original timeline time is after ``removed`` ranges are taken out and a cold open of ``cold_ms`` is
    put first (a time inside a removed range goes to its start)."""
    shift = 0
    for start, end in removed:
        if at_ms >= end:
            shift += end - start
        elif at_ms > start:
            shift += at_ms - start
    return int(at_ms - shift + cold_ms)


def _hits(start, end, protected) -> bool:
    return any(start < high and low < end for low, high, *_rest in protected)


# ----------------------------------------------------------------------------- the passes
def _picture_at(project, at_ms):
    import polish_recipe
    order = {track.id: index for index, track in enumerate(project.tracks)}
    shown = [clip for clip in polish_recipe.picture_clips(project) if clip.start_ms <= at_ms < clip.end_ms]
    return max(shown, key=lambda item: order.get(item.track_id, 0)) if shown else None


def _owner_framed(clip, project=None) -> bool:
    """Whether the owner framed the clip (a Transform that moves or scales it). The Short's own fill of a landscape
    shot (auto_plan's _fill_vertical: the fill scale, centred, no keys) is not the owner's framing."""
    transform = next((item for item in clip.effects if item.kind == "transform" and item.enabled), None)
    if transform is None or not (any(transform.keyframes.values())
                                 or float(transform.params.get("scale", 1.0)) != 1.0):
        return False
    if project is not None and not any(transform.keyframes.values()) and not float(transform.params.get("x", 0)) \
            and not float(transform.params.get("y", 0)):
        import tracking
        try:
            fill = tracking.fill_scale(project, project.source(clip.source_id))
        except (KeyError, ValueError, ZeroDivisionError):
            return True
        return abs(float(transform.params.get("scale", 1.0)) - fill) > 0.01
    return True


def _face_centre(project, faces, start, end):
    boxes = [box for at, found in (faces or {}).items() if start <= at < end for box in found]
    if not boxes:
        return None
    x, y, w, h = boxes[0][:4]
    return (round(min(0.95, max(0.05, (x + w / 2) / project.width)), 4),
            round(min(0.95, max(0.05, (y + h / 2) / project.height)), 4))


REFRAME = "clip.reframe"
FILL_SAMPLE_MS = 500    # The speaker's face is looked for this often when a landscape shot fills a vertical frame.
FILL_JUMP = 0.12        # A face that moves more than this share of the frame width at once: a new shot (a jump).


def fill_frame(project, store=None, cancel=None) -> list[Step]:
    """A landscape picture in a vertical frame fills the frame and follows the speaker's face (the live test of
    16 Nov: the talk sat as a thin band with black above and below; the training Shorts fill 9:16). One clip.reframe
    per landscape clip with no framing yet: the fill scale (tracking.fill_scale) and the pan that keeps the biggest
    face in the middle, a key every FILL_SAMPLE_MS, smoothed, jumping with the shot changes. Without the face model:
    filled and centred. A clip the owner framed (any Transform or Crop) keeps its framing."""
    import polish_recipe
    import tracking
    import vision
    if project.height <= project.width:
        return []
    steps = []
    for clip in polish_recipe.picture_clips(project):
        source = project.source(clip.source_id)
        track = project.track(clip.track_id)
        # The Short's own centred fill (auto_plan._fill_vertical, made by plan_base before this) is not the owner's
        # framing: such a clip still gets the face-following reframe (architecture audit, 17 Nov 2026 - a Short from
        # landscape footage stayed centre-cropped). A Crop, or a Transform the owner set, keeps its framing.
        if (getattr(track, "kind", "") != "Video" or source.media_type not in ("Video", "Image")
                or not source.width or not source.height or source.width <= source.height
                or any(effect.kind == "crop" for effect in clip.effects) or _owner_framed(clip, project)):
            continue
        scale = round(tracking.fill_scale(project, source), 4)
        _left, _top, rate = tracking.fitted_rect(project, source)
        room = max(0.0, (source.width * rate * scale - project.width) / 2)
        offset = int(getattr(clip, "effect_offset_ms", 0) or 0)
        locals_ = list(range(0, int(clip.duration_ms), FILL_SAMPLE_MS))
        found = {}
        if store is not None and source.media_type == "Video" and callable(getattr(store, "available", None)) \
                and store.available():
            times = {local: vision._source_ms(clip, clip.start_ms + local) for local in locals_}
            try:
                store.faces(source.path, sorted(set(times.values())), cancel)
                for local, at in times.items():
                    faces = store.faces_near(source.path, at, cancel)
                    if faces:
                        x, _y, w, _h = max(faces, key=lambda face: face[2] * face[3])[:4]
                        found[local] = x + w / 2
            except Exception:  # noqa: BLE001 - without faces the picture is filled and centred
                found = {}
        pans, last = [], None
        for local in locals_:
            centre = found.get(local, last)
            last = centre
            pans.append(0.0 if centre is None else max(-room, min(room, -(centre - source.width / 2) * rate * scale)))
        first_known = next((value for local, value in zip(locals_, pans) if local in found), 0.0)
        pans = [first_known if local < min(found or [0]) else value for local, value in zip(locals_, pans)]
        jump = FILL_JUMP * project.width
        smooth = []
        for index, value in enumerate(pans):  # A three-sample average that never reaches across a jump.
            near = [value]
            for other in (index - 1, index + 1):
                if 0 <= other < len(pans) and abs(pans[other] - value) < jump:
                    near.append(pans[other])
            smooth.append(sum(near) / len(near))
        keys, kept = [], None
        for index, (local, value) in enumerate(zip(locals_, smooth)):
            if kept is not None and abs(value - kept) >= jump and local - 40 > keys[-1][0] - offset:
                keys.append([offset + local - 40, round(kept, 1)])  # Hold, then jump with the shot.
            if kept is None or abs(value - kept) >= 6 or index == len(smooth) - 1:
                keys.append([offset + local, round(value, 1)])
                kept = value
        if len({value for _time, value in keys}) <= 1:  # One place all along: one value, no keys.
            keys = [[offset, keys[0][1] if keys else 0.0]]
        values = {"scale": [[offset, scale]], "x": keys}
        followed = "following the face" if found else "centred"
        steps.append(Step(REFRAME, {"clip_id": clip.id, "values": values},
                          f"The landscape shot fills the vertical frame ({followed}).", 0.85))
    return steps


def _framing_steps(project, brief, playbook, choices, faces, notes, filled=(), zooms=None) -> tuple[list[Step], int]:
    """Punch-ins on key moments (talk or picture, as the playbook allows) and a slow push-in on every other picture
    clip: one effect.apply_preset Transform per clip with all its keys. Never on a protected range; a clip the owner
    framed keeps its framing. ``zooms``: the editor's own punch-ins (timeline ms before the cuts, design_zooms) -
    then those and no others. Returns (steps, punch-ins)."""
    look = playbook.get("look") or {}
    timing = playbook.get("timing") or {}
    punch_to = min(MOST_PUNCH_TO, float(look.get("punch_to", 1.0) or 1.0))
    length = int(timing.get("punch_ms", 0) or 0)
    if zooms is not None:  # The editor chose: as the style's punch, or a plain one in a style without punches.
        punch_to = punch_to if punch_to > 1.0 else MOST_PUNCH_TO
        length = length if 0 < length < 4000 else FAST_PUNCH_MS
    punches: dict = {}
    gaps = word_gaps(project)
    if (zooms is not None or _uses(playbook, "punch_in")) and punch_to > 1.0 and length > 0:
        if zooms is not None:
            budget = len(zooms)
            wanted = [SimpleNamespace(start_ms=int(at), end_ms=int(at) + length, text="") for at in zooms]
        else:
            budget = punch_budget(playbook, brief.duration_ms)
            order = [choices.hook, *choices.emphasis, *brief.key_moments]
            wanted = [brief.moment(moment_id) for moment_id in dict.fromkeys(order)]
        chosen = []
        for moment in wanted:
            if moment is None or len(chosen) >= budget:
                continue
            start, end = moment.start_ms, min(moment.end_ms, moment.start_ms + length)
            if length < 4000:  # A punch-in (not a slow push): in and out in pauses, held ZOOM_HOLD_MS (2 Dec 2026).
                start = _at_gap(start, gaps, start - WORD_GAP_REACH_MS - 1, start + WORD_GAP_REACH_MS + 1)
                if start is None:
                    continue
                end = _at_gap(start + max(length, ZOOM_HOLD_MS), gaps, start + ZOOM_HOLD_MS * 3 // 4,
                              start + ZOOM_HOLD_MS + 2 * WORD_GAP_REACH_MS)
                if end is None:  # No word ends near: out at the next place between words, held at most 3 holds.
                    end = next((gap for gap in gaps if start + ZOOM_HOLD_MS * 3 // 4 <= gap
                                <= start + 3 * ZOOM_HOLD_MS), None)
                if end is None:
                    continue
            if end - start < 600 or _hits(start, end, brief.protected):
                continue
            if zooms is None and _uses(playbook, "chapter") and CHAPTER_TURN.match((moment.text or "").strip()):
                continue  # A chapter turn moves the speaker with a layout instead (speaker_layout_steps).
            if any(abs(start - other) < max(MIN_PUNCH_GAP_MS, length + 1000) or
                   (start < other_end + 1000 and other < end + 1000) for other, other_end, _m in chosen):
                continue  # Never two at once, and a second apart (a punch is held ZOOM_HOLD_MS now).
            chosen.append((start, end, moment))
        for start, end, moment in sorted(chosen, key=lambda item: item[0]):
            clip = _picture_at(project, start)
            if clip is None or (_owner_framed(clip, project) and clip.id not in filled) or end > clip.end_ms:
                continue
            punches.setdefault(clip.id, (clip, []))[1].append((start, end, moment))
    steps, count = [], 0
    for clip_id, (clip, items) in punches.items():
        offset = int(getattr(clip, "effect_offset_ms", 0) or 0)
        keys = []
        slow = length >= 4000
        for start, end, moment in items:
            local_start, local_end = offset + start - clip.start_ms, offset + end - clip.start_ms
            if slow:  # A slow push-in on a serious passage, reset by a cut (r5 E5).
                keys += [{"time_ms": local_start, "value": 1.0, "interpolation": "ease_in_out"},
                         {"time_ms": local_end - 40, "value": punch_to, "interpolation": "hold"},
                         {"time_ms": local_end, "value": 1.0, "interpolation": "hold"}]
            else:     # A punch-in: in at once between two words, held, back out between two later words.
                if local_start - 1 >= offset and (not keys or keys[-1]["time_ms"] < local_start - 1):
                    keys.append({"time_ms": local_start - 1, "value": 1.0, "interpolation": "hold"})
                keys += [{"time_ms": local_start, "value": punch_to, "interpolation": "hold"},
                         {"time_ms": local_end, "value": 1.0, "interpolation": "hold"}]
            count += 1
        centre = _face_centre(project, faces, items[0][0], items[0][1])
        params = {"anchor_x": centre[0], "anchor_y": centre[1]} if centre else {}
        if keys[0]["time_ms"] > offset:
            keys.insert(0, {"time_ms": offset, "value": 1.0, "interpolation": "hold"})
        words = ", ".join(f"{_seconds(start)} s" for start, _end, _moment in items)
        steps.append(Step("effect.apply_preset", {"clip_id": clip_id, "kind": "transform", "params": params,
                                                  "keyframes": {"scale": keys}},
                          f"Punch-in on the key moment(s) at {words} ({playbook['title']}).", 0.8))
    if _uses(playbook, "slow_push"):
        zoom_to = float(look.get("zoom_to", 1.0) or 1.0)
        import polish_recipe
        for clip in polish_recipe.picture_clips(project):
            if clip.id in punches or (_owner_framed(clip, project) and clip.id not in filled) or zoom_to <= 1.0:
                continue
            if _hits(clip.start_ms, clip.end_ms, brief.protected):
                notes.append(f"No slow push-in on {clip.id[:8]}: it shows a protected part.")
                continue
            first = int(getattr(clip, "effect_offset_ms", 0) or 0)
            keys = [{"time_ms": first, "value": 1.0, "interpolation": "ease_in_out"},
                    {"time_ms": first + int(clip.duration_ms), "value": zoom_to, "interpolation": "linear"}]
            steps.append(Step("effect.apply_preset", {"clip_id": clip.id, "kind": "transform", "params": {},
                                                      "keyframes": {"scale": keys}},
                              f"Slow push-in on the picture ({playbook['title']}).", 0.8))
    return steps, count


def _timeline_words(project) -> list[tuple[int, int]]:
    """Every transcript word of the clips on the timeline as (start, end) on timeline ms, in order."""
    found = []
    for clip in project.clips:
        if getattr(clip, "is_group", False) or not getattr(clip, "enabled", True):
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        for item in getattr(source, "transcript_words", None) or ():
            if len(item) < 2 or item[1] <= clip.in_ms or item[0] >= clip.in_ms + clip.duration_ms * speed:
                continue
            found.append((int(round(clip.start_ms + (max(item[0], clip.in_ms) - clip.in_ms) / speed)),
                          int(round(clip.start_ms + (min(item[1], clip.in_ms + clip.duration_ms * speed)
                                                     - clip.in_ms) / speed))))
    return sorted(found)


def _sentence_end_times(project) -> set[int]:
    """The timeline ms where a transcript word that ends a sentence ends (its text ends with a full stop, ? ! ۔ ؟:
    rules_engine.SENTENCE_END, as starter.shorts.whole_sentences reads it)."""
    from rules_engine import SENTENCE_END
    found = set()
    for clip in project.clips:
        if getattr(clip, "is_group", False) or not getattr(clip, "enabled", True):
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        out = clip.in_ms + clip.duration_ms * speed
        for item in getattr(source, "transcript_words", None) or ():
            if len(item) < 3 or not clip.in_ms < item[1] <= out:
                continue
            if str(item[2]).strip().rstrip("\"'”’»)]}").endswith(SENTENCE_END):
                found.add(int(round(clip.start_ms + (item[1] - clip.in_ms) / speed)))
    return found


def _clear_of_words(start: int, end: int, words, handle: int) -> tuple[int, int] | None:
    """(start, end) moved inward so that no word is inside it and ``handle`` ms stay beside each word; None when
    too little is left (a cut never falls inside a word: rules_engine "cut_inside_word")."""
    for low, high in words:
        if high + handle > start and low < start:      # A word at (or just before) the cut's start.
            start = high + handle
        if low - handle < end and high > end:          # A word at (or just after) the cut's end.
            end = low - handle
    inside = [(low, high) for low, high in words if low < end and high > start]
    if inside or end - start < 200:
        return None
    return int(start), int(end)


def _clean_edge(at: int, words, handle: int, side: str) -> bool:
    """Whether a cut at ``at`` passes the cut rule (rules_engine "cut_inside_word"): not inside a word, and
    ``handle`` (less its 20 ms tolerance) between the cut and the kept speech - before an out-point ("out"), after an
    in-point ("in")."""
    if any(start + 20 < at < end - 20 for start, end in words):
        return False
    if side == "out":
        before = [end for start, end in words if end <= at]
        return not before or at - max(before) >= handle - 20
    after = [start for start, end in words if start >= at]
    return not after or min(after) - at >= handle - 20


def _clean_range(edges, duration: int, words, handle: int) -> bool:
    """A range taken out: the kept speech before it ends cleanly (its start is an out-point) and the kept speech
    after it starts cleanly (its end is an in-point); the timeline's own start or end needs no check."""
    start, end = edges
    return ((start <= 0 or _clean_edge(start, words, handle, "out"))
            and (end >= duration or _clean_edge(end, words, handle, "in")))


def _safe_cut(at: int, words, handle: int) -> int:
    for _round in range(6):
        moved = _safe_cut_once(at, words, handle)
        if moved == at:
            break
        at = moved
    return at


def _safe_cut_once(at: int, words, handle: int) -> int:
    """A cut point near ``at`` that is not inside a word and keeps ``handle`` beside the words when the pause allows
    it (else the middle of the pause): the cut rule ("cut_inside_word")."""
    for low, high in words:
        if low - handle < at < high + handle:
            before = max((end for _start, end in words if end <= low), default=None)
            after = min((start for start, _end in words if start >= high), default=None)
            if at < (low + high) / 2:  # Move into the pause before the word.
                return int(before + handle if before is not None and low - before >= 2 * handle
                           else (before + low) // 2 if before is not None else max(0, low - handle))
            return int(high + handle if after is None or after - high >= 2 * handle else (high + after) // 2)
    return int(at)


def _outer_edges(start: int, end: int, duration: int, words, handle: int) -> tuple[int, int] | None:
    """A range at the start or the end of the timeline with its inner edge moved to a safe cut."""
    if start == 0 and end < duration:
        end = _safe_cut(end, words, handle)
    elif end == duration and start > 0:
        start = _safe_cut(start, words, handle)
    return (int(start), int(end)) if end - start >= 200 else None


def _talk_gaps(project, brief, playbook, handle: int = HANDLE_MS) -> list[tuple[int, int]]:
    """Pauses between sentences longer than the playbook's pause_max_ms, shortened to pause_keep_ms (at least
    ``handle`` - the cut rule's handle - kept beside each word); never in or right after a protected range
    (bayan-etiquette: a pause after Arabic words stays)."""
    timing = playbook.get("timing") or {}
    longest, keep = int(timing.get("pause_max_ms", 0) or 0), int(timing.get("pause_keep_ms", 0) or 0)
    if longest <= 0 or brief.talk_share < 0.3:
        return []
    import shorts_finder
    sentences = shorts_finder.gather(project).sentences
    words = _timeline_words(project)
    side = max(keep // 2, handle)
    near = [(low - 300, high + 300) for low, high, *_rest in brief.protected]
    found = []
    for before, after in zip(sentences, sentences[1:]):
        if after.start_ms - before.end_ms <= longest:
            continue
        edges = _clear_of_words(before.end_ms + side, after.start_ms - side, words, handle)
        if edges is not None and not _hits(*edges, near):
            found.append(edges)
    # A style cut in jump cuts (b1v03: one about every 2.7 s) also takes the long pauses BETWEEN WORDS of one
    # sentence (the owner's approved IMG_7188 edit like b1v03: 54 s became 43 s; 17 Nov 2026).
    between = int(timing.get("word_pause_max_ms", 0) or 0)
    if between > 0:
        for (_low, high), (low, _high) in zip(words, words[1:]):
            if low - high <= between:
                continue
            edges = _clear_of_words(high + side, low - side, words, handle)
            if edges is not None and not _hits(*edges, near) and edges not in found:
                found.append(edges)
    return sorted(found)


SILENT_END_MS = 250  # Quiet at least this long before the first word or after the last one is cut.


def _silent_ends(words, duration: int, handle: int) -> list[tuple[int, int]]:
    """The silence before the first word and after the last one, ``handle`` kept beside the words - for every goal
    and style (the owner, 18 Nov 2026: all three overnight edits still opened on a pause)."""
    if not words or duration <= 0:
        return []
    found = []
    first, last = min(low for low, _high in words), max(high for _low, high in words)
    if first - handle >= SILENT_END_MS:
        found.append((0, int(first - handle)))
    if duration - (last + handle) >= SILENT_END_MS:
        found.append((int(last + handle), int(duration)))
    return found


def _passage(project, brief, choices, instruction, handle: int = HANDLE_MS) -> tuple[int, int] | None:
    """A Short's passage: shorts_finder's candidate (whole sentences, quotations and verses whole, research R17)
    that holds the hook, else the best one; its length near the words' wanted length (instruction.length_s)."""
    import shorts_finder
    inputs = shorts_finder.gather(project)
    if not inputs.sentences:
        return None
    longest = int(getattr(instruction, "length_s", 0) or 0) or shorts_finder.MAX_S
    try:
        found, _report = shorts_finder.find_candidates(
            inputs, shorts_finder.empty_signals(inputs.duration_ms),
            max_s=max(shorts_finder.MIN_S + 1, min(shorts_finder.MAX_S, longest)))
    except Exception as quiet_error:  # noqa: BLE001 - no passage: the whole timeline stays
        logging.getLogger("cutroom").warning(
            "The Short's passage could not be found; the whole timeline stays: %s", quiet_error)
        return None
    if not found:
        return None
    hook = brief.moment(choices.hook)
    holding = [item for item in found if hook is not None and item.start_ms <= hook.start_ms < item.end_ms]
    chosen = (holding or found)[0]
    return int(chosen.start_ms), int(chosen.end_ms)


# ----------------------------------------------------------------------------- the length of a Short (request 109)
# EVAL, 15 Nov: every planner missed the Shorts' length (a 45 s Short came out 294.6 s: nothing was cut). The brain
# now cuts to the owner's length: a talk keeps ONE self-contained passage (whole sentences from a sentence start, no
# opening that leans on the sentence before it, a protected part whole or left out), a picture video keeps its best
# parts in story order; the result is checked against the target (+-LENGTH_SLACK, or under a ceiling).
LENGTH_SLACK = 0.10

DEFAULT_SHORT_S = 45          # A Short with no length said.


def length_target(brief, instruction, goal: str) -> tuple[int, int, int]:
    """(target, lowest, highest) in ms of the finished edit; (0, 0, 0) when no length applies. The words' length
    (a ceiling when said as "under 60 seconds": 70-100 % of it), else DEFAULT_SHORT_S for a Short (daily_short)."""
    seconds = float(getattr(instruction, "length_s", 0) or 0)
    ceiling = bool(getattr(instruction, "length_max", False))
    if not seconds and goal == "daily_short":
        seconds = DEFAULT_SHORT_S
    if seconds <= 0:
        return 0, 0, 0
    target = int(seconds * 1000)
    if ceiling:
        return int(target * 0.85), int(target * 0.7), target
    return target, int(target * (1 - LENGTH_SLACK)), int(target * (1 + LENGTH_SLACK))


def _inside(start: int, end: int, ranges) -> int:
    return sum(max(0, min(end, high) - max(start, low)) for low, high in ranges)


def talk_passage(project, brief, choices, low: int, high: int, gaps=(), handle: int = HANDLE_MS,
                 words=None, *, near_ms: int = 0, ceiling: bool = False) -> tuple[int, int] | None:
    """One self-contained passage of a talk whose length after the pause cuts inside it (``gaps``) is within
    [low, high]: from a sentence start (the hook's sentence first, then the best moments', then every sentence),
    whole sentences, no opening that leans on the sentence before (shorts_finder.dependent_opening), never across
    part of a protected range (recitation whole inside, or not touched). None when none fits.
    When no whole-sentence passage fits: the nearest one that misses by at most ``near_ms`` (never over ``high``
    when it is a ``ceiling``: "under 60 seconds"), then a passage between the talk's own pauses - on a vertical
    video it ends only where starter.shorts.whole_sentences sees a sentence end (a full stop, or a pause of
    rules_engine.SENTENCE_GAP_MS), so the rule never refuses the cut and leaves the whole talk (EVAL, 17 Nov: a
    45 s Short stayed 294.6 s)."""
    import shorts_finder
    sentences = shorts_finder.gather(project).sentences
    if not sentences:
        return None
    firsts = []
    for moment in [brief.moment(choices.hook), *brief.moments]:
        if moment is None:
            continue
        index = next((i for i, item in enumerate(sentences) if item.end_ms > moment.start_ms), None)
        if index is not None:
            firsts.append(index)
    firsts = list(dict.fromkeys(firsts + list(range(len(sentences)))))
    words = _timeline_words(project) if words is None else words

    def spanned(at):  # A word of a Draft transcript may run past the sentence's own edge.
        return any(start < at < end for start, end in words)

    def clear_before(at):  # Room for a clean cut (the handle on both sides) before ``at``.
        before = max((end for start, end in words if end <= at), default=None)
        return not spanned(at) and (before is None or at - before >= 2 * handle)

    def clear_after(at):
        after = min((start for start, end in words if start >= at), default=None)
        return not spanned(at) and (after is None or after - at >= 2 * handle)
    best, best_miss = None, None
    for first in firsts:
        if first and shorts_finder.dependent_opening(sentences[first].text):
            continue
        start = sentences[first].start_ms
        if not clear_before(start):
            continue
        for last in range(first, len(sentences)):
            end = sentences[last].end_ms
            if not clear_after(end):
                continue
            length = end - start - _inside(start, end, gaps)
            if length > 2 * high:
                break
            if any(low_p < end and start < high_p and not (start <= low_p and high_p <= end)
                   for low_p, high_p, *_rest in brief.protected):
                continue
            if low <= length <= high:
                return int(start), int(end)
            # None in the range yet: the nearest length either side (a passage of whole sentences with clean cuts
            # matters more than the exact seconds; the plan's note says the length).
            miss = (low - length) if length < low else (length - high)
            if (best_miss is None or miss < best_miss) and not (ceiling and length > high):
                best, best_miss = (int(start), int(end)), miss
            if length > high:
                break
    if best is not None and best_miss <= near_ms:
        return best  # Whole sentences a little off the length beat a passage that starts or ends mid-sentence.
    # A Draft transcript without full stops may give few sentence edges with room for a clean cut: the talk's own
    # pauses with room for a clean cut (twice the handle: the speaker's phrase ends) are passage edges too.
    # A pause runs from the latest end of the words before it (a Draft transcript's word times overlap: the word
    # before in order may end before an earlier, longer one does).
    edges, reach = [], None
    for (_start, end_w), (next_w, _next_end) in zip(words, words[1:]):
        reach = end_w if reach is None else max(reach, end_w)
        if next_w - reach >= 2 * handle:
            edges.append((reach, next_w))
    starts = sorted({words[0][0]} | {after for _before, after in edges}) if words else []
    ends = sorted({words[-1][1]} | {before for before, _after in edges}) if words else []
    if project.height > project.width:  # starter.shorts.whole_sentences: a Short ends on a sentence's end.
        from rules_engine import SENTENCE_GAP_MS
        sentence_ends = _sentence_end_times(project)
        ends = [at for at in ends if at == words[-1][1] or at in sentence_ends
                or any(before == at and after - before >= SENTENCE_GAP_MS for before, after in edges)]
    hook = brief.moment(choices.hook)
    if hook is not None:
        starts.sort(key=lambda at: (at < hook.start_ms - 1000, abs(at - hook.start_ms)))
    near, near_miss = None, None
    for start in starts:
        for end in (at for at in ends if at > start):
            length = end - start - _inside(start, end, gaps)
            if length > (high if ceiling else 2 * high):
                break
            if any(low_p < end and start < high_p and not (start <= low_p and high_p <= end)
                   for low_p, high_p, *_rest in brief.protected):
                continue
            if low <= length <= high:
                return int(start), int(end)
            miss = (low - length) if length < low else (length - high)
            if near_miss is None or miss < near_miss:
                near, near_miss = (int(start), int(end)), miss
    # Nothing of the length: the passage nearest to it of either kind (clean edges matter more than the seconds;
    # the plan's note says the length).
    found = [(miss, passage) for miss, passage in ((best_miss, best), (near_miss, near)) if passage is not None]
    return min(found)[1] if found else None


def picture_keep(brief, choices, target: int, high: int) -> list[tuple[int, int]]:
    """The ranges of a video with little talk to take out so that its best parts (the hook first, then by score)
    are kept in story order and the rest goes: about ``target`` long, never over ``high``."""
    parts = sorted(brief.moments, key=lambda item: item.start_ms)
    if not parts:
        return []
    ranked = sorted(parts, key=lambda item: (item.id != choices.hook, -item.score, item.start_ms))
    kept, total = [], 0
    for item in ranked:
        if total >= target:
            break
        if _hits(item.start_ms, item.end_ms, brief.protected):
            continue
        length = item.end_ms - item.start_ms
        if total + length > high:  # The last part, shortened to the target.
            kept.append((item.start_ms, item.start_ms + max(0, target - total)))
            total = target
            break
        kept.append((item.start_ms, item.end_ms))
        total += length
    kept = _merge([span for span in kept if span[1] > span[0]])
    removed, cursor = [], 0
    for start, end in kept:
        if start > cursor:
            removed.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < brief.duration_ms:
        removed.append((cursor, int(brief.duration_ms)))
    return removed


# A chapter turn: the talk moves on to its next point ("second", "next", "now", "doosri baat", "اب").
CHAPTER_TURN = re.compile(
    r"(?:so,?\s+|and\s+)?(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|next|finally|lastly|the (?:first|second|third|"
    r"next|last) (?:thing|point|lesson|step)|number (?:one|two|three)|step (?:one|two|three)|pehl[aeiy]|pahl[aeiy]|"
    r"doosr[aeiy]|dusr[aeiy]|teesr[aeiy]|tisr[aeiy]|aakhir(?:i)?|akhir(?:i)?|پہل[اےی]|دوسر[اےی]|تیسر[اےی]|آخر"
    r"(?:ی)?|اب)\b", re.IGNORECASE)
PICTURE_TYPES = ("Image",)


def _named_picture(project, moment) -> tuple[str, str] | None:
    """A still picture of the Media Bin the moment names (its file name holds one of the moment's key words):
    (source id, the word), else None - "the thing named" goes on a photo card."""
    if project is None:
        return None
    words = [str(word).strip(" .,?!:;،؟").lower() for word in (moment.keywords or [])]
    words = [word for word in words if len(word) >= 3]
    for source in getattr(project, "sources", ()):
        if getattr(source, "media_type", "") not in PICTURE_TYPES:
            continue
        name = re.split(r"[\W_]+", Path(str(source.name or source.path)).stem.lower())
        for word in words:
            if word in name:
                return source.id, str(word)
    return None


def _list_items(text: str) -> list[str]:
    """The items of a spoken list (three or more parts split by commas, "and" / "aur" / "اور" or numbers), each
    a few words; [] when the sentence is not a list."""
    parts = [part.strip(" .?!،؟") for part in re.split(r",|،|\band\b|\baur\b|\bاور\b|\b\d+[.)]", text or "")]
    parts = [part for part in parts if part.split()]
    items = [part for part in parts if len(part.split()) <= 4
             and not all(_clean_word(word).lower() in GENERIC_WORDS for word in part.split())]  # Not "and more".
    items = list(dict.fromkeys(items))
    if len(items) < 3 or len(items) < 0.6 * len(parts) or any(
            _clean_word(item.split()[0]).lower() in ("i", "we", "you", "he", "she", "they") for item in items):
        return []  # Not a list: long clauses, or sentences ("I take a great deal ...").
    return items


def _repeat_ranges(project, brief, handle: int = HANDLE_MS) -> list[tuple[int, int]]:
    """The first saying of a sentence (or a run of words) the speaker says again at once (speech_cleanup's
    repeat_candidates: a false start, a sentence said twice), never in a protected part - its edges moved into the
    pauses around it with ``handle`` beside the kept words when the pauses allow (_edge_cut), else the words' own
    edges (the cut rule then judges it)."""
    try:
        import speech_cleanup
    except ImportError:
        return []
    words = []
    for clip in project.clips:
        if getattr(clip, "is_group", False) or not getattr(clip, "enabled", True):
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        for item in getattr(source, "transcript_words", None) or ():
            if len(item) >= 3 and clip.in_ms <= item[0] and item[1] <= clip.in_ms + clip.duration_ms * speed:
                words.append((int(round(clip.start_ms + (item[0] - clip.in_ms) / speed)),
                              int(round(clip.start_ms + (item[1] - clip.in_ms) / speed)), str(item[2])))
    found = []
    candidates = speech_cleanup.repeat_candidates(sorted(words), min_words=3)
    for index, (start, end, *_rest) in enumerate(candidates):
        # Said three times or more in a row is meant (a dhikr, a refrain), never a false start: it stays.
        chained = any(0 <= other[0] - end < 1000 or 0 <= start - other[1] < 1000
                      for other in candidates[max(0, index - 1):index + 2] if other is not candidates[index])
        if not chained and not _hits(start, end, brief.protected):
            spoken = [(low, high) for low, high, _text in words]
            found.append(_edge_cut(int(start), int(end), spoken, handle, int(brief.duration_ms))
                         or (int(start), int(end)))
    found = _merge(found)
    if sum(end - start for start, end in found) > 0.1 * max(1, brief.duration_ms):
        return []  # So much "repetition" is the talk's own style or a misread transcript: nothing is cut.
    return found


# Retakes and fillers from the sound (his basics, points 1 and 2; speech_cleanup's second pass). The takes and the
# second pass's words are read from speech_cleanup.TAKES (prepare_takes made them before the edit); without them only
# the transcript's own repeats and filler words are cut, as before.
RETAKE_SHARE = 0.2      # Earlier takes over this share of the video: a misread, nothing is cut.
SOUND_FILLER_SHARE = 0.05


def _heard(project) -> list:
    """[(clip, TakePass)] of the talk clips at full speed whose recording has a second pass in this session."""
    import speech_cleanup
    found = []
    for clip in project.clips:
        if getattr(clip, "is_group", False) or not getattr(clip, "enabled", True):
            continue
        if abs(float(getattr(clip, "speed", 1.0) or 1.0)) != 1.0:
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        heard = speech_cleanup.known_takes(source.path)
        if heard is not None:
            found.append((clip, heard))
    return found


def _on_timeline(clip, spans) -> list:
    """Source-ms spans (start, end, ...) of ``clip``'s recording inside the clip, moved onto the timeline."""
    low, high = clip.in_ms, clip.in_ms + clip.duration_ms
    return [(int(clip.start_ms + max(item[0], low) - low), int(clip.start_ms + min(item[1], high) - low), *item[2:])
            for item in spans if item[1] > low and item[0] < high]


def _edge_cut(start: int, end: int, words, handle: int, duration: int) -> tuple[int, int] | None:
    """A cut that takes [start, end) out whole, its edges in the pauses around it with ``handle`` beside the kept
    words (the cut rule); None when the pauses are too short for that."""
    before = [high for low, high in words if high <= start + 20]
    after = [low for low, high in words if low >= end - 20]
    first = max(start - handle, (before[-1] + handle) if before else 0, 0)
    last = min(end + handle, (after[0] - handle) if after else duration, duration)
    if first > start + 30 or last < end - 30 or last - first < 120:
        return None
    kept = [(low, high) for low, high in words if not (first <= low and high <= last)]
    return (int(first), int(last)) if _clean_range((first, last), duration, kept, handle) else None


def _retake_ranges(project, brief, handle: int = HANDLE_MS) -> list[tuple[int, int]]:
    """The earlier sayings of words said again in the next take (speech_cleanup.retake_candidates on the second
    pass), as cuts on the timeline with clean edges: the earlier saying goes; when its edges touch other words, the
    same words at the start of the next take go instead (the text is the same). ``unclean``: how many were found
    but have no clean cut (the cut rule's ``handle`` beside the kept words) - they stay."""
    found, _unclean = _retakes(project, brief, handle)
    return found


DIP_REACH_MS = 120   # A retake's dip cut: the dip lies this near the edge of the words said again.


def _minus(span, removed) -> list[tuple[int, int]]:
    """The parts of ``span`` (start, end) no range of ``removed`` holds (60 ms or longer)."""
    pieces = [tuple(span)]
    for low, high in removed:
        pieces = [part for first, last in pieces for part in ((first, min(last, low)), (max(first, high), last))
                  if part[1] > part[0]]
    return [(int(first), int(last)) for first, last in pieces if last - first >= 60]


def _dip_cut(path, clip, heard, earlier, again, words, handle: int, duration: int) -> tuple[int, int] | None:
    """A retake cut whose one side touches other words (the owner's question 202, default): that side goes at the
    quietest point of a measured dip (transcription.quiet_dips) beside the words, the other side in the pause with
    ``handle`` beside the kept words (the cut rule). The earlier saying goes (its start at a dip); else the same
    words at the start of the next take (their end at a dip). The dip point is named to the cut rule
    (rules_engine.allow_retake_cut). None when no dip is there."""
    import rules_engine
    import transcription
    offset = clip.in_ms - clip.start_ms   # Timeline ms + offset = the recording's ms (full speed: _heard).

    def dip_near(at: int) -> int | None:
        dips = transcription.quiet_dips(heard.levels, at + offset - DIP_REACH_MS, at + offset + DIP_REACH_MS)
        if not dips:
            return None
        return min(dips, key=lambda dip: abs(dip[2] - (at + offset)))[2] - offset

    def kept(first: int, last: int) -> list:
        return [(low, high) for low, high in words if not (first - DIP_REACH_MS <= low and high <= last
                                                         + DIP_REACH_MS)]
    start, end = earlier
    again_start, again_end = again
    point, last = dip_near(start), again_start - handle
    if point is not None and end <= last and _clean_edge(last, kept(point, last), handle, "in"):
        rules_engine.allow_retake_cut(path, point + offset)
        return int(point), int(last)
    first, point = end + handle, dip_near(again_end)
    if point is not None and first <= again_start and _clean_edge(first, kept(first, point), handle, "out") \
            and point < duration:
        rules_engine.allow_retake_cut(path, point + offset)
        return int(first), int(point)
    return None


def _retakes(project, brief, handle: int = HANDLE_MS) -> tuple[list[tuple[int, int]], int]:
    import speech_cleanup
    words = _timeline_words(project)
    duration = int(brief.duration_ms)
    found, unclean = [], 0
    for clip, heard in _heard(project):
        takes = speech_cleanup.take_words(_on_timeline(clip, heard.takes), _on_timeline(clip, heard.words))
        for start, end, _kind, _text, again_start, again_end in speech_cleanup.retake_candidates(takes):
            if _hits(start, again_end, brief.protected):
                continue
            cut = (_edge_cut(start, end, words, handle, duration)
                   or _edge_cut(again_start, again_end, words, handle, duration)
                   or _dip_cut(project.source(clip.source_id).path, clip, heard, (start, end),
                               (again_start, again_end), words, handle, duration))
            if cut is None:
                unclean += 1
            else:
                found.append(cut)
    found = _merge(found)
    if sum(end - start for start, end in found) > RETAKE_SHARE * max(1, duration):
        return [], 0  # So many "takes" is the talk's own way of speaking or a misread: nothing is cut.
    return found, unclean


def _sound_filler_ranges(project, brief, handle: int = HANDLE_MS) -> list[tuple[int, int]]:
    """Fillers ("aaa", "umm") and coughs heard in the sound with no word in either pass
    (speech_cleanup.sound_fillers), as cuts on the timeline - never near a protected part (recitation)."""
    import speech_cleanup
    import transcription
    words = _timeline_words(project)
    spoken = [(low, high) for low, high in words]
    duration = int(brief.duration_ms)
    near = [(low - 300, high + 300) for low, high, *_rest in brief.protected]
    found, heard_ms = [], 0
    for clip, heard in _heard(project):
        sounds = transcription.voice_takes(heard.levels, pause_ms=100, least_ms=60)
        quiet_parts = speech_cleanup.voiced_without_words(_on_timeline(clip, sounds), spoken)
        for start, end, _kind, _text in speech_cleanup.sound_fillers(quiet_parts, spoken,
                                                                     _on_timeline(clip, heard.words)):
            heard_ms += end - start
            cut = _edge_cut(start, end, words, handle, duration)
            if cut is not None and not _hits(*cut, near):
                found.append(cut)
    if heard_ms > SOUND_FILLER_SHARE * max(1, duration):
        return []  # So many "fillers" is the talk's own sound or a misread: nothing is cut.
    return _merge(found)


def _structure(project, brief, playbook, choices, store, cancel, notes, *, handle: int = HANDLE_MS, goal: str = "",
               instruction=None, repeats: bool = True, cuts: bool = True,
               skip=()) -> tuple[list[Step], list, tuple | None, list]:
    """A Short's passage (everything else out), weak stretches and long pauses out (one timeline.extract_many),
    then the hook first as a cold open (all three of its steps or none: ``groups``). Cut edges keep the cut rule's
    ``handle`` beside every word. ``skip``: ranges (original timeline ms) the rules refused - a cut that overlaps
    one is left out, the other cuts stay (18 Nov 2026: one refused range took every repeat cut with it)."""
    skip = [(int(low), int(high)) for low, high in skip]

    def skipped(start, end) -> bool:
        return any(low < end and start < high for low, high in skip)
    del store, cancel  # The weak stretches were measured once, with the brief (brief.weak).
    timing = playbook.get("timing") or {}
    duration = int(brief.duration_ms)
    steps, removed, cold, groups = [], [], None, []
    words = _timeline_words(project)
    ranges = []
    target, low, high = length_target(brief, instruction, goal)
    length_cut = bool(target) and duration > high and cuts
    gaps = _talk_gaps(project, brief, playbook, handle) if _uses(playbook, "trim_weak") and cuts else []
    ends = _silent_ends(words, duration, handle) if cuts and brief.talk_share >= 0.3 and not length_cut else []
    if length_cut and brief.talk_share >= 0.3:  # A Short of a talk: one passage of the wanted length.
        ceiling = bool(getattr(instruction, "length_max", False))
        passage = talk_passage(project, brief, choices, low, high, gaps, handle, words,
                               near_ms=(high - low) // 2, ceiling=ceiling)
        if passage is None and goal == "daily_short":
            passage = _passage(project, brief, choices, instruction, handle)
        if passage is not None:
            start, end = passage
            if start > handle:
                ranges.append((0, max(0, start - handle)))
            if end + handle < duration:
                ranges.append((min(duration, end + handle), duration))
    elif length_cut:  # A short clip made shorter: its best parts in story order.
        ranges += picture_keep(brief, choices, target, high)
    ranges += [item for item in ends if item not in gaps]
    if _uses(playbook, "trim_weak") and cuts:
        ranges += gaps
        if brief.talk_share < 0.3:
            least = int(timing.get("weak_min_ms", 0) or 0)
            ranges += [tuple(item) for item in brief.weak if least and item[1] - item[0] >= least]
    if ranges:
        hook = brief.moment(choices.hook)
        cleared, unclean = [], 0
        for start, end in _merge(ranges):
            if start == 0 or end == duration:  # A Short's outer part: only its inner edge meets the speech.
                edges = _outer_edges(start, end, duration, words, handle)
            else:
                edges = _clear_of_words(start, end, words, handle)
            if edges is None or skipped(*edges):
                continue
            if not _clean_range(edges, duration, words, handle):
                unclean += 1
                continue
            # A protected part is never cut into; a Short may leave one out whole (it is outside its passage).
            whole = goal == "daily_short" or length_cut
            if any(low < edges[1] and edges[0] < high and not (whole and edges[0] <= low and high <= edges[1])
                   for low, high, *_rest in brief.protected):
                continue
            # The hook keeps its weak stretches; a pause inside it goes (b1v03 jump-cuts its hook too).
            pause = any(low <= edges[0] and edges[1] <= high for low, high in list(gaps) + ends)
            if not whole and not pause and hook is not None and edges[0] < hook.end_ms and hook.start_ms < edges[1]:
                continue
            cleared.append(edges)
        kept = []
        allowed = duration if goal == "daily_short" or length_cut else duration * (1 - MIN_KEEP_SHARE)
        for start, end in cleared:
            if sum(high - low for low, high in kept) + end - start > allowed:
                break
            kept.append((start, end))
        if unclean:
            notes.append(f"{unclean} cut(s) left out: the words there touch each other, so no cut keeps the "
                         f"{handle} ms beside them (the cut rule).")
        if kept:
            removed = kept
            total = sum(end - start for start, end in kept)
            what = "the parts outside the Short's passage and " if goal == "daily_short" else ""
            steps.append(Step("timeline.extract_many", {"ranges": [list(item) for item in kept]},
                              f"Take out {what}{len(kept)} weak or dead stretch(es), {total / 1000:.1f} s "
                              f"({playbook['title']}).", 0.7))
    if repeats and cuts and _uses(playbook, "trim_weak") and brief.talk_share >= 0.3:
        # The takes heard in the sound first: an earlier take of a sentence he says again goes, the last one stays
        # (its edges in the pauses, or at a measured dip - question 202).
        retakes, unclean = _retakes(project, brief, handle)
        if unclean:
            notes.append(f"{unclean} sentence(s) said again were left in: the words there touch each other and "
                         f"no quiet dip is there, so no cut keeps the {handle} ms beside them (the cut rule).")
        # A retake that runs into a pause already cut keeps the rest of it: the joint is that cut's own clean edge.
        taken = [piece for start, end in retakes if not skipped(start, end) for piece in _minus((start, end), removed)]
        if taken:
            shifted = [[remap(start, removed), remap(end, removed)] for start, end in taken]
            steps.append(Step("timeline.extract_many", {"ranges": shifted},
                              f"Take out {len(taken)} earlier take(s) of a sentence said again, heard in the sound "
                              "(the last take stays).", 0.7))
            removed = _merge(list(removed) + taken)
        # A sentence said twice in a row in the words: the first saying goes, as its own step after the cuts above
        # (its edges are word edges; when the cut rule refuses them, playbook_run plans again without this step).
        again = [(start, end) for start, end in _repeat_ranges(project, brief, handle)
                 if not any(low < end and start < high for low, high in removed) and not skipped(start, end)]
        if again:
            shifted = [[remap(start, removed), remap(end, removed)] for start, end in again]
            steps.append(Step("timeline.extract_many", {"ranges": shifted},
                              f"Take out {len(again)} sentence(s) said twice in a row (the first saying).", 0.7))
            removed = _merge(list(removed) + again)
    # Fillers ("um", "uh"...) out (craft_steps, fix prompt Phase 4.4); with the repeats: a refused cut re-plans
    # without both.
    if repeats and cuts and brief.talk_share >= 0.3:
        import craft_steps
        filler, more = craft_steps.filler_step(project, brief, playbook, removed, handle=handle,
                                               hook=brief.moment(choices.hook))
        if filler is not None and skip:
            more = [(start, end) for start, end in more if not skipped(start, end)]
            filler.args["ranges"] = [[remap(start, removed), remap(end, removed)] for start, end in more]
            filler = filler if more else None
        if filler is not None:
            steps.append(filler)
            removed = _merge(list(removed) + more)
        hook = brief.moment(choices.hook)
        if craft_steps.settings(playbook)["fillers"] and craft_steps._family(
                playbook, getattr(brief, "instruction", None), "structure", "clean_talk"):
            heard = [(start, end) for start, end in _sound_filler_ranges(project, brief, handle)
                     if not any(low < end and start < high for low, high in removed) and not skipped(start, end)
                     and (hook is None or end <= hook.start_ms or hook.end_ms <= start)]
            if heard:
                shifted = [[remap(start, removed), remap(end, removed)] for start, end in heard]
                steps.append(Step("timeline.extract_many", {"ranges": shifted},
                                  f"Take out {len(heard)} filler sound(s) and cough(s) heard where no word is said "
                                  f"(a second word pass heard no word there), "
                                  f"{sum(end - start for start, end in heard) / 1000:.1f} s.", 0.7))
                removed = _merge(list(removed) + heard)
    cold_ms = int(timing.get("cold_open_ms", 0) or 0)
    hook = brief.moment(choices.hook)
    if _uses(playbook, "hook_first") and cold_ms > 0 and hook is not None and hook.start_ms >= 1500 \
            and goal != "daily_short" and not length_cut:  # A cut Short opens on its passage.
        made = _cold_open(project, brief, hook, cold_ms, words, handle, removed)
        if made is None:
            notes.append("The hook was not put first: no clean cut fits around it (words, speed or protected).")
        else:
            cold, cold_steps = made
            first = len(steps)
            steps += cold_steps
            groups.append(list(range(first, len(steps))))
    return steps, removed, cold, groups


def _cold_open(project, brief, hook, cold_ms: int, words, handle: int, removed):
    """((source id, in, out), [the three steps]) of the hook put first, or None. A talk's hook is its sentences,
    whole (never a round second inside a word), with ``handle`` beside the first and last word; a picture's hook is
    up to ``cold_ms`` of its moment."""
    clip = _picture_at(project, hook.start_ms)
    if clip is None or getattr(clip, "is_group", False) or abs(float(getattr(clip, "speed", 1.0) or 1.0)) != 1.0:
        return None
    if _hits(hook.start_ms, hook.end_ms, brief.protected) or any(start < hook.end_ms and hook.start_ms < end
                                                                for start, end in removed):
        return None
    if brief.talk_share >= 0.3 and hook.text:
        if hook.end_ms - hook.start_ms > max(cold_ms * 3, 8000):
            return None  # A long hook would repeat too much: no cold open.
        before = [high for low, high in words if high <= hook.start_ms]
        after = [low for low, high in words if low >= hook.end_ms]
        start = hook.start_ms - handle
        if before:
            start = max(start, (before[-1] + hook.start_ms) // 2)
        end = hook.end_ms + handle
        if after:
            end = min(end, (after[0] + hook.end_ms) // 2)
        if any(low < start < high or low < end < high for low, high in words):
            return None
    else:
        start, end = hook.start_ms, min(hook.start_ms + cold_ms, max(hook.end_ms, hook.start_ms + 1000))
    start, end = max(clip.start_ms, int(start)), min(clip.end_ms, int(end))
    if end - start < 1000:
        return None
    source = project.source(clip.source_id)
    source_in = int(clip.in_ms + (start - clip.start_ms))
    cold = (source.id, source_in, source_in + int(end - start), int(start))
    old = (int(source.source_in_ms or 0), int(source.source_out_ms or source.duration_ms or cold[2]))
    return cold, [Step("media.set_range", {"source_id": source.id, "in_ms": cold[1], "out_ms": cold[2]},
                       "Mark the hook in its media for the cold open.", 0.8),
                  Step("clip.insert", {"source_id": source.id, "track_id": clip.track_id, "position_ms": 0},
                       f"Open on the hook ({hook.id}, {(end - start) / 1000:.1f} s) before the video starts.", 0.75),
                  Step("media.set_range", {"source_id": source.id, "in_ms": old[0], "out_ms": old[1]},
                       "Set the media's In / Out back as they were.", 0.8)]


def _captions_steps(project, brief, families, notes, *, max_chars: int = 42, removed=(),
                    cold_ms: int = 0, look=None, accent: bool = True, faces=None, cold_from=None,
                    max_cps: float = 0.0) -> list[Step]:
    """Captions from the transcript - ONE captions.insert_template with every cue (lines of at most ``max_chars``,
    whole words, 0.8-7 s) in a caption look kept inside the platform's safe area (caption_payload) - when captions
    may be used, the video has talk and the timeline has none yet; never over a protected range (a verse gets its
    own verse card). Emphasis only on captions that exist (captions.emphasise after them)."""
    import shorts_finder
    if "captions" not in families or brief.talk_share < 0.3:
        return []
    if any((getattr(track, "name", "") or "").casefold().startswith("caption") for track in project.tracks
           if any(clip.track_id == track.id for clip in project.clips)):
        return [Step("captions.emphasise", {"count": 1}, "One key word a caption in the accent colour.", 0.7)] \
            if accent else []
    payload = caption_payload(project, brief.platform, look)
    max_chars = min(max_chars, caption_line_chars(payload))  # The line the caption box really holds at its size.
    if (look or {}).get("style") == "word":  # Word captions (the training batch, b1v03): 1-3 words a line.
        max_chars = min(max_chars, WORD_CAPTION_CHARS)
    cues = []
    for start, end, text in shorts_finder.timeline_cues(project):
        if _hits(start, end, brief.protected):
            continue
        if any(low <= start and end <= high for low, high in removed):
            continue  # Its words were cut out.
        start, end = remap(start, removed, cold_ms), remap(end, removed, cold_ms)
        if end - start < 200:
            continue
        line_start = start
        per_char = (end - start) / max(1, len(text))
        lines = split_lines(text.split(), max_chars, MAX_CAPTION_WORDS)
        for number, line in enumerate(lines):
            line_end = end if number == len(lines) - 1 else line_start + int(per_char * len(line))
            cues.append([int(line_start), int(line_end), line])
            line_start = line_end
    cues = _readable_cues([[start, max(end, start + 833), text] for start, end, text in cues], max_chars,
                          max_cps or MAX_CAPTION_CPS)
    # A caption kept up longer to be read (one line a caption joins fewer) still ends where a protected part
    # (recitation) begins.
    sacred = sorted((remap(low, removed, cold_ms), remap(high, removed, cold_ms)) for low, high, *_r in brief.protected)
    for cue in cues:
        for low, high in sacred:
            if cue[0] < low < cue[1]:
                cue[1] = low
    cues = [cue for cue in cues if cue[1] > cue[0] and not _hits(cue[0], cue[1], sacred)]
    cues = _clear_of_cuts(project, cues, removed, cold_ms)
    cues = _inside_the_picture(cues, _picture_end(project, removed, cold_ms))
    if not cues:
        return []
    notes.append(f"{len(cues)} caption(s) made from the transcript.")
    moved = _captions_off_faces(project, payload, cues, faces, {"removed": list(removed), "cold_ms": cold_ms,
                                                                "cold_from": cold_from}, brief.platform)
    if moved:
        notes.append(f"{moved} caption line(s) given their own place, off the speaker's face.")
    made = [Step("captions.insert_template", {"payload": payload, "cues": cues},
                 f"Captions for the talk ({len(cues)} lines, inside the platform's safe area).", 0.8)]
    if accent:  # A calm style (Calm Bayan) keeps its captions plain: no yellow word in every line.
        font = str((look or {}).get("font") or "")
        made.append(Step("captions.emphasise", {"count": 1, **({"font": font} if font else {})},
                         "One key word a caption in the accent colour" + (f" ({font} font)." if font else "."),
                         0.7))
    return made


WORD_CAPTION_CHARS = 18   # A word caption's line: one to three words.


CARD_SHOWN_MS = 3000  # How long a rendered card is taken to show (its length is known only when it renders).


STOCK_MS = 3000          # A stock B-roll insert lasts this long (broll.py: 2-4 s) ...
STOCK_GAP_MS = 6000      # ... with at least this much of the speaker between two (broll.MIN_GAP_MS).


STOCK_LATE_MS = 2500   # A stock moment timed in a cut pause moves to the first kept moment this close after it.


def stock_places(stock, removed, cold_ms: int, protected, final_ms: int, left=None) -> list[tuple[dict, int]]:
    """[(stock item, its start on the final timeline)] of the stock B-roll that gets a place: never in a removed
    part, never near a protected range, never in the first 2 s, STOCK_GAP_MS apart (_stock_steps places these; the
    beat map counts them as something new on screen). A moment timed in a removed pause (the design gives a line's
    start, and the pace cuts the pause before its words) starts where the talk goes on, up to STOCK_LATE_MS later -
    proof run 4, IMG_7188: "video editing timeline computer" at 0:12.0 was dropped so, with no note. ``left``: a
    list that receives (item, why) for each one left out."""
    guard = [(remap(low, removed, cold_ms) - 300, remap(high, removed, cold_ms) + 300)
             for low, high, *_rest in protected]
    found, last = [], -STOCK_GAP_MS
    for item in sorted(stock or (), key=lambda entry: entry["at_ms"]):
        source_at = int(item["at_ms"])
        cut = next(((low, high) for low, high in removed if low <= source_at < high), None)
        if cut is not None:
            if cut[1] - source_at > STOCK_LATE_MS:
                if left is not None:
                    left.append((item, "its line was cut out"))
                continue
            source_at = int(cut[1])
        at = remap(source_at, removed, cold_ms)
        end = at + STOCK_MS
        why = ("it would come in the first 2 s" if at < 2000 else "it would run past the end" if end > final_ms
               else "too close to the B-roll before it" if at - last < STOCK_GAP_MS
               else "a verse or a quotation is there" if any(low < end and at < high for low, high in guard) else "")
        if why:
            if left is not None:
                left.append((item, why))
            continue
        found.append((item, at))
        last = at
    return found


def _stock_steps(project, stock, removed, cold_ms: int, protected, final_ms: int, notes) -> list[Step]:
    """The stock B-roll (stock_broll.fetch) as steps on the final timing: each file to the Media Bin (media.add with
    its probed record), then ONE broll.apply placing every insert for STOCK_MS from its line, its sound off - never
    in a removed part, never over a protected range (recitation is seen), never in the first 2 s, STOCK_GAP_MS apart.
    Decision 81/82 (20 Nov 2026): Claude chooses the moments, Cutroom finds and places them."""
    if not stock:
        return []
    talk = sorted((clip for clip in project.clips if not clip.is_group and getattr(project.source(clip.source_id),
                                                                                     "transcript", None)),
                  key=lambda clip: clip.start_ms)
    if not talk:
        return []
    adds, proposals, ids, left = [], [], {}, []
    placed = stock_places(stock, removed, cold_ms, protected, final_ms, left=left)
    for item, why in left:
        notes.append(f"The B-roll \"{item.get('query', '')}\" ({clock(remap(int(item['at_ms']), removed, cold_ms))}) "
                     f"was left out: {why}.")
    for item, at in placed:
        record = dict(item["source"])
        length = int(record.get("duration_ms") or 0)
        in_ms = max(0, min(1000, length - STOCK_MS)) if record.get("media_type") == "Video" else 0
        path = str(record.get("path") or "").casefold()
        if path in ids:  # The same file for two lines: in the Media Bin once.
            record["id"] = ids[path]
        else:
            ids[path] = record["id"]
            adds.append(Step("media.add", {"source": record}, f"B-roll for \"{item['query']}\" from "
                             f"{item['origin']} ({item['licence']}).", 0.8))
        proposals.append({"anchor": str(item.get("query") or "B-roll")[:80], "at_ms": int(at), "duration_ms": STOCK_MS,
                          "source_id": record["id"], "in_ms": int(in_ms), "score": 0.8, "method": "stock",
                          "origin": item["origin"], "asset_id": item["asset_id"], "licence": item["licence"],
                          "credit": item["credit"]})
    if not proposals:
        notes.append("The stock B-roll found had no free place (cut parts, a verse, too close to another).")
        return []
    return adds + [Step("broll.apply", {"clip_id": talk[0].id, "proposals": proposals},
                        f"{len(proposals)} B-roll shot(s) from free stock at the lines Claude chose.", 0.8)]


CALM_CAPTIONS = {"calm_bayan": "calm_bayan", "quiet_reflection": "calm_bayan"}  # Calm styles: calm captions.


def _styled_captions(captions: list, playbook, design, instruction, notes) -> list:
    """The captions in a style of the caption library (caption_styles.STYLES): the one the design chose, else the
    one the owner's words name, a calm style's calm captions, else the library's default (word cards, a key word in
    the accent colour). It replaces the plain captions.emphasise step - the style marks its own key words. The
    owner, 20 Nov 2026: "caption options are very few and very basic"; decision 81: Claude chooses."""
    if not any(step.cmd == "captions.insert_template" for step in captions):
        return captions
    import caption_styles
    chosen = str(getattr(design, "caption_style", "") or "")
    words = str(getattr(instruction, "text", "") or "")
    if chosen not in caption_styles.STYLES:
        look = playbook.get("captions") if isinstance(playbook.get("captions"), dict) else {}
        own = "serif_accent" if look.get("font") == "serif" else caption_styles.DEFAULT_STYLE  # The style's look.
        chosen = caption_styles.style_for_words(words, default=CALM_CAPTIONS.get(str(playbook.get("id", "")), own))
    name = caption_styles.STYLES[chosen]["name"]
    notes.append(f"Captions in the style \"{name}\".")
    return [step for step in captions if step.cmd != "captions.emphasise"] + [
        Step("captions.apply_style", {"style": chosen}, f"The captions in the style \"{name}\" (caption library).",
             0.8)]


def _captions_above_cards(project, captions, graphics, faces=None, context=None) -> int:
    """A caption shown with a rendered card under the captions moves up so it ends above the card's top
    (remotion_pieces.top_of), as in the owner's approved b1v03 edit ("with / clients" over the client rows) -
    never onto his face: where the words would then cover a head seen then (``faces``, the face map; on_face), the
    caption stays where it was (20 Nov 2026: IMG_7188's captions over the LinkRows card went up to y 921, onto his
    chin and beard). Returns how many captions moved."""
    shifted = _shifted_faces(faces, context or {}) if faces else {}
    import remotion_pieces
    cards = []
    for step in graphics:
        if step.cmd == "engine.render_layer":
            top = remotion_pieces.top_of(step.args.get("composition", ""), step.args.get("props") or {},
                                         step.args.get("grow", 1.0))
            if top is not None:
                start = int(step.args.get("start_ms", 0) or 0)
                cards.append((start, start + CARD_SHOWN_MS, top))
    moved = 0
    for step in captions:
        if step.cmd != "captions.insert_template" or not cards:
            continue
        box = step.args["payload"]["graphic"]
        height, frame = float(box["height"]), float(project.height)
        per_line = caption_line_chars(step.args["payload"])
        cues = step.args["cues"]
        for index, cue in enumerate(cues):
            tops = [top for low, high, top in cards if cue[0] < high and cue[1] > low]
            if not tops:
                continue
            at = float(cue[4]["y"]) if len(cue) > 4 and isinstance(cue[4], dict) and "y" in cue[4] else float(box["y"])
            wanted = round(min(tops) * frame - height, 1)
            heads = _near_heads(shifted, cue[0], cue[1]) if shifted else []
            if heads and on_face(box, max(0.0, wanted), cue[2], heads, per_line):
                continue  # Above the card is on his face: the words stay where they were.
            if at > wanted:
                cues[index] = [cue[0], cue[1], cue[2], list(cue[3]) if len(cue) > 3 and cue[3] else [],
                               {"y": max(0.0, wanted)}]
                moved += 1
    return moved


def _captions_off_faces(project, payload, cues, faces, context, platform: str) -> int:
    """A pro editor's caption placement: a line whose box would cover a face seen near its time (the face map,
    moved onto the final timeline) gets its own place - the nearest of the caption places (chest, middle, upper,
    inside the safe area) that covers no face then - as the cue's fifth item {"y": pixels}. A line no place
    clears stays where it is (the critic still reports it). Returns how many lines moved (EVAL, 17 Nov: captions
    of a talk covered the speaker's face twice)."""
    if not faces:
        return 0
    shifted = _shifted_faces(faces, context)
    graphic = payload["graphic"]
    y, h = float(graphic["y"]), float(graphic["height"])
    height = float(project.height)
    top = max(safe_area(platform, float(project.width), height).get("top", 0.06), 0.06) * height
    # The places: the style's, the caption places, and as low as the box may go above a Short's buttons (the text
    # sits in the middle of its box, so a lower box takes the words further from the chin).
    # On a wide video the lowest place keeps the caption's own bottom margin: the frame's very bottom (1 Dec 2026,
    # a 1920x1080 video) put four lines in the 5 % safe margin, and the rule then refused every caption.
    vertical = project.height > project.width
    floor = (BUTTONS_LINE if vertical else 1.0 - caption_bottom(platform, float(project.width), height)) * height
    lowest = floor - h - (1 if vertical else 0)
    places = sorted({round(max(top, share * height), 1) for share in CAPTION_PLACES.values()}
                    | {round(y, 1), round(max(y, lowest), 1)}, key=lambda at: abs(at - y))
    places = [at for at in places if at + h <= (height if vertical else floor + 0.5)]
    per_line = caption_line_chars(payload)
    moved = 0
    for index, cue in enumerate(cues):
        heads = _near_heads(shifted, cue[0], cue[1])
        if not heads or not on_face(graphic, y, cue[2], heads, per_line):
            continue
        place = next((at for at in places if not on_face(graphic, at, cue[2], heads, per_line)), None)
        if place is not None and place != round(y, 1):
            cues[index] = [cue[0], cue[1], cue[2], list(cue[3]) if len(cue) > 3 and cue[3] else [], {"y": place}]
            moved += 1
    return moved


BUTTONS_LINE = 0.8    # A vertical video's caption box ends above this (the rule 'Keep out of the platform buttons').


def text_band(graphic: dict, at: float, text: str, per_line: int) -> tuple[float, float, float, float]:
    """(x, y, w, h) of a caption's words when its box's top is at ``at``: the lines ``text`` takes, in the middle of
    the box (as they are drawn), 1.45 letter heights a line."""
    lines = max(1, min(3, caption_lines(text, per_line)))
    size = float(graphic.get("font_size") or 48)
    band = min(float(graphic["height"]), lines * size * 1.45)
    return (float(graphic["x"]), float(at) + (float(graphic["height"]) - band) / 2, float(graphic["width"]), band)


def on_face(graphic: dict, at: float, text: str, heads, per_line: int) -> bool:
    """Whether a caption's words at box top ``at`` cover a head (the face, its beard and chin: rules_engine.head_box)
    by more than 2 % of it. The words decide, not the box: the box is two and a half lines tall, the words of one
    line sit in its middle (20 Nov 2026: every box of IMG_7188 touched his beard, so no place was ever "clear")."""
    import rules_engine
    band = text_band(graphic, at, text, per_line)
    return any(rules_engine._intersection(band, head) > 0.02 * rules_engine._area(head) for head in heads)


MIN_CAPTION_MS = 900      # The caption rules: at least 0.7 s on screen (a margin over it) ...
MAX_CAPTION_MS = 6800     # ... at most 7 s ...
MAX_CAPTION_WORDS = 6     # ... and at most 7 words on screen in a Short (one line of a few words).
MAX_CAPTION_CPS = 18.0    # ... and at most 20 characters a second (comfortable reading, research K2).


CAPTION_LAG_MS = 1500     # A caption may start this much after its words, so the one before can be read.


def caption_need_ms(text: str, max_cps: float) -> int:
    """How long a caption must show: MIN_CAPTION_MS, or its reading characters (subtitles.reading_characters: as
    the reading-speed rule counts them) at ``max_cps``."""
    import subtitles
    return max(MIN_CAPTION_MS, int(math.ceil(subtitles.reading_characters(text) * 1000 / max(0.1, max_cps))))


def split_lines(words: list[str], max_chars: int, max_words: int = MAX_CAPTION_WORDS) -> list[str]:
    """``words`` in caption lines of at most ``max_chars`` characters and ``max_words`` words, filled in order -
    except that the last line never holds one word alone when the line before can give it one (the owner's proof,
    20 Nov 2026: "... کہ / اے"): the words before move down while both lines still fit."""
    lines: list[list[str]] = []
    for word in words:
        if lines and lines[-1] and len(" ".join(lines[-1] + [word])) <= max_chars and len(lines[-1]) < max_words:
            lines[-1].append(word)
        else:
            lines.append([word])
    if len(lines) >= 2 and len(lines[-1]) == 1 and len(lines[-2]) >= 3:
        before, last = lines[-2], lines[-1]
        while len(before) > 2 and len(last) < len(before) - 1:
            trial = [before[-1]] + last
            if len(" ".join(trial)) > max_chars or len(trial) > max_words:
                break
            last = trial
            before = before[:-1]
        lines[-2], lines[-1] = before, last
    return [" ".join(line) for line in lines]


def _split_long(cues, max_chars: int) -> list:
    """Each cue of more than MAX_CAPTION_WORDS words or wider than one ``max_chars`` line split into lines that fit,
    its time shared by their characters (a Draft transcript's long cue)."""
    out = []
    for start, end, text in cues:
        words = text.split()
        if len(words) <= MAX_CAPTION_WORDS and len(text) <= max_chars:
            out.append([start, end, text])
            continue
        lines = split_lines(words, max_chars, MAX_CAPTION_WORDS)
        total, at = sum(len(item) for item in lines), start
        for number, item in enumerate(lines):
            until = end if number == len(lines) - 1 else at + int((end - start) * len(item) / max(1, total))
            out.append([at, until, item])
            at = until
    return out


def _readable_cues(cues, max_chars: int, max_cps: float = MAX_CAPTION_CPS) -> list:
    """Cues that pass the caption rules, and EVERY spoken word in one (the owner, 18 Nov 2026: "never drop spoken
    words" - three edits lost all their captions when one line read too fast). A cue too long for one line splits
    (_split_long); never two at once (a caption ends where the next starts). One shorter than MIN_CAPTION_MS or read
    faster than ``max_cps`` (the active reading-speed rule's limit) joins the next one when the two fit one line;
    else it stays up as long as it needs, the next ones starting later, each at most CAPTION_LAG_MS after its words.
    A line the speech makes too fast even so is kept as it is (the validator reports it)."""
    cues = _split_long(sorted([list(cue[:3]) for cue in cues], key=lambda cue: cue[0]), max_chars)
    for index in range(len(cues) - 1):
        cues[index][1] = min(cues[index][1], cues[index + 1][0])
    joined, index = [], 0
    while index < len(cues):
        start, end, text = cues[index]
        index += 1
        # A caption too short to read takes the next ones in while they fit ONE line (the owner on proof run 4,
        # 2 Dec 2026: "almost all captions come in 2 lines") - even when the joined one is still a little short:
        # one card of 0.9 s reads better than two flashes of 0.45 s (proof run 7: "people" | "really").
        while index < len(cues) and cues[index][0] - end <= 600 and end - start < caption_need_ms(text, max_cps):
            together = f"{text} {cues[index][2]}"
            if caption_lines(together, max_chars) > 1 or len(together.split()) > MAX_CAPTION_WORDS:
                break
            end, text = min(cues[index][1], start + MAX_CAPTION_MS), together
            index += 1
        joined.append([start, end, text])
    kept, floor = [], 0
    for index, (start, end, text) in enumerate(joined):
        start = max(start, floor)
        end = max(end, start + min(MAX_CAPTION_MS, caption_need_ms(text, max_cps)))
        if index + 1 < len(joined):
            end = min(end, joined[index + 1][0] + CAPTION_LAG_MS)
        end = max(start + 1, min(end, start + MAX_CAPTION_MS))
        kept.append([int(start), int(end), text])
        floor = end
    return kept


def _picture_end(project, removed, cold_ms: int) -> int:
    """The end of the last picture of the edit on the final timeline (ms): the latest video clip's end after the
    cuts; 0 when there is none."""
    ends = [remap(clip.end_ms, removed, cold_ms) for clip in project.clips
            if getattr(project.track(clip.track_id), "kind", "") == "Video" and not clip.is_group]
    return int(max(ends, default=0))


RULE_CAPTION_MS = 700  # The caption rule's own least time on screen (MIN_CAPTION_MS keeps a margin over it).


def _inside_the_picture(cues, end_ms: int) -> list:
    """The cues fitted inside the picture: none runs past ``end_ms``; from the last one back, each ends where the
    next begins and starts earlier (to the rule's least time, RULE_CAPTION_MS) when it would be too short. Proof run 7 (4 Dec
    2026): in fast speech every caption kept up for its minimum time pushed the next ones later, the last one
    ("give up.") ran to 48.3 s while the picture ended at 46.8 s - the export ended on 1.5 s of black and silence,
    and the review spent its three rounds moving captions."""
    if not cues or end_ms <= 0 or cues[-1][1] <= end_ms:
        return cues
    fitted = [list(cue) for cue in cues]
    limit = end_ms
    for index in range(len(fitted) - 1, -1, -1):
        start, end = fitted[index][0], fitted[index][1]
        if end <= limit:
            break
        end = limit
        start = max(0, min(start, end - RULE_CAPTION_MS))
        fitted[index][0], fitted[index][1] = int(start), int(end)
        limit = start
    return [cue for cue in fitted if cue[1] > cue[0]]


def _clear_of_cuts(project, cues, removed, cold_ms: int) -> list:
    """Each caption that would end at a cut (a jump cut of the edit or a clip edge) ends two frames before it
    instead (the rule 'Captions and shot changes'); one left shorter than MIN_CAPTION_MS starts earlier into the
    free time before it, and one still too short to see joins the caption before it - its words are never lost."""
    frame = 1000.0 / float(getattr(project, "frame_rate", 0) or getattr(project, "fps", 30) or 30)
    cuts = {remap(start, removed, cold_ms) for start, _end in removed} | ({cold_ms} if cold_ms else set())
    for clip in project.clips:
        track = project.track(clip.track_id)
        if getattr(track, "kind", "") == "Video" and not clip.is_group:
            cuts |= {remap(clip.start_ms, removed, cold_ms), remap(clip.end_ms, removed, cold_ms)}
    cuts = sorted(at for at in cuts if at > 0)
    kept = []
    for start, end, text in cues:
        for cut in cuts:
            if cut - 2 * frame - frame / 2 < end <= cut + 6 * frame and not (
                    cut - 2 * frame - frame / 2 <= end <= cut - 2 * frame + frame / 2):
                end = int(cut - 2 * frame)
                break
        if end - start < MIN_CAPTION_MS:
            start = max(kept[-1][1] if kept else 0, min(start, end - MIN_CAPTION_MS))
        if end - start >= SHORTEST_CAPTION_MS or not kept:
            kept.append([start, max(end, start + 1), text])
        else:
            kept[-1] = [kept[-1][0], kept[-1][1], f"{kept[-1][2]} {text}"]
    return kept


SHORTEST_CAPTION_MS = 300  # A caption line shorter than this cannot be seen: its words join the line before.


def caption_lines(text: str, per_line: int) -> int:
    """How many lines ``text`` takes when its words wrap at ``per_line`` characters."""
    lines, width = 0, 0
    for word in text.split():
        if lines and width + 1 + len(word) <= per_line:
            width += 1 + len(word)
        else:
            lines, width = lines + 1, len(word)
    return lines


def caption_line_chars(payload) -> int:
    """The characters one line of the caption box holds at its font and size (about 0.58 of the size a letter),
    with room for the accent word's wider font."""
    graphic = payload["graphic"]
    size, width = float(graphic.get("font_size") or 48), float(graphic.get("width") or 800)
    letter = 0.58 * size  # Measured on the live test's frames: about 13 letters a line at 106 px in 823 px.
    return max(8, int(width / (1.12 * letter)))


def caption_bottom(platform: str, width: float, height: float) -> float:
    """The share of the frame's height a caption box keeps free below it: a vertical video's bottom fifth (the
    platform's buttons) and, on a wide video, a little more than the 5 % safe margin of the rule 'Text keeps the
    safe margins'. caption_payload and the places a line may move to (_captions_off_faces) share it."""
    safe = safe_area(platform, width, height)
    return max(0.22 if height > width else 0.06, safe.get("bottom", 0.0) + 0.02)


def caption_payload(project, platform: str, look=None) -> dict:
    """The default caption look (motion_templates.default_caption) moved inside the platform's safe area and the
    safe-zone rule's margins (a vertical video: clear of the bottom fifth and the right button column); ``look``: a
    playbook's "captions" ({"position": lower / middle / upper, "size": small / medium / large}; a taught style)."""
    from motion_templates import default_caption
    payload = default_caption(project)
    graphic = payload["graphic"]
    width, height = float(project.width), float(project.height)
    safe = safe_area(platform, width, height)
    vertical = height > width
    left = max(0.08, safe.get("left", 0.0))
    right = max(0.14 if vertical else 0.08, safe.get("right", 0.0) + 0.01)
    bottom = caption_bottom(platform, width, height)
    graphic["x"] = round(left * width, 1)
    graphic["width"] = round((1.0 - left - right) * width, 1)
    graphic["y"] = round(min(float(graphic["y"]), (1.0 - bottom) * height - float(graphic["height"])), 1)
    look = look or {}
    if look.get("size") in CAPTION_SIZES:
        graphic["font_size"] = round(float(graphic["font_size"]) * CAPTION_SIZES[look["size"]], 1)
    if look.get("position") in CAPTION_PLACES:
        top = max(safe.get("top", 0.06), 0.06)
        graphic["y"] = round(max(top * height, CAPTION_PLACES[look["position"]] * height), 1)
    # Two whole lines always fit the box (a third line was cut off at its edge), inside the bottom margin.
    graphic["height"] = round(max(float(graphic["height"]), 2.7 * float(graphic["font_size"])), 1)
    graphic["y"] = round(min(float(graphic["y"]), (1.0 - bottom) * height - float(graphic["height"])), 1)
    return payload


def _place_slots(brief, playbook, choices, removed, cold_ms, final_ms, notes, project=None,
                 islamic: bool = True, design=None, story=(), broll=()) -> list[Slot]:
    """The graphics on the final timeline: the title (over the hook), the closing line, a label, then each emphasis
    moment's icon, key words or card - one at a time, the playbook's gap between them, never on a protected range,
    within the budget; in a heavy edit (max_quiet_ms) a quiet stretch gets an icon accent. A style that uses them
    shows a question as a message bubble and a spoken list as a checklist card (the training batch).
    A planned edit (``design``): the design's animations (never under a ``story`` beat: [(start, end)] on the final
    timeline, story_spans), then the beat map (_beat_map; ``broll``: the stock inserts' spans, stock_places)."""
    import functools
    from caption_translate import arabic_spans
    timing = playbook.get("timing") or {}
    budgets = playbook["budgets"]
    gap = int(budgets.get("min_gap_ms", 0) or 0)
    budget = graphics_budget(playbook, final_ms)
    protected = [(remap(start, removed, cold_ms), remap(end, removed, cold_ms)) for start, end, *_r in
                 brief.protected]
    slots: list[Slot] = []

    def free(start, end, clear=()) -> bool:
        if start < 0 or end > final_ms or end - start < MIN_GRAPHIC_MS or _hits(start, end, protected):
            return False
        return all(end + gap <= low or high + gap <= start
                   for low, high in [(other.start_ms, other.end_ms) for other in slots] + list(clear))

    def add(move, start, end, clear=(), **values) -> bool:
        if len(slots) >= budget or not free(int(start), int(end), clear):
            return False
        slots.append(Slot(move, int(start), int(end), **values))
        return True
    hook = brief.moment(choices.hook)
    title_ms = int(timing.get("title_ms", 3000) or 3000)
    if _uses(playbook, "title") and choices.title:
        start = 0 if cold_ms or hook is None or brief.talk_share < 0.3 else remap(hook.start_ms, removed, cold_ms)
        if "title_at_ms" in timing:  # A style whose headline is on screen at a fixed time (the training batch).
            start = int(timing["title_at_ms"])
        start = start if start + title_ms <= final_ms * 0.5 else 0
        end = min(final_ms, start + title_ms)
        # A story beat there (proof run 2, IMG_7188: the title at 0.3 s was dropped under the first beat at 1.8 s):
        # the title ends before the beat when it can stay long enough, else it comes right after the beat.
        for low, high in sorted(story):
            if start < high + gap and low < end + gap:
                if low - gap - start >= MIN_GRAPHIC_MS:
                    end = low - gap
                else:
                    start, end = high + gap, min(final_ms, high + gap + title_ms)
        add("title", start, end, clear=story, moment=getattr(hook, "id", ""), words=choices.title,
            reason="the hook's title")
    closing_ms = int(timing.get("closing_ms", 3000) or 3000)
    closing = None
    if _uses(playbook, "closing_line") and choices.closing and final_ms >= 3 * closing_ms:
        closing = Slot("closing_line", final_ms - closing_ms, final_ms, words=choices.closing,
                       reason="the closing line")
        slots.append(closing)
    if _uses(playbook, "lower_third") and choices.label and brief.talk_share >= 0.3:
        # A talk's label (the speaker / the topic) comes first, at the start, before the moments take the budget.
        length = int(timing.get("lower_third_ms", 3000) or 3000)
        anchor = min(1000 + cold_ms, max(0, final_ms - length))
        add("lower_third", anchor, anchor + length, words=choices.label, reason="the speaker / the topic")
    # Claude chose the graphics - none is a choice too (the owner, 20 Nov 2026: "a graphic only where the words call
    # for it"; a calm, minimal edit may have none): nothing is added on the style's own rhythm.
    planned = bool(design is not None and project is not None)
    story = [(int(low), int(high)) for low, high, *_rest in story]
    clear_of_story = functools.partial(add, clear=story)  # The story's beats count as graphics (the min gap).
    if planned:  # The design's animations, where it put them - and nothing on the style's fixed rhythm.
        _design_slots(design, project, brief, playbook, removed, cold_ms, slots, clear_of_story, islamic, notes,
                      story=story, protected=protected, final_ms=final_ms, budget=budget)
        # Then something new every few seconds, each from the words said there (the owner, 18 Nov 2026).
        _beat_map(design, project, playbook, removed, cold_ms, final_ms, slots, clear_of_story, islamic, notes,
                  story=story, broll=broll, protected=protected)
    for moment_id in ([] if planned else choices.emphasis):
        moment = brief.moment(moment_id)
        if moment is None:
            continue
        start = remap(moment.start_ms, removed, cold_ms)
        words = [word for word in choices.words.get(moment_id, []) if word]
        options = []
        chosen = choices.moves.get(moment_id, "")
        if chosen and chosen not in OWN_FAMILIES:  # A catalog command the model chose for this moment.
            options.append((chosen, int(timing.get("emphasis_ms", 2400) or 2400)))
        if choices.icons.get(moment_id) and _uses(playbook, "icon_accent"):
            options.append(("icon_accent", int(timing.get("icon_ms", 2000) or 2000)))
        said = moment.text or ""
        quoted = bool(arabic_spans(said))  # A verse, a hadith or a dua never goes into a card or a bubble.
        items = [] if quoted else _list_items(said)
        if _uses(playbook, "bubble") and not quoted and ("?" in said or "؟" in said):
            options.append(("bubble", int(timing.get("card_ms", 2400) or 2400)))
        if _uses(playbook, "checklist") and len(items) >= 3:
            options.append(("checklist", min(5000, 1000 + 1000 * len(items[:5]))))
        picture = _named_picture(project, moment) if _uses(playbook, "photo") and not quoted else None
        if picture is not None:
            options.insert(0, ("photo", int(timing.get("card_ms", 2400) or 2400)))  # The thing itself, first.
        turn = not quoted and bool(CHAPTER_TURN.match(said.strip()))
        if turn and words and _uses(playbook, "chapter") and not cold_ms and sum(
                slot.move == "chapter" for slot in slots) < int(budgets.get("speaker_layouts", 2) or 0):
            options.insert(0, ("chapter", int(timing.get("layout_ms", 2500) or 2500)))
        share = float(budgets.get("stage_share", 0) or 0)
        staged = sum(slot.end_ms - slot.start_ms for slot in slots if slot.move == "card_scene")
        card_ms = int(timing.get("card_ms", 3000) or 3000)
        if words and _uses(playbook, "card_scene") and (
                (share and staged + card_ms <= share * final_ms)
                or (not share and moment.score >= 75 and not any(slot.move == "card_scene" for slot in slots))):
            options.append(("card_scene", card_ms))
        if words and _uses(playbook, "emphasis_word"):
            options.append(("emphasis_word", int(timing.get("emphasis_ms", 2400) or 2400)))
        # Any ready animation that fits what is SAID (preset_registry, Phase 4.1: by meaning - a number, a list, a
        # question, a contrast...), not only the few fixed moves; never on a verse, a hadith or a dua.
        # It comes after the moves made for this kind of moment (a question bubble, a checklist, a photo, a chapter
        # layout, the model's own choice) and before the general ones (a card scene, a key word, an icon); a style
        # whose words are cards (no "text_overlays" in its look) gets no moving-text preset.
        picked = ""
        if _uses(playbook, "preset") and not quoted and project is not None:
            import preset_registry
            used = [slot.asset.partition("#")[0] for slot in slots if slot.move == "preset"]
            families = ("cards", "icons") + (("overlays",) if (playbook.get("look") or {}).get("text_overlays")
                                             else ())
            for record in preset_registry.choose(
                    said, kind="chapter" if turn else "",
                    energy=preset_registry.energy_for(budgets.get("graphics_per_min")),
                    aspect="vertical" if project.height > project.width else "landscape", islamic=islamic,
                    used=used, count=8, have=("text",), families=families):
                if record.id not in used and not echoes(record) \
                        and preset_registry.fill(record, said) is not None:
                    picked = f"{record.id}#{record.matched}"  # What it was chosen for sets its mode later.
                    general = [index for index, option in enumerate(options)
                               if option[0] in ("card_scene", "emphasis_word", "icon_accent")]
                    options.insert(general[0] if general else len(options),
                                   ("preset", int(timing.get("card_ms", 2400) or 2400)))
                    break
        if turn:  # A chapter turn: the speaker layout, else the stage (grid_stage) before smaller words.
            options.sort(key=lambda option: option[0] not in ("chapter", "card_scene"))
        if chosen in OWN_FAMILIES:
            options.sort(key=lambda option: option[0] != chosen)
        elif not chosen and not turn and len(options) > 1:  # Variety: not the layout of the graphic before (X10).
            last = max(slots, key=lambda slot: slot.start_ms).move if slots else ""
            options.sort(key=lambda option: option[0] == last)
        for move, length in options:
            end = min(final_ms, start + length)
            if move == "bubble":
                shown = {"": " ".join(said.split()[:9])}
            elif move == "checklist":
                shown = {"": " | ".join(items[:5])}
            elif move == "photo":
                shown = {"": picture[1]}
            elif move == "preset":
                shown = {"": said[:120]}
            else:
                shown = {"": " ".join(words[:3])} if words else {}
            asset = (picked if move == "preset" else picture[0] if move == "photo"
                     else choices.assets.get(moment_id, "") if move == "icon_accent" or move not in OWN_FAMILIES
                     else "")
            placed = add(move, start, end, moment=moment_id, words=shown,
                         icon=choices.icons.get(moment_id, ""), reason=moment.why or f"key moment {moment_id}",
                         asset=asset)
            if not placed:  # Try the moment's end instead of its start.
                late = remap(moment.end_ms, removed, cold_ms)
                placed = add(move, late - length, late, moment=moment_id,
                             words=shown, icon=choices.icons.get(moment_id, ""),
                             reason=moment.why or f"key moment {moment_id}", asset=picked if move == "preset" else "")
            if placed:
                break
    if _uses(playbook, "lower_third") and choices.label and not any(slot.move == "lower_third" for slot in slots):
        length = int(timing.get("lower_third_ms", 3000) or 3000)
        people = [item for item in brief.moments if item.faces and item.id != choices.hook]
        if brief.talk_share >= 0.3:  # A talk: the speaker's label at the start (r5 A.3; BAYAN, 15 Nov).
            anchor = min(1000 + cold_ms, max(0, final_ms - length))
        else:
            anchor = remap(people[0].start_ms, removed, cold_ms) if people else min(final_ms // 3, 5000)
        if not add("lower_third", anchor, anchor + length, words=choices.label, reason="the people / the place"):
            for start in range(0, final_ms - length, 500):
                if add("lower_third", start, start + length, words=choices.label, reason="the people / the place"):
                    break
    quiet = int(budgets.get("max_quiet_ms", 0) or 0)
    bank = (playbook.get("phrases") or {}).get("pops") or {}
    pops = [word for pair in zip(bank.get("ur") or [], bank.get("en") or []) for word in pair]
    if planned:
        pass  # The designer chose every graphic: no fill for quiet stretches.
    elif quiet > 0 and _uses(playbook, "icon_accent") and not islamic and brief.talk_share >= 0.3:
        _talk_fills(brief, playbook, slots, add, removed, cold_ms, final_ms, quiet, budget, project)
    elif quiet > 0 and _uses(playbook, "icon_accent"):
        spare = itertools.cycle(DEFAULT_ICONS)
        length = int(timing.get("icon_ms", 2000) or 2000)
        changed = True
        while changed and len(slots) < budget:
            changed = False
            edges = sorted([(slot.start_ms, slot.end_ms) for slot in slots])
            starts = [0] + [end for _start, end in edges]
            ends = [start for start, _end in edges] + [final_ms]
            for low, high in zip(starts, ends):
                used = {slot.icon for slot in slots}
                icon = next((tag for tag in DEFAULT_ICONS if tag not in used), None) or next(spare)
                fills = [slot for slot in slots if slot.reason == "something moves in a quiet stretch"]
                turns = [move for move in ("icon_accent", "accent", "word_pop") if _uses(playbook, move)
                         and (move != "word_pop" or pops)] or ["icon_accent"]
                if high - low <= quiet:
                    continue
                first = len(fills) % len(turns)
                for move in turns[first:] + turns[:first]:  # The next in turn; another when it does not fit.
                    size = max(MIN_GRAPHIC_MS, int(timing.get("accent_ms", length) or length)) \
                        if move == "accent" else length
                    words = {"": pops[len(fills) // len(turns) % len(pops)]} if move == "word_pop" else {}
                    if add(move, (low + high - size) // 2, (low + high + size) // 2,
                           icon=icon if move == "icon_accent" else "", words=words,
                           reason="something moves in a quiet stretch"):
                        changed = True
                        break
                if changed:
                    break
    if closing is not None and len(slots) > budget:
        slots.remove(closing)
    # A planned edit never places the style's own emphasis moments (above), so it has nothing "kept clean" to say
    # (proof run 2, 2 Dec 2026: this note was in every planned edit and was false).
    left_out = [] if planned else [moment_id for moment_id in choices.emphasis
                                   if not any(slot.moment == moment_id for slot in slots)]
    if left_out:
        notes.append(f"Kept clean (no room in the budget or too close to another graphic): {', '.join(left_out)}.")
    return sorted(slots, key=lambda slot: slot.start_ms)


GENERIC_WORDS = {"the", "a", "an", "and", "but", "or", "so", "of", "to", "in", "on", "at", "for", "with", "is", "are",
                 "was", "were", "be", "been", "it", "its", "this", "that", "these", "those", "i", "you", "we", "they",
                 "he", "she", "my", "your", "our", "their", "me", "us", "them", "do", "did", "does", "have", "has",
                 "had", "not", "just", "very", "really", "think", "know", "going", "get", "got", "like", "thing",
                 "things", "lot", "kind", "sort", "also", "well", "then", "there", "here", "what", "when", "which",
                 "who", "how", "why", "can", "could", "would", "should", "will", "about", "all", "some", "any",
                 "take", "make", "made", "say", "said", "one", "way", "time", "yes", "okay", "um", "uh",
                 "means", "mean", "every", "many", "much", "still", "even", "each", "own", "other", "again",
                 "being", "into", "from", "than", "only", "more", "most", "out", "up", "if", "as", "by", "no",
                 "some", "across", "over", "under", "through", "after", "before", "around", "between", "during",
                 "without", "within", "nature", "would", "being", "doing", "seeing", "great", "deal"}


def _clean_word(word: str) -> str:
    return str(word).strip(" .,?!:;\"'()[]،؟")


def talk_words(moment) -> list[str]:
    """The words of a moment worth showing big: its numbers first, then its key words (not filler)."""
    numbers = [_clean_word(word) for word in (moment.text or "").split() if any(ch.isdigit() for ch in word)]
    words = [_clean_word(word) for word in (moment.keywords or [])]
    kept = [word for word in numbers + words if len(word) >= 3 or word.isdigit()]
    return [word for word in dict.fromkeys(kept) if word.lower() not in GENERIC_WORDS]


def headline(moment, most: int = 5) -> str:
    """The hook sentence's own words as a 2-5 word headline: the clause that holds its key word, cut to ``most``
    words around it, without the filler at its start ("and", "so", "I think")."""
    import re as _re
    clauses = [part.split() for part in _re.split(r"[,.;:!?،؟]", moment.text or "") if part.split()]
    if not clauses:
        return ""
    key = next(iter(talk_words(moment)), "").lower()

    def content(word) -> bool:
        plain = _clean_word(word).lower()
        return bool(plain) and plain not in GENERIC_WORDS and (len(plain) >= 4 or plain.isdigit())
    best, best_score = [], None
    for clause in clauses:
        for first in range(len(clause)):
            for size in range(2, most + 1):
                piece = clause[first:first + size]
                if len(piece) < size or not content(piece[0]) and _clean_word(piece[0]).lower() in GENERIC_WORDS \
                        or _clean_word(piece[-1]).lower() in GENERIC_WORDS:
                    continue
                words = [_clean_word(word).lower() for word in piece]
                score = (sum(content(word) for word in piece) - 0.3 * sum(not content(word) for word in piece),
                         key in words, -size)
                if best_score is None or score > best_score:
                    best, best_score = piece, score
    if not best and key:  # No clean piece: from the key word on, the filler at the end left off ("hold on").
        clause = next((part for part in clauses if key in [_clean_word(word).lower() for word in part]), [])
        at = next((index for index, word in enumerate(clause) if _clean_word(word).lower() == key), 0)
        best = clause[at:at + most]
        while len(best) > 2 and _clean_word(best[-1]).lower() in GENERIC_WORDS:
            best = best[:-1]
    return " ".join(_clean_word(word) for word in best if _clean_word(word))


def talk_choices(brief, playbook, choices, islamic: bool, designed: bool = False):
    """Graphics from THIS video (the live test of 16 Nov: "Patience", hearts and "Share it with your family" on an
    English engineering talk). On a talk that is not an Islamic video the phrase bank (Islamic words) is never
    used: the title is the hook sentence's own headline, and the bank's label and closing line are left out unless
    the model wrote its own. In a designed edit (``designed``) the bank's closing line is never used, an Islamic
    video's too: the editor plans the end, and the bank's words are not his (proof run 7, 4 Dec 2026: "Share it with
    your family" while he said "be sure to follow me"; the self-check and the review both had to remove it)."""
    import dataclasses
    phrases = playbook.get("phrases") or {}

    def banked(value, name) -> bool:
        bank = phrases.get(name) or {}
        return bool(value) and all(text in bank.values() for text in value.values())
    if designed and banked(choices.closing, "closing"):
        choices = dataclasses.replace(choices, closing={})
    if islamic or brief.talk_share < 0.3:
        return choices
    hook = brief.moment(choices.hook)
    title = choices.title
    # ``designed``: the edit design chose the title, and "" means it opens on his words alone (edit 1 of IMG_7188,
    # 17 Nov 2026: b1v03 has no headline, but the style made "LIFE AWAY WATCHING TUTORIALS" from the hook).
    if (not title or banked(title, "title")) and hook is not None and not (designed and not title):
        words = headline(hook)
        title = {"": words} if len(words.split()) >= 2 else {}
    words = {moment_id: (talk_words(brief.moment(moment_id))[:2] if brief.moment(moment_id) is not None
                                                                   and brief.moment(moment_id).text else picked)
             for moment_id, picked in choices.words.items()}
    words = {moment_id: picked for moment_id, picked in words.items() if picked}
    return dataclasses.replace(choices, title=title, words=words,
                               label={} if banked(choices.label, "label") else choices.label,
                               closing={} if banked(choices.closing, "closing") else choices.closing)


REPEAT_AFTER_MS = 10000   # A talk's word or icon shown again only this long after it was last on screen.


def talk_lines(project) -> list:
    """Every caption line of the timeline as a Moment (id "T<start>"): its key words (caption_emphasis) and the
    icon tags they suggest - what a quiet stretch may show of what is said there."""
    if project is None:
        return []
    import shorts_finder
    from edit_brief import Moment, icon_tags
    try:
        from caption_emphasis import pick_words
    except ImportError:
        pick_words = None
    lines = []
    for start, end, text in shorts_finder.timeline_cues(project):
        words = pick_words(text, count=3) if pick_words else []
        lines.append(Moment(f"T{int(start)}", int(start), int(end), 50, "", text, list(words),
                            icon_tags(list(words) + text.split())))
    return lines


def design_time(item, cues) -> int | None:
    """The timeline ms (before the cuts) of a design animation: the line that holds its words (the first words that
    match, punctuation and case left out), else its "m:ss"; None when neither is there."""
    import re as _re

    def plain(text):
        return " ".join(_re.sub(r"[^\w\s]", " ", str(text or "").casefold()).split())
    words = plain(item.get("words")).split()
    if words:
        for length in (min(6, len(words)), min(3, len(words))):
            probe = " ".join(words[:length])
            for start, _end, text in cues:
                if probe and probe in plain(text):
                    return int(start)
    found = _re.fullmatch(r"\s*(?:(\d+):)?(\d+(?:\.\d+)?)\s*", str(item.get("at") or ""))
    if found:
        return int((int(found.group(1) or 0) * 60 + float(found.group(2))) * 1000)
    return None


def design_zooms(project, design) -> list[int] | None:
    """The timeline ms (before the cuts) of the design's own punch-ins (design.zooms): where the first of its words
    is spoken in its line (design_time), else the line's start; None when the design named no zooms (Cutroom's own
    punch-ins then). The owner, 4 Dec 2026: the editor (Claude) decides, Vidu operates."""
    named = getattr(design, "zooms", None)
    if named is None:
        return None
    import shorts_finder
    from motion_templates import _spoken, spoken_words
    cues = shorts_finder.timeline_cues(project)
    heard = spoken_words(project)
    found = []
    for item in named:
        line = design_time(item, cues)
        if line is None:
            continue
        first = next((_spoken(word) for word in str(item.get("words") or "").split() if _spoken(word)), "")
        word = next((start for start, _end, text in heard
                     if first and _spoken(text) == first and line - 500 <= start <= line + 8000), None)
        found.append(int(word if word is not None else line))
    return sorted(set(found))


LINE_LATE_MS = 2500   # A planned animation whose line is taken may start up to this long after the line ends.


def said_at(named, line, words, removed) -> int | None:
    """When the design's ``named`` words are said in ``line`` ((start, end, text) before the cuts; ``words`` from
    spoken_words): the first kept word where its first words (up to 3) follow in order; None when they are not
    found there. Proof run 7 (4 Dec 2026): the 30-day grid came at the start of its long line, 2.6 s before he said
    "dedicate next 30 days", and the review spent a round moving it."""
    from motion_templates import _spoken
    wanted = [word for word in (_spoken(part) for part in str(named or "").split()) if word][:3]
    if not wanted:
        return None
    low, high = int(line[0]) - 500, max(int(line[1]), int(line[0]) + 1)
    kept = [(int(start), _spoken(text)) for start, _end, text, *_rest in words
            if low <= start < high and not any(cut_low <= start < cut_high for cut_low, cut_high in removed)]
    for size in range(len(wanted), 0, -1):
        if size == 1 < len(wanted) and len(wanted[0]) < 4:
            break  # A short first word alone ("the", "if") may be said anywhere in the line.
        for index in range(len(kept) - size + 1):
            if [text for _start, text in kept[index:index + size]] == wanted[:size]:
                return kept[index][0]
    return None


def clock(ms) -> str:
    """A time on the timeline as m:ss (the notes)."""
    seconds = max(0, int(round(int(ms) / 1000)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def words_begin(line, at: int, words, removed) -> int | None:
    """When the words of ``line`` ((start, end, text) before the cuts) begin on the kept timeline: its first word
    not cut out, else ``at`` moved past a cut pause; None when the whole line was cut. A caption line often starts
    in the pause before its words, and the fast pace cuts that pause (proof run 2, IMG_7188: three of the plan's
    animations were lost because their line's start was cut)."""
    low, high = int(line[0]), int(line[1])
    for start, _end, *_text in words:
        if low <= start < max(high, low + 1) and not any(cut_low <= start < cut_high for cut_low, cut_high in removed):
            return int(start)
    at = int(at)
    for cut_low, cut_high in removed:
        if cut_low <= at < cut_high:
            at = int(cut_high)
    return at if at < max(high, int(line[0]) + 1) else None


def story_spans(project, design, removed, cold_ms: int = 0) -> list[tuple[int, int]]:
    """[(start, end)] ms on the final timeline of the design story's beats (design.story["beats"], seconds before
    the cut), found as agent_runtime.story_beats finds them for the story: where their words are said after the
    cut, else their times moved through it. [] without a story or beats."""
    beats = (getattr(design, "story", None) or {}).get("beats") or []
    if not beats or project is None:
        return []
    import agent_runtime
    from motion_templates import spoken_words
    words = [(remap(start, removed, cold_ms) / 1000, remap(end, removed, cold_ms) / 1000, text)
             for start, end, text in spoken_words(project)
             if not any(low <= start < high for low, high in removed)]
    return [(int(round(beat.start * 1000)), int(round(beat.end * 1000)))
            for beat in agent_runtime.story_beats(beats, words, removed, cold_ms)]


def _design_slots(design, project, brief, playbook, removed, cold_ms, slots, add, islamic: bool, notes, *,
                  story=(), protected=(), final_ms: int = 0, budget: int = 0) -> None:
    """Each animation of the edit design (edit_design) as a slot at the line it names: the brain's own move for an
    emphasis word, an icon or a label; else the ready piece that shows that kind of moment (preset_registry, by the
    words said there) - never on a verse, a hadith or a dua, never twice the same piece when another fits.
    Its place: the first free start from when its words begin to LINE_LATE_MS after its line ends - never under a
    ``story`` beat ([(start, end)] on the final timeline; before 2 Dec 2026 the story dropped such a piece after
    compiling), never on a ``protected`` range. Left out only when no start is free, with a note saying why."""
    import preset_registry
    import shorts_finder
    from caption_translate import arabic_spans
    from motion_templates import spoken_words
    timing = playbook.get("timing") or {}
    gap = int((playbook.get("budgets") or {}).get("min_gap_ms", 0) or 0)
    cues = shorts_finder.timeline_cues(project)
    words = spoken_words(project)
    vertical = project.height > project.width
    energy = preset_registry.energy_for((playbook.get("budgets") or {}).get("graphics_per_min"))
    length = int(timing.get("card_ms", 2400) or 2400)
    left = []   # [(item, why it was left out)]
    for item in design.animations:
        at = design_time(item, cues)
        if at is None:
            left.append((item, "its words are not in the video's lines"))
            continue
        # Its line: the caption line at its time, else the next one within LINE_LATE_MS (a time in the pause before
        # a line: IMG_7188's 0:28 fell between a stray "The" and "real secret is just a high quality").
        line = next(((low, high, text) for low, high, text in cues if low <= at < high), None) or next(
            ((low, high, text) for low, high, text in cues if at <= low <= at + LINE_LATE_MS), (at, at + 1, ""))
        first = words_begin(line, at, words, removed)
        if first is None:
            left.append((item, "its line was cut out"))
            continue
        own = said_at(item.get("words"), line, words, removed)
        if own is not None and own >= first:
            first = own  # On its own words, not at the start of a long line.
        said = item.get("words") or line[2]
        if arabic_spans(said):
            left.append((item, "a verse, a hadith or a dua is said there"))
            continue
        start = remap(first, removed, cold_ms)
        latest = max(start, remap(line[1], removed, cold_ms)) + LINE_LATE_MS
        busy = [(slot.start_ms, slot.end_ms) for slot in slots] + list(story)
        # Its start is taken (the opening title, an earlier piece, a story beat): the first free start after it.
        starts = sorted({start, *(high + gap for _low, high in busy if start < high + gap <= latest),
                         *(high for _low, high in protected if start < high <= latest)})
        kind, why = item.get("kind", ""), f"the plan: {item.get('why') or item.get('kind')}"
        placed = roomy = False
        for begin in starts:
            # Shortened to the room before the next graphic when it does not fit whole (never under the minimum).
            following = min((low for low, _high in busy if low > begin), default=None)
            room = length if following is None else min(length, following - gap - begin)
            room = min(room, final_ms - begin) if final_ms else room
            if room < MIN_GRAPHIC_MS or _hits(begin, begin + room, protected) or any(
                    begin < high + gap and low < begin + room + gap for low, high in busy):
                continue
            roomy = True
            if item.get("made"):  # A new animation Claude made for this line (animation_maker).
                placed = not islamic and add("made", begin, begin + room, words={"": said[:120]}, reason=why,
                                             asset=item["made"], props=dict(item.get("props") or {}))
            else:
                placed = _design_one(kind, said, begin, room, why, timing, slots, add, energy, vertical, islamic,
                                     piece=item.get("piece", ""))
            if placed:
                break
        if placed:
            continue
        beat = next(((low, high) for low, high in story if low < latest and start < high), None)
        if roomy:
            reason = ("the graphics budget is used up" if budget and len(slots) >= budget
                      else "no new animation on an Islamic video" if item.get("made") and islamic
                      else "no ready piece shows its words")
        elif beat is not None:
            reason = f"the story beat {clock(beat[0])}-{clock(beat[1])} covers its line"
        else:
            reason = "other graphics or a protected part fill its line"
        left.append((item, reason))
    if left:
        notes.append(f"{len(left)} of the plan's {len(design.animations)} animation(s) had no place or ready piece: "
                     + "; ".join(f"{item.get('at')} {item.get('kind')}: {why}" for item, why in left[:6]) + ".")


BEAT_GAP_MS = {"heavy": 4000, "light": 7000}  # The beat map: a stretch this long with nothing new gets a piece.
BEAT_REASON = "the beat map: what is said there"
# A filler piece is never one shown less than this long before or after (a Short: never twice). Proof run 7 (4 Dec
# 2026): the design's clients rows at 8.8 s came back at 31.3 s as "People", and Claude's review removed it for
# repeating the piece used earlier.
BEAT_REPEAT_MS = 60000
SACRED_NEAR_MS = 5000   # In an Islamic video the beat map leaves the lines this close to a verse / hadith / dua.


def _beat_piece(text: str, at: int, slots, energy: str, aspect: str, islamic: bool, project=None):
    """The ready piece (preset_registry record, its ``matched`` set) that pictures ``text`` at ``at``: a content
    piece that stands alone (design_piece - never a generic pop, echo or icon), a fact piece only where the words
    say that fact, its shown words passing the text check (_shown_text_problem), never the same piece within
    BEAT_REPEAT_MS; None when none fits."""
    import preset_registry
    if preset_registry.sacred(text):
        return None
    pieces = [(slot.asset.partition("#")[0], slot.start_ms) for slot in slots if slot.move == "preset"]
    recent = {piece for piece, when in pieces if abs(when - at) < BEAT_REPEAT_MS}
    heard = preset_registry.kinds(text)
    for record in preset_registry.choose(text, energy=energy, aspect=aspect, islamic=islamic,
                                         used=[piece for piece, _when in pieces], count=12, have=("text",)):
        if not design_piece(record.id) or not getattr(record, "standalone", True) or record.id in recent \
                or echoes(record):
            continue
        if record.id in FACT_PIECES and not (record.matched in FACT_PIECES[record.id] and record.matched in heard):
            continue
        filled = preset_registry.fill(record, text)
        if filled is not None and not _shown_text_problem(filled["args"], project):
            return record
    return None


def _beat_map(design, project, playbook, removed, cold_ms, final_ms, slots, add, islamic: bool, notes, *,
              story=(), broll=(), protected=()) -> None:
    """The beat map (stage 3.7; the owner, 18 Nov 2026: "an animation should come every 2nd-3rd second"; 20 Nov:
    "a graphic only where the words call for it"): in a planned edit whose design graphics is "heavy" or "light",
    every stretch of the final timeline longer than BEAT_GAP_MS with no graphic, no ``story`` beat, no ``broll``
    insert and no ``protected`` part gets one ready piece for the words said in its middle (_beat_piece) - at most
    one a line, never on a verse, a hadith or a dua. A style with no quiet limit (calm: max_quiet_ms 0) gets none.
    A stretch where no piece fits stays plain (a punch-in carries it) and is counted in a note."""
    beat_gap = BEAT_GAP_MS.get(str(getattr(design, "graphics", "") or ""), 0)
    budgets = playbook.get("budgets") or {}
    if not beat_gap or not int(budgets.get("max_quiet_ms", 0) or 0):
        return
    import preset_registry
    import shorts_finder
    from motion_templates import spoken_words
    timing = playbook.get("timing") or {}
    gap = int(budgets.get("min_gap_ms", 0) or 0)
    length = int(timing.get("card_ms", 2400) or 2400)
    energy = preset_registry.energy_for(budgets.get("graphics_per_min"))
    aspect = "vertical" if project.height > project.width else "landscape"
    words = spoken_words(project)
    cues = shorts_finder.timeline_cues(project)
    # The lines the design heard as a verse, a hadith or a dua (design.sacred), as well as any Arabic quotation.
    heard = [design_time(item, cues) for item in getattr(design, "sacred", None) or ()]
    # In an Islamic video the lines just around a verse, a hadith or a dua stay plain too: there he often says the
    # verse again in his own words (IMG_7230: "ہر مشکل کے بعد آسانی ہے" after 94:5-6), and no piece may picture it.
    near = SACRED_NEAR_MS if islamic else 0
    lines = []
    for low, high, text in cues:
        first = words_begin((low, high, text), low, words, removed)
        if first is not None and not preset_registry.sacred(text) and not any(
                at is not None and low - near <= at < high + near for at in heard):
            lines.append((remap(first, removed, cold_ms), remap(high, removed, cold_ms), text))
    placed, plain, tried = 0, set(), set()
    while True:
        busy = _merge([(slot.start_ms, slot.end_ms) for slot in slots]
                      + [(int(low), int(high)) for low, high, *_rest in (*story, *broll, *protected)])
        edges = [(0, 0), *busy, (final_ms, final_ms)]
        stretch = next(((low, high) for (_a, low), (high, _b) in zip(edges, edges[1:])
                        if high - low > beat_gap and (low, high) not in tried), None)
        if stretch is None:
            break
        tried.add(stretch)
        low, high = stretch
        middle = (low + high) // 2
        near = sorted((line for line in lines if line[0] < high and low < line[1]
                       and not any(line[0] <= slot.start_ms < line[1] for slot in slots)),
                      key=lambda line: abs((line[0] + line[1]) // 2 - middle))
        for line_start, _line_end, text in near:
            begin = max(line_start, low + gap if low > 0 else low)
            room = min(length, high - (gap if high < final_ms else 0) - begin)
            if room < MIN_GRAPHIC_MS:
                continue
            record = _beat_piece(text, begin, slots, energy, aspect, islamic, project)
            if record is not None and add("preset", begin, begin + room, moment=f"T{line_start}",
                                          words={"": text[:120]}, reason=BEAT_REASON,
                                          asset=f"{record.id}#{record.matched}"):
                placed += 1
                break
        else:
            plain.add(stretch)
    if placed:
        notes.append(f"The beat map: {placed} more piece(s), each on the words said where nothing new was on screen "
                     f"for over {beat_gap / 1000:g} s.")
    if plain:
        notes.append(f"{len(plain)} stretch(es) over {beat_gap / 1000:g} s stay plain: no words there, or no ready "
                     "piece shows them (a punch-in carries them).")


# The b1v03 pieces that show a fact from the words, and the kinds of moment that give it (preset_registry.kinds):
# without one of them in the line the piece would show its defaults - "30 days" or "BUT" on any line (the owner's
# IMG_7188 review, 17 Nov 2026: a "BUT" over "without wasting his life watching tutorials").
FACT_PIECES = {"moment.value_ring": ("number", "percent", "days"), "moment.count_grid": ("number", "growth"),
               "moment.day_grid": ("days",), "moment.inverted_word": ("contrast",),
               "moment.notice_stack": ("messages", "question", "people"), "moment.link_rows": ("people", "list")}


GENERIC_PIECES = ("moment.word_captions", "overlay.text_pop", "overlay.echo_stack", "overlay.icon_glow",
                  "overlay.asset", "overlay.falling_assets", "overlay.object_sticker", "overlay.light_sweep")
# (decision 78: word pops, light sweeps and glowing icons were the generic pieces of his bad IMG_7188 edit)
SCRIPTURE_PIECES = ("overlay.hadith_card", "overlay.prayer_times")  # Verified text only, never a plan's words.


def design_piece(record_id: str) -> bool:
    """Whether a registry piece may picture a design's moment by itself: a b1v03 piece or an animated template
    with content, not a generic pop / echo / icon, never a card for a hadith or the prayer times."""
    return record_id.startswith(("moment.", "overlay.")) and record_id not in GENERIC_PIECES \
        and record_id not in SCRIPTURE_PIECES


def _design_one(kind, said, start, length, why, timing, slots, add, energy, vertical, islamic, piece="") -> bool:
    """One design animation at ``start``: True when it was placed. ``piece``: the b1v03 piece the design named
    (edit_design.pieces) - that piece and no other; otherwise the brain's own moves and the registry by kind."""
    import dataclasses
    import preset_registry
    if piece and word_echo(piece):
        piece = ""  # A piece of spoken words only: one that shows something else is chosen by the moment's kind.
    if piece:
        try:
            record = preset_registry.record(piece)
        except KeyError:
            return False
        if record.id.startswith("moment.") and preset_registry.sacred(said):
            return False  # Never on a verse, a hadith or a dua.
        heard = preset_registry.kinds(said)
        if record.id in FACT_PIECES:  # It shows a fact: only when the line says that kind of thing.
            matched = next((fit for fit in FACT_PIECES[record.id] if fit in heard), "")
            if not matched:
                return False
        else:
            matched = kind if kind in record.fits else (record.fits[0] if record.fits else "")
        if preset_registry.fill(dataclasses.replace(record, matched=matched), said) is None:
            return False
        return add("preset", start, start + length, words={"": said[:120]}, reason=why,
                   asset=f"{record.id}#{matched}")
    # No piece named: a b1v03 piece or one of Cutroom's own animated templates that fits the kind of moment (a
    # timer ring for a time, a serif key word, a number ring...) - never a generic word pop, echo or icon (the owner,
    # 17 Nov 2026: "useless"). 18 Nov 2026: with the b1v03 pieces alone 4 of 6 planned animations found no piece
    # ("too few animations").
    used = [slot.asset.partition("#")[0] for slot in slots if slot.move == "preset"]
    for record in preset_registry.choose(said, kind=kind if kind in preset_registry.KINDS else "", energy=energy,
                                         aspect="vertical" if vertical else "landscape", islamic=islamic, used=used,
                                         count=12, have=("text",)):
        if design_piece(record.id) and not echoes(record) and preset_registry.fill(record, said) is not None:
            return add("preset", start, start + length, words={"": said[:120]}, reason=why,
                       asset=f"{record.id}#{record.matched}")
    return False


def _talk_fills(brief, playbook, slots, add, removed, cold_ms, final_ms, quiet: int, budget: int,
                project=None) -> None:
    """A quiet stretch of a talk that is not an Islamic video gets something from what is said there: a number or
    a key word of that sentence big (word_pop), or an icon of its topic (the moment's icon tags). Nothing fitting:
    it stays quiet (the captions, a punch-in or a cut carry it) - never filler."""
    timing = playbook.get("timing") or {}
    length = int(timing.get("icon_ms", 2000) or 2000)
    shown: dict = {}   # A word or an icon shown, and when: it may come back after REPEAT_AFTER_MS.
    for slot in slots:
        for text in [*slot.words.values(), slot.icon]:
            if text:
                shown.setdefault(text.lower(), []).append(slot.start_ms)

    def fresh(text, at) -> bool:
        return all(abs(at - when) >= REPEAT_AFTER_MS for when in shown.get(text.lower(), []))
    # One graphic a sentence at most: a sentence with its own graphic already gets no fill (fewer, meaningful).
    spoken = []
    for moment in [*brief.moments, *talk_lines(project)]:
        start, end = remap(moment.start_ms, removed, cold_ms), remap(moment.end_ms, removed, cold_ms)
        if moment.text and end - start >= 0.6 * (moment.end_ms - moment.start_ms) \
                and not any(slot.moment == moment.id for slot in slots):
            spoken.append((start, end, moment))
    tried = set()
    changed = True
    while changed and len(slots) < budget:
        changed = False
        edges = sorted([(slot.start_ms, slot.end_ms) for slot in slots])
        for low, high in zip([0] + [end for _start, end in edges], [start for start, _end in edges] + [final_ms]):
            if high - low <= quiet or (low, high) in tried:
                continue
            tried.add((low, high))
            middle = (low + high) // 2
            near = sorted((item for item in spoken if item[0] < high and low < item[1]),
                          key=lambda item: abs((item[0] + item[1]) // 2 - middle))
            for start, end, moment in near:
                if any(slot.moment == moment.id for slot in slots):
                    continue  # One graphic a sentence.
                word = next((item for item in talk_words(moment) if fresh(item, middle)), "")
                icon = next((tag for tag in moment.icons if fresh(tag, middle)), "")
                for move, values in ((("word_pop", {"words": {"": word}}) if word and _uses(playbook, "word_pop")
                                      else ("", {})),
                                     (("icon_accent", {"icon": icon}) if icon else ("", {}))):
                    if not move:
                        continue
                    centre = min(max(middle, low + length // 2), high - length // 2)
                    if add(move, centre - length // 2, centre + length // 2, moment=moment.id,
                           reason="what is said there", **values):
                        shown.setdefault((word if move == "word_pop" else icon).lower(), []).append(centre)
                        changed = True
                        break
                if changed:
                    break
            if changed:
                break


def _check_words(slot: Slot, languages, project=None) -> dict:
    """The slot's words that may be shown ({language: words}); a talk's key words in their own script."""
    from polish_recipe import check_text
    kept = {}
    for code, text in slot.words.items():
        if not text:
            continue
        if code == "":
            from polish_recipe import _ARABIC_SCRIPT
            code = "ur" if _ARABIC_SCRIPT.search(text) else "en"
        if "|" in text:  # A checklist: each row is checked on its own; two good rows still make a list.
            rows = [row.strip() for row in text.split("|") if row.strip() and not check_text(row.strip(), code)]
            if len(rows) >= 2:
                kept[code] = " | ".join(rows)
            continue
        if not check_text(text, code):  # Dictionaries only: a Draft transcript's garbled words never pass.
            kept[code] = text
    order = [code for code in languages if code in kept] + [code for code in kept if code not in languages]
    return {code: kept[code] for code in order}


# ----------------------------------------------------------------------------- words behind the speaker (decision 67)
BEHIND = "title.behind_speaker"
BEHIND_MOVES = ("title", "emphasis_word", "word_pop", "card_scene")


def behind_rule(playbook) -> dict:
    """The playbook's words-behind-the-speaker rule (REFSTYLE / TEACH write "text_behind"): {"where": "title" or
    "key_moments", "per_minute", "min_gap_ms", "never_on_protected"}. Without one: once, on the title (decision
    67: calm and warm styles), at least 8 s apart."""
    rule = dict(playbook.get("text_behind") or {})
    where = rule.get("where") or (playbook.get("wishes") or {}).get("text_behind") or "title"
    return {"where": "key_moments" if where == "key_moments" else "title",
            "per_minute": float(rule.get("per_minute") or (3 if where == "key_moments" else 0)),
            "min_gap_ms": int(rule.get("min_gap_ms") or 8000)}


def _person_masked(project) -> bool:
    """Whether the speaker has a person mask (Isolate Subject) the words can go behind."""
    return any(getattr(clip, "subject_mask", None) for clip in getattr(project, "clips", ()))


def behind_slots(project, slots, playbook, final_ms: int, protected, masked: bool = False) -> list:
    """The slots whose words go behind the speaker (decision 67): the title only (a calm style), or key moments
    (the hook headline, a number, a key word) at most per_minute a minute, min_gap_ms apart, never on a protected
    range; none without a person mask or the command."""
    import command_layer
    if BEHIND not in command_layer.REGISTRY or not (masked or _person_masked(project)):
        return []  # ``masked``: the plan made the speaker's person mask itself (its steps carry the record).
    rule = behind_rule(playbook)
    if rule["where"] == "title":
        chosen = [slot for slot in slots if slot.move == "title"][:1]
    else:
        most = max(1, int(rule["per_minute"] * final_ms / 60000))
        chosen = []
        for slot in sorted(slots, key=lambda item: (item.move != "title", item.start_ms)):
            if slot.move not in BEHIND_MOVES or not slot.words or len(chosen) >= most:
                continue
            if any(abs(slot.start_ms - other.start_ms) < rule["min_gap_ms"] for other in chosen):
                continue
            chosen.append(slot)
    return [slot for slot in chosen if not _hits(slot.start_ms, slot.end_ms, protected)]


def _behind_step(slot, languages, project, look_name, record=None, store=None) -> Step | None:
    """title.behind_speaker for the slot's words; None when there are none or more than 4 (cut short they would be a
    fragment: the slot stays an ordinary title). ``record``: the plan's own person mask of the speaker. The words
    take the look's text colour that reads on the picture where they stand (_text_colour; proof run 7, 4 Dec 2026:
    a white "صبر" on a white wall above a white turban could not be read)."""
    words = _check_words(slot, languages, project)
    text = " ".join((next(iter(words.values()), "") if words else "").split())
    if not text or len(text.split()) > 4:
        return None
    import rules_engine
    # Long enough to read (the rule "Titles hold long enough to read": 1.5 s to notice it, plus its reading time).
    hold = 1500 + rules_engine.reading_ms(text, 17.0) + 100
    args = {"text": text, "start_ms": int(slot.start_ms),
            "duration_ms": max(500, hold, int(slot.end_ms - slot.start_ms))}
    if record:
        args["record"] = dict(record)
    if look_name:
        args["look"] = look_name
    colour = _text_colour(project, store, slot, behind_point(project), look_name)
    if colour:
        args["color"] = colour
    return Step(BEHIND, args, f"Big words \"{text}\" behind the speaker ({_seconds(slot.start_ms)}-"
                              f"{_seconds(slot.end_ms)} s; decision 67).", 0.75)


def behind_point(project) -> tuple[float, float]:
    """The middle of a title behind the speaker (shares of the frame): title_behind_words' block, high in the
    frame, one line of its usual size."""
    import title_behind_words as behind
    height = float(project.height)
    line = behind.DEFAULT_SIZE * min(float(project.width), height) * behind.LINE_SHARE
    return 0.5, round(behind.TOP_SHARE + line / 2 / height, 3)


def _behind_render(step, context):
    """A Remotion piece behind the speaker's head when the runtime made his person mask (context "behind"), as in
    the owner's approved b1v03 edit; any other step as it is."""
    import remotion_pieces
    y = (step.args.get("props") or {}).get("y")
    if step.cmd != "engine.render_layer" or not context.get("behind") or not isinstance(y, (int, float)) \
            or y >= remotion_pieces.HEAD_ZONE:
        return step  # A card under the captions stays in front of his chest (the approved b1v03 edit).
    return Step(step.cmd, {**step.args, "behind_speaker": True, "record": dict(context["behind"])}, step.reason,
                step.confidence)


def _graphic_steps(project, slots, faces, playbook, context, languages, notes) -> list[Step]:
    """Each slot as its command: a registered hook's, or Cutroom's own composition (polish_recipe's layouts)."""
    import polish_recipe
    steps = []
    protected = [(remap(start, context.get("removed", []), context.get("cold_ms", 0)),
                  remap(end, context.get("removed", []), context.get("cold_ms", 0)))
                 for start, end, *_r in getattr(context.get("brief"), "protected", [])]
    behind = {id(slot) for slot in behind_slots(project, slots, playbook, context.get("final_ms", 0), protected,
                                                 masked=bool(context.get("behind")))}
    builders = {"title": "title_band", "emphasis_word": "kinetic_words", "lower_third": "lower_third",
                "word_pop": "kinetic_words",
                "closing_line": "closing_line", "card_scene": "title_band"}
    for slot in slots:
        if id(slot) in behind:  # The words go behind the speaker instead (one step: title.behind_speaker).
            step = _behind_step(slot, languages, project, context.get("motion_look") or "",
                                context.get("behind") or None, context.get("store"))
            if step is not None:
                steps.append(step)
                continue
        hook = _HOOKS.get(slot.move)
        if hook is not None:
            made = hook(project, slot, context) or []
            steps.extend(made)
            if made:
                continue
        length = slot.end_ms - slot.start_ms
        heads = _places_taken(project, faces, context, slot.start_ms, slot.end_ms)
        if slot.move == "preset":
            step = _preset_step(project, slot, heads, languages, notes, context)
            if step is not None:
                steps.append(_behind_render(step, context))
            continue
        if slot.move == "made":
            import engines
            engine, composition = engines.split_engine("remotion", slot.asset)  # "hyperframes:vidu-made/Name"
            steps.append(_behind_render(Step(
                "engine.render_layer", {"engine": engine, "composition": composition, "props": dict(slot.props),
                                        "start_ms": slot.start_ms},
                f"A new animation made for this video: {slot.reason} ({_seconds(slot.start_ms)} s; "
                f"{engines.TITLES[engine]}).", 0.8), context))
            continue
        if slot.move not in OWN_FAMILIES:
            import command_layer
            spec = command_layer.REGISTRY.get(slot.move)
            if spec is not None and not slot.asset and any(param.name == "asset_id" for param in spec.params):
                found = asset_options([slot.icon or "star"], "icon")  # A move that shows an asset gets one.
                slot.asset = found[0] if found else ""
            args = prefill(spec, project, slot, faces=_shifted_faces(faces, context)) if spec is not None else None
            if args is None:
                notes.append(f"{slot.move} could not be filled for {slot.reason}; left out.")
                continue
            steps.append(Step(slot.move, args, f"{spec.title} for {slot.reason} ({_seconds(slot.start_ms)}-"
                                                 f"{_seconds(slot.end_ms)} s; the model's choice).", 0.75))
            continue
        if slot.move == "chapter":
            continue  # A speaker layout: made before the cuts (speaker_layout_steps).
        overlay = _overlay_step(project, slot, heads, languages, notes, context)
        if overlay is not None:
            steps.append(overlay)
            line = _underline_step(slot, overlay, playbook)
            if line is not None:
                steps.append(line)
            continue
        if slot.move == "accent":
            continue  # No ready accent on this PC: left out (said in _overlay_step's note).
        if slot.move == "icon_accent":
            child = polish_recipe._Child(project, length, f"Icon ({slot.icon or 'star'})")
            _icon(child, project, slot.icon or "star", heads, playbook)
            chosen = f"; the library's {slot.asset} waits for the overlay engine" if slot.asset else ""
            steps.append(Step("title.insert_motion", {"payload": child.payload(), "start_ms": slot.start_ms},
                              f"Glowing {slot.icon or 'star'} icon for {slot.reason} ({_seconds(slot.start_ms)}-"
                              f"{_seconds(slot.end_ms)} s{chosen}).", 0.8))
            continue
        layout = builders.get(slot.move)
        if layout is None:
            continue
        words = _check_words(slot, languages, project)
        if not words:
            notes.append(f"No words could be shown for the {slot.move.replace('_', ' ')} at "
                         f"{_seconds(slot.start_ms)} s (none passed the content check).")
            continue
        item = polish_recipe.Item(layout, words)
        child = polish_recipe._Child(project, length, polish_recipe.LAYOUT_TITLES[layout])
        polish_recipe.BUILDERS[layout](child, project, item, heads)
        steps.append(Step("title.insert_motion", {"payload": child.payload(), "start_ms": slot.start_ms},
                          f"{_MOVE_WORDS.get(slot.move, slot.move)} {polish_recipe._quoted(item)} for {slot.reason} "
                          f"({_seconds(slot.start_ms)}-{_seconds(slot.end_ms)} s).", 0.8))
    return steps


# ----------------------------------------------------------------------------- the fast motion overlays
# Icons, accents, key words and labels are graphic.insert_motion_overlay presets (motion_overlay.py: drawn by ThorVG
# and piped into the export: 14 of them added 13-32 s to the 21 s clip's export, where the same graphics as
# compositions took about 0.37 s a frame at 4K). The opening title and the closing line stay title.insert_motion
# cards (their layouts need the composition). An asset is used only when it is in this PC's asset cache (installed),
# so planning, checking and applying never download; prefetch_assets() fetches the few a plan may use beforehand.
OVERLAY = "graphic.insert_motion_overlay"

# Pieces whose whole picture is words he says (the owner on proof run 4, 2 Dec 2026: "a third caption comes at the
# very top" - serif_keyword, pill_label and message_bubble repeated the spoken words over the captions, 2-3 texts at
# once). The captions show his words; a piece must show something else (a picture, a number, a scene).
WORD_ECHO_PRESETS = ("serif_keyword", "pill_label", "message_bubble", "text_pop", "echo_stack", "text_sequence",
                     "word_wall")
WORD_ECHO_REASON = "it only shows words he says, and the captions already show them"
HEADLINE_SIZE, OPENING_MS = 0.1, 3500  # The hook's big headline in the first seconds is the video's title: it stays.


def word_echo(record_id: str) -> bool:
    """Whether a registry piece ("overlay.serif_keyword", or a bare preset name) only repeats the spoken words."""
    return str(record_id).partition("#")[0].rpartition(".")[2] in WORD_ECHO_PRESETS


def echoes(record) -> bool:
    """Whether a chosen registry piece only shows his words again: a word-echo piece (word_echo), or any piece
    chosen only for the line's key phrase (preset_registry "key_phrase" - a full-screen stage of his sentence; proof
    run 6, 4 Dec 2026: "where businesses and clients trust" on a grid stage over the captions that said it)."""
    return word_echo(record.id) or str(getattr(record, "matched", "") or "") == "key_phrase"


def has_captions(project) -> bool:
    """Whether the timeline shows captions (a Captions track with clips)."""
    tracks = {track.id for track in project.tracks if str(track.name).casefold().startswith("caption")}
    return any(clip.track_id in tracks for clip in project.clips)


def refuse_word_echoes(steps, captions: bool) -> list:
    """Each motion-overlay step of a WORD_ECHO_PRESETS piece gets its error (WORD_ECHO_REASON) when ``captions``
    show the words; returns the steps so refused."""
    refused = []
    for step in steps:
        args = step.args or {}
        opening = float(args.get("size") or 0) >= HEADLINE_SIZE and int(args.get("start_ms") or 0) < OPENING_MS
        if captions and step.cmd == OVERLAY and word_echo(str(args.get("preset") or "")) and not opening \
                and not step.error:
            step.error = f"Left out: {WORD_ECHO_REASON}."
            refused.append(step)
    return refused
OVERLAY_TEXT_MOVES = ("emphasis_word", "lower_third", "word_pop")
ACCENT_ASSETS = ("drift:sparkles-twinkle", "tabler:sparkles")   # Starter-pack accents (motion_assets.STARTER_PACK).


def _overlay_ready() -> bool:
    import command_layer
    return OVERLAY in command_layer.REGISTRY


def installed_assets() -> set:
    """The ids of the motion assets in this PC's cache (motion_assets.data_dir()); empty when none is set."""
    try:
        import motion_assets
        folder = motion_assets.data_dir()
        if folder is None:
            return set()
        return set(motion_assets.MotionAssets(folder).installed())
    except Exception:  # noqa: BLE001 - no cache: no asset overlays
        return set()


def ready_asset(words, category: str = "icon", installed=None) -> str:
    """The best asset for the words that is installed here ("" when none is)."""
    installed = installed_assets() if installed is None else installed
    if not installed:
        return ""
    for asset in asset_options(words, category, limit=12):
        if asset in installed:
            return asset
    return ""


def wanted_assets(brief, families) -> list[str]:
    """The assets a plan for this brief may use (the best icon for each moment's tags and the default icons, the
    accents): prefetch_assets fetches them before the plan is compiled."""
    if "icons" not in families:
        return []
    tags = list(dict.fromkeys([tag for item in brief.moments for tag in item.icons[:1]] + list(DEFAULT_ICONS)))
    found = [next(iter(asset_options([tag], "icon", limit=1)), "") for tag in tags]
    return [asset for asset in dict.fromkeys([*found, *ACCENT_ASSETS]) if asset]


def _overlay_point(project, heads, width_share: float, height_share: float, layout: str) -> tuple[float, float]:
    """The middle (shares of the frame) of a block placed off the heads and inside the safe area."""
    import polish_recipe
    width, height = width_share * project.width, height_share * project.height
    best = None
    for side in ("right", "left", ""):
        x, y, covered = polish_recipe._place(project, width, height, layout, heads, side=side)
        if best is None or covered < best[2] - 1e-6:
            best = (x, y, covered)
        if covered <= 0:
            break
    x, y, _covered = best
    return (round(min(1.0, max(0.0, (x + width / 2) / project.width)), 4),
            round(min(1.0, max(0.0, (y + height / 2) / project.height)), 4))


_NOT_SHOWN = {"preset", "look", "mode", "moment", "asset_id", "clip_id", "track_id", "template_id", "source_id",
              "icon", "style", "kind", "align", "position", "color", "colour", "font"}


def _shown_text_problem(args, project=None) -> str:
    """Why a piece of on-screen text in a preset's arguments may not be shown ("" when all of it may)."""
    from polish_recipe import _ARABIC_SCRIPT, check_text

    def texts(value, key=""):
        if key in _NOT_SHOWN:
            return
        if isinstance(value, str):
            if any(ch.isalpha() for ch in value):
                yield value
        elif isinstance(value, dict):
            for inner, item in value.items():
                yield from texts(item, inner)
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from texts(item, key)
    for text in texts(args):
        problem = check_text(text, "ur" if _ARABIC_SCRIPT.search(text) else "en", project=project)
        if problem:
            return f"'{text[:40]}' {problem}"
    return ""


def _preset_step(project, slot, heads, languages, notes, context=None) -> Step | None:
    """A registry preset (preset_registry, chosen by meaning in _place_slots) filled from the moment's own words."""
    import dataclasses
    import preset_registry
    ident, _sep, matched = str(slot.asset or "").partition("#")
    try:
        record = dataclasses.replace(preset_registry.record(ident), matched=matched)
    except KeyError:
        return None
    # Filled from the moment's whole sentence (the registry takes the number, the list items, the name... out of it);
    # then every piece of text that will be ON SCREEN passes the same check as any shown words (polish_recipe).
    said = (slot.words or {}).get("", "") or next(iter((slot.words or {}).values()), "")
    filled = preset_registry.fill(record, said) if said else None
    if filled is None:
        notes.append(f"The {record.name} at {_seconds(slot.start_ms)} s could not be filled; left out.")
        return None
    problem = _shown_text_problem(filled["args"], project)
    if problem:
        notes.append(f"The {record.name} at {_seconds(slot.start_ms)} s was left out: {problem}.")
        return None
    args = dict(filled["args"], start_ms=int(slot.start_ms), duration_ms=int(slot.end_ms - slot.start_ms))
    look = (context or {}).get("motion_look") or ""
    if "full" not in record.places and "point" not in record.places:
        block = (0.7, 0.16)
        if record.command == OVERLAY and not args.get("size"):
            fitted = card_size(project, str(args.get("preset") or ""))
            if fitted:  # A chart card or a ring is as big as the block it is placed in (PIECE_SHAPES).
                args["size"], block = fitted
        x, y = _overlay_point(project, heads, block[0], block[1], "kinetic_words")
        x, y = _off_the_captions(project, record.command == OVERLAY, x, y, (context or {}).get("caption_box"))
        if record.command == OVERLAY and len(str(args.get("text") or "")) > CENTRED_TEXT_CHARS:
            x = 0.5  # A phrase is fitted to most of the width: centred, so no end runs off the frame (IMG_7188).
        if record.command == OVERLAY:
            args.update(x=x, y=y)
        else:
            args["params"] = {**args.get("params", {}), "x": x, "y": y}
    if look and record.command == OVERLAY:
        args["look"] = look
    if record.command == OVERLAY and args.get("text") and "x" in args and "y" in args \
            and not on_own_card(str(args.get("preset") or "")):
        # The look's text colour that reads best on the picture behind it, as for the brain's own words (the
        # owner's IMG_7188 review: white words on a light turban could not be read). Never on a piece with its own
        # card: its "color" is the accent drawn ON the card (on_own_card).
        colour = _text_colour(project, (context or {}).get("store"), slot, (args["x"], args["y"]), look)
        if colour:
            args["color"] = colour
    step = Step(record.command, args, f"{record.name.replace('_', ' ').capitalize()} for {slot.reason} "
                                      f"({_seconds(slot.start_ms)}-{_seconds(slot.end_ms)} s; preset registry).", 0.8)
    import remotion_pieces
    # The owner's b1v03 piece in Remotion when it is installed, in the colours of the edit's motion look.
    return remotion_pieces.step_for(step, look=(context or {}).get("motion_look") or "") or step


CENTRED_TEXT_CHARS = 12  # A text piece longer than this is centred across the frame.
# Pieces drawn on a card of their own (glass, a bubble, a stage, a banner): their "color" is the accent ON that card
# (the chart's line, the chip, the bar), not words on the picture. Proof runs 6 and 7 (4 Dec 2026): the picture's
# "ink" colour (#0c0c0e) made a line chart's line and chip black on its dark card - "an empty dark box".
OWN_CARD_PRESETS = ("quote_card", "stat_card", "compare_bars", "bar_chart", "line_chart", "rating_stars", "price_tag",
                    "specs_card", "quiz_card", "pros_cons", "news_banner", "follow_card", "hadith_card",
                    "prayer_times", "lower_third", "info_card", "photo_card", "message_bubble", "grid_stage",
                    "device_frame", "name_tag_sticker")


# A piece's default width (share of the short side) and its height for its width: anim_library's line_chart
# (0.86, ch = 0.7 cw) and bar_chart (0.86, 0.78), motion_presets' number_ring (0.42, a circle). At their own size
# they were bigger than the block they were placed in - 929 x 650 px, a 454 px ring - and covered his face
# (proof runs 6 and 7, 4 Dec 2026).
PIECE_SHAPES = {"line_chart": (0.86, 0.7), "bar_chart": (0.86, 0.78), "number_ring": (0.42, 1.0)}


def card_size(project, preset: str):
    """(size, (width share, height share)) of a piece of PIECE_SHAPES fitted to a block CARD_PIECE_H of a tall
    frame high (twice that in a wide one; the overlay's ``size`` is a share of the short side); None for other
    pieces."""
    shape = PIECE_SHAPES.get(str(preset).rpartition(".")[2])
    if not shape:
        return None
    default, aspect = shape
    width, height = float(project.width), float(project.height)
    unit = min(width, height)
    high = CARD_PIECE_H if height > width else 2 * CARD_PIECE_H  # A wide frame has room beside the speaker.
    card_w = min(default * unit, high * height / aspect, 0.94 * width)
    return round(card_w / unit, 3), (round(card_w / width, 4), round(card_w * aspect / height, 4))


def on_own_card(preset: str) -> bool:
    """Whether a motion overlay preset draws on a card of its own (OWN_CARD_PRESETS)."""
    return str(preset).rpartition(".")[2] in OWN_CARD_PRESETS
# What a piece really draws, as shares of the frame (measured on the IMG_7188 review frames, 17 Nov 2026): moving
# words up to 0.9 W x 0.2 H; a card (calendar, tutorial card, rows) about 0.65 W x 0.2 H.
TEXT_PIECE_H, CARD_PIECE_H = 0.2, 0.2


def _off_the_captions(project, text: bool, x: float, y: float, caption_box) -> tuple[float, float]:
    """A piece's centre (shares) moved off the captions' box when it would cover it - as a pro places them (the
    owner's IMG_7188 review, 17 Nov 2026: three pieces sat on the caption): moving words go up into the band above
    the head (the title band), a card goes just under the captions (above a Short's bottom buttons)."""
    if not caption_box:
        return x, y
    height = float(project.height)
    _left, top, _width, tall = (float(value) for value in caption_box)
    size = (TEXT_PIECE_H if text else CARD_PIECE_H) * height
    centre = y * height
    if centre + size / 2 <= top or centre - size / 2 >= top + tall:
        return x, y  # Clear of the captions already.
    safe = safe_area("", float(project.width), height)
    vertical = project.height > project.width
    lowest = (1.0 - max(0.22 if vertical else 0.06, safe.get("bottom", 0.0) + 0.02)) * height
    if text or top + tall + size > lowest:
        new = max(safe.get("top", 0.06), 0.06) * height + size / 2
    else:
        new = top + tall + 0.012 * height + size / 2
    return x, round(min(1.0, max(0.0, new / height)), 4)


def _overlay_step(project, slot, heads, languages, notes, context=None) -> Step | None:
    """The slot as a motion overlay (None: it stays a composition - a card, or no ready asset). Words are cards
    unless the playbook's look asks for "text_overlays"."""
    presets = ((context or {}).get("playbook") or {}).get("overlay_presets") or {}
    text_moves = (*OVERLAY_TEXT_MOVES, *presets)
    if not _overlay_ready() or slot.move not in ("icon_accent", "accent", *text_moves):
        return None
    look = ((context or {}).get("playbook") or {}).get("look") or {}
    if slot.move in text_moves and not look.get("text_overlays"):
        return None
    length = int(slot.end_ms - slot.start_ms)
    args = {"start_ms": int(slot.start_ms), "duration_ms": length}
    if slot.move == "icon_accent":
        asset = slot.asset if slot.asset and slot.asset in installed_assets() else ready_asset([slot.icon or "star"])
        if not asset:
            return None
        x, y = _overlay_point(project, heads, 0.24, 0.14, "title_band")
        args.update(preset="icon_glow", asset_id=asset, x=x, y=y)
        reason = f"Glowing {slot.icon or 'star'} icon ({asset}) for {slot.reason}"
    elif slot.move == "accent":
        installed = installed_assets()
        asset = next((item for item in ACCENT_ASSETS if item in installed), "") or ready_asset(
            ["sparkle"], "accent", installed)
        if not asset:
            notes.append(f"No ready accent on this PC for {_seconds(slot.start_ms)} s; left out.")
            return None
        x, y = _overlay_point(project, heads, 0.3, 0.16, "kinetic_words")
        args.update(preset="asset", asset_id=asset, x=x, y=y)
        reason = f"Accent ({asset}) for {slot.reason}"
    else:
        words = _check_words(slot, languages, project)
        if not words:
            return None
        text = next(iter(words.values()))
        preset = (((context or {}).get("playbook") or {}).get("overlay_presets") or {}).get(slot.move, "text_pop")
        x, y = _overlay_point(project, heads, 0.7, 0.1, "kinetic_words")
        args.update(preset="text_pop", text=text[:120], x=x, y=y)
        if preset == "pill_label":
            args.update(preset="pill_label", mode="accent")
        elif preset == "grid_stage":  # A designed stage over the whole frame (the voice goes on).
            args.update(preset="grid_stage", mode="grid")
            args.pop("x")
            args.pop("y")
        elif preset == "info_card":
            args.update(preset="info_card", title=text[:60], items=text.split()[:4], mode="rows")
        elif preset == "photo_card":  # The thing named: the Media Bin's picture on a card.
            if not slot.asset:
                return None
            x, y = _overlay_point(project, heads, 0.62 * min(project.width, project.height) / project.width, 0.36,
                                  "kinetic_words")
            args.update(preset="photo_card", image=slot.asset, mode="card", x=x, y=y)
        elif preset == "headline":  # The hook headline: 2-5 words, big and high (the training batch's README).
            x, y = _overlay_point(project, heads, 0.9, 0.14, "title_band")
            args.update(preset="text_pop", text=text[:60], x=0.5, y=min(y, 0.2), size=0.12)
        elif preset in ("checklist", "bubble"):  # A spoken list ticked row by row; a question as a message bubble.
            rows = [item.strip()[:48] for item in text.split("|") if item.strip()][:5]
            card = min(0.94, 0.8 * min(project.width, project.height) / project.width)
            tall = 0.06 + 0.045 * len(rows) if preset == "checklist" else 0.12
            x, y = _overlay_point(project, heads, card, tall, "kinetic_words")
            if preset == "checklist":
                args.update(preset="info_card", mode="checklist", title="", items=rows, x=x, y=y)
                args.pop("text", None)
            else:
                args.update(preset="message_bubble", mode="question", x=x, y=y)
        colour = _text_colour(project, (context or {}).get("store"), slot, (x, y), (context or {}).get("motion_look"))
        if colour:
            args["color"] = colour
        reason = f"{_MOVE_WORDS.get(slot.move, 'Words')} \"{text}\" pop for {slot.reason}"
    look = (context or {}).get("motion_look") or ""
    if look:
        args["look"] = look  # The cards' look: one palette and one glow colour for every graphic of the edit.
    return Step(OVERLAY, args, f"{reason} ({_seconds(slot.start_ms)}-{_seconds(slot.end_ms)} s).", 0.8)


def _underline_step(slot, overlay, playbook) -> Step | None:
    """A hand-drawn line under the one key word of a key moment (drawn_underline under its text_pop)."""
    args = overlay.args
    text = str(args.get("text") or "")
    if not _uses(playbook, "underline") or slot.move != "emphasis_word" or args.get("preset") != "text_pop" \
            or len(text.split()) != 1 or float(args.get("y", -1)) < 0 or slot.end_ms - slot.start_ms < 900:
        return None
    line = {"preset": "drawn_underline", "start_ms": int(slot.start_ms) + 300,
            "duration_ms": int(slot.end_ms - slot.start_ms) - 300, "text": text, "x": args["x"],
            "y": round(min(0.95, float(args["y"]) + 0.05), 4), "mode": "line"}
    if args.get("look"):
        line["look"] = args["look"]
    return Step(OVERLAY, line, f"A line drawn under \"{text}\" ({_seconds(slot.start_ms)} s).", 0.75)


FACE_WEIGHT = 3  # A face counts this many times a busy cell of the Video Map when a place is chosen.


def _caption_box(captions) -> tuple | None:
    """The box the captions of this plan take (their template's text box), None without captions."""
    for step in captions or ():
        if step.cmd == "captions.insert_template":
            graphic = (step.args.get("payload") or {}).get("graphic") or {}
            try:
                return (float(graphic["x"]), float(graphic["y"]), float(graphic["width"]), float(graphic["height"]))
            except (KeyError, TypeError, ValueError):
                return None
    return None


# Mean change (0-255 grey) in the hands' area between two samples 0.5 s apart from which he gestures. Measured
# every 2 s of IMG_7230 / 7232 / 7233 (360 px samples): 2.5-5.4 while he holds still (a hand-held phone), 7-21 while
# his hands move (IMG_7232 8-26 s and 48-52 s, IMG_7230 at 16 s).
GESTURE_DIFF = 6.0
GESTURE_STEP_MS = 500  # As the Video Map's samples (edit_brief.SAMPLE_STEP_MS).


def still_hands(project, store, shifted_faces, times, context=None) -> set:
    """The (final timeline) sampled times where the picture in the hands' area (rules_engine.hands_box) does not
    move: he holds his hands still, so a card may sit there. Measured on the Video Map's cached 360 px samples;
    without them nothing is known to be still (he is taken to gesture)."""
    if store is None or not callable(getattr(store, "frames", None)):
        return set()
    removed, cold_ms = _removed_of(context)
    return {at for at in times if (shifted_faces or {}).get(at)
            and hands_moving(project, store, unmap(at, removed, cold_ms), shifted_faces[at]) is False}


def hands_moving(project, store, at_ms: int, faces) -> bool | None:
    """Whether the hands' areas under ``faces`` (canvas boxes) change between the two Video Map samples around
    ``at_ms`` (the timeline of ``project``; GESTURE_STEP_MS apart): True while he gestures, False while he holds
    still, None when it cannot be seen (no picture, no sample)."""
    import rules_engine
    pair = _sample_pair(project, store, at_ms)
    if pair is None:
        return None
    before, after = pair
    rows, columns = before.shape
    seen = False
    for box in faces or ():
        x, y, w, h = rules_engine.hands_box(box)
        left, top = max(0, int(x / project.width * columns)), max(0, int(y / project.height * rows))
        right = min(columns, int((x + w) / project.width * columns))
        bottom = min(rows, int((y + h) / project.height * rows))
        if right - left < 4 or bottom - top < 4:
            continue
        seen = True
        change = abs(before[top:bottom, left:right].astype(float) - after[top:bottom, left:right].astype(float))
        if float(change.mean()) >= GESTURE_DIFF:
            return True
    return False if seen else None


def _removed_of(context) -> tuple:
    return (list((context or {}).get("removed") or []), int((context or {}).get("cold_ms") or 0))


def _sample_pair(project, store, at_ms: int):
    """The grey Video Map samples (360 px) just before and just after ``at_ms`` of the picture shown then (the
    timeline of ``project``), or None."""
    clip = _picture_at(project, at_ms)
    if clip is None or store is None or not callable(getattr(store, "frames", None)):
        return None
    try:
        import cv2
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        first = int((clip.in_ms + (at_ms - clip.start_ms) * speed) // GESTURE_STEP_MS * GESTURE_STEP_MS)
        paths = store.frames(project.source(clip.source_id).path, [first, first + GESTURE_STEP_MS])
        pictures = [cv2.imread(str(path), cv2.IMREAD_GRAYSCALE) for path in paths]
    except Exception:  # noqa: BLE001 - no sample: not known to be still
        return None
    if len(pictures) != 2 or any(picture is None for picture in pictures) or pictures[0].shape != pictures[1].shape:
        return None
    return pictures[0], pictures[1]


def _hands_taken(project, shifted_faces, context, start: int, end: int) -> list:
    """The hands' areas a card keeps off during [start, end): one under every face seen then (or within
    FACE_REACH_MS), except at the times he holds his hands still (still_hands)."""
    import rules_engine
    times = [at for at in (shifted_faces or {}) if start - FACE_REACH_MS <= at < end + FACE_REACH_MS]
    if not times:
        return []
    still = still_hands(project, context.get("store"), shifted_faces, times, context)
    return [rules_engine.hands_box(box) for at in times if at not in still for box in shifted_faces[at]]


def _places_taken(project, faces, context, start: int, end: int) -> list:
    """The boxes a graphic must stay off during [start, end) on the final timeline: every face seen in that time
    (or within FACE_REACH_MS: a face that moves under a graphic is avoided wherever it goes; weighted
    FACE_WEIGHT) and the Video Map's busy cells of the shots shown then (its free areas: faces grown for the body,
    burned-in text, busy edges - over the whole shot)."""
    shifted = _shifted_faces(faces, context)
    heads = _near_heads(shifted, start, end) * FACE_WEIGHT
    heads = heads + _hands_taken(project, shifted, context, start, end) * FACE_WEIGHT
    if context.get("caption_box"):  # The captions' place: a title never covers them (EVAL, 15 Nov).
        heads = heads + [context["caption_box"]] * FACE_WEIGHT
    brief = context.get("brief")
    busy = list(getattr(brief, "busy", None) or [])
    if not busy:
        return heads
    removed, cold_ms, since = context.get("removed", []), context.get("cold_ms", 0), context.get("cold_from")
    width, height = float(project.width), float(project.height)
    cells = set()
    for low, high, taken in busy:
        spans = [(remap(low, removed, cold_ms), remap(high, removed, cold_ms))]
        if cold_ms and since is not None and low < since + cold_ms and since < high:
            spans.append((0, cold_ms))  # The cold open shows the hook's shot first.
        if any(first < end and start < last for first, last in spans):
            cells.update(taken)
    return heads + [((cell % 3) * width / 3, (cell // 3) * height / 3, width / 3, height / 3) for cell in cells]


def _text_colour(project, store, slot, point, look_name) -> str:
    """The look's text colour that reads best on the picture behind the words (the sample the Video Map filed at
    the slot's middle; WCAG contrast, motion_look.contrast): the paper white on a dark place, the navy or ink on a
    light one. "" without a look or a picture (the preset's own colour)."""
    try:
        import motion_look
        look = motion_look.look(look_name or motion_look.DEFAULT_LOOK)
    except Exception:  # noqa: BLE001 - the preset's own colour
        return ""
    choices = [look.palette[name] for name in ("paper", "cream", "navy", "ink") if name in look.palette]
    behind = _behind(project, store, (slot.start_ms + slot.end_ms) // 2, point)
    if not choices or not behind:
        return ""
    return max(choices, key=lambda colour: motion_look.contrast(colour, behind))


def _behind(project, store, at_ms: int, point) -> str:
    """The mean colour (#RRGGBB) of the picture around ``point`` (shares) at a timeline time, from the cached 360 px
    sample; "" when it cannot be read."""
    if store is None or not callable(getattr(store, "frames", None)):
        return ""
    clip = _picture_at(project, at_ms)
    if clip is None:
        return ""
    try:
        import cv2
        speed = abs(float(getattr(clip, "speed", 1.0) or 1.0))
        source_ms = int(round((clip.in_ms + (at_ms - clip.start_ms) * speed) / 500) * 500)
        path = store.frames(project.source(clip.source_id).path, [source_ms])[0]
        picture = cv2.imread(str(path))
        if picture is None:
            return ""
        rows, columns = picture.shape[:2]
        x, y = int(point[0] * columns), int(point[1] * rows)
        part = picture[max(0, y - rows // 16):y + rows // 16, max(0, x - columns // 4):x + columns // 4]
        blue, green, red = (int(value) for value in part.reshape(-1, 3).mean(axis=0))
        return f"#{red:02x}{green:02x}{blue:02x}"
    except Exception:  # noqa: BLE001 - no picture: the preset's own colour
        return ""


def _sweep_step(slot) -> Step | None:
    """A light sweep across a card (the opening title, the closing line; r5 C.7), as a motion overlay."""
    if slot is None or not _overlay_ready():
        return None
    start = int(slot.start_ms) + 300
    length = max(600, min(1100, int(slot.end_ms) - start - 300))
    return Step(OVERLAY, {"preset": "light_sweep", "start_ms": start, "duration_ms": length},
                f"A light sweep across the {slot.move.replace('_', ' ')} ({_seconds(start)}-"
                f"{_seconds(start + length)} s).", 0.8)


_MOVE_WORDS = {"word_pop": "Word", "title": "Title", "emphasis_word": "Key words", "lower_third": "Label",
               "closing_line": "Closing line",
               "card_scene": "Card"}


def _shifted_faces(faces, context) -> dict:
    """The faces map moved onto the final timeline (after the cuts and the cold open); the cold open at the start
    shows the hook, so the hook's faces are there too."""
    removed, cold_ms = context.get("removed", []), context.get("cold_ms", 0)
    if not faces or (not removed and not cold_ms):
        return faces or {}
    found = {remap(at, removed, cold_ms): boxes for at, boxes in faces.items()}
    since = context.get("cold_from")
    if cold_ms and since is not None:
        for at, boxes in faces.items():
            if since - FACE_REACH_MS <= at < since + cold_ms + FACE_REACH_MS:
                found.setdefault(max(0, min(cold_ms - 1, at - since)), []).extend(boxes)
    return found


def _near_heads(faces, start: int, end: int) -> list:
    """The head boxes seen during a slot or within FACE_REACH_MS of it (the face map is sampled about once a
    second; a title must not cover a face seen just before or after)."""
    import polish_recipe
    return polish_recipe._heads(faces, start - FACE_REACH_MS, end + FACE_REACH_MS)


# ----------------------------------------------------------------------------- the icon (Cutroom's own)
def _icon_points(tag: str) -> list:
    """The icon's outline as closed path nodes in its own box (0-1)."""
    def straight(points):
        return [[round(x, 4), round(y, 4)] * 3 for x, y in points]
    if tag in ("heart", "hands"):
        points = []
        for index in range(24):
            t = 2 * math.pi * index / 24
            x = 16 * math.sin(t) ** 3
            y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
            points.append((0.5 + x / 34, 0.47 - y / 34))
        return straight(points)
    if tag == "home":
        return straight([(0.5, 0.08), (0.92, 0.46), (0.8, 0.46), (0.8, 0.9), (0.58, 0.9), (0.58, 0.64),
                         (0.42, 0.64), (0.42, 0.9), (0.2, 0.9), (0.2, 0.46), (0.08, 0.46)])
    if tag == "moon":
        outer = [(0.5 + 0.45 * math.cos(a), 0.5 + 0.45 * math.sin(a))
                 for a in [math.radians(60 + 240 * i / 16) for i in range(17)]]
        inner = [(0.66 + 0.36 * math.cos(a), 0.5 + 0.36 * math.sin(a))
                 for a in [math.radians(250 - 140 * i / 12) for i in range(13)]]
        return straight(outer + inner)
    if tag == "book":
        return straight([(0.08, 0.2), (0.46, 0.14), (0.5, 0.2), (0.54, 0.14), (0.92, 0.2), (0.92, 0.84),
                         (0.54, 0.78), (0.5, 0.84), (0.46, 0.78), (0.08, 0.84)])
    if tag in ("sun", "light"):
        count, inner = 12, 0.62
    elif tag in ("sparkle", "clock", "leaf"):
        count, inner = 4, 0.3
    else:
        count, inner = 5, 0.42
    nodes = []
    for index in range(count * 2):
        angle = -math.pi / 2 + index * math.pi / count
        reach = 0.5 if index % 2 == 0 else 0.5 * inner
        nodes.append((0.5 + reach * math.cos(angle), 0.5 + reach * math.sin(angle)))
    return straight(nodes)


def _icon(child, project, tag: str, heads, playbook) -> None:
    """A glowing line-art style icon: a soft halo that breathes, a dark disc, the gold icon popping in with a
    spring and a glow, a gold underline drawing on; beside the faces (polish_recipe's places), one gentle pulse."""
    import polish_recipe
    unit = float(min(project.width, project.height))
    size = 0.16 * unit
    accent, deep = polish_recipe._p("rule"), polish_recipe._p("rule_deep")
    box_w, box_h = size * 1.5, size * 1.5
    best = None
    for side in ("right", "left", ""):
        # The top zone first: a head bent down (no face found) is usually in the middle of the frame.
        x, y, covered = polish_recipe._place(project, box_w, box_h, "title_band", heads, side=side)
        if best is None or covered < best[2] - 1e-6:
            best = (x, y, covered)
        if covered <= 0:
            break
    x, y, _covered = best
    cx, cy = x + box_w / 2, y + box_h / 2
    halo = child.layer({"kind": "ellipse", "text": "", "x": round(cx - size * 0.75, 1), "y": round(cy - size * 0.75, 1),
                        "width": round(size * 1.5, 1), "height": round(size * 1.5, 1), "color": accent},
                       "Halo", 0, anchor=(cx, cy), opacity=0.28)
    child.pop(halo, 0, low=0.3, stiffness=200, damping=15)
    child.key(halo, "opacity", 0, 0.0)
    child.key(halo, "opacity", 220, 0.28)
    disc = child.layer({"kind": "ellipse", "text": "", "x": round(cx - size * 0.55, 1), "y": round(cy - size * 0.55, 1),
                        "width": round(size * 1.1, 1), "height": round(size * 1.1, 1),
                        "color": polish_recipe._p("band")},
                       "Disc", 60, anchor=(cx, cy), opacity=polish_recipe._p("band_opacity"))
    child.pop(disc, 0, low=0.2, stiffness=240, damping=15)
    icon_size = size * 0.62
    icon = child.layer({"kind": "path", "text": "", "x": round(cx - icon_size / 2, 1),
                        "y": round(cy - icon_size / 2, 1), "width": round(icon_size, 1),
                        "height": round(icon_size, 1), "color": accent, "gradient_color": deep,
                        "gradient_angle": 90.0, "path_points": _icon_points(tag), "path_closed": True},
                       f"Icon {tag}", 160, anchor=(cx, cy))
    child.pop(icon, 0, stiffness=300, damping=11)
    glow = child.run("effect.add", clip_id=icon[0], kind="glow")
    child.run("effect.update", clip_id=icon[0], effect_id=glow,
              params={"threshold": 0.2, "radius": 14.0, "intensity": 0.8})
    thickness = max(4.0, 0.006 * unit)
    line = child.layer(polish_recipe._rect((cx - size * 0.45, cy + size * 0.68, size * 0.9, thickness),
                                           polish_recipe._p("label_bar"), ""), "Underline", 420)
    child.draw(line, 0, 450, "from_centre")
    if child.length > 1600:
        child.pulse([icon, halo], 1100)
    child.leave([halo, disc, icon, line])


def _sparkle_step(project, brief, choices, playbook, removed, cold_ms, final_ms, slots=()) -> Step | None:
    """Light sparkles over the payoff (the best moment in the last half), for a warm style only - in a stretch no
    other graphic holds (never two fighting at once: live test of 15 Nov, sparkles under a label)."""
    import polish_recipe
    if not _uses(playbook, "sparkles") or (playbook.get("look") or {}).get("sparkles") != "payoff":
        return None
    late = [item for item in brief.moments if item.start_ms >= brief.duration_ms // 2
            and not _hits(item.start_ms, item.end_ms, brief.protected)]
    if not late:
        return None
    length = int((playbook.get("timing") or {}).get("sparkles_ms", 3000) or 3000)
    start = remap(late[0].start_ms, removed, cold_ms)
    taken = sorted((slot.start_ms, slot.end_ms) for slot in slots)
    gaps = [(low, high) for low, high in zip([0] + [end for _s, end in taken], [s for s, _e in taken] + [final_ms])
            if high - low >= 1000 and low >= final_ms // 2]
    if taken and gaps:  # The free stretch nearest the payoff.
        low, high = min(gaps, key=lambda gap: abs(gap[0] - start))
        start, length = low, min(length, high - low)
    elif taken and any(low < start + length and start < high for low, high in taken):
        return None
    end = min(final_ms, start + length)
    if end - start < 1000:
        return None
    installed = installed_assets()
    accent = next((item for item in ACCENT_ASSETS if item in installed), "")
    if accent and _overlay_ready():  # The fast overlay instead of a particle composition.
        return Step(OVERLAY, {"preset": "asset", "asset_id": accent, "start_ms": int(start),
                              "duration_ms": int(end - start)},
                    f"Light sparkles on the payoff ({late[0].id}, {accent}, {_seconds(start)}-{_seconds(end)} s).",
                    0.7)
    child = polish_recipe._particles(project, end - start)
    return Step("title.insert_motion", {"payload": child.payload(), "start_ms": int(start)},
                f"Light sparkles on the payoff ({late[0].id}, {_seconds(start)}-{_seconds(end)} s).", 0.7)


def _seconds(ms) -> str:
    return f"{int(ms) / 1000:.1f}"


TEXT_SIZES = {"small": 0.8, "medium": 1.0, "large": 1.25}
CAPTION_SIZES = {"small": 0.8, "medium": 1.0, "large": 1.2}
# A caption's top as a share of the height ("lower": the default; "chest": the training batch's captions).
CAPTION_PLACES = {"upper": 0.2, "middle": 0.45, "chest": 0.56}


def text_place(playbook) -> dict:
    """Where a taught style puts its words (its playbook's placement: text_zone top / middle / bottom, text_side
    left / centre / right, text_size small / medium / large; "auto" or absent: the layouts' own) for polish_recipe's
    TEXT_PLACE."""
    placement = playbook.get("placement") or {}
    found = {}
    if placement.get("text_zone") in ("top", "middle", "bottom"):
        found["zone"] = placement["text_zone"]
    if placement.get("text_side") in ("left", "centre", "right"):
        found["side"] = placement["text_side"]
    if placement.get("text_size") in TEXT_SIZES:
        found["scale"] = TEXT_SIZES[placement["text_size"]]
    return found


# The brief's platform -> brain_knowledge's platforms whose safe areas apply (the strictest side of each wins).
SAFE_PLATFORMS = {"shorts": ("youtube_shorts", "instagram_reels", "tiktok"), "youtube_long": ("youtube_long",)}


def safe_area(platform: str, width, height) -> dict:
    """{"top", "bottom", "left", "right"}: the shares of the frame the platform's buttons and titles cover
    (brain_knowledge.platforms' safe_area_px at their size); {} when unknown or the shape does not match."""
    try:
        import brain_knowledge
        known = brain_knowledge.platforms()
    except Exception:  # noqa: BLE001 - the layouts' own margins only
        return {}
    vertical = float(height) > float(width)
    found: dict = {}
    for key in SAFE_PLATFORMS.get(platform, ()):
        item = known.get(key) or {}
        size, margins = item.get("size") or [0, 0], item.get("safe_area_px") or {}
        if len(size) != 2 or not size[0] or not size[1] or (size[1] > size[0]) != vertical:
            continue
        for side, across in (("top", size[1]), ("bottom", size[1]), ("left", size[0]), ("right", size[0])):
            found[side] = max(found.get(side, 0.0), float(margins.get(side, 0)) / float(across))
    return found


LAYOUT = "layout.speaker"


def unmap(at_ms: int, removed, cold_ms: int = 0) -> int:
    """The original timeline time of a time on the final timeline (remap's other way)."""
    at = int(at_ms) - cold_ms
    for start, end in sorted(removed):
        if at >= start:
            at += end - start
    return at


def _framed_then(clip, start: int, end: int, framing, margin: int = 600) -> bool:
    """Whether a framing step (a punch-in, a slow push-in) moves ``clip`` near [start, end) (timeline ms)."""
    offset = int(getattr(clip, "effect_offset_ms", 0) or 0)
    low, high = offset + start - clip.start_ms - margin, offset + end - clip.start_ms + margin
    for step in framing:
        if step.args.get("clip_id") != clip.id:
            continue
        keys = (step.args.get("keyframes") or {}).get("scale") or []
        if any(key.get("interpolation") == "linear" for key in keys):  # A push-in over the whole clip.
            return True
        if any(low <= int(key.get("time_ms", 0)) <= high for key in keys):
            return True
    return False


def _framing_marks(project, framing, removed, cold_ms) -> set:
    """The final-timeline times where a framing step (a key moment's punch-in) changes a clip's scale."""
    clips = {clip.id: clip for clip in project.clips}
    marks = set()
    for step in framing:
        clip = clips.get(step.args.get("clip_id"))
        if clip is None:
            continue
        offset = int(getattr(clip, "effect_offset_ms", 0) or 0)
        for key in (step.args.get("keyframes") or {}).get("scale") or []:
            at = clip.start_ms + int(key.get("time_ms", 0) or 0) - offset
            if clip.start_ms < at < clip.end_ms:
                marks.add(remap(at, removed, cold_ms))
    return marks


# Calm framing (the owner on proof run 4, 2 Dec 2026: "very awkward zoom in zoom out" - IMG_7188 jumped between 100 %
# and 120 % about every second, in the middle of words, to keep the picture from standing still).
ZOOM_HOLD_MS = 3000       # A zoom (in or back out) holds at least this long ...
MOST_PUNCH_TO = 1.12      # ... goes in this far at most ...
WORD_GAP_REACH_MS = 700   # ... and changes only in a pause between two words this near the planned time (or at a cut).
WORD_GAP_MS = 0           # Any place between two words will do (whisper's words often touch); never inside one.


def word_gaps(project, removed=(), cold_ms: int = 0) -> list[int]:
    """The final-timeline times a zoom may change at: between two kept words (the middle of the pause, or where
    they touch), and each cut's place (a jump cut hides a change). [] when the clips have no words."""
    kept = [(remap(start, removed, cold_ms), remap(end, removed, cold_ms)) for start, end in _timeline_words(project)
            if not any(low <= start < high for low, high in removed)]
    if not kept:
        return []
    gaps = {(end + start) // 2 for (_s, end), (start, _e) in zip(kept, kept[1:]) if start - end >= WORD_GAP_MS}
    gaps |= {remap(start, removed, cold_ms) for start, _end in removed}
    return sorted(gaps)


def _at_gap(at: int, gaps, low: int, high: int) -> int | None:
    """The pause between words nearest ``at`` (within WORD_GAP_REACH_MS) inside (low, high); ``at`` itself when the
    video has no words to go by; None when no pause is near."""
    if not gaps:
        return at
    near = [gap for gap in gaps if low < gap < high and abs(gap - at) <= WORD_GAP_REACH_MS]
    return min(near, key=lambda gap: abs(gap - at)) if near else None


def _quiet_punches(project, brief, playbook, slots, removed, cold_ms, final_ms, framing, faces, filled,
                   left: int) -> list[Step]:
    """A stretch longer than the playbook's max_quiet_ms with no graphic (nothing meaningful to show there - 16 Nov:
    never filler) gets a punch-in instead, at most ``left`` of them: never across a cut, over a protected range, in
    the cold open or near the clip's own framing. Calm framing (2 Dec 2026): every zoom holds ZOOM_HOLD_MS, goes in
    at most MOST_PUNCH_TO and changes only in a pause between words."""
    look = playbook.get("look") or {}
    quiet = int(playbook["budgets"].get("max_quiet_ms", 0) or 0)
    punch_to = min(MOST_PUNCH_TO, float(look.get("punch_to", 1.0) or 1.0))
    length = int((playbook.get("timing") or {}).get("punch_ms", 0) or 0)
    if quiet <= 0 or left <= 0 or punch_to <= 1.0 or length <= 0 or not _uses(playbook, "punch_in"):
        return []
    hold = max(quiet, ZOOM_HOLD_MS)
    gaps = word_gaps(project, removed, cold_ms)
    steps: list[Step] = []
    edges = sorted((slot.start_ms, slot.end_ms) for slot in slots)
    cuts = sorted({remap(start, removed, cold_ms) for start, _end in removed} | ({cold_ms} if cold_ms else set())
                  | _framing_marks(project, framing, removed, cold_ms))
    # A cut is a change too (a jump cut), and so is a key moment's own punch-in: the stretches between graphics,
    # split at both (the rule-book edit of 18 Nov 2026: one punch-in inside 27.9-38.1 s left it all still).
    stretches = []
    for low, high in zip([0] + [end for _start, end in edges], [start for start, _end in edges] + [final_ms]):
        points = [low] + [at for at in cuts if low < at < high] + [high]
        stretches += list(zip(points, points[1:]))
    used = 0
    for low, high in sorted(stretches, key=lambda item: item[0] - item[1]):  # The longest first.
        low = max(low, cold_ms)
        if high - low < 2 * hold or used >= left:
            continue
        # In and out through the stretch (punch-ins alternate so the frame never creeps; 18 Nov: one punch in the
        # middle left a 6.2 s stretch still), each zoom held ``hold`` and changed in a pause between words - the
        # study's "never still over 1.5 s" switched every second, mid-word, and looked awkward (2 Dec 2026).
        parts = (high - low) // hold
        planned = [low + (high - low) * index // parts for index in range(1, parts)]
        points = []
        for at in planned:
            moved = _at_gap(at, gaps, max(low, points[-1] if points else low) + hold * 3 // 4, high - hold * 3 // 4)
            if moved is not None:
                points.append(moved)
        points = points[:2 * (left - used)]  # An in / out pair is one punch-in of the budget.
        if not points:
            continue
        first, last = unmap(low, removed, cold_ms), unmap(high - 1, removed, cold_ms) + 1
        clip = _picture_at(project, first)
        if (last - first != high - low or _hits(first, last, brief.protected) or clip is None or last > clip.end_ms
                or (_owner_framed(clip, project) and clip.id not in filled)
                or _framed_then(clip, first + 1, last - 1, framing + steps, 0)):
            continue
        offset = int(getattr(clip, "effect_offset_ms", 0) or 0) - clip.start_ms
        keys = [{"time_ms": offset + first, "value": 1.0, "interpolation": "hold"}]
        for index, at in enumerate(points):
            keys.append({"time_ms": offset + unmap(at, removed, cold_ms),
                         "value": punch_to if index % 2 == 0 else 1.0, "interpolation": "hold"})
        if len(points) % 2:  # Back out when the stretch ends (a graphic or a cut takes over there).
            keys.append({"time_ms": offset + last - 1, "value": 1.0, "interpolation": "hold"})
        used += (len(points) + 1) // 2
        centre = _face_centre(project, faces, first, last)
        params = {"anchor_x": centre[0], "anchor_y": centre[1]} if centre else {}
        steps.append(Step("effect.apply_preset", {"clip_id": clip.id, "kind": "transform", "params": params,
                                                  "keyframes": {"scale": keys}},
                          f"Punches in and out from {_seconds(low)} s to {_seconds(high)} s: nothing new to show "
                          f"there, so the picture keeps moving ({playbook['title']}).", 0.8))
    return steps


def speaker_layout_steps(project, slots, removed, cold_ms, faces, framing, look_name, notes) -> list[Step]:
    """Each chapter-turn slot as layout.speaker (the speaker makes room for the next point's words), at its
    ORIGINAL time: it is made before the cuts, which then move it with the speaker (timeline.extract_many takes
    the same time out of every track). Left out over a cut, a clip edge or the clip's own punch-in / push-in."""
    import command_layer
    steps = []
    for slot in [item for item in slots if item.move == "chapter"]:
        text = " ".join(next(iter(slot.words.values()), "").split()[:4]) if slot.words else ""
        start, end = unmap(slot.start_ms, removed, cold_ms), unmap(slot.end_ms - 1, removed, cold_ms) + 1
        clip = _picture_at(project, start)
        reason = ""
        if LAYOUT not in command_layer.REGISTRY or cold_ms:
            reason = "no speaker layout here"
        elif not text or end - start != slot.end_ms - slot.start_ms:
            reason = "a cut falls inside it"
        elif clip is None or end > clip.end_ms or getattr(project.track(clip.track_id), "kind", "") != "Video":
            reason = "it is not inside one speaker clip"
        elif _framed_then(clip, start, end, framing):
            reason = "the clip has its own punch-in or push-in then"
        if reason:
            notes.append(f"No speaker layout at {_seconds(slot.start_ms)} s: {reason}.")
            slot.move = "card_scene"  # The stage instead (grid_stage in a style with words as overlays).
            continue
        landscape = project.width > project.height
        layout = "speaker_side" if landscape else ("speaker_circle", "speaker_bottom")[len(steps) % 2]
        args = {"clip_id": clip.id, "layout": layout, "start_ms": int(start), "duration_ms": int(end - start),
                "text": text}
        centre = _face_centre(project, faces, start, end)
        if centre:
            args.update(face_x=centre[0], face_y=centre[1])
        if look_name:
            args["look"] = look_name
        steps.append(Step(LAYOUT, args, f"The speaker makes room for the next point \"{text}\" "
                                        f"({_seconds(slot.start_ms)}-{_seconds(slot.end_ms)} s; a chapter turn).",
                          0.75))
    return steps


def compile_plan(project, brief, playbook, choices: Choices, *, faces=None, languages=("ur", "en"), store=None,
                 cancel=None, islamic: bool = False, families=None, handle_ms: int = HANDLE_MS, goal: str = "",
                 instruction=None, repeats: bool = True, cuts: bool = True, fill=(), design=None,
                 caption_cps: float = 0.0, skip=(), stock=()) -> Compiled:
    """The moves of ``playbook`` with ``choices`` as Cutroom commands (see the module's docstring), with notes in
    plain words for what was left out and why. ``handle_ms``: the cut rule's handle beside a word; ``goal``: a
    Short ("daily_short") keeps only its passage. ``fill``: the clip.reframe steps (fill_frame) already applied to
    ``project`` - they go first, and the clips they framed still get punch-ins. ``caption_cps``: the active caption
    reading-speed rule's limit (0: MAX_CAPTION_CPS). ``skip``: cut ranges the rules refused (_structure).
    ``stock``: the free stock B-roll stock_broll.fetch found for the design's moments (_stock_steps)."""
    notes: list[str] = []
    lead, project, faces = _prepared(project, faces, notes)  # The frame size and the re-timed words go first.
    fill = list(fill)
    filled = {step.args.get("clip_id") for step in fill}
    languages = list(languages) or ["ur", "en"]
    if families is None:
        families = families_for(playbook, instruction)
    playbook = steer(playbook, families)
    playbook, pace_note = paced(playbook, instruction if instruction is not None else brief.instruction)
    if pace_note:
        notes.append(pace_note)
    # Order of passes: framing and captions on the clips as they are (a cut keeps them with their pictures and
    # words), then the structure, then the graphics on the final timing - so no step names a clip a cut removed.
    zooms = design_zooms(project, design) if design is not None else None
    framing, punches = _framing_steps(project, brief, playbook, choices, faces, notes, filled, zooms=zooms)
    if zooms is not None:
        notes.append(f"{punches} punch-in(s) where the editor's plan put them ({len(zooms)} named).")
    framing = fill + framing
    # Caption lines: about 32 characters on a vertical frame, 42 on a landscape one (research r5 K2), so a line
    # never wraps down into the platform's buttons (VALIDATE: a caption at 51 s did).
    structure, removed, cold, groups = _structure(project, brief, playbook, choices, store, cancel, notes,
                                                  handle=handle_ms, goal=goal, instruction=instruction,
                                                  repeats=repeats, cuts=cuts, skip=skip)
    cold_ms = (cold[2] - cold[1]) if cold else 0
    captions = _captions_steps(project, brief, families, notes,
                               max_chars=32 if project.height > project.width else 42, removed=removed,
                               cold_ms=cold_ms, look=playbook.get("captions") if isinstance(
                                   playbook.get("captions"), dict) else None,
                               accent=(playbook.get("defaults") or {}).get("caption_accent", True) is not False,
                               faces=faces, cold_from=cold[3] if cold else None, max_cps=caption_cps)
    captions = _styled_captions(captions, playbook, design, instruction, notes)
    final_ms = int(brief.duration_ms) - sum(end - start for start, end in removed) + cold_ms
    target, low, high = length_target(brief, instruction, goal)
    if target and not low <= final_ms <= high:
        notes.append(f"The edit is {final_ms / 1000:.1f} s; the length asked for is {low / 1000:.0f}-"
                     f"{high / 1000:.0f} s (no whole passage of that length was found).")
    choices = talk_choices(brief, playbook, choices, islamic, designed=design is not None)
    # The story's beats and the stock B-roll are known now: the graphics keep off the beats (the story would drop
    # them), and the beat map counts both as something new on screen.
    story = story_spans(project, design, removed, cold_ms)
    broll = [(at, at + STOCK_MS) for _item, at in stock_places(stock, removed, cold_ms, brief.protected, final_ms)]
    slots = _place_slots(brief, playbook, choices, removed, cold_ms, final_ms, notes, project, islamic, design,
                         story=story, broll=broll)
    look_name = str(getattr(design, "motion_look", "") or (playbook.get("look") or {}).get("motion_look") or "")
    layouts = speaker_layout_steps(project, slots, removed, cold_ms, faces, framing, look_name, notes)
    quiet = [] if zooms is not None else _quiet_punches(  # The editor's zooms are the only zooms.
        project, brief, playbook, slots, removed, cold_ms, final_ms, framing, faces, filled,
        punch_budget(playbook, final_ms))  # Their own budget: they stand in for a graphic.
    framing, punches = framing + quiet, punches + len(quiet)
    context = {"brief": brief, "playbook": playbook, "choices": choices, "removed": removed, "cold_ms": cold_ms,
               "languages": languages, "faces": faces, "final_ms": final_ms, "motion_look": look_name,
               "cold_from": cold[3] if cold else None, "store": store,
               "caption_box": _caption_box(captions), "behind": dict(getattr(design, "behind", None) or {})}
    import polish_recipe
    safe_token = polish_recipe.SAFE.set(safe_area(brief.platform, project.width, project.height))
    place_token = polish_recipe.TEXT_PLACE.set(text_place(playbook))
    token = None
    if look_name:  # The graphics in the playbook's motion look (motion_look.polish_palette), else polish's gold.
        try:
            import motion_look
            token = polish_recipe._PALETTE.set({**polish_recipe.PALETTE, **motion_look.polish_palette(look_name)})
        except (ImportError, KeyError, ValueError) as error:
            notes.append(f"The look '{look_name}' could not be used ({error}); the gold look was used.")
    try:
        graphics = _graphic_steps(project, slots, faces, playbook, context, languages, notes)
        echoes = refuse_word_echoes(graphics, bool(captions) or has_captions(project))
        if echoes:
            graphics = [step for step in graphics if step not in echoes]
            notes.append(f"{len(echoes)} text piece(s) left out: {WORD_ECHO_REASON}.")
        _captions_above_cards(project, captions, graphics, faces, context)
        sparkle = _sparkle_step(project, brief, choices, playbook, removed, cold_ms, final_ms, slots)
    finally:
        if token is not None:
            polish_recipe._PALETTE.reset(token)
        polish_recipe.SAFE.reset(safe_token)
        polish_recipe.TEXT_PLACE.reset(place_token)
    # The crafts (craft_steps, fix prompt Phase 4.4): colour and voice cleaning on the original clips (first, like
    # the framing); transitions, sound accents and a nasheed / music bed on the final timing (last, guarded).
    import craft_steps
    crafted = craft_steps.crafts(project, brief, playbook, slots, removed, islamic=islamic, cold_ms=cold_ms,
                                 final_ms=final_ms, steps=framing + layouts + structure, graphics=graphics,
                                 look=look_name)
    notes += crafted.notes
    offset = len(framing) + len(layouts) + len(crafted.first)
    groups = [[offset + index for index in group] for group in groups]
    captions = captions + _stock_steps(project, stock, removed, cold_ms, brief.protected, final_ms, notes)
    steps = framing + layouts + crafted.first + structure + captions + graphics
    if sparkle is not None:
        steps.append(sparkle)
    for move in ("light_sweep", "broll"):
        if not _uses(playbook, move):
            continue
        hook = _HOOKS.get(move)
        if hook is not None:
            for slot in [item for item in slots if item.move in ("title", "card_scene")][:1]:
                steps.extend(hook(project, Slot(move, slot.start_ms, slot.end_ms, slot.moment), context) or [])
        elif move == "light_sweep":
            presets = playbook.get("overlay_presets") or {}
            for card in [item for item in slots if item.move in ("title", "closing_line")
                         and item.move not in presets][:2]:  # Over a card; a big headline stays clear.
                sweep = _sweep_step(card)
                if sweep is not None:
                    steps.append(sweep)
    if punches:
        notes.append(f"{punches} punch-in(s) on key moments.")
    first_graphic = offset + len(structure) + len(captions)
    protected = [(remap(start, removed, cold_ms), remap(end, removed, cold_ms)) for start, end, *_r in brief.protected]
    kept = steps[:first_graphic] + _guard(steps[first_graphic:], protected, notes) + crafted.last
    groups = [[len(lead) + index for index in group] for group in groups]
    return Compiled(lead + kept, notes, slots, removed, cold, final_ms, groups)


# ----------------------------------------------------------------------------- before the plan: frame and words
SOCIAL_FRAME = (1080, 1920)   # Every vertical social video is made in this frame (his basics, point 9).
SOCIAL_ASPECT_SLACK = 0.02    # A vertical sequence this near 9:16 is a social video's frame.


def _social_frame(project) -> tuple[int, int] | None:
    """The frame a vertical social video is made in when its sequence is smaller (SOCIAL_FRAME), else None."""
    width, height = int(project.width), int(project.height)
    target_w, target_h = SOCIAL_FRAME
    if height <= width or (width, height) == SOCIAL_FRAME or width > target_w or height > target_h:
        return None
    if abs(width / height - target_w / target_h) > SOCIAL_ASPECT_SLACK * target_w / target_h:
        return None
    return SOCIAL_FRAME


def _prepared(project, faces, notes) -> tuple[list[Step], object, dict]:
    """(the steps that go before the plan, the project the plan is made for, the faces on its frame): a smaller
    vertical sequence becomes 1080x1920 (scaled up, said in the notes), and each talk whose second word pass is
    known (speech_cleanup.TAKES) gets its words re-timed by it (speech_cleanup.retime_words) - so the cuts, the cut
    rule and the captions read the words where they are said, a saying whisper dropped included."""
    import speech_cleanup
    lead: list[Step] = []
    frame = _social_frame(project)
    retimed = {}
    for source in getattr(project, "sources", ()):
        heard = speech_cleanup.known_takes(source.path) if source.transcript_words else None
        if heard is None:
            continue
        words = speech_cleanup.retime_words(source.transcript_words, heard.words)
        if words != [list(item)[:3] for item in source.transcript_words]:
            retimed[source.id] = words
    if frame is None and not retimed:
        return lead, project, faces
    from project import clone_data
    view = clone_data(project)
    if frame is not None:
        old_w, old_h = int(project.width), int(project.height)
        lead.append(Step("sequence.settings", {"width": frame[0], "height": frame[1], "fps": project.fps},
                         f"Make the frame {frame[0]}x{frame[1]}, the size Shorts, Reels and TikTok show best.", 0.9))
        view.width, view.height = frame
        scale_x, scale_y = frame[0] / old_w, frame[1] / old_h
        notes.append(f"The video was {old_w}x{old_h}; it is made {frame[0]}x{frame[1]} for Shorts. The picture is "
                     f"scaled up {scale_x:.2g} times, so it is a little softer than a {frame[1]} recording.")
        faces = {at: [(box[0] * scale_x, box[1] * scale_y, box[2] * scale_x, box[3] * scale_y)
                      for box in boxes] for at, boxes in (faces or {}).items()} if faces else faces
    for source_id, words in retimed.items():
        source = view.source(source_id)
        source.transcript_words = words
        lead.append(Step("media.attach_transcript", {"source_id": source_id, "cues": [list(cue) for cue in
                                                                                      source.transcript],
                                                     "words": words},
                         f"Fit the words of {source.name} to a second word pass that hears each take on its own "
                         "(a sentence said again keeps both sayings).", 0.9))
    if retimed:
        notes.append(f"The words of {len(retimed)} talk(s) were fitted to a second word pass that hears each take "
                     "on its own.")
    return lead, view, faces


def _span(step) -> tuple[int, int] | None:
    """(start, end) on the timeline of a step that places something there, None when it does not say."""
    args = step.args or {}
    start = next((args[name] for name in _SLOT_TIME if isinstance(args.get(name), (int, float))), None)
    if start is None:
        return None
    length = args.get("duration_ms")
    if not isinstance(length, (int, float)):
        payload = args.get("payload") if isinstance(args.get("payload"), dict) else {}
        clips = (payload.get("project") or {}).get("clips") or []
        length = max((int(clip.get("start_ms", 0)) + int(clip.get("duration_ms", 0)) for clip in clips), default=0)
    return int(start), int(start) + int(length or 1)


def _guard(steps, protected, notes) -> list:
    """The hard rule, last: no graphic, icon, asset, overlay or registered move over a protected range (recitation,
    Arabic quotations) on the final timeline - whatever placed it."""
    kept = []
    for step in steps:
        span = _span(step)
        if span is not None and _hits(*span, protected):
            notes.append(f"Left out over a protected part (recitation): {step.reason or step.cmd}")
            continue
        kept.append(step)
    return kept


__all__ = ["Choices", "Compiled", "DEFAULT_ICONS", "ICON_TAGS", "MOVES", "PlaybookError", "SYSTEM", "Slot",
           "ask_choices", "choice_request", "choice_schema", "compile_plan", "default_choices", "graphics_budget",
           "load_playbook", "playbooks", "punch_budget", "read_choices", "register_move", "remap"]
