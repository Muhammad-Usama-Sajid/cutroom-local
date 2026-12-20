"""The edit brain's knowledge of Cutroom (owner's requests 102-103, 15 November 2026): what every tool does, when,
where and why to use it, what the editing words mean, which platform wants what, and which model does which job.

How it is built (the professional method for tool-using agents, research r6 of 15 November):
  cards      ONE card per registered command. The facts (id, what it does, parameters, goals, "use when", the
             test example) are GENERATED from the command catalog, so they never drift. Hand-written editor
             notes (knowledge/cards/<family>.json) add the judgment: when / when not, where to place it, why,
             by video kind, what it goes with, limits (Islamic rules) and cost. Every registered command must be
             listed in exactly one family file - problems() names a command without a card, or a card for a
             command that does not exist, and tests/test_brain_knowledge.py fails on either.
  glossary   knowledge/glossary.json: the editing words (Short, Reel, hook, lower third, B-roll, J / L cut ...)
             with their trigger words in English, Roman Urdu and Urdu, mapped to the tools that do them;
             knowledge/platforms.json: the platforms' shapes and limits with sources and dates.
  understand understand(text, video_map=None, provider=None): the owner's instruction read by the glossary's
             rules first (intents, what to avoid, platform, length, kind of video, style words); a model is
             asked only about words no rule read, as a closed choice of the glossary's ids.
  retrieval  relevant_cards(intents, kind, budget_chars): only the few cards that matter, short, for a 4B
             model's prompt - never the whole catalog (cards_prompt() gives them as one text block).
  models     knowledge/models.json: which model does which job; the Local / Paid / Mixed side of each routed task
             comes from ai_budget.routed_side, so the table cannot drift from the code.
  page       capabilities_html() / write_capabilities_page(): Help > What Cutroom Can Do, a plain page made from
             all of the above (it changes with every update, because the cards come from the catalog).

Nothing here is trained: knowledge is looked up, short and current. The owner's corrections reach the model as
examples through ai_learning (BRAIN), not through these files.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import html
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent
KNOWLEDGE_DIR = ROOT / "knowledge"
KINDS = ("bayan_long", "bayan_short", "family_moment", "motion_explainer", "recitation", "other")  # edit_brief's
KIND_WORDS = {"bayan_long": "a long Bayan", "bayan_short": "a short talk", "family_moment": "a family moment",
              "motion_explainer": "an explainer", "recitation": "a recitation", "other": "any video"}
ISLAMIC_KINDS = frozenset({"bayan_long", "bayan_short", "recitation"})
COSTS = ("fast", "medium", "slow")
COST_WORDS = {"fast": "fast (a timeline change)", "medium": "medium (seconds: it measures or draws)",
              "slow": "slow (a model, a render or the internet: up to minutes)"}
NEEDS = {"model": "a model on this PC", "paid": "a paid AI key (Paid or Mixed video only)",
         "network": "the internet", "owner": "the owner's own choice (not for AI plans)",
         "mask": "a person or object mask first", "engine": "Remotion or HyperFrames installed"}
NOTE_FIELDS = ("when", "not_when", "why", "where", "by_kind", "pairs_with", "limits")
CARD_FIELDS = NOTE_FIELDS + ("cost", "needs")
# Which Auto Edit goal an instruction asks for when it names several things (the bigger job first).
GOAL_ORDER = ("daily_short", "podcast", "documentary", "clean_talk", "polish", "captions")
# What a kind of video needs when the words name nothing (relevant_cards without intents).
KIND_INTENTS = {"bayan_long": ("clean_talk", "captions", "lower_third", "chapters"),
                "bayan_short": ("short_video", "hook", "captions", "word_captions"),
                "family_moment": ("family_video", "transitions", "color_grade"),
                "motion_explainer": ("motion_graphics", "kinetic_text", "callout"),
                "recitation": ("recitation", "captions"), "other": ("captions",)}
SHORT_FORM = frozenset({"youtube_shorts", "instagram_reels", "tiktok", "whatsapp_status"})


# ----------------------------------------------------------------------------- the data files
def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def families(folder: Path | None = None) -> list[dict]:
    """The card families (knowledge/cards/*.json), sorted by file name; each with its "file" name."""
    folder = Path(folder or KNOWLEDGE_DIR) / "cards"
    result = []
    for path in sorted(folder.glob("*.json")):
        data = _read(path)
        data["file"] = path.name
        result.append(data)
    return result


def glossary(folder: Path | None = None) -> dict:
    return _read(Path(folder or KNOWLEDGE_DIR) / "glossary.json")


def platforms(folder: Path | None = None) -> dict:
    return _read(Path(folder or KNOWLEDGE_DIR) / "platforms.json")["platforms"]


def model_rows(folder: Path | None = None) -> list[dict]:
    return list(_read(Path(folder or KNOWLEDGE_DIR) / "models.json")["rows"])


# ----------------------------------------------------------------------------- the registered commands
def _const(node):
    return node.value if isinstance(node, ast.Constant) else None


_EXTENSION_CACHE: dict = {}


def extension_commands(root: Path | None = None) -> dict[str, dict]:
    """The command-layer commands of the first-party extensions (extensions/<name>/), read from their source
    without running them: every dict literal with an "id" of the extension's prefix, a title and a "use_when"
    (the spec api.register_command takes). The window registers them when the extension starts; the brain
    knows them either way. Read again only when a file changed."""
    base = Path(root or ROOT) / "extensions"
    files = sorted(base.glob("*/extension.json")) + sorted(base.glob("*/*.py"))
    stamp = (str(base), tuple((str(path), path.stat().st_mtime_ns) for path in files))
    if _EXTENSION_CACHE.get("stamp") == stamp:
        return {key: dict(value) for key, value in _EXTENSION_CACHE["found"].items()}
    found: dict[str, dict] = {}
    for manifest_path in sorted(base.glob("*/extension.json")):
        try:
            manifest = _read(manifest_path)
        except (OSError, ValueError):
            continue
        folder = manifest_path.parent
        prefix = manifest.get("command_prefix") or re.sub(r"[^a-z]", "_", str(manifest.get("id") or folder.name))
        for source in sorted(folder.glob("*.py")):
            try:
                tree = ast.parse(source.read_text(encoding="utf-8"))
            except (OSError, SyntaxError, ValueError):
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Dict):
                    continue
                values = {_const(key): value for key, value in zip(node.keys, node.values) if key is not None}
                command_id = _const(values.get("id")) if "id" in values else None
                if (not isinstance(command_id, str) or not command_id.startswith(prefix + ".")
                        or "use_when" not in values or "title" not in values):
                    continue
                goals = values.get("goals")
                found[command_id] = {
                    "id": command_id, "title": _const(values["title"]) or command_id,
                    "description": _const(values.get("description")) or "", "use_when": _const(values["use_when"]) or "",
                    "params": [], "goals": [g for g in (_const(item) for item in getattr(goals, "elts", ())) if g],
                    "example": {}, "result": _const(values.get("result")) or "",
                    "destructive": bool(_const(values.get("destructive"))), "source": f"extension {folder.name}"}
    _EXTENSION_CACHE.update(stamp=stamp, found=found)
    return {key: dict(value) for key, value in found.items()}


