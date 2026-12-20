"""Caption translation: Urdu -> English and back, with an Islamic-terms glossary (Phase E rank 8; research report 01
R1; docs/research/caption-translation.md).

The command captions.translate (Editor.translate_captions, attached by attach()) makes ONE new caption track named
after the language ("Captions (English)") from the selected captions, or from every caption: each new caption keeps
its caption's In and Out exactly and shows at most two lines of LINE_LIMIT (42) characters. ONE undo.

What is never machine-translated:
- a verified Quran verse caption (the "Quran Verses" track, quran_captions.py): in an Urdu track it gets the Kanzul
  Iman line the Quran Translation track shows for it, or the owner's Kanzul Iman file's line; without one it stays
  in Arabic, with a note. In an English track it shows its reference only - "(Surah Al-Baqarah 2:255)" - until the
  owner records the permission of the English Kanz ul Iman's translator (decision 63; Editor.quran_translation_english
  then gives the line). Verse text never goes to an engine;
- a caption over a protected part of its recording (recitation, quotations: Media > Protected ranges): kept as it is;
- Arabic quotations inside a caption (arabic_spans: words written with Arabic-only letters or harakat) and the
  honorifics (rules_engine.HONORIFICS and the glossary's own): kept as they are, beside their names;
- the glossary's terms (resources/glossary/islamic_terms.json, the owner may edit it): written in their preferred
  spelling for the language ("salah", "Insha'Allah", "Rasulullah"), never as a meaning.
Before an engine sees a caption, each of these parts becomes a placeholder (PLACEHOLDER, "⟦1⟧"); after it, the
placeholders get the kept words back, and variant spellings of the glossary's terms become the preferred one.

Engines (engine_for_video): the video's AI mode decides, as everywhere else (docs/DECISIONS.md, X7 / R18):
- Paid and Mixed: ProviderEngine - ONE batched request (at most MAX_PER_REQUEST captions a request) through the
  provider path the window gives: ai_budget.GuardedProvider, so the request is estimated and checked against the
  video's budget before anything is sent; ``confirm(estimate)`` shows the cost first. Without a paid connection, a
  key or the owner's consent nothing is sent and the sentence says what is needed.
- Local: LocalModelEngine - IndicTrans2 (MIT code and weights, CTranslate2 int8 on the CPU), a download-on-request
  that REFUSES until its checksum is recorded in LOCAL_MODEL (none is recorded yet; Cutroom never downloads it by
  itself). Until then a Local video's translation says plainly that it needs the model or Paid / Mixed AI.
- FakeEngine: a small word list, for tests and the command's example. It translates nothing real.
The command runs the engine the window set on the editor (Editor.caption_translation_engine) or, with
``translations``, takes the caption texts already translated (an agent or the window's background job).
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys

import fonts

LANGUAGES = {"en": "English", "ur": "Urdu", "ar": "Arabic"}
TARGETS = ("en", "ur")              # Languages a caption can be translated into (Arabic is a source only).
LINE_LIMIT = 42                     # Characters a caption line (Netflix / YouTube practice).
MAX_LINES = 2
MAX_PER_REQUEST = 120               # Captions in one paid request (an Urdu answer is about one token a letter).
POSITIONS = ("above", "below", "same")
PLACEHOLDER = "⟦{}⟧"
PLACEHOLDER_RE = re.compile(r"⟦(\d+)⟧")
GLOSSARY_FILE = (Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "glossary"
                 / "islamic_terms.json")
TASK = "translate"                  # The task name in the ledger (ai_budget.Guard records it).

# The local model (docs/research/caption-translation.md). A download-on-request: no checksum is recorded yet, so it
# refuses. Fill sha256 (and url) only after downloading the files by hand and checking them once.
LOCAL_MODEL = {
    "id": "indictrans2-dist-200m-ct2-int8",
    "name": "IndicTrans2 distilled 200M (CTranslate2 int8)",
    "licence": "MIT (code and weights)",
    "source": "https://github.com/AI4Bharat/IndicTrans2",
    "read": "2026-11-13",
    "folder": "indictrans2",
    "files": {"en-indic": {"url": "", "sha256": ""}, "indic-en": {"url": "", "sha256": ""}},
    "codes": {"en": "eng_Latn", "ur": "urd_Arab"},
}

NEEDS_ENGINE = ("Translating captions needs a translation model, and none is ready for this video. Choose Paid or "
                "Mixed AI for this video and connect a paid AI in Settings > Connections, or install the local "
                "translation model (see docs/research/caption-translation.md). Nothing was changed.")
NO_PAID = ("This video uses paid AI for translation, but no paid AI is connected (Settings > Connections), so "
           "nothing was sent. Connect one, or use Local AI with the local translation model.")
NO_LOCAL = ("This video uses Local AI, and the local translation model (IndicTrans2) is not on this PC. It can be "
            "downloaded only after its checksum is recorded (docs/research/caption-translation.md). Until then, "
            "choose Paid or Mixed AI for this video to translate its captions. Nothing was sent.")
NOT_SENT = "You chose not to send the captions, so nothing was sent and nothing was changed."
VERSE_NOTE = ("{name}: a Quran verse is never machine-translated. It stays in Arabic because the Kanzul Iman file is "
              "not on this PC.")
# Decision 63 (14 November; docs/research/kanz-ul-iman-english.md): an English track shows a verse in Kanz ul Iman's
# English rendering only after its translator's permission is recorded; until then the verse's reference alone.
ENGLISH_VERSE_NOTE = ("{name}: in English a Quran verse shows only its reference. The English Kanz ul Iman is used "
                      "after you record its translator's permission.")
PROTECTED_NOTE = "Caption {number} is over a protected part (recitation or a quotation): kept as it is."
ARABIC_NOTE = "Caption {number} is an Arabic quotation: kept as it is."
LONG_NOTE = "Caption {number} is longer than two lines of 42 characters: shorten it or split the caption."


# ----------------------------------------------------------------------------- the glossary
@dataclass(frozen=True)
class Term:
    id: str
    kind: str
    spellings: dict          # language -> preferred spelling ("" = none)
    forms: dict              # language -> [forms found in text]
    never_translate: bool
    never_emphasise: bool


@dataclass(frozen=True)
class Glossary:
    terms: tuple
    honorifics: tuple
    never_emphasise: tuple
    path: str = ""

    def instructions(self, source: str, target: str) -> str:
        """The glossary in words for a language model (the paid request's system text)."""
        lines = [f"Translate from {LANGUAGES.get(source, source)} to {LANGUAGES.get(target, target)}.",
                 "Copy every placeholder such as ⟦1⟧ exactly once, where it belongs in the sentence; never translate "
                 "or drop it (it stands for a name, a term, an honorific or an Arabic quotation).",
                 "Keep the meaning faithful and plain; do not add or leave out ideas. Do not translate Quran verses "
                 "(none are given). Keep honorifics with the name they follow."]
        spelled = [(term.forms.get(source, []), term.spellings.get(target, "")) for term in self.terms]
        pairs = [f"{forms[0]} -> {spelling}" for forms, spelling in spelled if forms and spelling]
        if pairs:
            lines.append("Preferred spellings: " + "; ".join(pairs) + ".")
        return "\n".join(lines)

    def emphasis_blocked(self) -> set:
        """Folded words never emphasised: names of Allah (owner's question 23 default) and honorifics."""
        words = set()
        for term in self.terms:
            if term.never_emphasise:
                for language, forms in term.forms.items():
                    for form in list(forms) + [term.spellings.get(language, "")]:
                        words.update(_fold(part) for part in form.split())
        for item in self.never_emphasise + self.honorifics:
            words.update(_fold(part) for part in item.split())
        words.discard("")
        return words

    def topic_words(self) -> set:
        """Folded single words of the glossary's terms (Islamic topic words for emphasis), minus blocked ones."""
        words = set()
        for term in self.terms:
            if term.never_emphasise or term.kind == "name_of_allah":
                continue
            for language, forms in term.forms.items():
                for form in list(forms) + [term.spellings.get(language, "")]:
                    words.update(_fold(part) for part in form.split() if len(part) > 2)
        words.discard("")
        return words - self.emphasis_blocked()


def _fold(word: str) -> str:
    """A word to compare: no surrounding punctuation, no harakat, small letters."""
    core = "".join(ch for ch in str(word) if not ("ً" <= ch <= "ٟ" or ch == "ٰ"))
    return core.strip(".,;:!?\"'()[]{}«»“”‘’-–—…،؛؟۔").casefold()


def load_glossary(path=None) -> Glossary:
    """The glossary file (the bundled one unless ``path``), checked; a broken file is a plain ValueError."""
    from rules_engine import HONORIFICS
    target = Path(path) if path else GLOSSARY_FILE
    try:
        data = json.loads(Path(target).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"The glossary {Path(target).name} could not be read ({error}). Fix or replace the file.") \
            from None
    if not isinstance(data, dict) or data.get("format") != "cutroom-glossary" or not isinstance(data.get("terms"),
                                                                                                list):
        raise ValueError(f"{Path(target).name} is not a Cutroom glossary (format \"cutroom-glossary\", terms).")
    terms = []
    for number, item in enumerate(data["terms"], start=1):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise ValueError(f"Glossary term {number} needs an id.")
        match = item.get("match") if isinstance(item.get("match"), dict) else {}
        forms = {language: sorted({str(form).strip() for form in values if str(form).strip()}, key=len,
                                  reverse=True)
                 for language, values in match.items() if isinstance(values, list)}
        spellings = {language: str(item.get(language) or "").strip() for language in LANGUAGES}
        terms.append(Term(item["id"], str(item.get("kind") or "term"), spellings, forms,
                          bool(item.get("never_translate")), bool(item.get("never_emphasise"))))
    extra = [str(text).strip() for text in data.get("honorifics", []) if str(text).strip()]
    blocked = tuple(str(text).strip() for text in data.get("never_emphasise", []) if str(text).strip())
    return Glossary(tuple(terms), tuple(dict.fromkeys(list(HONORIFICS) + extra)), blocked, str(target))


# ----------------------------------------------------------------------------- the words kept as they are
_LETTER = r"(?:[^\W\d_]|[ؐ-ًؚ-ٰٟۖ-ۭ])"
ARABIC_ONLY = set("ةيكىأإؤئ") | {chr(code) for code in range(0x064B, 0x0653)}
URDU_ONLY = set("ٹڈڑںہھیےکگۃۂ")


def _word_pattern(form: str, latin: bool) -> re.Pattern:
    body = r"\s+".join(re.escape(part) for part in form.split())
    return re.compile(rf"(?<!{_LETTER}){body}(?!{_LETTER})", re.IGNORECASE if latin else 0)


def _arabic_word(word: str) -> str:
    """ "arabic" (Arabic-only letters or harakat, no Urdu-only letter), "neutral" (Arabic script, nothing to tell),
    or "" (not Arabic script, or Urdu)."""
    letters = {ch for ch in word if "؀" <= ch <= "ۿ" or "ﭐ" <= ch <= "﻿"}
    if not letters:
        return ""
    if letters & URDU_ONLY:
        return ""
    return "arabic" if letters & ARABIC_ONLY else "neutral"


def arabic_spans(text: str) -> list[tuple[int, int]]:
    """Character spans of the Arabic quotations in ``text``: runs of Arabic-script words with at least two words
    written in Arabic (not Urdu) letters, without the neutral words at their ends."""
    words = [(match.start(), match.end(), _arabic_word(match.group())) for match in re.finditer(r"\S+", text)]
    spans, run = [], []
    for item in words + [(len(text), len(text), "")]:
        if item[2]:
            run.append(item)
            continue
        while run and run[-1][2] == "neutral":
            run.pop()
        while run and run[0][2] == "neutral":
            run.pop(0)
        if sum(1 for word in run if word[2] == "arabic") >= 2:
            spans.append((run[0][0], run[-1][1]))
        run = []
    return spans


@dataclass
class Protected:
    text: str                                   # with placeholders
    values: dict = field(default_factory=dict)  # number -> the words it stands for in the translation


def protect(text: str, glossary: Glossary, source: str, target: str) -> Protected:
    """``text`` with its glossary terms, honorifics and Arabic quotations as placeholders."""
    found: list[tuple[int, int, str]] = []  # (start, end, kept words)

    def free(start: int, end: int) -> bool:
        return all(end <= low or start >= high for low, high, _value in found)

    for low, high in arabic_spans(text):
        found.append((low, high, text[low:high]))
    entries = []
    for term in glossary.terms:
        spelling = term.spellings.get(target, "")
        if not spelling and not term.never_translate:
            continue
        for form in term.forms.get(source, []):
            entries.append((form, spelling))
    for honorific in glossary.honorifics:
        entries.append((honorific, None))
    entries.sort(key=lambda entry: len(entry[0]), reverse=True)
    for form, spelling in entries:
        latin = form.isascii()
        for match in _word_pattern(form, latin).finditer(text):
            if free(match.start(), match.end()):
                found.append((match.start(), match.end(), spelling if spelling else match.group()))
    found.sort()
    pieces, values, cursor = [], {}, 0
    for number, (low, high, value) in enumerate(found, start=1):
        pieces.append(text[cursor:low])
        pieces.append(PLACEHOLDER.format(number))
        values[number] = value
        cursor = high
    pieces.append(text[cursor:])
    return Protected("".join(pieces), values)


def restore(text: str, values: dict) -> str:
    """The placeholders of a translation given back their words; one an engine dropped goes at the end."""
    seen = set()

    def back(match):
        number = int(match.group(1))
        if number in values and number not in seen:
            seen.add(number)
            return values[number]
        return ""

    result = PLACEHOLDER_RE.sub(back, text)
    missing = [values[number] for number in sorted(values) if number not in seen]
    if missing:
        result = f"{result.rstrip()} {' '.join(missing)}"
    return " ".join(result.split())


def prefer(text: str, glossary: Glossary, target: str) -> str:
    """Variant spellings of the glossary's terms in ``text`` become the preferred spelling for ``target``."""
    for term in glossary.terms:
        spelling = term.spellings.get(target, "")
        if not spelling:
            continue
        for form in term.forms.get(target, []):
            if form == spelling:
                continue
            text = _word_pattern(form, form.isascii()).sub(lambda _match, value=spelling: value, text)
    return text


# ----------------------------------------------------------------------------- two lines of 42
def _units(text: str, honorifics) -> list[str]:
    """The words of ``text``; an honorific (one or several words) is joined to the word before it, so a line never
    starts with one (rules_engine's starter rule "Honorifics stay with names")."""
    words = text.split()
    units: list[str] = []
    index = 0
    ordered = sorted((item.split() for item in honorifics if item.split()), key=len, reverse=True)
    while index < len(words):
        for parts in ordered:
            size = len(parts)
            if [word.casefold().strip("(),.") for word in words[index:index + size]] == \
                    [part.casefold().strip("(),.") for part in parts] and units:
                units[-1] = " ".join([units[-1]] + words[index:index + size])
                index += size
                break
        else:
            units.append(words[index])
            index += 1
    return units


def two_lines(text: str, limit: int = LINE_LIMIT, honorifics=()) -> str:
    """``text`` as one line, or two lines broken at the best space (the longer line as short as possible, a break
    after punctuation preferred); never inside an honorific. A text too long for two lines still gets two."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    units = _units(text, honorifics)
    if len(units) < 2:
        return text
    best = None
    for cut in range(1, len(units)):
        first, second = " ".join(units[:cut]), " ".join(units[cut:])
        longest = max(len(first), len(second))
        score = (longest > limit, longest - (3 if first[-1:] in ".,;:!?،؛؟۔" else 0), len(first) > len(second))
        if best is None or score < best[0]:
            best = (score, f"{first}\n{second}")
    return best[1]


def fits(text: str, limit: int = LINE_LIMIT) -> bool:
    lines = text.split("\n")
    return len(lines) <= MAX_LINES and all(len(line) <= limit for line in lines)


# ----------------------------------------------------------------------------- which captions, and what they are
@dataclass
class Item:
    clip_id: str
    start: int
    end: int
    text: str
    kind: str        # "speech" (translated), "verse", "protected" or "arabic" (kept)
    number: int = 0
    name: str = ""   # A verse caption's reference ("Al-Fatiha 1:2")
    kept: str = ""   # What a kept caption shows in the new track


def is_translation_track(track) -> bool:
    return track.name in {track_name(code) for code in LANGUAGES}


def track_name(language: str) -> str:
    return f"Captions ({LANGUAGES[language]})"


def _protected_at(project, start: int, end: int) -> bool:
    """True when a recording under [start, end) shows part of one of its protected ranges."""
    sources = {source.id: source for source in project.sources}
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if (source is None or not source.protected_ranges or clip.is_group or not clip.enabled
                or source.media_type not in ("Video", "Audio") or clip.end_ms <= start or clip.start_ms >= end):
            continue
        low = clip.in_ms + round((max(start, clip.start_ms) - clip.start_ms) * (clip.speed or 1.0))
        high = clip.in_ms + round((min(end, clip.end_ms) - clip.start_ms) * (clip.speed or 1.0))
        if any(a < high and b > low for a, b in source.protected_ranges):
            return True
    return False


def _verse_line(project, clip, lines) -> str:
    """The Kanzul Iman line for a verse caption: the Quran Translation track's caption beside it (its line and
    reference), else the owner's Kanzul Iman file's line; "" when there is none."""
    from quran_captions import TRANSLATION_TRACK
    tracks = {track.id for track in project.tracks if track.name == TRANSLATION_TRACK}
    for other in project.clips:
        if other.track_id in tracks and other.label == clip.label and other.start_ms < clip.end_ms \
                and other.end_ms > clip.start_ms:
            graphic = project.source(other.source_id).graphic
            if graphic is not None and "\n" in graphic.text:
                return graphic.text
    found = re.search(r"(\d+):(\d+)", clip.label or "")
    if lines is not None and found:
        try:
            line = lines.line(int(found.group(1)), int(found.group(2)))
        except (ValueError, KeyError, TypeError):
            line = ""
        if line:
            return f"{line}\n{clip.label}"
    return ""


def reference_only(name: str) -> str:
    """What an English track shows for a verse without a permitted English translation (decision 63): its reference
    in brackets - "(Surah Al-Baqarah 2:255)", "(Surah Al-Baqarah 2:255, part)", "(Bismillah, before Surah
    Al-Ikhlas)"."""
    name = " ".join(str(name or "").split())
    part = name.endswith(" (part)")
    name = name[:-len(" (part)")] if part else name
    found = re.fullmatch(r"Bismillah \((.+)\)", name)
    if found:
        return f"(Bismillah, before Surah {found.group(1)})"
    return f"(Surah {name}{', part' if part else ''})" if name else "(A Quran verse)"


