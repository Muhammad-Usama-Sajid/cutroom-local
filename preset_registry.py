"""The preset registry (fix prompt Phase 4.1, "the quality gap"): every ready motion preset Cutroom can place, as one
record the edit brain can read, and ``choose`` - the presets that fit a moment by what is SAID in it.

Before this, the brain (edit_compile.py) reached about 10 of the presets, by fixed move names. Now one list holds
them all:

  overlay.*   graphic.insert_motion_overlay presets (motion_overlay.PRESETS: the four first ones, the training
              batch's motion_presets.PRESETS with its UI animations, and anim_library.PRESETS)
  moment.*    graphic.insert_ui_moment moments (reference_match.MOMENTS)
  layout.*    the footage layouts (footage_layouts.METHODS: layout.cutout_sticker, layout.split ...)
  speaker.*   layout.speaker layouts (motion_presets.LAYOUTS)

What a record says comes from two places:
  - the CODE (read each time, never copied): the preset's words (its PRESETS text), modes, item limits, value
    range, what it needs (an asset, a picture, icons, the speaker clip, a person mask), the Islamic-only list,
    and the motion-look palette roles its drawing code reads (found in the builder's source);
  - the knowledge cards (knowledge/cards/*.json): when, when not and where, as the cards say it;
  - TRAITS below (our own judgment, one row per preset): what a moment must have for it (``fits``), its energy,
    where it sits, the aspects it suits, whether it suits an Islamic video, and whether it is playful.

``choose(moment_text, ...)`` reads the moment with simple offline rules (English, Roman Urdu and Urdu words; no
network, no model): a number, a list, a question, a contrast, a name, a place, a quote, a chapter turn, a call to
action ... (``kinds``). It keeps the presets whose ``fits`` meet those kinds, respects the aspect, the energy and
the Islamic rules, puts presets already used last, and is deterministic. Nothing is ever chosen for a Quran verse,
a hadith or a dua (Arabic quotations, or words that quote them): those stay clean.

``fill(record, moment_text)`` gives the command and the arguments to place a chosen preset from the moment's own
words (None when the words are not enough). docs/ADDING_A_PRESET.md is the contract a new preset must meet.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field, replace
from functools import lru_cache
import inspect
import json
from pathlib import Path
import re
import sys
import textwrap

CARDS_DIR = Path(__file__).resolve().parent / "knowledge" / "cards"
ENERGIES = ("calm", "medium", "high")
ASPECTS = ("vertical", "landscape")
PLACES = ("top", "middle", "bottom", "side", "full", "point")
ISLAMIC = ("yes", "no", "only")       # Suits an Islamic video / not in one / ONLY in one.
SOURCES = ("overlay", "moment", "layout", "speaker")
NEEDS = ("text", "asset", "assets", "image", "point", "clip", "mask")
DEFAULT_HAVE = ("text", "clip")      # What the brain can always give: the moment's words and the speaker's clip.
# What a moment can have (kinds). choose() finds most of them in the words; "thing" and "owner_quote" only come
# from the caller (kind=...): a named object with its picture, the owner's own translation of a hadith.
KINDS = {
    "number": "a number is said (5, 70%, 1,200, five, paanch, پانچ)",
    "percent": "a share or a percent (70%, percent, fisad, فیصد)",
    "price": "a price or money ($12, Rs 500, price, qeemat, قیمت)",
    "time": "a length of time (minutes, days, ghante, saal, منٹ)",
    "days": "a count of days or a challenge (30 days, Ramadan, streak)",
    "rating": "a rating (out of 5, stars, reviews)",
    "growth": "something grows (grew, doubled, badh gaya, اضافہ)",
    "list": "a spoken list of 2-5 short items (patience, prayer and charity)",
    "long_list": "a long list (6 or more items)",
    "steps": "steps in order (step one, first ... then, pehle ... phir)",
    "question": "a question (?, why, kya, kyun, کیا)",
    "contrast": "a turn (but, instead, lekin, magar, لیکن)",
    "comparison": "two things compared (vs, better than, pehle aur baad, مقابلہ)",
    "wrong_idea": "a wrong idea or a myth (wrong, myth, ghalat, غلط)",
    "name": "a person's name or title (my name is, Dr., Maulana, مولانا)",
    "place": "a place (city, masjid, Makkah, shehar, شہر)",
    "quote": "a saying in quotation marks or with 'said' (never a verse or a hadith)",
    "chapter": "a chapter turn (first, next, finally, ab, doosra, دوسرا)",
    "ending": "the call to action (subscribe, follow, comment, share)",
    "page": "a page, an app or a post (website, profile, channel)",
    "messages": "messages or comments people send (inbox, DMs, paigham)",
    "series": "a series of videos or lessons (episodes, part 2, dars)",
    "people": "people (friends, family, parents, log, دوست)",
    "effort": "effort or time spent (hours, hard work, mehnat, محنت)",
    "change": "a change from one state to another (from X to Y, became, badal gaya)",
    "many": "many tools, ideas or habits",
    "calm": "a soft, calm moment (peace, sukoon, rahmat, نور)",
    "news": "news or an announcement (breaking, khabar, اعلان)",
    "prayer_times": "prayer times (Fajr 05:12, Maghrib)",
    "key_phrase": "a short key line (every moment has one)",
    "thing": "a named object whose picture or icon is at hand (given by the caller)",
    "owner_quote": "the owner's own translation of a hadith or a dua (given by the caller, Islamic videos only)",
}


@dataclass(frozen=True)
class Preset:
    """One ready preset: how to place it, what it shows, which moments it fits and where it may (not) go."""
    id: str                       # "overlay.stat_card", "moment.value_ring", "layout.split", "speaker.speaker_side"
    name: str                     # its name in the code ("stat_card")
    source: str                   # one of SOURCES
    command: str                  # the catalog command that places it
    args: dict                    # the fixed arguments that pick it ({"preset": "stat_card"})
    family: str                   # edit_compile.FAMILIES
    shows: str                    # what it shows, in plain words (from the code)
    fits: tuple                   # moment kinds (KINDS) it is made for, the best first
    requires: tuple               # kinds that must ALL be there too (compare_bars needs a number)
    energy: str                   # one of ENERGIES
    places: tuple                 # where it sits (PLACES)
    face_free: bool               # it needs an area without a face
    avoid: str                    # where NOT to use it (the knowledge card's "not_when")
    aspects: tuple                # ASPECTS it suits
    islamic: str                  # one of ISLAMIC
    playful: bool                 # playful / decorative: never in an Islamic video
    standalone: bool              # False: it goes with another graphic (an underline needs words on screen)
    needs: tuple                  # NEEDS beyond the words (from the code)
    modes: tuple                  # its modes (from the code)
    mode_for: dict                # the mode for a matched kind ({"list": "checklist"})
    items: tuple                  # (fewest, most) items it takes, () when none (from the code)
    value: tuple                  # (low, high) of its value, () when none (from the code)
    palette_roles: tuple          # motion-look palette roles its drawing reads (from its source)
    when: str = ""                # the knowledge card's "when"
    where: str = ""               # the knowledge card's "where"
    matched: str = ""             # set by choose(): the moment kind it was chosen for
    score: float = 0.0            # set by choose()
    extra: dict = field(default_factory=dict)

    def place_args(self) -> dict:
        """The fixed arguments plus the mode for the matched kind."""
        args = dict(self.args)
        mode = self.mode_for.get(self.matched, "")
        if mode:
            args["mode"] = mode
        return args

    def summary(self) -> dict:
        """Plain data for a model's prompt or a JSON answer."""
        return {"id": self.id, "command": self.command, "args": self.place_args(), "shows": self.shows,
                "fits": list(self.fits), "energy": self.energy, "places": list(self.places),
                "avoid": self.avoid, "matched": self.matched}


