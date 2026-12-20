"""The offline Urdu word check (task CRAFT; research note r9 "typography" section 5): a word a model writes in Urdu
must be a real word - Cutroom refuses unknown words and never "corrects" one to a similar word (that would be one
more invented word).

A word is known when, after normalise(), it is in:
  - the Hunspell Urdu list ur_PK.dic (116 381 words; LGPL-2.1-or-later), or
  - wordfreq 3.1.1's Urdu list (23 201 words with frequencies; data CC BY-SA 4.0), or
  - the video's own words: its transcripts, captions and titles, its Quran / Kanzul Iman lines, or
  - the Quran text and the Kanzul Iman translation Cutroom has (the Arabic of a verse or a dua), or
  - the Islamic glossary (resources/glossary/islamic_terms.json), or
  - the owner's glossary <data>/urdu_words_owner.txt (one word or name per line; he adds names and terms once).

Both lists ship in resources/urdu_words/ (not downloaded to the data folder): Cutroom works offline from its first
start, the tests need no network, and the files are small (1.8 MB). Their licences and attribution are in
resources/urdu_words/README.md; DEPENDENCIES.md lists them with their SHA-256.

Normalisation: Unicode NFC; Arabic yeh / alef maksura -> Urdu yeh (U+06CC), Arabic kaf -> keheh (U+06A9), Arabic
heh -> heh goal (U+06C1); vowel marks (tashkeel), Quran marks, the superscript alef, tatweel and the zero-width
joiners and direction marks are removed; punctuation around a word is stripped.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import threading
import unicodedata

RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "urdu_words"
HUNSPELL_FILE = RESOURCE_DIR / "ur_PK.dic"
WORDFREQ_FILE = RESOURCE_DIR / "wordfreq_ur.txt"
GLOSSARY_FILE = RESOURCE_DIR.parent / "glossary" / "islamic_terms.json"
OWNER_FILE = "urdu_words_owner.txt"   # In the data folder: the owner's own names and terms, one a line.
LIST_SHA256 = {"ur_PK.dic": "d5db8f4c8887471c5ff18b35cb4852c7271e56644ef5d0677e2bd97741d2d429",
               "wordfreq_ur.txt": "693d311d0aedcf6c1201cd532b1e95667527e9676a778f2a65348d27d21af324"}
_LETTERS = str.maketrans({"\u064A": "\u06CC", "\u0649": "\u06CC", "\u0643": "\u06A9", "\u0647": "\u06C1"})
# Marks removed: tashkeel and other combining Arabic marks, the superscript alef, Quran annotation signs, tatweel,
# zero-width (non-)joiners and direction marks.
_MARKS = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06DC\u06DF-\u06E8\u06EA-\u06ED\u0640"
                    "\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]")
# A word: a run of Arabic-script letters and marks (punctuation such as the Arabic comma, the full stop U+06D4
# and the question mark, digits and Latin letters end it).
_WORD = re.compile("[\u0621-\u063A\u0640-\u065F\u066E-\u06D3\u06D5-\u06ED\u06EE\u06EF\u06FA-\u06FF"
                   "\u0750-\u077F\u200C\u200D]+")
_LETTER = re.compile("[\u0621-\u063A\u0641-\u064A\u066E-\u06D3\u06D5\u06FA-\u06FF\u0750-\u077F]")

# An entry with one of these needs normalise(): the Arabic letters it maps, the marks it removes (decomposed hamza
# and madda forms are marks too until NFC joins them).
_NEEDS_WORK = re.compile(_MARKS.pattern[:-1] + "\u064A\u0649\u0643\u0647\u0654\u0655\u0653]")

_LOCK = threading.Lock()
_BASE: set[str] | None = None
_RELIGIOUS: set[str] | None = None


def normalise(word: str) -> str:
    """The form both the lists and the checked words are compared in (module docstring)."""
    text = unicodedata.normalize("NFC", str(word or ""))
    text = _MARKS.sub("", text).translate(_LETTERS)
    return text.strip()


def tokens(text: str) -> list[str]:
    """The Urdu-script words of a text, in order, as written (punctuation and Latin words left out)."""
    return [word for word in _WORD.findall(str(text or "")) if _LETTER.search(word)]


def _words_of(text: str) -> set[str]:
    return {normalise(token) for token in tokens(text)} - {""}


def _read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return []


def _entry_words(entry: str) -> set[str]:
    """One list entry's words: most entries are one plain word that needs no work (the fast path)."""
    if " " in entry or not _WORD.fullmatch(entry):
        return _words_of(entry)
    return {normalise(entry) if _NEEDS_WORK.search(entry) else entry}


def _hunspell() -> set[str]:
    words: set[str] = set()
    for line in _read_lines(HUNSPELL_FILE)[1:]:  # The first line is the count.
        entry = line.split("/", 1)[0].strip()
        if entry and not entry.startswith("#"):
            words |= _entry_words(entry)
    return words


def _wordfreq() -> set[str]:
    words: set[str] = set()
    for line in _read_lines(WORDFREQ_FILE):
        if line and not line.startswith("#"):
            words |= _entry_words(line.split("\t", 1)[0])
    return words