def registered_commands(*, include_extensions: bool = True) -> dict[str, dict]:
    """Every command Cutroom has: the command layer's registry (Cutroom's own, and any extension the window has
    started), plus the first-party extensions' commands read from their source."""
    import command_catalog
    import command_layer
    command_catalog.install_commands()
    statics = extension_commands() if include_extensions else {}
    result = {}
    for key, spec in command_layer.REGISTRY.items():
        data = spec.as_dict()
        data["source"] = statics[key]["source"] if key in statics else "cutroom"
        data["live"] = True
        result[key] = data
    for key, data in statics.items():
        result.setdefault(key, {**data, "live": False})
    return result


def _owner_only() -> frozenset:
    try:
        from auto_plan import NOT_FOR_MODELS
    except Exception:  # noqa: BLE001 - the cards' own "owner" needs still apply
        return frozenset()
    return frozenset(NOT_FOR_MODELS)


# ----------------------------------------------------------------------------- cards
def _sentence(text: str, limit: int = 170) -> str:
    text = " ".join(str(text or "").split())
    end = text.find(". ")
    first = text if end < 0 else text[:end + 1]
    if len(first) <= limit:
        return first
    cut = first[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + " ..."


@dataclass
class Card:
    id: str
    title: str
    what: str
    use_when: str
    params: list = field(default_factory=list)
    goals: tuple = ()
    example: dict = field(default_factory=dict)
    family: str = ""
    family_title: str = ""
    cost: str = "fast"
    needs: tuple = ()
    notes: dict = field(default_factory=dict)
    owner_only: bool = False
    destructive: bool = False
    source: str = "cutroom"
    live: bool = True

    def has_notes(self) -> bool:
        """Whether an editor wrote judgment for it (more than the generated facts and the cost)."""
        return any(self.notes.get(key) for key in NOTE_FIELDS)

    def args_text(self) -> str:
        parts = []
        for param in self.params:
            name = param.get("name", "")
            if param.get("choices"):
                name += "=" + "|".join(str(choice) for choice in param["choices"][:6] if choice != "")
            elif not param.get("required", True) and param.get("default") not in (None, "", [], {}):
                name += f"={param['default']}"
            parts.append(name)
        return ", ".join(parts)

    def short(self, kind: str = "", max_chars: int = 520) -> str:
        """The card as one short entry for a small model, in this order while it fits: the limits (Islamic rules;
        always kept), the note for this kind of video, when, when not, then where, arguments, partners and cost.
        When it is too long the "what" sentence is shortened first."""
        notes = self.notes
        parts = []
        if notes.get("limits"):
            parts.append(f"Limits: {notes['limits']}")
        if kind and notes.get("by_kind", {}).get(kind):
            parts.append(f"For {KIND_WORDS.get(kind, kind)}: {notes['by_kind'][kind]}")
        parts.append(f"Use when: {notes.get('when') or _sentence(self.use_when, 200)}")
        if notes.get("not_when"):
            parts.append(f"Not when: {notes['not_when']}")
        head = f"- {self.id} ({self.title}): {_sentence(self.what)}"
        needed = len(head) + sum(len(part) + 2 for part in parts)
        if needed > max_chars:
            room = 170 - (needed - max_chars)
            head = f"- {self.id} ({self.title})" + (f": {_sentence(self.what, room)}" if room >= 40 else ".")
        optional = []
        if notes.get("where"):
            optional.append(f"Where: {notes['where']}")
        if self.params:
            optional.append(f"Args: {self.args_text()}")
        if notes.get("pairs_with"):
            optional.append("Goes with: " + ", ".join(notes["pairs_with"]))
        if self.cost != "fast":
            optional.append(f"Cost: {self.cost}")
        text = head
        for index, part in enumerate(parts + optional):
            keep = index == 0 and part.startswith("Limits:")  # A limit is never left out.
            if len(text) + len(part) + 2 > max_chars and not keep and part.startswith("Use when:"):
                room = max_chars - len(text) - len(" Use when: ") - len(" ...") - 3
                if room >= 40:  # "Use when" is shortened, never left out: the model must know when to use it.
                    part = "Use when: " + _sentence(part[len("Use when: "):], room)
            if len(text) + len(part) + 2 > max_chars and not keep:
                continue
            text += f" {part}." if not part.endswith(".") else f" {part}"
        return text

    def as_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "what": self.what, "use_when": self.use_when,
                "params": self.params, "goals": list(self.goals), "example": self.example, "family": self.family,
                "cost": self.cost, "needs": list(self.needs), "notes": self.notes, "owner_only": self.owner_only,
                "destructive": self.destructive, "source": self.source}