def english_verse(item: Item, english) -> str:
    """An English track's text for a verse caption: the permitted English line and the reference (``english`` - an
    object with line(sura, verse), set only after the owner recorded the translator's permission), else the
    reference alone."""
    found = re.search(r"(\d+):(\d+)", item.name or "")
    if english is not None and found:
        try:
            line = english.line(int(found.group(1)), int(found.group(2)))
        except (ValueError, KeyError, TypeError):
            line = ""
        if line:
            return f"{line}\n{item.name}"
    return reference_only(item.name)


def gather(project, clip_ids=None, *, lines=None) -> list[Item]:
    """The captions to translate, in time order: ``clip_ids`` (captions or Quran verse captions), or every caption
    on the caption tracks that are not translations, with every Quran verse caption."""
    from quran_captions import VERSE_TRACK
    tracks = {track.id: track for track in project.tracks if track.kind == "Video"}
    caption_tracks = {tid for tid, track in tracks.items() if track.name.casefold().startswith("caption")}
    verse_tracks = {tid for tid, track in tracks.items() if track.name == VERSE_TRACK}
    if clip_ids is None:
        chosen = [clip for clip in project.clips if not clip.is_group and (
            clip.track_id in verse_tracks or (clip.track_id in caption_tracks
                                              and not is_translation_track(tracks[clip.track_id])))]
    else:
        if not isinstance(clip_ids, list) or not clip_ids or not all(isinstance(item, str) for item in clip_ids):
            raise ValueError("Give the captions to translate as a list of clip ids, or none for every caption.")
        chosen = []
        for clip_id in dict.fromkeys(clip_ids):
            clip = project.clip(clip_id)
            if clip.is_group or clip.track_id not in caption_tracks | verse_tracks:
                raise ValueError("Choose captions: text clips on a Captions track (or Quran verse captions).")
            chosen.append(clip)
    items = []
    for clip in chosen:
        source = project.source(clip.source_id)
        graphic = source.graphic
        if graphic is None or graphic.kind != "text" or not graphic.text.strip():
            continue
        text = graphic.text
        if clip.track_id in verse_tracks:
            line = _verse_line(project, clip, lines)
            items.append(Item(clip.id, clip.start_ms, clip.end_ms, text, "verse", name=clip.label or source.name,
                              kept=line or text))
        elif _protected_at(project, clip.start_ms, clip.end_ms):
            items.append(Item(clip.id, clip.start_ms, clip.end_ms, text, "protected", kept=text))
        elif arabic_spans(text) and "".join(text[a:b] for a, b in arabic_spans(text)).replace(" ", "") == \
                "".join(text.split()):
            items.append(Item(clip.id, clip.start_ms, clip.end_ms, text, "arabic", kept=text))
        else:
            items.append(Item(clip.id, clip.start_ms, clip.end_ms, text, "speech"))
    items.sort(key=lambda item: (item.start, item.end, item.clip_id))
    for number, item in enumerate(items, start=1):
        item.number = number
    if not items:
        raise ValueError("There are no captions with words to translate.")
    return items