# ----------------------------------------------------------------------------- our judgment, one row per preset
def _t(fits, energy, places, *, requires=(), face_free=True, aspects=ASPECTS, islamic="yes", playful=False,
       standalone=True, family="overlays", mode_for=None, avoid="") -> dict:
    return {"fits": tuple(fits), "requires": tuple(requires), "energy": energy, "places": tuple(places),
            "face_free": face_free, "aspects": tuple(aspects), "islamic": islamic, "playful": playful,
            "standalone": standalone, "family": family, "mode_for": dict(mode_for or {}), "avoid": avoid}


V = ("vertical",)
TRAITS = {
    "overlay": {
        "icon_glow": _t(("thing", "key_phrase"), "medium", ("side", "top"), family="icons"),
        "light_sweep": _t(("chapter", "calm"), "calm", ("full",), face_free=False),
        "asset": _t(("thing",), "high", ("side", "middle"), family="icons", playful=True, islamic="no"),
        "text_pop": _t(("key_phrase",), "medium", ("middle",)),
        "pill_label": _t(("list", "name", "key_phrase"), "medium", ("side", "bottom")),
        "info_card": _t(("steps", "list"), "medium", ("middle", "bottom"), family="cards",
                        mode_for={"list": "checklist", "steps": "rows"}),
        "photo_card": _t(("thing", "place"), "medium", ("middle",), family="cards"),
        "message_bubble": _t(("question", "ending", "messages"), "medium", ("middle", "bottom"), family="cards",
                             mode_for={"question": "question", "ending": "comment_box", "messages": "answer"}),
        "grid_stage": _t(("chapter", "key_phrase"), "high", ("full",), face_free=False, family="cards"),
        "device_frame": _t(("page",), "medium", ("middle",), family="cards"),
        "drawn_underline": _t(("key_phrase",), "calm", ("middle",), standalone=False,
                              avoid="On its own: it draws under words another graphic shows."),
        "object_sticker": _t(("thing",), "high", ("side",), family="icons", playful=True, islamic="no"),
        "progress_line": _t(("percent", "time", "growth"), "medium", ("bottom", "middle"),
                            mode_for={"time": "thin"}),
        "timer_ring": _t(("time",), "medium", ("side", "top")),
        "step_counter": _t(("steps", "list"), "medium", ("bottom", "top")),
        "number_ring": _t(("number", "percent"), "high", ("top", "middle"), requires=("number",)),
        "icon_row": _t(("list", "many"), "medium", ("middle", "bottom"), family="icons"),
        "orbit_icons": _t(("many", "list"), "medium", ("top",), aspects=V, family="icons"),
        "echo_stack": _t(("key_phrase",), "high", ("middle",)),
        "text_sequence": _t(("change", "list"), "medium", ("middle",), mode_for={"list": "stack"}),
        "word_wall": _t(("long_list", "list"), "medium", ("side", "middle"), mode_for={"long_list": "numbered"}),
        "cross_out": _t(("wrong_idea",), "high", ("point",), face_free=False, standalone=False,
                        avoid="On its own: it crosses out a word or number another graphic shows."),
        "name_tag_sticker": _t(("name",), "medium", ("side", "bottom"), family="cards", playful=True,
                               islamic="no"),
        "falling_assets": _t(("calm",), "calm", ("full",), face_free=False, playful=True, islamic="no"),
        "serif_keyword": _t(("key_phrase",), "calm", ("middle",)),
        "lower_third": _t(("name",), "calm", ("bottom",)),
        "quote_card": _t(("quote",), "calm", ("middle",), family="cards"),
        "stat_card": _t(("number", "price", "percent"), "medium", ("side", "middle"), requires=("number",),
                        family="cards"),
        "compare_bars": _t(("comparison", "percent"), "medium", ("middle",), requires=("number",),
                           family="cards"),
        "bar_chart": _t(("comparison", "growth"), "medium", ("middle",), requires=("number", "list"),
                        family="cards"),
        "line_chart": _t(("growth",), "medium", ("middle",), family="cards"),
        "rating_stars": _t(("rating",), "medium", ("side", "middle"), family="cards", islamic="no"),
        "price_tag": _t(("price",), "high", ("side",), requires=("number",), family="cards", islamic="no"),
        "specs_card": _t(("list",), "medium", ("middle",), requires=("number",), family="cards"),
        "callout_pointer": _t(("thing", "place"), "medium", ("point",), face_free=False),
        "spotlight": _t(("thing",), "medium", ("point",), face_free=False),
        "location_pin": _t(("place",), "medium", ("point", "side"), face_free=False),
        "quiz_card": _t(("question",), "medium", ("middle",), requires=("list",), family="cards"),
        "pros_cons": _t(("comparison", "contrast"), "medium", ("middle",), requires=("list",), family="cards"),
        "news_banner": _t(("news",), "high", ("bottom",), islamic="no"),
        "podcast_speaker": _t(("name",), "calm", ("bottom", "side")),
        "follow_card": _t(("ending",), "medium", ("middle",), family="cards"),
        "hadith_card": _t(("owner_quote",), "calm", ("middle",), family="cards", islamic="only"),
        "prayer_times": _t(("prayer_times",), "calm", ("middle",), family="cards", islamic="only"),
        "geometric_frame": _t(("chapter", "calm"), "calm", ("full",), face_free=False, islamic="only"),
    },
    "moment": {
        "value_ring": _t(("number", "percent", "days"), "high", ("top",), requires=("number",), face_free=False,
                         family="cards"),
        "media_card": _t(("effort", "series"), "medium", ("bottom",), family="cards"),
        "paper_fall": _t(("chapter",), "high", ("full",), face_free=False, family="transitions", playful=True,
                         islamic="no"),
        "link_rows": _t(("people", "list"), "medium", ("bottom", "middle"), family="cards"),
        "count_grid": _t(("number", "growth"), "medium", ("bottom",), requires=("number",), family="cards"),
        "phone_stage": _t(("page",), "high", ("full",), face_free=False, aspects=V, family="cards"),
        "notice_stack": _t(("messages", "question"), "medium", ("bottom",), family="cards"),
        "day_grid": _t(("days",), "medium", ("bottom", "middle"), family="cards"),
        "card_row": _t(("series",), "medium", ("bottom",), family="cards"),
        "inverted_word": _t(("contrast", "wrong_idea"), "high", ("middle",)),
        "select_line": _t(("key_phrase",), "calm", ("middle",), standalone=False,
                          avoid="On its own: it draws under a phrase another graphic or the captions show."),
        "word_captions": _t((), "medium", ("bottom",), standalone=False, family="captions",
                            avoid="As a moment's graphic: it is the captions of a part."),
    },
    "layout": {
        "cutout_sticker": _t(("name",), "medium", ("side",), face_free=False, family="framing"),
        "new_background": _t(("place",), "high", ("full",), face_free=False, family="framing"),
        "make_room": _t(("list", "steps"), "medium", ("side",), face_free=False, family="framing",
                        standalone=False, avoid="On its own: it makes room for a card or words placed with it."),
        "split_layout": _t(("comparison",), "medium", ("full",), face_free=False, family="framing"),
        "focus_box": _t(("key_phrase",), "calm", ("middle",), face_free=False, family="framing"),
        "band_layout": _t((), "calm", ("full",), face_free=False, aspects=V, family="framing", standalone=False,
                          avoid="For one moment: it frames a whole landscape part in a tall video."),
    },
    "speaker": {
        "speaker_circle": _t(("list", "many", "chapter"), "medium", ("full",), face_free=False, family="framing"),
        "speaker_bottom": _t(("list", "steps"), "medium", ("full",), face_free=False, aspects=V,
                             family="framing"),
        "speaker_side": _t(("comparison", "list"), "medium", ("full",), face_free=False, family="framing"),
    },
}