def cards(registry: dict | None = None, folder: Path | None = None) -> dict[str, Card]:
    """id -> Card for every registered command (a command without a family entry gets a card with no family, so
    the page still shows it; problems() reports it)."""
    registry = registered_commands() if registry is None else registry
    owner_only = _owner_only()
    entries: dict[str, tuple[dict, dict]] = {}
    for family in families(folder):
        for command_id, note in (family.get("commands") or {}).items():
            entries.setdefault(command_id, (family, note or {}))
    result = {}
    for command_id in sorted(registry):
        spec = registry[command_id]
        family, note = entries.get(command_id, ({}, {}))
        needs = tuple(note.get("needs") or ())
        result[command_id] = Card(
            id=command_id, title=spec.get("title", command_id), what=spec.get("description", ""),
            use_when=spec.get("use_when", ""), params=list(spec.get("params") or []),
            goals=tuple(spec.get("goals") or ()), example=dict(spec.get("example") or {}),
            family=family.get("id", ""), family_title=family.get("title", ""),
            cost=note.get("cost") or family.get("cost") or "fast", needs=needs,
            notes={key: note[key] for key in NOTE_FIELDS if note.get(key)},
            owner_only=command_id in owner_only or "owner" in needs, destructive=bool(spec.get("destructive")),
            source=spec.get("source", "cutroom"), live=bool(spec.get("live", True)))
    return result


def counts(registry: dict | None = None, folder: Path | None = None) -> dict:
    every = cards(registry, folder)
    gloss = glossary(folder)
    return {"cards": len(every), "with_notes": sum(card.has_notes() for card in every.values()),
            "families": len(families(folder)), "concepts": len(gloss["concepts"]), "styles": len(gloss["styles"]),
            "platforms": len(platforms(folder)), "model_rows": len(model_rows(folder))}


# ----------------------------------------------------------------------------- the completeness check
def problems(registry: dict | None = None, folder: Path | None = None) -> list[str]:
    """Everything that keeps the knowledge from being complete and true, in plain sentences (empty: all good)."""
    registry = registered_commands() if registry is None else registry
    found: list[str] = []
    seen: dict[str, str] = {}
    family_ids = set()
    for family in families(folder):
        name = family["file"]
        for key in ("id", "title", "about"):
            if not str(family.get(key) or "").strip():
                found.append(f"knowledge/cards/{name} has no '{key}'.")
        if family.get("id") and name != f"{family['id']}.json":
            found.append(f"knowledge/cards/{name}: the file name should be {family['id']}.json.")
        family_ids.add(family.get("id"))
        if family.get("cost", "fast") not in COSTS:
            found.append(f"knowledge/cards/{name}: cost must be one of {', '.join(COSTS)}.")
        commands = family.get("commands") or {}
        if not commands:
            found.append(f"knowledge/cards/{name} lists no command.")
        for command_id, note in commands.items():
            where = f"knowledge/cards/{name}, {command_id}"
            if command_id in seen:
                found.append(f"{command_id} has a card in both {seen[command_id]} and {name}.")
            seen[command_id] = name
            if command_id not in registry:
                found.append(f"{where}: no such command (renamed or removed?) - change or remove the card.")
            if not isinstance(note, dict):
                found.append(f"{where}: the card must be an object.")
                continue
            for key in sorted(set(note) - set(CARD_FIELDS)):
                found.append(f"{where}: unknown field '{key}' (fields: {', '.join(CARD_FIELDS)}).")
            if note.get("cost", "fast") not in COSTS:
                found.append(f"{where}: cost must be one of {', '.join(COSTS)}.")
            for need in note.get("needs") or ():
                if need not in NEEDS:
                    found.append(f"{where}: unknown need '{need}' (one of {', '.join(NEEDS)}).")
            for kind in (note.get("by_kind") or {}):
                if kind not in KINDS:
                    found.append(f"{where}: unknown video kind '{kind}' (one of {', '.join(KINDS)}).")
            for other in note.get("pairs_with") or ():
                if other not in registry:
                    found.append(f"{where}: goes with '{other}', which is not a command.")
    for command_id in sorted(set(registry) - set(seen)):
        found.append(f"No card for the command {command_id}: add it to one file in knowledge/cards/ "
                     "(at least {\"" + command_id + "\": {}}; editor notes for an important one).")
    found += _glossary_problems(registry, family_ids, folder)
    return found


def _glossary_problems(registry: dict, family_ids: set, folder: Path | None) -> list[str]:
    from ui_command_catalog import UI_COMMANDS
    found = []
    try:
        from auto_plan import GOALS
    except Exception:  # noqa: BLE001
        GOALS = {key: None for key in GOAL_ORDER}
    gloss = glossary(folder)
    known_platforms = platforms(folder)
    ids = [concept.get("id") for concept in gloss["concepts"]]
    for duplicate in sorted({item for item in ids if ids.count(item) > 1}):
        found.append(f"The glossary has the concept '{duplicate}' twice.")
    for concept in gloss["concepts"]:
        where = f"glossary concept '{concept.get('id')}'"
        for key in ("id", "term", "means", "pro"):
            if not str(concept.get(key) or "").strip():
                found.append(f"{where} has no '{key}'.")
        words = concept.get("words") or {}
        if not any(words.get(language) for language in ("en", "roman_ur", "ur")):
            found.append(f"{where} has no trigger words.")
        for language, patterns in words.items():
            for pattern in [*patterns, *(concept.get("weak_words") or [])]:
                try:
                    re.compile(pattern)
                except re.error as error:
                    found.append(f"{where}: the {language} word '{pattern}' is not a valid pattern ({error}).")
        for tool in concept.get("tools") or ():
            if tool not in registry:
                found.append(f"{where} names the tool '{tool}', which is not a command.")
        for key in concept.get("ui") or ():
            if key not in UI_COMMANDS:
                found.append(f"{where} names the menu command '{key}', which does not exist.")
        if not concept.get("tools") and not concept.get("ui"):
            found.append(f"{where} names no tool and no menu command.")
        for family in concept.get("families") or ():
            if family not in family_ids:
                found.append(f"{where} names the family '{family}', which has no file in knowledge/cards/.")
        for kind in concept.get("kinds") or ():
            if kind not in KINDS:
                found.append(f"{where}: unknown video kind '{kind}'.")
        if concept.get("goal") and concept["goal"] not in GOALS:
            found.append(f"{where}: the goal '{concept['goal']}' is not an Auto Edit goal.")
        if concept.get("platform") and concept["platform"] not in known_platforms:
            found.append(f"{where}: the platform '{concept['platform']}' is not in knowledge/platforms.json.")
    for style in gloss["styles"]:
        for pattern in style.get("words") or ():
            try:
                re.compile(pattern)
            except re.error as error:
                found.append(f"Style '{style.get('id')}': '{pattern}' is not a valid pattern ({error}).")
        for key in style.get("sets") or {}:
            if key not in ("energy", "graphics", "mood", "captions", "look"):
                found.append(f"Style '{style.get('id')}' sets the unknown field '{key}'.")
    for key, platform in known_platforms.items():
        for field_name in ("title", "aspect", "size", "max_s", "usual_s", "facts", "sources"):
            if not platform.get(field_name):
                found.append(f"Platform '{key}' has no '{field_name}'.")
        for source in platform.get("sources") or ():
            if not (str(source.get("url", "")).startswith("https://") and source.get("kind") in
                    ("official", "secondary") and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(source.get("read", "")))):
                found.append(f"Platform '{key}': each source needs an https url, kind and the date read.")
    for row in model_rows(folder):
        if not (row.get("job") and row.get("local") and row.get("paid") and (row.get("task") or row.get("side"))):
            found.append(f"Model row '{row.get('job')}' needs job, local, paid and a task or a side.")
    return found