def guess_language(texts) -> str:
    """ "ur" when most letters are Urdu / Arabic script, else "en"."""
    from subtitles import caption_script
    joined = " ".join(texts)
    return "ur" if caption_script(joined) == "arabic" else "en"


def spoken_language(project) -> str | None:
    """The language the video speaks, as far as Cutroom knows it: from its transcripts (the media's transcript
    lines), else from its own captions (not a translation track, not the Quran verses); None with no words yet.
    The default first language of the video's titles and captions (ai_budget.default_languages, R14)."""
    texts = [str(cue[2]) for source in project.sources if getattr(source, "transcript", None)
             for cue in source.transcript if len(cue) > 2 and str(cue[2]).strip()]
    if not texts:
        tracks = {track.id: track for track in project.tracks if track.kind == "Video"
                  and track.name.casefold().startswith("caption") and not is_translation_track(track)}
        for clip in project.clips:
            if clip.track_id in tracks and not clip.is_group:
                graphic = project.source(clip.source_id).graphic
                if graphic is not None and graphic.kind == "text" and graphic.text.strip():
                    texts.append(graphic.text)
    return guess_language(texts) if texts else None


def default_target(source: str, caption_languages=None) -> str:
    """The language Translate... offers first for captions in ``source``: the first of this video's caption
    languages (asked at the video's start, R14; ai_budget.VideoLedger.languages) that captions can be translated
    into and that is not ``source``; with none, the other of Urdu and English."""
    for code in caption_languages or ():
        if code in TARGETS and code != source:
            return code
    return "en" if source != "en" else "ur"