# ----------------------------------------------------------------------------- what the code says
def _modules():
    import footage_layouts
    import motion_overlay  # It loads motion_presets and anim_library and joins their presets.
    import motion_presets
    import anim_library
    import reference_match
    return motion_overlay, motion_presets, anim_library, reference_match, footage_layouts


_SCANNED = ("motion_overlay", "motion_presets", "anim_library", "reference_match", "footage_layouts")
_PALETTE = re.compile(r"palette\[\s*[\"'](\w+)[\"']\s*\]")
_ACCENT = re.compile(r"\[\s*[\"']accent[\"']\s*\]")


def _source(function) -> str:
    try:
        return textwrap.dedent(inspect.getsource(function))
    except (OSError, TypeError):
        return ""


def _roles_in(text: str, module, seen: set) -> set:
    """The palette roles ``text`` reads, and those of the module's own functions it calls (followed through)."""
    roles = set(_PALETTE.findall(text))
    if _ACCENT.search(text):
        roles.add("accent")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return roles
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            target = getattr(module, node.id, None)
            if inspect.isfunction(target) and target.__module__ in _SCANNED and target not in seen:
                seen.add(target)
                roles |= _roles_in(_source(target), sys.modules[target.__module__], seen)
    return roles


def _roles_of(function) -> tuple:
    import motion_look
    seen = {function}
    found = _roles_in(_source(function), sys.modules[function.__module__], seen)
    return tuple(role for role in motion_look.PALETTE_ROLES if role in found)


def _base_roles(name: str) -> tuple:
    """The roles one of motion_overlay's own first presets reads: its branch of the first build_plan, with the
    palette names the function sets before the branches."""
    import motion_look
    motion_overlay = _modules()[0]
    function = motion_overlay._BEFORE_ANIM["build_plan"]
    text = _source(function)
    tree = ast.parse(text)
    body = tree.body[0].body
    named = {}
    for statement in body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1 \
                and isinstance(statement.targets[0], ast.Name):
            roles = _PALETTE.findall(ast.get_source_segment(text, statement) or "")
            if roles:
                named[statement.targets[0].id] = roles
    found: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare) \
                and isinstance(node.test.left, ast.Name) and node.test.left.id == "preset" \
                and isinstance(node.test.ops[0], ast.Eq) and isinstance(node.test.comparators[0], ast.Constant) \
                and node.test.comparators[0].value == name:
            lines = text.splitlines()[node.body[0].lineno - 1:node.body[-1].end_lineno]
            branch = textwrap.dedent("\n".join(lines))
            found |= _roles_in(branch, motion_overlay, {function})
            used = {item.id for item in ast.walk(ast.parse(branch)) if isinstance(item, ast.Name)}
            found |= {role for var, roles in named.items() if var in used for role in roles}
    return tuple(role for role in motion_look.PALETTE_ROLES if role in found)