# ----------------------------------------------------------------------------- understanding an instruction
_URDU_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_TOKEN = re.compile(r"[\w']+|[,.;:!?،۔]")
NEG_BEFORE = {"no", "not", "without", "dont", "don't", "never", "bina", "baghair", "bagair", "بغیر", "بنا", "بِنا"}
NEG_AFTER = {"nahi", "nahin", "nai", "mat", "na", "baghair", "bagair", "بغیر", "نہیں", "مت", "نہ"}
NEG_GAP_BEFORE = {"any", "the", "a", "koi", "kisi", "kuch"}
NEG_GAP_AFTER = {"ke", "ki", "ka", "ko", "bilkul", "to", "bhi", "کے", "کی", "بالکل", "بھی"}
ROMAN_URDU = set("""ko ka ki ke se mein bana banao banado karo kar karna do dein dena sath saath wala wali isko isse
iska iski yeh ye hai hain aur bhi sirf zara thora thoda chahiye lagao laga lagana daal dalo nahi nahin mat bina
achi acha accha kuch jaldi kardo krdo kr ho hona tha thi mujhe hum bas hata hatao hatado nikal nikalo dalna
lagado liye lie liya poora pura pe par""".split())
FILLER = ROMAN_URDU | set("""a an the it this that these my our your his her its to for with and or of in on at by as be
is are please make do edit video videos clip it's into some more less very really just like also so me us i we you
can could would should want need give put use add keep version style look way kind type ok okay thanks thank about
around nearly then from all one ہے ہیں کو کے کی کا سے میں اور یہ اس ذرا تھوڑا کریں کرو کردیں کر دیں بنائیں بناؤ بنا
دو ویڈیو والی والا ایڈٹ ایڈیٹ ساتھ لیے لئے اسے اس کو""".split())
_NUMBERS = {"one": 1, "ek": 1, "aik": 1, "two": 2, "do": 2, "three": 3, "teen": 3, "four": 4, "char": 4, "chaar": 4,
            "five": 5, "panch": 5, "paanch": 5, "ten": 10, "das": 10, "fifteen": 15, "pandrah": 15, "twenty": 20,
            "bees": 20, "thirty": 30, "tees": 30, "forty": 40, "chalees": 40, "fifty": 50, "pachas": 50,
            "pachaas": 50, "sixty": 60, "saath": 60, "ninety": 90, "nabbe": 90, "half": 0.5, "aadha": 0.5,
            "adha": 0.5, "dedh": 1.5, "dhai": 2.5, "ایک": 1, "دو": 2, "تین": 3, "چار": 4, "پانچ": 5, "دس": 10,
            "پندرہ": 15, "بیس": 20, "تیس": 30, "چالیس": 40, "پچاس": 50, "ساٹھ": 60, "نوے": 90, "آدھا": 0.5,
            "ڈیڑھ": 1.5, "ڈھائی": 2.5}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted(map(re.escape, _NUMBERS), key=len, reverse=True)) + ")"
_UNIT_S = r"(?:seconds?|secs?|sec|s|sekand|سیکنڈ)"
_UNIT_M = r"(?:minutes?|mins?|mint|m|منٹ)"
_LENGTH = re.compile(rf"(?<!\w)(?:(under|less\s+than|max(?:imum)?|at\s+most|up\s+to|tak)\s+)?{_NUM}"
                     rf"(?:\s*(?:-|to|se|سے)\s*{_NUM})?\s*({_UNIT_M}|{_UNIT_S})(?!\w)", re.IGNORECASE)


def _number(text: str) -> float:
    text = text.casefold()
    return float(text) if re.fullmatch(r"\d+(?:\.\d+)?", text) else float(_NUMBERS.get(text, 0))


def _pattern(fragment: str) -> re.Pattern:
    return re.compile(rf"(?<![\w])(?:{fragment})(?![\w])", re.IGNORECASE)


def _compiled(gloss: dict):
    concepts, styles = [], []
    for concept in gloss["concepts"]:
        for language, fragments in (concept.get("words") or {}).items():
            for fragment in fragments:
                concepts.append((concept["id"], _pattern(fragment), False))
        for fragment in concept.get("weak_words") or ():
            concepts.append((concept["id"], _pattern(fragment), True))
    for style in gloss["styles"]:
        for fragment in style.get("words") or ():
            styles.append((style, _pattern(fragment)))
    return concepts, styles


def detect_language(text: str) -> str:
    """"ur" (Urdu script), "roman_ur" (Urdu in Latin letters) or "en"."""
    if re.search(r"[؀-ۿ]", text):
        return "ur"
    words = {word.casefold() for word in re.findall(r"[A-Za-z']+", text)}
    return "roman_ur" if words & ROMAN_URDU else "en"


def _negated(text: str, start: int, end: int) -> bool:
    before = [token.casefold() for token in _TOKEN.findall(text[:start])][-3:]
    after = [token.casefold() for token in _TOKEN.findall(text[end:])][:3]
    if before and before[-1] in NEG_BEFORE:
        return True
    if len(before) >= 2 and before[-2] in NEG_BEFORE and before[-1] in NEG_GAP_BEFORE:
        return True
    if after and after[0] in NEG_AFTER:
        return True
    return len(after) >= 2 and after[0] in NEG_GAP_AFTER and after[1] in NEG_AFTER