# ----------------------------------------------------------------------------- engines
class FakeEngine:
    """For tests and the command's example: a small word list, word by word; placeholders and unknown words stay.
    ``calls`` counts the requests (one batch per translate call)."""
    WORDS = {
        ("ur", "en"): {"صبر": "patience", "بہت": "very", "اہم": "important", "ہے": "is", "یہ": "this", "اور": "and",
                       "پڑھو": "pray", "دو": "give", "ہم": "we", "سب": "all", "کو": "to", "کی": "of", "کا": "of",
                       "دن": "day", "آج": "today", "ہمیں": "we must", "شکر": "gratitude", "کرنا": "do",
                       "چاہیے": "should", "دل": "heart", "سے": "from", "مسجد": "mosque", "میں": "in"},
        ("en", "ur"): {"patience": "صبر", "is": "ہے", "very": "بہت", "important": "اہم", "this": "یہ", "and": "اور"},
    }

    def __init__(self, words: dict | None = None):
        self.words = words
        self.calls = 0
        self.last_texts: list[str] = []

    def translate(self, texts, source: str, target: str, instructions: str = "") -> list[str]:
        self.calls += 1
        self.last_texts = list(texts)
        table = self.words if self.words is not None else self.WORDS.get((source, target), {})
        result = []
        for text in texts:
            result.append(" ".join(table.get(word, word) if not PLACEHOLDER_RE.fullmatch(word) else word
                                   for word in text.split()))
        return result