@lru_cache(maxsize=None)
def _cards() -> dict:
    found = {}
    for name in ("motion_graphics", "animation_library", "ui_moments", "layouts"):
        try:
            found[name] = json.loads((CARDS_DIR / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            found[name] = {}
    return found


def _card_for(source: str, name: str, command: str) -> dict:
    cards = _cards()
    if source == "overlay":
        own = (cards["animation_library"].get("presets") or {}).get(name)
        return own or (cards["motion_graphics"].get("commands") or {}).get(command) or {}
    if source == "moment":
        general = (cards["ui_moments"].get("commands") or {}).get(command) or {}
        own = (cards["ui_moments"].get("moments") or {}).get(name) or {}
        return {**general, **own}
    if source == "layout":
        return (cards["layouts"].get("commands") or {}).get(command) or {}
    return (cards["motion_graphics"].get("commands") or {}).get(command) or {}


def _overlay_facts(name: str) -> dict:
    motion_overlay, motion_presets, anim_library, _reference_match, _layouts = _modules()
    modes = tuple(anim_library.MODES.get(name) or motion_presets.MODES.get(name) or ())
    needs = []
    if name in motion_overlay.NEEDS_ASSET or name == "object_sticker":  # ui_values refuses object_sticker without
        needs.append("asset")                                            # its object (asset_id).
    if name in motion_presets.NEEDS_IMAGE:
        needs.append("image")
    if motion_presets.UI_ICON_COUNTS.get(name, (0, 0))[0] > 0:
        needs.append("assets")
    if name in ("callout_pointer", "spotlight"):  # They point at a thing in the picture: its x / y.
        needs.append("point")
    if name in anim_library.ITEM_LIMITS:
        items = tuple(anim_library.ITEM_LIMITS[name])
    elif name in motion_presets.UI_ITEM_LIMITS:
        items = (0, motion_presets.UI_ITEM_LIMITS[name])
    elif name == "pill_label":
        items = (0, 4)  # motion_overlay._batch_options: "A stack holds at most 4 pills."
    elif name == "info_card":
        items = (0, motion_presets.MAX_ITEMS)
    else:
        items = ()
    value = tuple(anim_library.VALUES.get(name) or motion_presets.UI_VALUES.get(name) or ())
    if name in anim_library.BUILDERS:
        roles = _roles_of(anim_library.BUILDERS[name])
    elif name in motion_presets.UI_BUILDERS:
        roles = _roles_of(motion_presets.UI_BUILDERS[name])
    elif name in motion_presets.PRESETS:
        roles = _roles_of(getattr(motion_presets, f"_{name}"))
    else:
        roles = _base_roles(name)
    if name in anim_library.ISLAMIC_ONLY:
        islamic = "only"
    else:
        islamic = None
    return {"shows": motion_overlay.PRESETS[name], "modes": modes, "needs": tuple(needs), "items": items,
            "value": value, "palette_roles": roles, "islamic_code": islamic}


@lru_cache(maxsize=None)
def _catalog() -> dict:
    import command_catalog
    return {entry["method"]: entry for entry in command_catalog.ENTRIES}


def _build() -> tuple:
    motion_overlay, motion_presets, _anim, reference_match, footage_layouts = _modules()
    names = {"overlay": list(motion_overlay.PRESETS), "moment": list(reference_match.MOMENTS),
             "layout": list(footage_layouts.METHODS), "speaker": list(motion_presets.LAYOUTS)}
    catalog = _catalog()
    records = []
    for source in SOURCES:
        for name in names[source]:
            traits = TRAITS[source].get(name)
            if traits is None:
                continue  # No record yet: missing() names it and the test fails.
            facts = {"modes": (), "needs": (), "items": (), "value": (), "islamic_code": None}
            if source == "overlay":
                command, args = "graphic.insert_motion_overlay", {"preset": name}
                facts.update(_overlay_facts(name))
            elif source == "moment":
                command, args = "graphic.insert_ui_moment", {"moment": name}
                moment = reference_match.MOMENTS[name]
                facts.update(shows=moment["about"], palette_roles=_roles_of(moment["build"]))
            elif source == "layout":
                command, args = catalog[name]["id"], {}
                function = footage_layouts.METHODS[name]
                needs = ["clip"]
                if "person mask" in catalog[name]["description"] and name != "make_room":
                    needs.append("mask")
                if "Media Bin" in catalog[name]["description"]:
                    needs.append("image")
                facts.update(shows=catalog[name]["title"] + ": " + (inspect.getdoc(function) or "").split("\n")[0],
                             needs=tuple(needs), palette_roles=_roles_of(function))
            else:
                command, args = catalog["speaker_layout"]["id"], {"layout": name}
                facts.update(shows=motion_presets.LAYOUTS[name], needs=("clip",), items=(0, motion_presets.MAX_ITEMS),
                             palette_roles=_roles_of(motion_presets.speaker_layout))
            card = _card_for(source, name, command)
            islamic = facts.pop("islamic_code") or traits["islamic"]
            avoid = " ".join(part for part in (traits["avoid"], str(card.get("not_when") or "")) if part)
            records.append(Preset(
                id=f"{source}.{name}", name=name, source=source, command=command, args=args,
                family=traits["family"], shows=facts["shows"], fits=traits["fits"], requires=traits["requires"],
                energy=traits["energy"], places=traits["places"], face_free=traits["face_free"],
                avoid=avoid or "Over recitation, a verse, a hadith or a dua; over the face.",
                aspects=traits["aspects"], islamic=islamic, playful=traits["playful"],
                standalone=traits["standalone"], needs=facts["needs"], modes=facts["modes"],
                mode_for=traits["mode_for"], items=facts["items"], value=facts["value"],
                palette_roles=facts["palette_roles"], when=str(card.get("when") or ""),
                where=str(card.get("where") or "")))
    return tuple(records)


@lru_cache(maxsize=1)
def records() -> tuple:
    """Every record, in a fixed order (overlays, moments, layouts, speaker layouts; each in the code's order)."""
    return _build()


def record(ident: str) -> Preset:
    """The record by its id ("overlay.stat_card") or its name ("stat_card"; the first source that has it)."""
    for item in records():
        if item.id == ident:
            return item
    for item in records():
        if item.name == ident:
            return item
    raise KeyError(f"No preset {ident!r} in the registry.")


def in_code() -> dict:
    """{source: [names]} of every preset the code has today."""
    motion_overlay, motion_presets, _anim, reference_match, footage_layouts = _modules()
    return {"overlay": list(motion_overlay.PRESETS), "moment": list(reference_match.MOMENTS),
            "layout": list(footage_layouts.METHODS), "speaker": list(motion_presets.LAYOUTS)}


def missing() -> list[str]:
    """The presets of the code with no row in TRAITS, and the rows that name no preset of the code."""
    code = in_code()
    found = [f"{source}.{name} has no record (add its row to preset_registry.TRAITS)."
             for source, names in code.items() for name in names if name not in TRAITS[source]]
    found += [f"{source}.{name} is in TRAITS but the code has no such preset."
              for source, rows in TRAITS.items() for name in rows if name not in code.get(source, ())]
    return found


def energy_for(graphics_per_min) -> str:
    """A playbook's energy from its graphics budget: up to 3 a minute calm, up to 9 medium, more high."""
    rate = float(graphics_per_min or 0)
    return "calm" if rate <= 3 else "medium" if rate <= 9 else "high"


# ----------------------------------------------------------------------------- reading the moment
def _words(*items: str) -> str:
    return "|".join(items)


_I = re.IGNORECASE
_DIGIT = re.compile(r"[0-9۰-۹٠-٩]")
_NUMBER_WORDS = re.compile(r"\b(" + _words(
    "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "fifteen", "twenty",
    "thirty", "forty", "fifty", "hundred", "thousand", "million", "billion", "dozen", "teen", "chaar", "char",
    "paanch", "panch", "chhe", "chay", "saat", "aath", "nau", "das", "bees", "tees", "chalees", "pachas", "sattar",
    "assi", "sau", "hazaar", "hazar", "lakh", "crore", "karor", "تین", "چار", "پانچ", "چھ", "سات", "آٹھ", "دس", "بیس",
    "تیس", "سو", "ہزار", "لاکھ", "کروڑ") + r")\b", _I)
_RULES = (  # (kind, pattern, strength)
    ("percent", r"%|٪|\bper ?cent\b|\bf(?:i|ee|ii)sad\b|فیصد", 1.0),
    ("price", r"[$€£]\s?\d|\brs\.?\s?\d|\brupees?\b|\brupay\w*|روپے|\bdollars?\b|\bprices?\b|\bcosts?\b|\bqee?mat\b"
              r"|قیمت|\bdiscount\b|\bsale\b", 0.9),
    ("time", r"\b(seconds?|minutes?|hours?|weeks?|months?|years?|minat|ghant[aey]|hafte|hafta|mahin[ae]|saal)\b"
             r"|سیکنڈ|منٹ|گھنٹ|ہفت|مہین|سال", 0.7),
    ("days", r"\d+\s*(days?|din)\b|\b(thirty|tees|forty|chalees)\s+(days?|din)\b|\d+\s*دن", 0.95),
    ("days", r"\b(challenge|streak|ramadan|ramzan)\b|رمضان", 0.6),
    ("rating", r"\bout of (5|five|10|ten)\b|\bstars?\b|\bratings?\b|\brated\b|\breviews?\b|\d(\.\d)?\s?/\s?5\b", 0.9),
    ("growth", r"\bgr[eo]w(s|n|ing|th)?\b|\bincrease[ds]?\b|\bdoubled\b|\btripled\b|\bwent up\b|\brose\b"
               r"|\bba[rd]h\s?(gay[aei]|rah[aei]|ta|ti)\b|\bizafa\b|اضافہ|بڑھ", 0.8),
    ("steps", r"\bsteps?\b|\bfirst\b.*\bthen\b|\bpehl[eay]\b.*\bphir\b|\bqadam\b|مرحل|\bhow to\b|پہلے.*پھر", 0.85),
    ("contrast", r"\b(but|however|instead|although|yet|lekin|magar|balke|balkay|bajaye)\b|لیکن|مگر|بلکہ|بجائے",
     0.8),
    ("comparison", r"\b(vs\.?|versus|compared|than|difference|before and after|muqabl[ae]\w*|behtar|farq)\b"
                   r"|\bpehle aur baad\b|بہتر|مقابل|فرق", 0.85),
    ("wrong_idea", r"\b(myths?|wrong|not true|false|mistakes?|ghalat|galat|ghalti|jhoot)\b|غلط|جھوٹ", 0.85),
    ("name", r"\b(my name is|mera naam|meet)\s+\w+|\b(dr|mr|mrs|ms|prof)\.?\s+[A-Z]\w+|\b(sheikh|shaykh|maulana"
             r"|molana|mufti|imam|ustadh?|hafiz|qari|professor)\s+\w+|(مولانا|مفتی|شیخ|حافظ|قاری|میرا نام)\s+\S+",
     0.95),
    ("place", r"\b(city|country|village|masjid|mosque|makkah|mecca|madinah|medina|lahore|karachi|islamabad|london"
              r"|shehar|sheher|gaon|mulk)\b|شہر|ملک|گاؤں|مسجد|مکہ|مدینہ", 0.8),
    ("quote", r"[\"“”«»]|\b(said|says|once told|quote)\b|\b(kaha|kehte|kehta)\b|کہا|قول", 0.75),
    ("ending", r"\b(subscribe|follow|comment|share|like this|link in|turn on|notifications?|bell icon|join)\b"
               r"|سبسکرائب|فالو|شیئر|کمنٹ", 1.0),
    ("page", r"\b(website|app|page|profile|post|account|instagram|tiktok|youtube|channel)\b|ویب سائٹ|ایپ", 0.75),
    ("messages", r"\b(messages?|dms?|inbox|emails?|replies|paigham)\b|پیغام", 0.8),
    ("series", r"\b(series|episodes?|part \d|lessons|classes|dars)\b|درس", 0.7),
    ("people", r"\b(people|friends|family|parents|children|kids|brothers|sisters|log|dost|walid\w*|maa baap|"
               r"clients?|customers?|businesses|buyers|followers|viewers|subscribers|students|audience)\b"
               r"|لوگ|دوست|والد|بچے", 0.6),
    ("effort", r"\b(wasted|effort|hard work|struggle|mehnat|koshish)\b|محنت|کوشش", 0.7),
    ("change", r"\bfrom\b.+\bto\b|\bbecame\b|\bturned into\b|\bchanged\b|\bban ga\w*|\bbadal\w*|بدل|بن گ", 0.7),
    ("many", r"\b(tools|apps|ideas|habits|skills|cheezein|cheezen)\b|چیزیں|عادتیں", 0.6),
    ("calm", r"\b(peace|calm|quiet|rest|gentle|sukoon|sakoon|aram|rahmat|mercy|noor)\b|سکون|آرام|رحمت|نور", 0.6),
    ("news", r"\b(breaking|news|announced|announcement|khabar)\b|خبر|اعلان", 0.85),
)
_COMPILED = tuple((kind, re.compile(pattern, _I), strength) for kind, pattern, strength in _RULES)
_QUESTION_START = re.compile(r"^\W*(what|why|how|when|where|who|which|is|are|do|does|did|can|should|kya|kyun|kyon"
                             r"|kaise|kaisay|kab|kahan|kaun|konsa|کیا|کیوں|کیسے|کب|کہاں|کون)\b", _I)
_CHAPTER = re.compile(r"^\W*(?:so,?\s+|and\s+|aur\s+)?(?:first(?:ly)?|second(?:ly)?|third(?:ly)?|next|finally|lastly"
                      r"|the (?:first|second|third|next|last) (?:thing|point|lesson|step)|number (?:one|two|three)"
                      r"|pehl[aeiy]|pahl[aeiy]|doosr[aeiy]|dusr[aeiy]|teesr[aeiy]|aakhir\w*|akhir\w*|ab"
                      r"|پہل[اےی]|دوسر[اےی]|تیسر[اےی]|آخر\w*|اب)\b", _I)
_PRAYERS = re.compile(r"\b(fajr|zuhr|dhuhr|asr|maghrib|isha)\b|فجر|ظہر|عصر|مغرب|عشاء", _I)
_CLOCK = re.compile(r"\b\d{1,2}[:.]\d{2}\b")
# Words that quote the Quran, a hadith or a dua: with a verb of saying (or quotation marks) the moment is sacred.
_SACRED_SOURCE = re.compile(r"\b(quran|qur'an|koran|ayah|ayat|aayat|surah|sura|hadith|hadees|hadis|prophet|rasool"
                            r"|rasul|nabi|allah|pbuh|saw)\b|ﷺ|حدیث|آیت|سورۃ|سورہ|قرآن|رسول|نبی|اللہ", _I)
_SACRED_SAYING = re.compile(r"\b(says?|said|tells?|told|farmaya|farmate|farmata|irshad|kaha|reported|narrated"
                            r"|states?)\b|[\"“”«»]|فرمایا|فرماتے|فرماتا|ارشاد|کہا|روایت", _I)
_SPLIT = re.compile(r",|،|;|\band\b|\bor\b|\baur\b|\bya\b|(?<!\S)(?:اور|یا)(?!\S)|\b\d+[.)]\s", _I)
_PRONOUNS = ("i", "we", "you", "he", "she", "they", "it", "this", "that", "main", "hum", "aap", "tum", "wo", "yeh")
_NUMBER_TOKEN = re.compile(r"[$€£]?\s?[0-9۰-۹٠-٩][0-9۰-۹٠-٩,]*(?:\.[0-9۰-۹٠-٩]+)?\s?(?:%|٪|k\b|m\b)?", _I)
_EASTERN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def sacred(text: str) -> bool:
    """True when the words quote the Quran, a hadith or a dua (an Arabic quotation, or words that quote one): no
    preset goes on such a moment."""
    text = str(text or "")
    try:
        from caption_translate import arabic_spans
        if arabic_spans(text):
            return True
    except ImportError:  # pragma: no cover - caption_translate ships with Cutroom
        pass
    return bool(_SACRED_SOURCE.search(text) and _SACRED_SAYING.search(text))


def list_items(text: str) -> list[str]:
    """The items of a spoken list: 2 or more short parts (1-4 words) split by commas, and / or / aur / ya / اور /
    یا or numbers; [] when the sentence is not a list."""
    parts = [part.strip(" .?!:،؟\"'“”") for part in _SPLIT.split(str(text or "")) if part]
    parts = [part for part in parts if part.split()]
    if len(parts) < 2:
        return []
    items = [part for part in parts if len(part.split()) <= 4]
    if len(items) < 2 or len(items) < 0.6 * len(parts) \
            or any(item.split()[0].lower().strip(",.") in _PRONOUNS for item in items):
        return []
    return list(dict.fromkeys(items))


def number_in(text: str) -> str:
    """The first number said in digits (with its $, % or k), "" when none."""
    found = _NUMBER_TOKEN.search(str(text or ""))
    return found.group().strip(" ,") if found else ""


def number_value(token: str) -> float | None:
    """The value of a number token ("$12,400" -> 12400.0, "70%" -> 70.0, "2.4k" -> 2400.0)."""
    plain = str(token or "").translate(_EASTERN).lower().replace(",", "").strip(" $€£%٪")
    scale = 1.0
    if plain.endswith("k"):
        plain, scale = plain[:-1], 1e3
    elif plain.endswith("m"):
        plain, scale = plain[:-1], 1e6
    try:
        return float(plain.strip()) * scale
    except ValueError:
        return None


def kinds(text: str) -> dict:
    """{kind: strength 0-1} of the moment's words, strongest first; {} for a sacred moment (sacred())."""
    text = " ".join(str(text or "").split())
    if not text or sacred(text):
        return {}
    found: dict = {}

    def put(kind: str, strength: float) -> None:
        found[kind] = max(found.get(kind, 0.0), strength)
    if _DIGIT.search(text):
        put("number", 1.0)
    elif _NUMBER_WORDS.search(text):
        put("number", 0.8)
    for kind, pattern, strength in _COMPILED:
        if pattern.search(text):
            put(kind, strength)
    if "?" in text or "؟" in text:
        put("question", 1.0)
    elif _QUESTION_START.search(text):
        put("question", 0.7)
    if _CHAPTER.search(text):
        put("chapter", 0.9)
    items = list_items(text)
    if len(items) >= 6:
        put("long_list", 1.0)
        put("list", 0.8)
    elif len(items) >= 3:
        put("list", 1.0)
    elif len(items) == 2:
        put("list", 0.5)
    prayers = _PRAYERS.findall(text)
    if prayers and (_CLOCK.search(text) or len(prayers) >= 2):
        put("prayer_times", 1.0)
    if "number" in found:
        for kind in ("percent", "price", "days", "rating", "prayer_times"):
            if found.get(kind, 0) >= 0.9:  # The more telling kind of number wins over a plain number.
                found[kind] = 1.0
                found["number"] = min(found["number"], 0.8)
    words = len(text.split())
    put("key_phrase", 0.5 if words <= 8 else 0.3)
    return dict(sorted(found.items(), key=lambda pair: (-pair[1], list(KINDS).index(pair[0]))))


# ----------------------------------------------------------------------------- choosing
_RANK = {energy: index for index, energy in enumerate(ENERGIES)}
_FIT_WEIGHT = (1.0, 0.85, 0.75, 0.7)


def _fit(item: Preset, found: dict) -> tuple[float, str]:
    if any(kind not in found for kind in item.requires):
        return 0.0, ""
    best, matched = 0.0, ""
    for index, kind in enumerate(item.fits):
        if kind in found:
            score = found[kind] * _FIT_WEIGHT[min(index, len(_FIT_WEIGHT) - 1)]
            if score > best + 1e-9:
                best, matched = score, kind
    return best, matched


def choose(moment_text: str, *, kind: str = "", energy: str = "medium", aspect: str = "vertical",
           islamic: bool = False, used=(), count: int = 3, have=DEFAULT_HAVE, families=None) -> list[Preset]:
    """The presets that fit the moment, best first (at most ``count``; each with ``matched`` - the kind it was
    chosen for - and ``score``).

    kind      a moment kind the caller knows (one of KINDS: "chapter", "thing", "owner_quote" ...), counted as
              fully present; "recitation" or a sacred moment gets nothing
    energy    the video's energy (ENERGIES): a calm video gets no high-energy preset; a matching energy is
              preferred
    aspect    "vertical" or "landscape": only presets that suit it
    islamic   an Islamic video: no playful preset and none marked "no"; the Islamic-only presets only here
    used      ids or names of presets already in the edit: they come after every other preset that fits
    have      what the caller can give (NEEDS): a preset that needs more (a picture, icons, a person mask) is left
              out
    families  edit_compile families allowed (None: all)
    Deterministic: the same words and arguments give the same list."""
    if energy not in ENERGIES:
        raise ValueError(f"energy is one of {', '.join(ENERGIES)}.")
    if aspect not in ASPECTS:
        raise ValueError(f"aspect is one of {', '.join(ASPECTS)}.")
    if kind and kind != "recitation" and kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)} (or empty).")
    if kind == "recitation":
        return []
    found = kinds(moment_text)
    if not found and str(moment_text or "").strip():
        return []  # Sacred: nothing on a verse, a hadith or a dua.
    if kind:
        if kind == "owner_quote" and not islamic:
            return []
        found = {kind: 1.0, **{key: value for key, value in found.items() if key != kind}}
    have = set(have or ()) | {"text"}
    used = [str(item) for item in (used or ())]
    order = {item.id: index for index, item in enumerate(records())}
    scored = []
    for item in records():
        if not item.standalone or aspect not in item.aspects:
            continue
        if families is not None and item.family not in families:
            continue
        if islamic and (item.playful or item.islamic == "no"):
            continue
        if not islamic and item.islamic == "only":
            continue
        if _RANK[item.energy] - _RANK[energy] >= 2:
            continue  # A calm video gets no high-energy preset.
        if any(need not in have for need in item.needs):
            continue
        score, matched = _fit(item, found)
        if score <= 0:
            continue
        if item.energy == energy:
            score += 0.05
        times = sum(1 for name in used if name in (item.id, item.name))
        last = max((index for index, name in enumerate(used) if name in (item.id, item.name)), default=-1)
        scored.append(((times, last, -round(score, 6), order[item.id]), replace(item, matched=matched,
                                                                                 score=round(score, 4))))
    scored.sort(key=lambda pair: pair[0])
    return [item for _key, item in scored[:max(0, int(count))]]