def _length(text: str) -> tuple[float, list]:
    match = _LENGTH.search(text)
    if not match:
        return 0.0, []
    limit, first, second, unit = match.group(1), match.group(2), match.group(3), match.group(4)
    scale = 60.0 if re.fullmatch(_UNIT_M, unit, re.IGNORECASE) else 1.0
    low, high = _number(first) * scale, (_number(second) * scale if second else 0.0)
    if not low:
        return 0.0, []
    high = max(low, high) if high else low
    low = 0.0 if limit else low
    return round(min(high, 43200.0), 1), [round(low, 1), round(min(high, 43200.0), 1)]


def _map_facts(video_map) -> dict:
    """What a Video Map (video_map.build, a dict) says about the kind of video, the shape and the recitation."""
    if not isinstance(video_map, dict):
        return {}
    media = video_map.get("media") or {}
    duration = int(media.get("duration_ms") or 0)
    width, height = int(media.get("width") or 0), int(media.get("height") or 0)
    segments = video_map.get("segments") or []
    protected = video_map.get("protected") or []
    protected_ms = sum(max(0, int(item.get("end_ms", 0)) - int(item.get("start_ms", 0)))
                       for item in protected if isinstance(item, dict))
    facts = {"duration_ms": duration, "aspect": ("9:16" if height > width else "16:9" if width > height else "1:1")
             if width and height else "", "speech": bool(segments), "recitation": bool(protected)}
    if duration and protected_ms > duration / 2:
        facts["kind"] = "recitation"
    elif segments and duration >= 10 * 60_000:
        facts["kind"] = "bayan_long"
    elif not segments and duration and duration <= 5 * 60_000:
        facts["kind"] = "family_moment"
    return facts


def understand(text: str, video_map=None, provider=None, *, cancel_event=None, folder: Path | None = None) -> dict:
    """The owner's instruction read: {"text", "language", "intents" (glossary ids, in the order said), "avoid"
    (ids said with "no / bina / nahi"), "platform", "aspect", "length_s" (0: not said), "target_s" ([min, max]
    or []), "kind" (KINDS or ""), "style_words", "style" ({energy, graphics, mood, captions, look}), "goal" (an
    Auto Edit goal or ""), "families", "cards" (the relevant card ids), "read", "unread", "by_model", "notes",
    "summary"}. Rules and the glossary first; ``provider`` (a model) is asked only about the words no rule read,
    as a closed choice of the glossary's ids. ``video_map``: a Video Map (video_map.build) for the kind and
    shape of the video."""
    gloss = glossary(folder)
    known = {concept["id"]: concept for concept in gloss["concepts"]}
    concept_patterns, style_patterns = _compiled(gloss)
    raw = " ".join(str(text or "").split())
    plain = raw.translate(_URDU_DIGITS)
    covered = [False] * len(plain)
    hits: list[tuple[int, str, bool]] = []      # (position, concept id, weak)
    avoid: list[str] = []
    read: list[str] = []
    for concept_id, pattern, weak in concept_patterns:
        for match in pattern.finditer(plain):
            for index in range(match.start(), match.end()):
                covered[index] = True
            if match.group(0) not in read:
                read.append(match.group(0))
            if _negated(plain, match.start(), match.end()):
                if concept_id not in avoid:
                    avoid.append(concept_id)
            else:
                hits.append((match.start(), concept_id, weak))
    hits.sort()
    intents: list[str] = []
    for _position, concept_id, weak in hits:
        if concept_id not in intents and concept_id not in avoid and not weak:
            intents.append(concept_id)
    style: dict = {}
    style_words: list[str] = []
    by_concepts = list(covered)  # A style word inside a concept's words ("light" of "light leak") is not a style.
    for style_entry, pattern in style_patterns:
        for match in pattern.finditer(plain):
            if any(by_concepts[match.start():match.end()]):
                continue
            for index in range(match.start(), match.end()):
                covered[index] = True
            if _negated(plain, match.start(), match.end()):
                continue
            if style_entry["id"] not in style_words:
                style_words.append(style_entry["id"])
            for key, value in style_entry.get("sets", {}).items():
                style.setdefault(key, value)
            read.append(match.group(0))
    length_s, target = _length(plain)
    for match in _LENGTH.finditer(plain):
        for index in range(match.start(), match.end()):
            covered[index] = True
        read.append(match.group(0))
        break
    unread = [match.group(0) for match in re.finditer(r"[\w']+", plain)
              if not any(covered[match.start():match.end()]) and match.group(0).casefold() not in FILLER
              and not match.group(0).isdigit() and len(match.group(0)) >= 3]
    result = {"text": raw, "language": detect_language(raw), "intents": intents, "avoid": avoid, "platform": "",
              "aspect": "", "length_s": length_s, "target_s": target, "kind": "", "style_words": style_words,
              "style": style, "goal": "", "families": [], "cards": [], "read": read, "unread": unread,
              "by_model": [], "notes": []}
    weak_platform = next((known[concept_id].get("platform") for _p, concept_id, weak in hits if weak), "")
    if unread and provider is not None:
        _ask_model(result, provider, known, cancel_event=cancel_event)
    _resolve(result, known, weak_platform, _map_facts(video_map), folder)
    return result


