"""The generation gate: what Cutroom may ask an AI model to make for this owner (deep research of 13 November 2026,
report 03 sections 2.6 and 2.8, combined report rank 25 and section 5; open questions 27-29 with their defaults).

Every generation request passes here BEFORE any money is spent, and every result passes here before it is placed.

  Rules      resources/generation_rules.json (the owner may edit it): classes of subjects with a verdict, a plain
             reason and words in English, Urdu, Arabic and Roman Urdu. Verdicts:
               never    prophets, Companions and angels; the Divine; the Hereafter; real holy places; text in the
                        picture (letters, calligraphy, Quran text); changes to recitation; music; lip sync, avatars
                        and voice clones. No switch turns these on.
               blocked  people (faces, hands, silhouettes, crowds) and animals - off by default; the owner's own
                        switches "allow_people" / "allow_animals" (<data>/ai/generation.json) can turn one on.
               caution  made-up mosque architecture: allowed, with a note (it is labelled AI-made when published).
             Safe classes (nature and skies, patterns, textures, maps, extending a shot, filling to 9:16, removing an
             object, nature sounds) are named in the answer so the owner sees what was understood.
  Prompts    check_prompt(prompt, kind): whole words (an English word with its plural; an Urdu / Arabic word with
             or without al- / wa- / bi- / li- / fa- / ka- and a short ending). Negated words ("no people", "without
             text", "لوگوں کے بغیر", "بدون ناس") do not count, up to the next comma, "but", "and" or "with".
             Conservative: words that only suggest people (a market, a busy street, praying) count as people, and
             any name of a holy place counts, even in a stylised prompt. The answer carries the prompt to send,
             with "no people, no animals, no text, no real holy places..." added for what is blocked. A SOUND is
             allowed only when it names a nature sound (wind, rain, water, birds, fire ...; decision R29 of 14
             November) - nothing musical, nothing else.
  Results    check_picture(picture, ...): letters (burned_text.text_boxes, no model), faces (a face detector when
             the PC has the face model), nudity (the content policy's classifier when present), real holy places
             (decision R28: the model's own words about its picture, and a picture model for them when one is
             given). A picture with letters, a face or a holy place is refused; the file is not placed.
  Operations check_operation(name, on_recitation=..., on_speaker=...): extend a shot, fill to 9:16, remove an
             object, nature sounds - never on recitation (and not on a speaker where the rules say so); lip sync,
             avatars, voice clones, music and changes to recitation are refused.

Plain-language refusals: one sentence per blocked class, naming the word that was found.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sys
import threading
import unicodedata

RULES_FILE = (Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources"
              / "generation_rules.json")
SWITCH_FILE = "generation.json"            # <data>/ai/generation.json: the owner's switches.
SWITCHES = ("allow_people", "allow_animals")
KINDS = ("image", "video", "sound")
NEVER, BLOCKED, CAUTION, SAFE = "never", "blocked", "caution", "safe"
MAX_PROMPT = 1000
LANGUAGES = ("en", "roman_ur", "ur", "ar")
NATURE_SOUND = "nature_sound"              # The safe class a generated sound must name (decision R29).
NOT_NATURE_REASON = ("Generated sounds are nature sounds only: wind, rain, thunder, water, waves, birds, leaves or "
                     "fire. Name one of them. Nothing musical is ever generated.")
HOLY_PLACES = "holy_places"


class GateError(ValueError):
    """The rules file cannot be read; the text is plain English."""


@dataclass(frozen=True)
class Hit:
    id: str          # the class id ("people", "holy_places", ...)
    title: str
    verdict: str     # NEVER, BLOCKED, CAUTION
    reason: str
    word: str        # what was found, as written in the prompt (or "letters", "a face" for a result)


@dataclass
class Verdict:
    allowed: bool
    hits: list = field(default_factory=list)       # [Hit]
    safe: list = field(default_factory=list)       # ids of the safe classes recognised
    notes: list = field(default_factory=list)      # plain sentences shown beside an allowed request
    prompt: str = ""                               # what goes to the model (the owner's words + the "no ..." line)

    @property
    def refused(self) -> list:
        return [hit for hit in self.hits if hit.verdict in (NEVER, BLOCKED)]

    @property
    def reason(self) -> str:
        """One plain paragraph: why it is refused ("" when allowed)."""
        if self.allowed:
            return ""
        parts = []
        seen = set()
        for hit in self.refused:
            if hit.id in seen:
                continue
            seen.add(hit.id)
            parts.append(f"{hit.title} (\"{hit.word}\"): {hit.reason}")
        return "Cutroom will not generate this. " + " ".join(parts)

    def words(self) -> str:
        """The answer in one paragraph for the dialog."""
        if not self.allowed:
            return self.reason
        understood = (", ".join(item.replace("_", " ") for item in self.safe) if self.safe
                      else "nothing Cutroom knows by name")
        return " ".join([f"Allowed. Understood: {understood}."] + list(self.notes))


# ----------------------------------------------------------------------------- normalising text
_APOSTROPHES = "'’‘`ʿʾʼ"
_ARABIC_MARKS = re.compile("[ً-ٰٟـۖ-ۭ]")
_ARABIC_MAP = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",      # alef forms -> alef
    "ى": "ي", "ی": "ي", "ے": "ي", "ۓ": "ي",      # alef maqsura, Farsi / Urdu ye
    "ئ": "ي", "ؤ": "و",                                              # hamza seats
    "ک": "ك",                                                                  # keheh -> kaf
    "ہ": "ه", "ۂ": "ه", "ھ": "ه", "ة": "ه",      # he forms, teh marbuta
    "ۃ": "ه", "ۀ": "ه",
    "ں": "ن",                                                                  # noon ghunna -> noon
})
_ARABIC_WORD = re.compile("[؀-ۿﭐ-﷿ﹰ-﻿]+")
_ARABIC_PREFIXES = ("و", "ف", "ب", "ل", "ك")                    # wa fa bi li ka
_ARABIC_ENDINGS = frozenset({"ه", "ها", "هم", "ات", "ين",
                             "ون", "ان", "ي", "و", "يه"})
_LATIN_JOINS = {"man made": "manmade", "human made": "humanmade", "no one": "noone"}
# Negation: the words after it (up to a comma, "but", "and", "with") do not count.
_LATIN_NEGATION = re.compile(
    r"\b(?:no|not|without|zero|nor|free of|devoid of|bina|baghair|bagair|baghayr)\s+(?:any\s+)?"
    r".*?(?=\s+(?:but|and|with|except|while|where|showing|show|aur|magar|lekin)\b|[,.;:!?\n]|$)")
_ARABIC_NEGATION_BEFORE = re.compile(
    "(?:بدون|بلا|دون|بغير)\\s+\\S+")
_ARABIC_NEGATION_AFTER = re.compile(
    "\\S+\\s+(?:كي\\s+)?(?:بغير|نهين)")    # "X (ke) baghair", "X nahin"


def latin_text(text: str) -> str:
    """Lower case, no accents, no apostrophes, hyphens as spaces, one space between words."""
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.casefold().replace("“", '"').replace("”", '"')
    for char in _APOSTROPHES:
        value = value.replace(char, "")
    value = re.sub(r"[-_/]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    for joined, word in _LATIN_JOINS.items():
        value = value.replace(joined, word)
    return value


def arabic_text(text: str) -> str:
    """Urdu and Arabic letters in one form (no vowel marks; one alef, ye, kaf and he), one space between words."""
    value = _ARABIC_MARKS.sub("", str(text or "")).translate(_ARABIC_MAP)
    return re.sub(r"\s+", " ", value).strip()


def _without_negations(text: str) -> tuple[str, str]:
    """(the Latin text, the Arabic-script text) with negated words taken out."""
    latin = _LATIN_NEGATION.sub(" ", latin_text(text))
    arabic = arabic_text(text)
    arabic = _ARABIC_NEGATION_AFTER.sub(" ", arabic)
    arabic = _ARABIC_NEGATION_BEFORE.sub(" ", arabic)
    return latin, arabic


def _candidates(token: str) -> set:
    """A word and its forms without a joined prefix (wa-, fa-, bi-, li-, ka-, al-, lil-)."""
    found = {token}
    if token.startswith("لل") and len(token) > 3:                 # lil- = li + al-
        found.update({"ال" + token[2:], token[2:]})
    for prefix in _ARABIC_PREFIXES:
        if token.startswith(prefix) and len(token) > 3:
            found.add(token[1:])
    for word in list(found):
        if word.startswith("ال") and len(word) > 3:
            found.add(word[2:])
    return found


# ----------------------------------------------------------------------------- the rules
@dataclass
class _Class:
    id: str
    title: str
    verdict: str
    reason: str
    kinds: tuple
    switch: str
    latin: re.Pattern | None
    arabic_words: tuple
    arabic_phrases: tuple
    arabic_marks: tuple       # single signs matched anywhere (the sign of salutation)

    def applies(self, kind: str) -> bool:
        return not self.kinds or kind in self.kinds

    def find(self, latin: str, arabic: str, tokens: list) -> str:
        """The first word of this class found, as normalised, "" when none."""
        if self.latin is not None:
            found = self.latin.search(latin)
            if found:
                return found.group(0).strip()
        if self.arabic_marks:
            for mark in self.arabic_marks:
                if mark in arabic:
                    return mark
        if self.arabic_phrases:
            spaced = f" {' '.join(tokens)} "
            for phrase in self.arabic_phrases:
                if f" {phrase}" in spaced or f" ال{phrase}" in spaced:
                    return phrase
        for token in tokens:
            for form in _candidates(token):
                for word in self.arabic_words:
                    if form == word:
                        return token
                    if len(word) >= 3 and form.startswith(word) and form[len(word):] in _ARABIC_ENDINGS:
                        return token
        return ""


def _latin_pattern(words, patterns) -> re.Pattern | None:
    pieces = []
    for word in sorted({latin_text(word) for word in words if str(word).strip()}, key=len, reverse=True):
        body = r"\s+".join(re.escape(part) for part in word.split(" "))
        pieces.append(rf"(?<![a-z0-9]){body}(?:s|es)?(?![a-z0-9])")
    pieces += [str(pattern) for pattern in patterns or () if str(pattern).strip()]
    return re.compile("|".join(pieces)) if pieces else None


def _compile(entry: dict, default_verdict: str) -> _Class:
    words = entry.get("words") or {}
    latin_words = [*(words.get("en") or ()), *(words.get("roman_ur") or ())]
    arabic = [arabic_text(word) for language in ("ur", "ar") for word in (words.get(language) or ()) if word.strip()]
    marks = tuple(word for word in arabic if len(word) == 1 and not _ARABIC_WORD.fullmatch(word))
    marks += tuple(word for word in arabic if len(word) == 1 and "ﭐ" <= word <= "﷿")
    phrases = tuple(sorted({word for word in arabic if " " in word}, key=len, reverse=True))
    single = tuple(sorted({word for word in arabic if " " not in word and word not in marks}, key=len, reverse=True))
    return _Class(str(entry.get("id") or ""), str(entry.get("title") or entry.get("id") or ""),
                  str(entry.get("verdict") or default_verdict), str(entry.get("reason") or ""),
                  tuple(entry.get("kinds") or ()), str(entry.get("switch") or ""),
                  _latin_pattern(latin_words, entry.get("patterns")), single, phrases, tuple(set(marks)))


class Rules:
    """The rules of one file (load_rules caches them by the file's modification time)."""

    def __init__(self, data: dict, path: Path | None = None):
        if not isinstance(data, dict) or data.get("format") != "cutroom-generation-rules":
            raise GateError("The generation rules file is not Cutroom's (resources/generation_rules.json).")
        self.path = path
        self.read = str(data.get("read") or "")
        self.source = str(data.get("source") or "")
        self.negative = {str(key): str(value) for key, value in (data.get("negative") or {}).items()}
        self.classes = [_compile(entry, NEVER) for entry in data.get("classes") or [] if isinstance(entry, dict)]
        self.safe = [_compile(entry, SAFE) for entry in data.get("safe") or [] if isinstance(entry, dict)]
        self.operations = {str(name): dict(value) for name, value in (data.get("operations") or {}).items()
                           if isinstance(value, dict)}
        for item in self.classes:
            if item.verdict not in (NEVER, BLOCKED, CAUTION):
                raise GateError(f"The generation rules give '{item.id}' an unknown verdict '{item.verdict}'.")
            if item.verdict == BLOCKED and item.switch not in SWITCHES:
                raise GateError(f"The blocked class '{item.id}' needs a switch: one of {', '.join(SWITCHES)}.")

    def by_id(self, class_id: str) -> _Class | None:
        return next((item for item in self.classes if item.id == class_id), None)


_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


def load_rules(path=None) -> Rules:
    """The rules from ``path`` (resources/generation_rules.json by default), read again when the file changed."""
    path = Path(path or RULES_FILE)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError as error:
        raise GateError(f"The generation rules file is missing ({path.name}); reinstall Cutroom.") from error
    with _CACHE_LOCK:
        cached = _CACHE.get(str(path))
        if cached is not None and cached[0] == stamp:
            return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise GateError(f"The generation rules file could not be read ({path.name}: {error}).") from error
    rules = Rules(data, path)
    with _CACHE_LOCK:
        _CACHE[str(path)] = (stamp, rules)
    return rules


# ----------------------------------------------------------------------------- the owner's switches
def read_switches(data_dir) -> dict:
    """{"allow_people": False, "allow_animals": False} unless the owner switched one on (<data>/ai/generation.json)."""
    values = dict.fromkeys(SWITCHES, False)
    if data_dir is None:
        return values
    try:
        stored = json.loads((Path(data_dir) / "ai" / SWITCH_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return values
    if isinstance(stored, dict):
        for name in SWITCHES:
            values[name] = stored.get(name) is True
    return values


def set_switch(data_dir, name: str, value: bool) -> dict:
    """The owner's own choice (never a model's): switch a blocked class on or off. Returns every switch."""
    if name not in SWITCHES:
        raise GateError(f"'{name}' is not a generation switch ({', '.join(SWITCHES)}).")
    values = read_switches(data_dir)
    values[name] = bool(value)
    path = Path(data_dir) / "ai" / SWITCH_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(values, indent=1), encoding="utf-8")
    os.replace(temporary, path)
    return values


# ----------------------------------------------------------------------------- checking a prompt
def _original_word(prompt: str, found: str) -> str:
    """The found word as the owner wrote it (case kept) when it can be located, else the normalised form."""
    if not found:
        return found
    if _ARABIC_WORD.search(found):
        words = _ARABIC_WORD.findall(prompt)
        size = len(found.split(" "))
        for index in range(len(words) - size + 1):
            if arabic_text(" ".join(words[index:index + size])) == found:
                return " ".join(words[index:index + size])
        return found
    match = re.search(re.escape(found).replace(r"\ ", r"[\s\-_/]+"), prompt, re.IGNORECASE)
    return match.group(0) if match else found


def check_prompt(prompt: str, kind: str = "image", *, switches: dict | None = None,
                 rules: Rules | None = None) -> Verdict:
    """May this be generated? (see the module text). Never raises for a prompt; GateError for a broken rules
    file."""
    rules = rules or load_rules()
    switches = {**dict.fromkeys(SWITCHES, False), **(switches or {})}
    text = re.sub(r"\s+", " ", str(prompt or "")).strip()
    if kind not in KINDS:
        return Verdict(False, [Hit("kind", "Unknown kind", NEVER, f"Generate one of {', '.join(KINDS)}.", kind)])
    if not text:
        return Verdict(False, [Hit("empty", "No description", NEVER,
                                   "Describe what to generate first, for example \"a calm desert at dawn\".", "")])
    if len(text) > MAX_PROMPT:
        return Verdict(False, [Hit("long", "Too long", NEVER,
                                   f"A description is at most {MAX_PROMPT} characters.", f"{len(text)} characters")])
    latin, arabic = _without_negations(text)
    tokens = _ARABIC_WORD.findall(arabic)
    hits, notes = [], []
    for item in rules.classes:
        if not item.applies(kind):
            continue
        found = item.find(latin, arabic, tokens)
        if not found:
            continue
        verdict = item.verdict
        if verdict == BLOCKED and switches.get(item.switch):
            notes.append(f"{item.title}: allowed because you switched on '{item.switch.replace('_', ' ')}'. "
                         "The result is still checked before it is used.")
            continue
        hits.append(Hit(item.id, item.title, verdict, item.reason, _original_word(text, found)))
        if verdict == CAUTION:
            notes.append(item.reason)
    safe = [item.id for item in rules.safe if item.applies(kind) and item.find(latin, arabic, tokens)]
    if kind == "sound" and NATURE_SOUND not in safe and not any(hit.verdict in (NEVER, BLOCKED) for hit in hits):
        # Decision R29 (14 November): generated sound effects are allowed for nature only, never anything musical.
        hits.append(Hit("not_nature", "Not a nature sound", NEVER, NOT_NATURE_REASON, text[:60]))
    refused = [hit for hit in hits if hit.verdict in (NEVER, BLOCKED)]
    if not refused and kind in ("image", "video"):
        notes.append("The result is checked for letters and faces before it is placed.")
    return Verdict(not refused, hits, safe, notes, model_prompt(text, kind, switches, rules) if not refused else "")


def model_prompt(prompt: str, kind: str, switches: dict | None = None, rules: Rules | None = None) -> str:
    """The owner's words with the "no people, no animals, no text..." line for what stays blocked."""
    rules = rules or load_rules()
    switches = {**dict.fromkeys(SWITCHES, False), **(switches or {})}
    parts = []
    if kind in ("image", "video"):
        if not switches.get("allow_people"):
            parts.append(rules.negative.get("people", ""))
        if not switches.get("allow_animals"):
            parts.append(rules.negative.get("animals", ""))
        parts.append(rules.negative.get("text", ""))
        parts.append(rules.negative.get(HOLY_PLACES, ""))  # Decision R28: never a real holy place, not even drawn.
    parts.append(rules.negative.get("music", "") if kind in ("video", "sound") else "")
    line = ", ".join(part for part in parts if part)
    return f"{prompt.strip()}. {line[:1].upper()}{line[1:]}." if line else prompt.strip()


# ----------------------------------------------------------------------------- checking a result
def check_picture(picture, *, letters=None, faces=None, nsfw=None, holy_place=None, described: str = "",
                  switches: dict | None = None, rules: Rules | None = None) -> Verdict:
    """A generated picture (a BGR array) before it is used. ``letters(picture) -> boxes`` (burned_text.text_boxes),
    ``faces(picture) -> count`` and ``nsfw(picture) -> score 0..1`` are each skipped when None (said in the notes).
    Real holy places (decision R28) are never kept: ``holy_place(picture) -> the place's name ("" for none)`` when a
    picture model for them is on the PC, and ``described`` - the words the model sent with its picture, if any - is
    read for any holy place's name (the prompt's own word lists)."""
    rules = rules or load_rules()
    switches = {**dict.fromkeys(SWITCHES, False), **(switches or {})}
    hits, notes = [], []

    def hit(class_id: str, word: str, fallback_title: str, fallback_reason: str, verdict: str = NEVER):
        item = rules.by_id(class_id)
        hits.append(Hit(class_id, item.title if item else fallback_title, verdict,
                        item.reason if item else fallback_reason, word))

    holy = rules.by_id(HOLY_PLACES)
    if described and holy is not None:
        text = re.sub(r"\s+", " ", str(described))[:MAX_PROMPT * 4]
        latin, arabic = _without_negations(text)
        found = holy.find(latin, arabic, _ARABIC_WORD.findall(arabic))
        if found:
            hit(HOLY_PLACES, _original_word(text, found), "Real holy places", "A real holy place is never generated.")
    if holy_place is None:
        notes.append("Holy places in the picture were checked only by the model's own words (no picture model for "
                     "them is on this PC); the request already told the model never to draw one.")
    else:
        place = str(holy_place(picture) or "").strip()
        if place and not any(item.id == HOLY_PLACES for item in hits):
            hit(HOLY_PLACES, place, "Real holy places", "A real holy place is never generated.")

    if letters is None:
        notes.append("Letters were not checked (the OpenCV add-on is missing).")
    else:
        boxes = list(letters(picture) or [])
        if boxes:
            hit("text", f"{len(boxes)} line(s) of letters", "Text in the picture",
                "A generated picture never carries words.")
    if faces is None:
        notes.append("Faces were not checked (the face model is not on this PC; Reframe can download it).")
    else:
        count = int(faces(picture) or 0)
        if count and not switches.get("allow_people"):
            hit("people", f"{count} face(s)", "People", "Pictures of people are blocked.", BLOCKED)
    if nsfw is not None:
        import content_policy
        score = float(nsfw(picture) or 0.0)
        if content_policy.status_for(score) != "ok":
            hits.append(Hit("nudity", "Content policy", NEVER, "Cutroom does not use nude or sexually explicit "
                            "content (content policy).", f"score {score:.2f}"))
    refused = [item for item in hits if item.verdict in (NEVER, BLOCKED)]
    return Verdict(not refused, hits, [], notes)


# ----------------------------------------------------------------------------- operations
def check_operation(name: str, *, on_recitation: bool = False, on_speaker: bool = False,
                    rules: Rules | None = None) -> Verdict:
    """May a generative edit run here? Never on recitation; not on a speaker where the rules say so."""
    rules = rules or load_rules()
    entry = rules.operations.get(name)
    if entry is None:
        return Verdict(False, [Hit(name, "Unknown operation", NEVER, "Cutroom does not know this generative edit.",
                                   name)])
    title, reason = str(entry.get("title") or name), str(entry.get("reason") or "")
    if entry.get("verdict") == NEVER:
        return Verdict(False, [Hit(name, title, NEVER, reason, name)])
    not_on = set(entry.get("not_on") or ())
    if on_recitation and "recitation" in not_on:
        return Verdict(False, [Hit(name, title, NEVER, "It is never used on a recitation: recitation is never "
                                                       "lengthened or changed.", "recitation")])
    if on_speaker and "speaker" in not_on:
        return Verdict(False, [Hit(name, title, BLOCKED, "It is not used on a person speaking: the face area must "
                                                         "never be re-made.", "a speaker")])
    return Verdict(True, [], [name], [reason] if reason else [])


__all__ = ["BLOCKED", "CAUTION", "GateError", "HOLY_PLACES", "Hit", "KINDS", "MAX_PROMPT", "NATURE_SOUND", "NEVER",
           "RULES_FILE", "Rules", "SAFE", "SWITCHES", "Verdict", "arabic_text", "check_operation", "check_picture",
           "check_prompt", "latin_text", "load_rules", "model_prompt", "read_switches", "set_switch"]