# ----------------------------------------------------------------------------- filling a chosen preset
_FILLERS = {"so", "and", "the", "a", "an", "to", "of", "is", "are", "that", "this", "it", "but", "um", "uh", "you",
            "know", "like", "really", "very", "just", "toh", "ki", "ka", "ke", "hai", "hain", "ye", "yeh", "wo",
            "aur", "bhi", "ek"}


_EDGE_WORDS = _FILLERS | {"in", "on", "at", "for", "with", "we", "i", "my", "our", "your", "be", "was", "were",
                          "has", "have", "had", "from", "by", "as", "or", "mein", "se", "par", "ko",
                          # A piece never starts or ends on a helper word: "will see the result", "نے دنیا کی تمام
                          # جابز", "ایلن مس نے" (the owner's proof, 20 Nov 2026: Claude's review removed such pieces
                          # as "a meaningless fragment of the sentence"). Negations (not, don't, نہیں) stay.
                          "will", "would", "can", "could", "should", "shall", "do", "does", "did", "he", "she",
                          "they", "them", "his", "her", "their", "its", "then", "than", "if", "when", "who",
                          "which", "what", "about", "into", "there", "been", "being",
                          "نے", "کی", "کا", "کے", "کو", "سے", "میں", "پر", "ہے", "ہیں", "تھا", "تھی", "تھے", "اور",
                          "تو", "یہ", "وہ", "بھی", "کہ", "جو", "گا", "گی", "گے", "ہو", "ہی", "کر", "رہا", "رہی",
                          "رہے", "والے", "والا", "والی", "اس", "ان", "ایک", "تک"}