def _resolve(result: dict, known: dict, weak_platform: str, facts: dict, folder: Path | None) -> None:
    """Platform, aspect, kind, goal, length and the tool families from the intents (and the Video Map)."""
    intents = result["intents"]
    all_platforms = platforms(folder)
    if not result["platform"]:
        result["platform"] = next((known[item]["platform"] for item in intents if known[item].get("platform")),
                                  "") or weak_platform
    if not result["aspect"]:
        result["aspect"] = next((known[item]["aspect"] for item in intents if known[item].get("aspect")), "")
    if not result["aspect"] and result["platform"]:
        result["aspect"] = all_platforms[result["platform"]]["aspect"]
    if not result["aspect"] and facts.get("aspect"):
        result["aspect"] = facts["aspect"]
        result["notes"].append(f"The shape is the video's own ({facts['aspect']}).")
    short_form = result["platform"] in SHORT_FORM or result["aspect"] == "9:16"
    if not result["kind"]:
        kinds = [kind for item in intents for kind in known[item].get("kinds", ())]
        if "bayan_long" in kinds and "bayan_short" in kinds:  # A Bayan: long or short by what else was said.
            short = short_form or (0 < result["length_s"] <= 180)
            if not short and not any(known[item].get("platform") == "youtube_long" for item in intents):
                short = facts.get("kind") != "bayan_long" and 0 < facts.get("duration_ms", 0) <= 180_000
            kinds = ["bayan_short" if short else "bayan_long"]
        elif short_form and "bayan_long" in kinds:
            kinds = ["bayan_short"]
        if kinds:
            result["kind"] = kinds[0]
        elif facts.get("kind"):
            result["kind"] = facts["kind"]
            result["notes"].append(f"The kind of video comes from the video itself: {KIND_WORDS[facts['kind']]}.")
        if result["kind"] == "bayan_long" and short_form:
            result["kind"] = "bayan_short"
    if facts.get("recitation"):
        result["notes"].append("The video has recitation: it is protected (no cut, no speed change, no music, no "
                               "zoom over it).")
    goals = [known[item]["goal"] for item in intents if known[item].get("goal")]
    if result["platform"] in SHORT_FORM:
        goals.append("daily_short")
    result["goal"] = next((goal for goal in GOAL_ORDER if goal in goals), "")
    if not result["target_s"]:
        if result["platform"]:
            low, high = all_platforms[result["platform"]]["usual_s"]
            if result["kind"] == "bayan_short" and result["platform"] in SHORT_FORM:
                low, high = 30, 60
            result["target_s"] = [low, high]
    families_seen: list[str] = []
    for item in intents:
        for family in known[item].get("families", ()):
            if family not in families_seen:
                families_seen.append(family)
    result["families"] = families_seen
    if "music" in result["intents"] and result["kind"] in ISLAMIC_KINDS:
        result["notes"].append("An Islamic video uses no ordinary music (decision 60); a nasheed is allowed.")
    picked = relevant_cards(intents, result["kind"], budget_chars=2400, platform=result["platform"],
                            avoid=result["avoid"], max_cards=8, folder=folder)
    result["cards"] = [entry["id"] for entry in picked]
    words = [known[item]["term"] for item in intents[:4]]
    shape = f", {result['aspect']}" if result["aspect"] else ""
    low, high = (result["target_s"] or [0, 0])[:2]
    span = "" if not result["target_s"] else f", {high:g} s" if low == high else f", {low:g}-{high:g} s"
    kind = f" ({KIND_WORDS[result['kind']]})" if result["kind"] else ""
    avoid = (" Not: " + ", ".join(known[item]["term"] for item in result["avoid"]) + ".") if result["avoid"] else ""
    result["summary"] = ((", ".join(words) or "No editing words found") + kind + shape + span + "." + avoid)


def instruction_schema(concept_ids, platform_ids) -> dict:
    """The closed question about the unread words: a free "why" first (reason free, constrain late), then only
    ids that exist."""
    return {"type": "object", "additionalProperties": False,
            "required": ["why", "intents", "avoid", "platform", "kind", "length_s"],
            "properties": {"why": {"type": "string", "maxLength": 300},
                           "intents": {"type": "array", "maxItems": 6,
                                       "items": {"type": "string", "enum": list(concept_ids)}},
                           "avoid": {"type": "array", "maxItems": 4,
                                     "items": {"type": "string", "enum": list(concept_ids)}},
                           "platform": {"type": "string", "enum": ["", *platform_ids]},
                           "kind": {"type": "string", "enum": ["", *KINDS]},
                           "length_s": {"type": "number", "minimum": 0, "maximum": 43200}}}


INSTRUCTION_SYSTEM = ("You read a video editor's short instruction (English, Urdu or Roman Urdu). Cutroom already "
                      "read some words; say what the other words ask for, then choose only from the ids offered. "
                      "Answer with one JSON object that follows the schema; use [] or \"\" for anything not said.")


def _ask_model(result: dict, provider, known: dict, *, cancel_event=None) -> None:
    import auto_plan
    platform_ids = sorted(platforms())
    lines = [f"The instruction: \"{result['text']}\"",
             "Cutroom already read: " + (", ".join(f'"{word}"' for word in result["read"]) or "nothing") + ".",
             "Words it could not read: " + ", ".join(f'"{word}"' for word in result["unread"]) + ".",
             "Intent ids: " + "; ".join(f"{key} = {concept['term']}" for key, concept in known.items()),
             "Platforms: " + ", ".join(platform_ids) + ". Kinds: " + ", ".join(KINDS) + "."]
    try:
        answer = auto_plan.ask(provider, INSTRUCTION_SYSTEM, "\n".join(lines),
                               instruction_schema(list(known), platform_ids), cancel_event=cancel_event,
                               what="the instruction")
    except Exception:  # noqa: BLE001 - the rules' reading stands on its own
        if cancel_event is not None and cancel_event.is_set():
            raise
        result["notes"].append("The model could not read the other words; the rules' reading is used.")
        return
    if not isinstance(answer, dict):
        return
    for key in ("intents", "avoid"):
        for item in answer.get(key) or ():
            if item in known and item not in result[key] and item not in result["avoid" if key == "intents"
                                                                                     else "intents"]:
                result[key].append(item)
                result["by_model"].append(f"{key}:{item}")
    if answer.get("platform") in platforms() and not result["platform"]:
        result["platform"] = answer["platform"]
        result["by_model"].append("platform")
    if answer.get("kind") in KINDS and not result["kind"]:
        result["kind"] = answer["kind"]
        result["by_model"].append("kind")
    try:
        length = float(answer.get("length_s") or 0)
    except (TypeError, ValueError):
        length = 0.0
    if 0 < length <= 43200 and not result["length_s"]:
        result["length_s"] = round(length, 1)
        result["target_s"] = [round(length, 1), round(length, 1)]
        result["by_model"].append("length_s")