SCHEMA = {"type": "object", "additionalProperties": False, "required": ["translations"],
          "properties": {"translations": {"type": "array", "items": {"type": "string"}}}}
SYSTEM = ("You translate video captions of Islamic talks (Bayans). Answer with JSON: {\"translations\": [...]}, one "
          "translated caption for each caption given, in the same order, nothing else. Each caption is shown on "
          "its own, so keep each one's meaning in that caption.")


def request_text(texts, source: str, target: str, glossary: Glossary) -> tuple[str, str]:
    """(system, prompt) of one paid request."""
    system = SYSTEM + "\n" + glossary.instructions(source, target)
    prompt = json.dumps({"from": LANGUAGES.get(source, source), "to": LANGUAGES.get(target, target),
                         "captions": [{"n": number, "text": text} for number, text in enumerate(texts, start=1)]},
                        ensure_ascii=False)
    return system, prompt


class ProviderEngine:
    """A language model through the provider path (for a paid one: ai_budget.GuardedProvider, so each request is
    estimated and checked against the video's budget first). ``confirm(estimate) -> bool`` sees the whole cost
    (ai_budget.Estimate of every request together) before the first is sent."""

    def __init__(self, provider, glossary: Glossary | None = None, *, provider_id: str = "", model: str = "",
                 confirm=None):
        self.provider = provider
        self.glossary = glossary
        self.provider_id = provider_id or str(getattr(provider, "id", "") or "")
        self.model = model or str(getattr(provider, "model", "") or "")
        self.confirm = confirm

    def chunks(self, texts) -> list[list[str]]:
        texts = list(texts)
        return [texts[index:index + MAX_PER_REQUEST] for index in range(0, len(texts), MAX_PER_REQUEST)] or [[]]

    def estimate(self, texts, source: str, target: str):
        """The cost before sending (ai_budget.estimate per request, added up), as one Estimate."""
        from ai_budget import Estimate, estimate
        glossary = self.glossary or load_glossary()
        parts = [estimate(self.provider_id, self.model, *request_text(chunk, source, target, glossary), SCHEMA,
                          task=TASK) for chunk in self.chunks(texts)]
        first = parts[0]
        return Estimate(first.provider, first.model, TASK, sum(p.input_tokens for p in parts),
                        sum(p.likely_output for p in parts), sum(p.most_output for p in parts),
                        sum(p.likely_usd for p in parts), sum(p.most_usd for p in parts), first.note)

    def translate(self, texts, source: str, target: str, instructions: str = "") -> list[str]:
        glossary = self.glossary or load_glossary()
        texts = list(texts)
        if self.confirm is not None and not self.confirm(self.estimate(texts, source, target)):
            raise ValueError(NOT_SENT)
        result = []
        for chunk in self.chunks(texts):
            system, prompt = request_text(chunk, source, target, glossary)
            answer = self.provider.complete_json(system, prompt, SCHEMA, name="caption_translation")
            got = answer.get("translations") if isinstance(answer, dict) else None
            if not isinstance(got, list) or len(got) != len(chunk) or not all(isinstance(t, str) for t in got):
                raise ValueError(f"The model gave {len(got) if isinstance(got, list) else 'no'} translations for "
                                 f"{len(chunk)} captions, so nothing was changed. Try again.")
            result.extend(got)
        return result