_INNER_EDGE = 3  # A helper word inside a piece's words costs this many letters: a short whole phrase beats a long
# run across "... نے کہا" ("ایلن مس" rather than "ایلن مس نے کہا").


def _phrase(text: str, most: int = 5) -> str:
    """A short, natural piece of what was said: an unbroken run of at most ``most`` words inside ONE clause (never
    across a comma or a full stop), the run with the most meaningful letters, small words only trimmed at its ends -
    "I take a great deal of joy in solving problems" gives "joy in solving problems", not "I take great deal joy"
    (17 Nov 2026: dropping every small word read badly on screen)."""
    best, best_score = [], -1
    for clause in re.split(r"[,;.!?،؛؟\n]+", str(text or "")):
        words = [word.strip("\"'“”()") for word in clause.split()]
        words = [word for word in words if word]
        for start in range(len(words)):
            for end in range(start + 1, min(len(words), start + most) + 1):
                run = words[start:end]
                while run and run[0].lower() in _EDGE_WORDS:
                    run = run[1:]
                while run and run[-1].lower() in _EDGE_WORDS:
                    run = run[:-1]
                if not run:
                    continue
                score = sum(len(word) for word in run if word.lower() not in _EDGE_WORDS) \
                    - _INNER_EDGE * sum(1 for word in run if word.lower() in _EDGE_WORDS)
                if score > best_score:
                    best, best_score = run, score
    if not best:
        words = [word.strip(".,!?;:،؟\"'“”") for word in str(text or "").split()]
        best = [word for word in words if word][:most]
    return " ".join(best)