# ----------------------------------------------------------------------------- retrieval for planners
def relevant_cards(intents, kind: str = "", budget_chars: int = 1800, *, platform: str = "", avoid=(),
                   for_models: bool = True, max_cards: int = 10, registry: dict | None = None,
                   folder: Path | None = None) -> list[dict]:
    """The few cards that matter for these intents (glossary ids, most important first) and this kind of video,
    each as short text, best first, all together at most ``budget_chars``: [{"id", "family", "text", "score"}].
    ``for_models``: only commands an AI plan may use now (registered in this session, not owner-only)."""
    gloss = glossary(folder)
    known = {concept["id"]: concept for concept in gloss["concepts"]}
    every = cards(registry, folder)
    intents = [item for item in (intents or ()) if item in known] or list(KIND_INTENTS.get(kind, ()))
    avoided = {tool for item in (avoid or ()) if item in known for tool in known[item].get("tools", ())}
    scores: dict[str, float] = {}

    def add(command_id, value):
        if command_id in every:
            scores[command_id] = scores.get(command_id, 0.0) + value

    for position, item in enumerate(intents):
        weight = 1.0 if position == 0 else 0.8 if position < 3 else 0.6
        for rank, tool in enumerate(known[item].get("tools", ())):
            add(tool, (10.0 - min(rank, 8) * 0.8) * weight)
        for family in known[item].get("families", ()):
            for card in every.values():
                if card.family == family:
                    add(card.id, (1.5 if card.has_notes() else 0.3) * weight)
    for card in every.values():
        if kind and card.notes.get("by_kind", {}).get(kind) and card.id in scores:
            add(card.id, 2.0)
    if kind in ISLAMIC_KINDS or any(known[item].get("islamic") for item in intents):
        add("media.protect_ranges", 12.0)  # Recitation is found and protected before any other edit.
    if platform in SHORT_FORM:
        add("clip.reframe", 1.0)
    for command_id in list(scores):
        for other in every[command_id].notes.get("pairs_with", ()):
            if scores[command_id] >= 6:
                add(other, 1.0)
    # Never pushed out by longer cards: recitation's protection on an Islamic video, and the first tool of the
    # first two intents (a kind's main tools: chapters for a long Bayan, a Short's reframe ...).
    musts = ["media.protect_ranges"] if "media.protect_ranges" in scores and (
        kind in ISLAMIC_KINDS or any(known[item].get("islamic") for item in intents)) else []
    for item in intents[:2]:  # The first tool of each a model may use now.
        musts += [tool for tool in known[item].get("tools", ()) if tool in scores and (
            not for_models or (not every[tool].owner_only and every[tool].live))][:1]
    picked, used = [], 0
    for command_id in sorted(scores, key=lambda key: (key not in musts, musts.index(key) if key in musts else 0,
                                                      -scores[key], key)):
        card = every[command_id]
        if for_models and (card.owner_only or not card.live):
            continue
        if command_id in avoided:
            continue
        text = card.short(kind)
        if used + len(text) + 1 > budget_chars:
            room = budget_chars - used - 1
            if picked and (command_id not in musts or room < 120):
                continue
            text = card.short(kind, max_chars=max(120, room))  # A must is shortened to fit, never left out.
        picked.append({"id": command_id, "family": card.family, "text": text, "score": round(scores[command_id], 2)})
        used += len(text) + 1
        if len(picked) >= max_cards:
            break
    return picked


def cards_prompt(intents, kind: str = "", budget_chars: int = 1800, **options) -> str:
    """relevant_cards() as one text block for a planner's prompt."""
    picked = relevant_cards(intents, kind, budget_chars=budget_chars, **options)
    if not picked:
        return ""
    return "Tools that fit this edit (use these command ids):\n" + "\n".join(entry["text"] for entry in picked)


def concepts_prompt(intents, budget_chars: int = 700, folder: Path | None = None) -> str:
    """What the instruction's words mean and how professionals do them, short."""
    known = {concept["id"]: concept for concept in glossary(folder)["concepts"]}
    lines, used = [], 0
    for item in intents or ():
        if item not in known:
            continue
        line = f"- {known[item]['term']}: {known[item]['means']} Good practice: {known[item]['pro']}"
        if used + len(line) > budget_chars and lines:
            break
        lines.append(line[:budget_chars])
        used += len(line) + 1
    return ("What the words mean:\n" + "\n".join(lines)) if lines else ""


# ----------------------------------------------------------------------------- model routing
# Where a job that is not one of AISettings' routed tasks runs, per video mode: "local" always on this PC; "paid"
# only with a paid key (nothing in a Local video); "mode" follows the video (the paid AI in Paid and Mixed).
FIXED_SIDES = {"local": {"local": "local", "paid": "local", "mixed": "local"},
               "paid": {"local": "none", "paid": "paid", "mixed": "paid"},
               "mode": {"local": "local", "paid": "paid", "mixed": "paid"}}


def model_routing(folder: Path | None = None) -> list[dict]:
    """knowledge/models.json with each routed task's side per mode from ai_budget.routed_side."""
    from ai_budget import MODES, routed_side
    rows = []
    for row in model_rows(folder):
        row = dict(row)
        if row.get("task"):
            row["sides"] = {mode: routed_side(row["task"], mode) for mode in MODES}
        else:
            row["sides"] = dict(FIXED_SIDES[row.get("side", "local")])
        rows.append(row)
    return rows


# ----------------------------------------------------------------------------- Help > What Cutroom Can Do
def _colours() -> dict:
    try:
        import ui_theme
        names = {"bg": "surface.window", "panel": "surface.panel", "text": "text.primary", "muted": "text.muted",
                 "accent": "accent.line", "line": "line.default", "warn": "state.warning"}
        return {key: ui_theme.color(token).name() for key, token in names.items()}
    except Exception:  # noqa: BLE001 - a page without the app's theme still reads
        return {"bg": "#20242b", "panel": "#262b33", "text": "#e6eaf0", "muted": "#a7b0bd", "accent": "#70acf0",
                "line": "#3a424e", "warn": "#f0b45c"}