def local_model_status(models_dir=None) -> tuple[bool, str]:
    """(ready, sentence) for the local translation model: never ready until its checksums are recorded and its
    files are in ``models_dir``/indictrans2 with those checksums."""
    files = LOCAL_MODEL["files"]
    if not all(record["sha256"] for record in files.values()):
        return False, NO_LOCAL
    if models_dir is None:
        return False, NO_LOCAL
    from checksums import file_sha256
    folder = Path(models_dir) / LOCAL_MODEL["folder"]
    for direction, record in files.items():
        archive = folder / f"{direction}.zip"
        try:
            if file_sha256(archive) != record["sha256"]:
                return False, f"The local translation model's {direction} file does not match its checksum."
        except OSError:
            return False, NO_LOCAL
    return True, ""


def download_local_model(models_dir=None, **_options) -> None:
    """The download-on-request. It refuses while no checksum is recorded (and Cutroom never starts it by itself)."""
    if not all(record["sha256"] and record["url"] for record in LOCAL_MODEL["files"].values()):
        raise ValueError("The local translation model cannot be downloaded yet: its checksum is not recorded "
                         "(docs/research/caption-translation.md). Nothing was downloaded.")
    raise ValueError("Downloading the local translation model is not built yet. Nothing was downloaded.")


class LocalModelEngine:
    """IndicTrans2 through CTranslate2 and SentencePiece (optional packages, not dependencies), from the checked
    model folder. Refuses with a plain sentence when the model or the packages are missing."""

    def __init__(self, models_dir):
        ready, why = local_model_status(models_dir)
        if not ready:
            raise ValueError(why)
        self.folder = Path(models_dir) / LOCAL_MODEL["folder"]

    def translate(self, texts, source: str, target: str, instructions: str = "") -> list[str]:
        try:
            import ctranslate2
            import sentencepiece
        except ImportError:
            raise ValueError("The local translation model needs the ctranslate2 and sentencepiece packages, which "
                             "are not installed. Nothing was changed.") from None
        direction = "en-indic" if source == "en" else "indic-en"
        folder = self.folder / direction
        translator = ctranslate2.Translator(str(folder), device="cpu", compute_type="int8", inter_threads=1)
        source_model = sentencepiece.SentencePieceProcessor(model_file=str(folder / "source.model"))
        target_model = sentencepiece.SentencePieceProcessor(model_file=str(folder / "target.model"))
        codes = LOCAL_MODEL["codes"]
        batch = [[codes[source], codes[target]] + source_model.encode(text, out_type=str) for text in texts]
        output = translator.translate_batch(batch, beam_size=4, max_batch_size=16)
        return [target_model.decode(result.hypotheses[0]) for result in output]