_PEOPLE = next(re.compile(pattern, _I) for kind, pattern, _strength in _RULES if kind == "people")


def people_said(text: str, most: int = 3) -> list[str]:
    """The words for people he says ("clients", "businesses", "لوگ"), each once, Latin ones capitalised - what a
    rows piece may show when no names are said (never a sample name)."""
    found = []
    for match in _PEOPLE.finditer(str(text or "")):
        word = match.group().strip()
        word = word[:1].upper() + word[1:] if word.isascii() else word
        if word.casefold() not in {item.casefold() for item in found}:
            found.append(word)
    return found[:most]


def _quoted(text: str) -> str:
    found = re.search(r"[\"“«]([^\"”»]{3,120})[\"”»]", text)
    return found.group(1).strip() if found else _phrase(text, 12)


_NAME_SAID = re.compile(r"(?i:\bmy name is|\bmera naam|\bmeet|میرا نام)\s+(\S+(?:\s+[A-Z]\S*){0,2})")
_NAME_TITLED = re.compile(r"((?i:\b(?:dr|mr|mrs|ms|prof|sheikh|shaykh|maulana|molana|mufti|imam|ustadh?|hafiz"
                          r"|qari|professor)\b)\.?\s+\S+(?:\s+[A-Z]\S*)?|(?:مولانا|مفتی|شیخ|حافظ|قاری)\s+\S+)")