def capabilities_html(registry: dict | None = None, folder: Path | None = None) -> str:
    """The plain page: every tool by family with what it does and when to use it, the words, the platforms and
    which model does which job. Made from the cards, so it is current after every update."""
    from ui_command_catalog import UI_COMMANDS
    esc = html.escape
    every = cards(registry, folder)
    gloss = glossary(folder)
    numbers = counts(registry, folder)
    colours = _colours()
    out = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><title>What Cutroom Can Do</title><style>",
           f"body{{background:{colours['bg']};color:{colours['text']};font:15px/1.5 'Segoe UI',sans-serif;"
           "max-width:1000px;margin:0 auto;padding:16px}",
           f"h1,h2{{color:{colours['accent']}}} h3{{margin:14px 0 2px;font-size:15px}}",
           f".muted,small{{color:{colours['muted']}}} .warn{{color:{colours['warn']}}}",
           f"table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid {colours['line']};padding:4px 6px;"
           "vertical-align:top;text-align:left}",
           f".card{{background:{colours['panel']};padding:6px 10px;margin:6px 0;border-radius:6px}}",
           "code{font-family:Consolas,monospace}</style></head><body>",
           "<h1>What Cutroom Can Do</h1>",
           f"<p>{numbers['cards']} tools in {numbers['families']} groups ({numbers['with_notes']} with an editor's "
           f"advice), {numbers['concepts']} editing words, {numbers['platforms']} platforms. This page is made from "
           "Cutroom's own command list, so it changes with every update.</p>",
           "<p class='muted'>How Cutroom's AI uses it: it reads your instruction with these words, takes only the "
           "few tools that fit, and chooses among them. Every AI edit has a recovery checkpoint and one undo.</p>",
           "<h2>Which AI does which job</h2><table><tr><th>Job</th><th>On this PC</th><th>Paid AI</th>"
           "<th>Local / Paid / Mixed video</th></tr>"]
    for row in model_routing(folder):
        sides = " / ".join(row["sides"][mode] for mode in ("local", "paid", "mixed"))
        out.append(f"<tr><td>{esc(row['job'])}</td><td>{esc(row['local'])}</td><td>{esc(row['paid'])}</td>"
                   f"<td>{esc(sides)}</td></tr>")
    out.append("</table><h2>Platforms</h2><table><tr><th>Platform</th><th>Shape</th><th>Longest</th>"
               "<th>Usual</th><th>Facts</th></tr>")
    for platform in platforms(folder).values():
        sources = ", ".join(f"<a href='{esc(source['url'])}'>{esc(source['kind'])}</a>"
                            for source in platform["sources"])
        out.append(f"<tr><td>{esc(platform['title'])}</td><td>{esc(platform['aspect'])}</td>"
                   f"<td>{_clock(platform['max_s'])}</td><td>{platform['usual_s'][0]}-{platform['usual_s'][1]} s"
                   f"</td><td>{' '.join(esc(fact) for fact in platform['facts'])} <small>({sources}; checked "
                   f"{esc(platform['sources'][0]['read'])})</small></td></tr>")
    out.append("</table><h2>Editing words</h2>")
    for concept in gloss["concepts"]:
        tools = ", ".join(f"<code>{esc(tool)}</code>" for tool in concept.get("tools", ()))
        menus = ", ".join(esc(key.replace("_", " ")) for key in concept.get("ui", ()))
        out.append(f"<div class='card'><b>{esc(concept['term'])}</b>: {esc(concept['means'])}<br>"
                   f"<span class='muted'>Good practice: {esc(concept['pro'])}</span><br><small>Tools: "
                   f"{tools or menus}</small></div>")
    by_family: dict[str, list[Card]] = {}
    for card in every.values():
        by_family.setdefault(card.family, []).append(card)
    for family in families(folder):
        out.append(f"<h2>{esc(family['title'])}</h2><p class='muted'>{esc(family['about'])}</p>")
        for card in by_family.get(family["id"], []):
            out.append(_card_html(card))
    if by_family.get(""):
        out.append("<h2>Not yet described</h2>")
        out += [_card_html(card) for card in by_family[""]]
    out.append("<h2>Menu commands</h2><table><tr><th>Menu command</th><th>What it does</th><th>Use when</th></tr>")
    for key in sorted(UI_COMMANDS):
        description, use_when = UI_COMMANDS[key]
        out.append(f"<tr><td>{esc(key.replace('_', ' '))}</td><td>{esc(description.lstrip('$ '))}</td>"
                   f"<td>{esc(use_when)}</td></tr>")
    out.append("</table></body></html>")
    return "\n".join(out)


def _clock(seconds) -> str:
    seconds = int(seconds)
    if seconds >= 3600:
        return f"{seconds / 3600:g} h"
    return f"{seconds // 60} min" if seconds % 60 == 0 and seconds >= 60 else f"{seconds} s"


def _card_html(card: Card) -> str:
    esc = html.escape
    notes = card.notes
    rows = [f"<h3>{esc(card.title)} <small><code>{esc(card.id)}</code></small></h3>{esc(card.what)}"]
    rows.append(f"<br><b>Use when:</b> {esc(notes.get('when') or card.use_when)}")
    for key, label in (("not_when", "Not when"), ("why", "Why"), ("where", "Where"), ("limits", "Limits")):
        if notes.get(key):
            rows.append(f"<br><b>{label}:</b> {esc(notes[key])}")
    for kind, text in (notes.get("by_kind") or {}).items():
        rows.append(f"<br><b>For {esc(KIND_WORDS.get(kind, kind))}:</b> {esc(text)}")
    if notes.get("pairs_with"):
        rows.append("<br><b>Goes with:</b> " + ", ".join(f"<code>{esc(item)}</code>" for item in notes["pairs_with"]))
    extra = [COST_WORDS[card.cost]] + [NEEDS[need] for need in card.needs]
    if card.owner_only:
        extra.append("only by your own click (AI plans do not use it)")
    if card.source != "cutroom":
        extra.append(card.source)
    rows.append(f"<br><small>{esc('; '.join(extra))}</small>")
    return "<div class='card'>" + "".join(rows) + "</div>"


def write_capabilities_page(folder, registry: dict | None = None) -> Path:
    """Write the page as <folder>/what-cutroom-can-do.html and return its path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "what-cutroom-can-do.html"
    target.write_text(capabilities_html(registry), encoding="utf-8")
    return target


__all__ = ["Card", "KINDS", "COSTS", "NEEDS", "families", "glossary", "platforms", "model_rows",
           "extension_commands", "registered_commands", "cards", "counts", "problems", "detect_language",
           "understand", "instruction_schema", "relevant_cards", "cards_prompt", "concepts_prompt", "model_routing",
           "capabilities_html", "write_capabilities_page"]