def engine_for_video(settings, mode: str | None, *, consent=None, guard=None, confirm=None, models_dir=None,
                     glossary: Glossary | None = None) -> tuple:
    """(engine or None, note) for a video in ``mode`` - the pattern of shorts_finder.ranking_providers: Paid and
    Mixed use the connected paid provider (AISettings.paid_choice), held to the video's budget by ``guard(provider,
    choice)`` (the window gives ai_budget.GuardedProvider) after ``consent(provider id)``; without either nothing is
    sent. Local uses the local model when it is installed. ``note`` says plainly what is missing."""
    if mode in ("paid", "mixed"):
        from ai_providers import PROVIDERS
        choice = settings.paid_choice() if settings is not None else None
        if choice is None:
            return None, NO_PAID
        info = PROVIDERS[choice["provider"]]
        if consent is None or not consent(info.id):
            return None, f"You did not allow sending the captions to {info.title}, so nothing was sent."
        if guard is None:
            return None, f"{info.title} needs this video's budget first, so nothing was sent."
        provider = guard(settings.provider("plan", choice=choice), choice)
        return ProviderEngine(provider, glossary, provider_id=info.id, model=choice["model"], confirm=confirm), ""
    try:
        return LocalModelEngine(models_dir), ""
    except ValueError as error:
        return None, str(error)


# ----------------------------------------------------------------------------- the command
def _place(graphic, project, position: str) -> None:
    if position == "above":
        graphic.y = max(0.0, float(graphic.y) - float(graphic.height))
    elif position == "below":
        graphic.y = max(0.0, min(float(project.height) - float(graphic.height),
                                 float(graphic.y) + float(graphic.height)))


def translations_for(items, translations, glossary: Glossary, source: str, target: str, engine) -> dict:
    """clip id -> the finished text of each speech caption: from ``translations`` (clip id -> text), or from the
    engine (one batch: placeholders in, words back out); glossary spellings preferred."""
    speech = [item for item in items if item.kind == "speech"]
    texts: dict[str, str] = {}
    if translations is not None:
        if not isinstance(translations, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                         for k, v in translations.items()):
            raise ValueError("translations: give {caption clip id: translated text}.")
        for item in speech:
            if not str(translations.get(item.clip_id, "")).strip():
                raise ValueError(f"No translation was given for caption {item.number} ({item.text[:40]}).")
            texts[item.clip_id] = " ".join(translations[item.clip_id].split())
    elif speech:
        protected = [protect(item.text, glossary, source, target) for item in speech]
        try:
            answers = engine.translate([p.text for p in protected], source, target, glossary.instructions(source,
                                                                                                         target))
        except InterruptedError as stop:  # ai_budget.BudgetStop: nothing was sent.
            raise ValueError(str(stop)) from None
        except RuntimeError as error:  # ai_providers.ProviderError
            raise ValueError(f"The translation could not be made: {error} Nothing was changed.") from None
        if not isinstance(answers, list) or len(answers) != len(speech):
            raise ValueError("The translation engine gave the wrong number of captions, so nothing was changed.")
        for item, guarded, answer in zip(speech, protected, answers):
            texts[item.clip_id] = restore(str(answer), guarded.values)
    for clip_id, text in texts.items():
        texts[clip_id] = two_lines(prefer(text, glossary, target), LINE_LIMIT, glossary.honorifics)
    return texts