def _base() -> set[str]:
    """Hunspell + wordfreq + the glossary, read once per process (about 0.2 s on a quiet PC, 10 MB)."""
    global _BASE
    with _LOCK:
        if _BASE is None:
            _BASE = _hunspell() | _wordfreq() | _glossary_words()
        return _BASE


def _glossary_words() -> set[str]:
    try:
        data = json.loads(GLOSSARY_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    found: set[str] = set()

    def walk(value):
        if isinstance(value, str):
            found.update(_words_of(value))
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key not in ("about", "id", "kind"):
                    walk(item)
    walk(data.get("terms", []))
    return found


def _religious(data_dir=None) -> set[str]:
    """The words of the verified Quran text (and of the Kanzul Iman translation when it is installed in the data
    folder), read only when a word is not in the lists."""
    global _RELIGIOUS
    with _LOCK:
        if _RELIGIOUS is None:
            words: set[str] = set()
            try:
                import quran_text
                for _sura, _verse, text in quran_text.load().verses():
                    words.update(_words_of(text))
            except Exception:  # noqa: BLE001 - without the Quran text the lists still check
                pass
            _RELIGIOUS = words
        words = _RELIGIOUS
    if data_dir is None:
        return words
    try:
        import quran_text
        translation = quran_text.KanzulIman(data_dir)
        if translation.available():
            extra: set[str] = set()
            for line in translation.load().values():
                extra.update(_words_of(line))
            return words | extra
    except Exception:  # noqa: BLE001 - not installed: the verses' Arabic still counts
        pass
    return words


def owner_words(data_dir) -> set[str]:
    """The owner's glossary (<data>/urdu_words_owner.txt): every Urdu word on its lines ('#' starts a comment)."""
    if data_dir is None:
        return set()
    words: set[str] = set()
    for line in _read_lines(Path(data_dir) / OWNER_FILE):
        if not line.strip().startswith("#"):
            words.update(_words_of(line))
    return words


def add_owner_word(data_dir, word: str) -> None:
    """Add a word or a name to the owner's glossary (the Rules tab or a refusal's "This word is right")."""
    path = Path(data_dir) / OWNER_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as stream:
        stream.write(str(word).strip() + "\n")


def project_words(project) -> set[str]:
    """The video's own words: transcripts (cues and word timings), every text graphic (captions, titles), the Quran
    / Kanzul Iman lines on its clips, its media and clip names."""
    if project is None:
        return set()
    words: set[str] = set()
    for source in getattr(project, "sources", []):
        for cue in getattr(source, "transcript", None) or []:
            if len(cue) >= 3:
                words.update(_words_of(str(cue[2])))
        for item in getattr(source, "transcript_words", None) or []:
            if len(item) >= 3:
                words.update(_words_of(str(item[2])))
        graphic = getattr(source, "graphic", None)
        if graphic is not None and getattr(graphic, "kind", "") == "text":
            words.update(_words_of(graphic.text))
        words.update(_words_of(getattr(source, "name", "")))
    for clip in getattr(project, "clips", []):
        line = getattr(clip, "quran_line", None) or {}
        words.update(_words_of(str(line.get("line", ""))))
        words.update(_words_of(getattr(clip, "label", "")))
    return words


def unknown_words(text: str, *, project=None, extra=(), data_dir=None) -> list[str]:
    """The Urdu words of ``text`` Cutroom does not know, as written, each once, in order. ``extra``: more known
    words (a phrase bank, names the caller trusts); ``data_dir``: the owner's glossary and Kanzul Iman there."""
    words = tokens(text)
    if not words:
        return []
    base = _base()
    local = None
    unknown, seen = [], set()
    for word in words:
        form = normalise(word)
        if not form or form in base or form in seen:
            continue
        if local is None:
            local = project_words(project) | owner_words(data_dir) | {normalise(item) for value in extra
                                                                     for item in tokens(str(value))}
        if form in local:
            continue
        seen.add(form)
        unknown.append(word)
    if unknown:
        religious = _religious(data_dir)
        unknown = [word for word in unknown if normalise(word) not in religious]
    return unknown


def why_unknown(text: str, *, project=None, extra=(), data_dir=None) -> str:
    """polish_recipe.check_text's form: "" when every Urdu word is known, else why the text is refused."""
    unknown = unknown_words(text, project=project, extra=extra, data_dir=data_dir)
    if not unknown:
        return ""
    shown = ", ".join(unknown[:5]) + (" ..." if len(unknown) > 5 else "")
    return (f"it has Urdu words Cutroom does not know ({shown}): use real words (or the video's own words); "
            "a name can be added to your word list")


def known(word: str, *, project=None, extra=(), data_dir=None) -> bool:
    return not unknown_words(word, project=project, extra=extra, data_dir=data_dir)


def list_sizes() -> dict:
    """How many words each shipped list holds (after normalisation), for the About box and the tests."""
    hunspell, frequency = _hunspell(), _wordfreq()
    return {"hunspell": len(hunspell), "wordfreq": len(frequency), "together": len(hunspell | frequency)}


__all__ = ["HUNSPELL_FILE", "LIST_SHA256", "OWNER_FILE", "WORDFREQ_FILE", "add_owner_word", "known", "list_sizes",
           "normalise", "owner_words", "project_words", "tokens", "unknown_words", "why_unknown"]