_NAME_TAIL = {"hai", "hain", "ka", "ki", "ke", "hoon", "hun", "here", "ہے", "ہیں", "کا", "کی", "کے"}


def _name(text: str) -> str:
    """The name said ("My name is Ahmed Khan" -> "Ahmed Khan", "Maulana Tariq ka bayan" -> "Maulana Tariq")."""
    found = _NAME_SAID.search(text) or _NAME_TITLED.search(text)
    if not found:
        return _phrase(text, 3)
    words = [word.strip(".,!?;:،؟") for word in found.group(1).split()]
    while len(words) > 1 and words[-1].lower() in _NAME_TAIL:
        words.pop()
    return " ".join(words)


def fill(item: Preset, moment_text: str) -> dict | None:
    """{"cmd", "args"} to place ``item`` from the moment's own words (the caller adds the time, the place, the
    clip and any asset or picture); None when the words do not hold what the preset shows."""
    text = " ".join(str(moment_text or "").split())
    if not text or sacred(text):
        return None
    args = item.place_args()
    items = list_items(text)
    number = number_in(text)
    matched = item.matched or (item.fits[0] if item.fits else "key_phrase")
    if item.source == "overlay":
        low, high = item.items or (0, 0)
        if item.name in ("icon_glow", "light_sweep", "asset", "text_pop"):  # The first presets: words at most.
            if item.name == "text_pop":
                args["text"] = _phrase(text, 5)
            return {"cmd": item.command, "args": args}
        if item.name in ("compare_bars", "bar_chart", "specs_card"):
            rows = [f"{_phrase(re.sub(_NUMBER_TOKEN, ' ', part), 3)}: {number_in(part)}" for part in items
                    if number_in(part)]
            if len(rows) < max(low, 1):
                return None
            args["items"] = rows[:high]
            args["title"] = ""
            return {"cmd": item.command, "args": args}
        if high and items:
            args["items"] = [part[:48] for part in items[:high]]
        if low and len(args.get("items") or []) < low:
            return None
        if matched in ("number", "percent", "price") and number:
            args["text"] = number
            args["title"] = _phrase(re.sub(_NUMBER_TOKEN, " ", text), 3)[:60]
        elif matched == "name":
            args["text"] = _name(text)
        elif matched == "quote":
            args["text"] = _quoted(text)[:120]
        elif matched in ("question", "messages"):
            args["text"] = " ".join(text.split()[:9])
        else:
            args["text"] = _phrase(text)
        if item.name == "info_card":
            args.setdefault("title", "")
            args.pop("text", None)
            if not args.get("items"):
                return None
        if item.name in ("text_sequence", "word_wall", "step_counter", "pros_cons") and not args.get("items"):
            return None
        if item.value and number and item.name in ("progress_line", "number_ring") and matched == "percent":
            share = number_value(number)
            if share is not None and 0 <= share <= 100:
                args["value"] = round(share / 100, 4)
        return {"cmd": item.command, "args": args}
    if item.source == "moment":
        params: dict = {}
        value = number_value(number) if number else None
        if item.name in ("value_ring", "count_grid"):
            if value is None:
                return None
            params = {"to": value, "label": _phrase(re.sub(_NUMBER_TOKEN, " ", text), 3)[:24]}
            if "%" in number or "٪" in number:
                params["suffix"] = "%"
        elif item.name == "inverted_word":
            found = re.search(r"\b(but|however|instead|stop|wait|lekin|magar|balke)\b|لیکن|مگر|بلکہ", text, _I)
            params = {"text": (found.group() if found else "BUT").upper()[:16]}
        elif item.name == "day_grid":
            days = int(value) if value is not None and 2 <= value <= 60 else 30
            params = {"days": days, "filled": days, "title": _phrase(text, 3)[:30]}
        elif item.name in ("link_rows", "notice_stack") and not items:
            # People named without a list (clients, businesses): the rows show the people word he says ("Clients"),
            # never the piece's sample names (20 Nov 2026: "Ali, Sara, Usman" - names he never says - got the
            # IMG_7188 piece removed by Claude's review); no people and no list: nothing.
            people = people_said(text)
            if not people:
                return None
            params = {"rows": [{"title": word, "note": ""} for word in people]} if item.name == "link_rows" else \
                {"rows": [{"name": word, "text": ""} for word in people]}
        elif item.name == "link_rows":
            params = {"rows": [{"title": part[:40], "note": ""} for part in items[:5]]}
        elif item.name == "card_row":
            params = {"cards": max(2, min(6, len(items) or 4)), "captions": [part[:24] for part in items[:6]]}
        elif item.name == "media_card":
            params = {"titles": [_phrase(text, 5)[:40]]}
        elif item.name == "notice_stack":
            params = {"rows": [{"name": part[:24], "text": ""} for part in items[:5]]}
        elif item.name in ("paper_fall", "phone_stage"):
            params = {}
        else:
            return None
        return {"cmd": item.command, "args": {**args, "params": params}}
    args = dict(args)
    if item.source == "speaker":
        args["text"] = _phrase(text, 5)
        if items:
            args["items"] = [part[:48] for part in items[:5]]
    elif item.name == "focus_box":
        args["text"] = _phrase(text, 6)
    return {"cmd": item.command, "args": args}


def describe(items=None) -> list[dict]:
    """Plain rows (summary()) of ``items`` (default: every record) for a model's prompt or a JSON answer."""
    return [item.summary() for item in (records() if items is None else items)]


def counts() -> dict:
    """How many records each source has, and in all."""
    found = {source: sum(1 for item in records() if item.source == source) for source in SOURCES}
    found["all"] = len(records())
    return found


__all__ = ["ASPECTS", "DEFAULT_HAVE", "ENERGIES", "ISLAMIC", "KINDS", "NEEDS", "PLACES", "Preset", "SOURCES",
           "TRAITS", "choose", "counts", "describe", "energy_for", "fill", "in_code", "kinds", "list_items",
           "missing", "number_in", "number_value", "record", "records", "sacred"]