def translate_captions(self, language: str = "en", clip_ids: list | None = None, translations: dict | None = None,
                       engine: str = "auto", position: str = "above", source_language: str = "") -> dict:
    """Translate captions into a new caption track named after ``language`` (see the module). ``clip_ids``: the
    captions (none: every caption); ``translations``: {clip id: text} already translated (no engine is asked);
    ``engine``: "auto" (the engine the window set for this video's AI mode) or "fake" (tests); ``position``:
    where the new captions sit ("above" the originals, "below", or the "same" place). ONE undo. Returns {"track",
    "track_id", "captions", "translated", "kept", "notes"}."""
    from effects import validate_graphic
    from project import Clip, Source, Track, new_id
    if language not in TARGETS:
        raise ValueError("Translate into English (\"en\") or Urdu (\"ur\").")
    if position not in POSITIONS:
        raise ValueError("position must be above, below or same.")
    if engine not in ("auto", "fake"):
        raise ValueError("engine must be auto or fake.")
    glossary = load_glossary(getattr(self, "caption_glossary_path", None))
    items = gather(self.project, clip_ids, lines=getattr(self, "quran_translation", None))
    speech = [item for item in items if item.kind == "speech"]
    source = source_language or (guess_language(item.text for item in speech) if speech else "ur")
    if source not in LANGUAGES:
        raise ValueError("source_language must be en, ur or ar (or empty: found from the captions).")
    if speech and source == language and translations is None:
        raise ValueError(f"These captions are already in {LANGUAGES[language]}. Choose the other language.")
    chosen = FakeEngine() if engine == "fake" else getattr(self, "caption_translation_engine", None)
    if speech and translations is None and chosen is None:
        raise ValueError(NEEDS_ENGINE)
    texts = translations_for(items, translations, glossary, source, language, chosen)
    notes = []
    english = getattr(self, "quran_translation_english", None)
    for item in items:
        if item.kind == "verse" and language == "en":
            item.kept = english_verse(item, english)
            if english is None:
                notes.append(ENGLISH_VERSE_NOTE.format(name=item.name or f"Verse caption {item.number}"))
        elif item.kind == "verse" and item.kept == item.text:
            notes.append(VERSE_NOTE.format(name=item.name or f"Verse caption {item.number}"))
        elif item.kind == "protected":
            notes.append(PROTECTED_NOTE.format(number=item.number))
        elif item.kind == "arabic":
            notes.append(ARABIC_NOTE.format(number=item.number))
        elif item.kind == "speech" and not fits(texts[item.clip_id]):
            notes.append(LONG_NOTE.format(number=item.number))
    name = track_name(language)

    def change(project) -> dict:
        found = next((track for track in project.tracks if track.kind == "Video" and track.name == name), None)
        if found is None:
            found = Track(new_id(), name, "Video")
            last_video = max((index for index, track in enumerate(project.tracks) if track.kind == "Video"),
                             default=-1)
            project.tracks.insert(last_video + 1, found)
        self._unlocked(project, found.id)
        spans = [(item.start, item.end) for item in items]
        project.clips = [clip for clip in project.clips if not (
            clip.track_id == found.id and any(low < clip.end_ms and high > clip.start_ms for low, high in spans))]
        added = 0
        for item in items:
            original = project.clip(item.clip_id)
            graphic = deepcopy(project.source(original.source_id).graphic)
            graphic.text = texts[item.clip_id] if item.kind == "speech" else item.kept
            # Urdu in Noto Nastaliq Urdu, English back in the stock font; a font the owner chose is kept.
            graphic.font_family = fonts.default_family(graphic.font_family, graphic.text, translated=True)
            if item.kind == "verse" and graphic.font_family == fonts.QURAN_FONT and graphic.text != item.text:
                # The Quran font is for the verified verse only: its reference or translation line is not a verse.
                graphic.font_family = fonts.URDU_FONT if fonts.is_urdu(graphic.text) else fonts.STOCK_FAMILY
            graphic.word_times = []
            graphic.emphasis_words = []
            if item.kind == "speech":
                graphic.alignment = "center"
            _place(graphic, project, position)
            validate_graphic(graphic)
            label = item.name if item.kind == "verse" else f"{LANGUAGES[language]} {item.number}"
            caption = Source(new_id(), "", graphic.text.split("\n")[0][:80] or label, "Graphic",
                             item.end - item.start, True, False, project.width, project.height, graphic=graphic)
            project.sources.append(caption)
            project.clips.append(Clip(new_id(), caption.id, found.id, item.start, 0, item.end - item.start,
                                      label=label))
            added += 1
        return {"track": name, "track_id": found.id, "captions": added, "translated": len(texts),
                "kept": added - len(texts), "notes": notes}

    return self._change(change)


METHODS = {"translate_captions": translate_captions}


def attach(editor_class) -> None:
    """Give the Editor captions.translate, with ``caption_translation_engine`` (None until the window sets the
    engine of the open video's AI mode), ``caption_glossary_path`` (None: the bundled glossary) and
    ``quran_translation_english`` (None: English tracks show a verse's reference only, decision 63; set only once
    the owner recorded the permission of the English Kanz ul Iman's translator)."""
    for attribute in ("caption_translation_engine", "caption_glossary_path", "quran_translation_english"):
        if attribute not in editor_class.__dict__:
            setattr(editor_class, attribute, None)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["FakeEngine", "GLOSSARY_FILE", "Glossary", "LANGUAGES", "LINE_LIMIT", "LOCAL_MODEL", "LocalModelEngine",
           "NEEDS_ENGINE", "NO_LOCAL", "NO_PAID", "ProviderEngine", "Term", "arabic_spans", "attach",
           "default_target", "download_local_model", "engine_for_video", "fits", "gather", "guess_language",
           "load_glossary", "local_model_status", "prefer", "protect", "restore", "spoken_language", "track_name",
           "translate_captions", "translations_for", "two_lines"]
