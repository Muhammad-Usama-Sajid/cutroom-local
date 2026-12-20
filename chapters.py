"""Chapters and quotes for long talks (Bayans), written for the owner (Phase E wave 1, batch D; the combined report of
13 November 2026, rank 5; details in docs/research/deep-2026-11-13/04 section 2.6 and 06 section 2.3).

    from_project(project)        the chapters of the open sequence: whole sentences of its transcript on timeline
                                 time (shorts_finder.gather), the protected parts and the recognised verses
    chapters(sentences, ...)     [Chapter]: topic boundaries from the words (shorts_finder.topic_boundaries, no
                                 model) merged to a few chapters for the talk's length, never inside a protected part
                                 (recitation, quotations) or a recognised verse; each recognised recitation is its own
                                 chapter named by sura and verse numbers ("Surah Al-Mulk 67:1-5"). YouTube's rules
                                 (CHAPTER_RULES): the first at 0:00, at least three, each 10 s or longer - fewer than
                                 three make no chapters at all ([]).
    titles                       model-free: the chapter's own topic words (the words it says more than the rest of
                                 the talk), in the talk's language. name_with_model(...) may give the topic chapters a
                                 short title through the video's provider (the window's video_provider: consent and
                                 the video's budget); a recitation chapter is never renamed by a model.
    description_text(chapters)   the "0:00 Title" lines of a description.
    decide(project, ...)         THE chapters, in one place (question 110): the chapter markers when there are any,
                                 else the named markers that look like sections (section_problem; YouTube's spacing),
                                 else the transcript (from_project) - with every marker used or skipped and why, in
                                 plain words (Decision.summary). The Make Chapters dialog, chapters.make (Complete
                                 Edit), chapters.text and the Publishing description (chapters_from_markers) use it.
    write_markers(editor, ...)   the chapters as blue markers, ONE undo; the markers Make Chapters wrote before are
                                 replaced, the owner's own markers stay. The Publishing extension already turns the
                                 markers into the description's chapters (chapters_from_markers).
    quotes(sentences, ...)       a few short whole sentences worth sharing: never cut inside a sentence, never a
                                 sentence that leans on the one before it, never a protected part or a verse (R17;
                                 the verse text comes only from the verified Quran file, R15).

Commands (attach()): chapters.make (Editor.make_chapters, writes the markers, one undo) and chapters.text
(Editor.chapters_text, read-only: the chapters, their description lines and the quotes).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import math
import re

import shorts_finder as sf

# YouTube's chapter rules. They can change: kept here, in one place, with their source and the date they were read.
CHAPTER_RULES = {
    "first_at_ms": 0,          # The first chapter starts at 0:00.
    "min_count": 3,            # At least three chapters, or YouTube shows none.
    "min_length_ms": 10_000,   # Each chapter 10 seconds or longer.
    "source": "https://support.google.com/youtube/answer/9884579 (Video chapters); docs/research/deep-2026-11-13/"
              "06-creators-publishing-linking.md section 2.3",
    "read": "2026-11-13",
}
CHAPTER_MIN_MS = CHAPTER_RULES["min_length_ms"]
CHAPTERS_MIN = CHAPTER_RULES["min_count"]
MAX_CHAPTERS = 15            # Report 04: 5-15 chapters for a 1-2 hour talk.
MS_PER_CHAPTER = 6 * 60_000  # About one chapter per 6 minutes of talk (1 h: 10, 2 h: 15).
TITLE_WORDS = 3              # A model-free title names up to three topic words.
TITLE_MAX_CHARS = 60
VERSE_JOIN_MS = 5000         # Verse captions this close together are one recitation.
MARKER_COLOR = "blue"
MARKER_TAG = "Made by Make Chapters."  # The comment of the markers this module writes (replaced next time).
QUOTE_WORDS = (6, 30)        # A quote is one whole sentence of 6-30 words ...
QUOTE_MS = (2000, 20000)     # ... 2-20 seconds long ...
QUOTE_GAP_MS = 60_000        # ... and the quotes are a minute apart.
MAX_QUOTES = 5
_VERSE_LABEL = re.compile(r"(\d{1,3}):(\d{1,3})")

TITLE_SYSTEM = """You name the chapters of a long talk (a Bayan) for a video description, for Cutroom, a video editor.
Each chapter has an id and the words spoken in it. Give each a short title (at most 6 words) in the language of the
talk, faithful to what is said, calm and respectful: no clickbait, no anger, no exaggeration. Never quote or name a
Quran verse or a hadith you are not given. Answer only with the JSON asked for."""
TALK_LANGUAGE = "in the language of the\ntalk"   # The words title_system replaces with the video's title language.


def title_system(language: str | None = None) -> str:
    """TITLE_SYSTEM; with ``language`` (a code of ai_budget.LANGUAGES: the first of the video's title languages, the
    owner's answer R14) the titles are asked in that language instead of the talk's. An unknown code: the talk's."""
    from ai_budget import LANGUAGES
    if language not in LANGUAGES:
        return TITLE_SYSTEM
    return TITLE_SYSTEM.replace(TALK_LANGUAGE, f"in {LANGUAGES[language]} (the language chosen for this\nvideo's "
                                               "titles)")


@dataclass
class Chapter:
    start_ms: int
    title: str
    kind: str = "topic"      # "topic" or "recitation" (named by sura and verse numbers; never by a model).
    why: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Recitation:
    """A recognised recitation on timeline time: sura, first and last verse (0 = the Basmala before a sura)."""
    start_ms: int
    end_ms: int
    sura: int
    first: int
    last: int

    @property
    def title(self) -> str:
        import quran_text
        name = quran_text.sura_name(self.sura)
        if self.first == 0 and self.last == 0:
            return f"Bismillah (Surah {name})"
        first = max(1, self.first)
        verses = f"{first}" if self.last == first else f"{first}-{self.last}"
        return f"Surah {name} {self.sura}:{verses}"


@dataclass
class Quote:
    start_ms: int
    end_ms: int
    text: str
    why: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def clock(ms: int) -> str:
    """YouTube's chapter time: "0:00", "12:34", "1:02:03" (seconds rounded down, so a chapter never starts early)."""
    seconds = max(0, int(ms) // 1000)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


# ----------------------------------------------------------------------------- recognised verses (read-only)
def recitations_of(project) -> list[Recitation]:
    """The certain recitations of the open sequence: the clips of quran_captions' "Quran Verses" track, whose labels
    are verse references ("Al-Baqarah 2:255", "... (part)", "Bismillah (Al-Ikhlas)"). Pieces of the same sura with
    the next verse (or the same one) within VERSE_JOIN_MS are one recitation. Uncertain matches (the orange
    "Possible: ... - check" markers) are not named: they are only protected from cuts."""
    import quran_text
    from quran_captions import VERSE_TRACK
    tracks = {track.id for track in project.tracks if track.name == VERSE_TRACK}
    pieces = []
    for clip in project.clips:
        if clip.track_id not in tracks or clip.is_group:
            continue
        label = str(clip.label or "")
        found = _VERSE_LABEL.search(label)
        if found:
            sura, verse = int(found.group(1)), int(found.group(2))
        else:
            name = label[label.find("(") + 1:label.rfind(")")] if label.startswith("Bismillah (") else ""
            if name not in quran_text.SURA_NAMES:
                continue
            sura, verse = quran_text.SURA_NAMES.index(name) + 1, 0
        if 1 <= sura <= quran_text.SURA_COUNT:
            pieces.append((clip.start_ms, clip.start_ms + clip.duration_ms, sura, verse))
    pieces.sort()
    found_ranges: list[Recitation] = []
    for start, end, sura, verse in pieces:
        last = found_ranges[-1] if found_ranges else None
        if (last is not None and last.sura == sura and verse in (last.last, last.last + 1)
                and start - last.end_ms <= VERSE_JOIN_MS):
            last.end_ms, last.last = max(last.end_ms, end), max(last.last, verse)
            if last.first == 0 and verse:
                last.first = verse
        else:
            found_ranges.append(Recitation(start, end, sura, verse, verse))
    return found_ranges


def recitations_from_matches(matches, at=None) -> list[Recitation]:
    """Recitations from quran_match.Match records (source time) or dicts with sura / first / last / start_ms /
    end_ms; ``at(ms)`` turns a source time into timeline time (None: the same). Only certain ones are named."""
    found = []
    for item in matches or []:
        get = item.get if isinstance(item, dict) else lambda key, default=None, obj=item: getattr(obj, key, default)
        if not get("certain", True):
            continue
        first = get("first", get("first_verse"))
        last = get("last", get("last_verse", first))
        start, end = int(get("start_ms")), int(get("end_ms"))
        if at is not None:
            start, end = at(start), at(end)
        found.append(Recitation(start, end, int(get("sura")), int(first), int(last)))
    return sorted(found, key=lambda item: item.start_ms)


# ----------------------------------------------------------------------------- titles without a model
# Urdu words that carry no topic, beyond shorts_finder's stop words (helper BAYAN, request 109: a 5 min Bayan's chapter
# was titled "ہوگا، ہوں اور ایسا" - "will be, am and such"). Folded as the tokens are (text_fold) when first used.
TITLE_STOPWORDS = (
    "ہوگا", "ہوگی", "ہوں", "ہوا", "ہوئی", "ہوئے", "ہوتا", "ہوتی", "ہوتے", "تھے", "گا", "گی", "گے", "ایسا", "ایسی",
    "ایسے", "ویسا", "ایک", "اس", "ان", "اسی", "انہی", "انہیں", "انہوں", "اسے", "جس", "جن", "جسے", "کچھ", "سب",
    "کیوں", "کب", "کہاں", "کون", "کیسے", "کوئی", "کسی", "اپنے", "اپنی", "اپنا", "ہمارے", "ہماری", "ہمارا", "تمہارے",
    "آپ", "کرتے", "کرتی", "کرتا", "کرنا", "کرنے", "کیا", "کئے", "کیے", "گئے", "گئی", "رہا", "رہی", "والے", "والی",
    "والا", "بہت", "پھر", "اب", "یہاں", "وہاں", "جب", "تب", "لیکن", "مگر", "اگر", "تک", "ساتھ", "بعد", "پہلے", "نے",
    "ہی", "دیا", "دی", "دے", "دیں", "لیا", "لی", "لے", "سکتا", "سکتی", "سکتے", "چاہیے", "یعنی", "جی", "ہاں", "نہ",
    "وہی", "یہی", "کہا", "کہتے", "کہتا", "کہ", "تو", "جاتا", "جاتی", "جاتے", "جائے", "رہے", "آج")
_TITLE_STOP: set = set()


def _title_stop() -> set:
    if not _TITLE_STOP:
        from text_fold import fold_script
        _TITLE_STOP.update(fold_script(word).casefold() for word in TITLE_STOPWORDS)
    return _TITLE_STOP


def _surface_words(text: str) -> list[tuple[str, str]]:
    """(token as shorts_finder folds it, the word as written) for each word of ``text`` that carries a topic."""
    pairs = []
    stop = _title_stop()
    for word in sf.WORDS.findall(text):
        folded = sf._tokens(word)
        if folded and folded[0] not in stop:
            pairs.append((folded[0], word))
    return pairs


def _overlaps(start: int, end: int, ranges) -> bool:
    return any(low < end and high > start for low, high, *_rest in ranges)


def topic_titles(spans, sentences, avoid=()) -> list[str]:
    """A title per span (start_ms, end_ms): the words the span says most, weighed against the other spans (tf-idf),
    as they are written, joined in the talk's own way ("Prayer, mosque and wudu"); sentences inside ``avoid``
    (protected parts, verses) are not read. A span without such words gets its first sentence, shortened."""
    bags, written = [], []
    for start, end in spans:
        bag, forms = Counter(), {}
        for sentence in sentences:
            if sentence.start_ms >= end or sentence.end_ms <= start:
                continue
            if _overlaps(sentence.start_ms, sentence.end_ms, avoid):
                continue
            for token, word in _surface_words(sentence.text):
                bag[token] += 1
                forms.setdefault(token, Counter())[word] += 1
        bags.append(bag)
        written.append(forms)
    count = len(bags)
    seen = Counter(token for bag in bags for token in bag)
    titles = []
    for index, (start, end) in enumerate(spans):
        bag, forms = bags[index], written[index]
        scored = sorted(bag, key=lambda token: (-bag[token] * math.log(1 + count / seen[token]), token))
        chosen = [token for token in scored if bag[token] >= 2][:TITLE_WORDS] or scored[:1]
        # A word also written in small letters is an ordinary word ("Prayer" at a sentence's start is "prayer");
        # a name is always written with its capital ("Allah", "Madinah") and keeps it.
        words = [next((word for word, _n in forms[token].most_common() if word == word.lower()),
                      forms[token].most_common(1)[0][0]) for token in chosen]
        if words:
            arabic = sum(1 for word in words if sf.ARABIC.search(word)) > len(words) / 2
            comma, conjunction = ("، ", " اور ") if arabic else (", ", " and ")
            title = words[0] if len(words) == 1 else comma.join(words[:-1]) + conjunction + words[-1]
            title = title[:1].upper() + title[1:]
        else:
            first = next((s.text for s in sentences if start <= s.start_ms < end
                          and not _overlaps(s.start_ms, s.end_ms, avoid)), "")
            title = sf.short_title(first, TITLE_MAX_CHARS) if first else ""
        titles.append(title[:TITLE_MAX_CHARS].strip() or f"Part {index + 1}")
    return titles


# ----------------------------------------------------------------------------- the chapters
def _inside(at: int, ranges) -> bool:
    return any(low < at < high for low, high, *_rest in ranges)


def target_count(duration_ms: int) -> int:
    """How many chapters a talk of this length gets at most: one per MS_PER_CHAPTER, 3 to MAX_CHAPTERS."""
    return max(CHAPTERS_MIN, min(MAX_CHAPTERS, round(duration_ms / MS_PER_CHAPTER)))


def chapters(sentences, duration_ms: int, *, protected=(), recitations=(), pauses=None,
             most: int | None = None) -> list[Chapter]:
    """The chapters of a talk by YouTube's rules ([] when the talk does not make three). ``sentences``:
    shorts_finder.Sentence on timeline time; ``protected``: (start, end, ...) ranges no chapter starts inside;
    ``recitations``: Recitation records (each its own chapter); ``pauses``: the pause after each sentence
    (shorts_finder.gap_pauses, with a speech map when there is one); ``most``: at most this many chapters."""
    duration = int(duration_ms or 0)
    sentences = list(sentences)
    if duration < CHAPTERS_MIN * CHAPTER_MIN_MS:
        return []
    most = max(CHAPTERS_MIN, int(most or target_count(duration)))
    gap = max(CHAPTER_MIN_MS, duration // (most * 3))
    recitations = [item for item in recitations if 0 <= item.start_ms < duration]
    blocked = list(protected) + [(item.start_ms, item.end_ms) for item in recitations]
    chosen: dict[int, Chapter] = {}

    def free(at: int, room: int) -> bool:
        return (CHAPTER_MIN_MS <= at or at == 0) and duration - at >= CHAPTER_MIN_MS and all(
            abs(at - other) >= room for other in chosen)

    # 1. Each recitation is its own chapter; the talk after it starts the next one.
    for item in recitations:
        at = 0 if item.start_ms < CHAPTER_MIN_MS else item.start_ms
        if free(at, CHAPTER_MIN_MS) and len(chosen) < most:
            chosen[at] = Chapter(at, item.title, "recitation", "A recognised recitation.")
    if 0 not in chosen:
        chosen[0] = Chapter(0, "", "topic", "The start.")
    for item in recitations:
        after = next((s.start_ms for s in sentences if s.start_ms >= item.end_ms
                      and not _inside(s.start_ms, blocked)), None)
        if after is not None and free(after, CHAPTER_MIN_MS) and len(chosen) < most:
            chosen[after] = Chapter(after, "", "topic", "The talk goes on after the recitation.")
    # 2. Topic boundaries, deepest first, never inside a protected part, a verse or a quotation.
    boundaries = sf.topic_boundaries(sentences, pauses)
    pause_list = list(pauses or [max(0, b.start_ms - a.end_ms) for a, b in zip(sentences, sentences[1:])])
    candidates = sorted(boundaries.items(), key=lambda item: -item[1])
    if len(candidates) < CHAPTERS_MIN:  # Too few topic changes: the longest pauses help.
        extra = sorted((index for index, pause in enumerate(pause_list)
                        if pause >= sf.LONG_PAUSE_MS and index not in boundaries), key=lambda i: -pause_list[i])
        candidates += [(index, 0.0) for index in extra]
    def take(room: int) -> None:
        for index, depth in candidates:
            if len(chosen) >= most:
                break
            if index + 1 >= len(sentences):
                continue
            at = sentences[index + 1].start_ms
            if _inside(at, blocked):  # A topic changes inside a protected part: the chapter starts after the part.
                end = max(high for low, high, *_rest in blocked if low < at < high)
                at = next((s.start_ms for s in sentences if s.start_ms >= end and not _inside(s.start_ms, blocked)),
                          None)
            if at is None or at in chosen or not free(at, room):
                continue
            why = "A new topic starts here" + (f" after a {pause_list[index] / 1000:.1f} s pause." if index <
                                               len(pause_list) and pause_list[index] >= sf.LONG_PAUSE_MS else ".")
            chosen[at] = Chapter(at, "", "topic", why if depth else "A long pause.")
    take(gap)
    if len(chosen) < CHAPTERS_MIN:  # Topics close together (a 5 min Bayan): YouTube's own 10 s spacing is enough.
        take(CHAPTER_MIN_MS)
    # 3. YouTube's rules: the first at 0:00 and each 10 s or longer (free() above); at least three.
    ordered = [chosen[at] for at in sorted(chosen)]
    if len(ordered) < CHAPTERS_MIN:
        return []
    # 4. Titles from the topic words of each chapter (recitations keep their verse reference).
    ends = [item.start_ms for item in ordered[1:]] + [duration]
    spans = [(item.start_ms, end) for item, end in zip(ordered, ends)]
    titles = topic_titles(spans, sentences, avoid=blocked)
    used = Counter()
    for item, title in zip(ordered, titles):
        if item.kind == "topic":
            item.title = "Introduction" if item.start_ms == 0 and title == "Part 1" else title
        used[item.title.casefold()] += 1
        if used[item.title.casefold()] > 1:
            item.title = f"{item.title} ({used[item.title.casefold()]})"
    return ordered


def from_project(project, *, pauses=None, most: int | None = None, recitations=None) -> list[Chapter]:
    """The chapters of the open sequence (whole sentences on timeline time, its protected parts and Arabic
    quotations, its certain verse captions). ``recitations`` replaces the verse captions when given."""
    inputs = sf.gather(project)
    found = recitations_of(project) if recitations is None else list(recitations)
    return chapters(inputs.sentences, inputs.duration_ms, protected=inputs.protected, recitations=found,
                    pauses=pauses, most=most)


def description_text(found) -> str:
    """The chapters as the lines of a description: "0:00 Introduction" ... ("" for none)."""
    rows = []
    for item in found or []:
        start, title = (item.start_ms, item.title) if isinstance(item, Chapter) else (item[0], item[1])
        title = " ".join(str(title).split())
        if title:
            rows.append(f"{clock(start)} {title}")
    return "\n".join(rows)


# ----------------------------------------------------------------------------- chapters from markers (question 110)
# The owner's answer (QUESTIONS/ANSWERED.md section 12, question 110; 14 November 2026): when a sequence has no
# chapter markers, its named markers become the chapters "whatever is best depending on the video" - Cutroom uses
# them when they look like sections. One place decides (decide / from_markers): the Make Chapters dialog,
# chapters.make (Complete Edit), chapters.text and the Publishing description all ask it.
#   1. Chapter markers always win: Make Chapters' markers (MARKER_TAG), blue markers (MARKER_COLOR) and markers whose
#      comment says "chapter". YouTube's rules decide which of them are used.
#   2. Else the named markers that look like sections: a point marker, no comment, a name that is a title
#      (section_problem), spaced by YouTube's rules. Chapter markers that did not make three chapters join them.
#   3. Else the transcript (from_project), as before.
# YouTube's rules were read again on 2026-11-14 at https://support.google.com/youtube/answer/9884579 ("Video
# chapters"): the first timestamp 00:00, at least three timestamps in ascending order, each chapter at least 10 s.
UNCERTAIN_COLOR = "orange"   # quran_captions: an uncertain verse match, "Possible: ... - check".
_UNCERTAIN_NAME = re.compile(r"^\s*Possible:.*-\s*check\s*$", re.IGNORECASE)
START_NAME_MS = 1000         # A marker in the first second names the 0:00 chapter.
START_TITLE = "Intro"        # The 0:00 chapter's name when no marker names it.
SECTION_MAX_CHARS = 100      # YouTube cuts a chapter title at 100 characters; a longer name is a sentence.
SECTION_MAX_WORDS = 12
# The first word of a note to the editor ("fix audio", "check this", "todo: trim"), never of a section title.
NOTE_FIRST_WORDS = frozenset({
    "todo", "to-do", "tbd", "fixme", "fix", "check", "recheck", "redo", "retake", "rerecord", "re-record", "cut",
    "trim", "delete", "remove", "mute", "replace", "sync", "note", "temp", "tmp", "xxx"})
# Words that make a short name a note about the recording ("audio low", "echo here", "b-roll").
NOTE_WORDS = frozenset({"todo", "fixme", "tbd", "xxx", "audio", "noise", "echo", "volume", "glitch", "mic", "lag",
                        "b-roll", "broll", "retake", "re-record", "rerecord"})
# A name that ends with "?" is a title only when it asks a real question ("What is patience?"); "audio ok?" is a note.
QUESTION_WORDS = frozenset({
    "what", "why", "how", "who", "whom", "whose", "when", "where", "which", "kya", "kyun", "kyon", "kaise", "kaun",
    "kab", "kahan", "کیا", "کیوں", "کیسے", "کون", "کب", "کہاں", "ما", "ماذا", "لماذا", "كيف", "من", "متى", "أين"})
# Names Cutroom or other editors give a new marker ("Marker 3" - main_window's M key, "Untitled", "M2", "12").
_DEFAULT_NAME = re.compile(r"^(?:(?:new\s+)?marker|untitled|m)?\s*#?\s*\d*$", re.IGNORECASE)
_TIMECODE = re.compile(r"^\d{1,2}(?::\d{2}){1,2}(?:[.,]\d+)?$")
_NOTE_SPLIT = re.compile(r"[\s:;,.!/()\[\]-]+")


@dataclass
class MarkerNote:
    """One marker as the chapters read it: used or skipped, and why, in plain words."""
    position_ms: int
    name: str
    used: bool
    why: str

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Decision:
    """Where a sequence's chapters come from. ``source``: "chapter markers", "named markers", "transcript" or
    "none"; ``chapters`` follow YouTube's rules (or are empty); ``markers``: every marker read, used or skipped;
    ``note``: one or two plain sentences for the owner."""
    source: str
    chapters: list
    markers: list
    note: str = ""

    def points(self) -> list[dict]:
        """The chapters as the Publishing extension keeps them: [{"at_ms", "title"}]."""
        return [{"at_ms": int(item.start_ms), "title": item.title} for item in self.chapters]

    def summary(self) -> str:
        """The note, then which markers were used and which were skipped and why (plain words, a few lines)."""
        lines = [self.note] if self.note else []
        used = [item.name for item in self.markers if item.used]
        skipped = [item for item in self.markers if not item.used]
        if used:
            lines.append("Used: " + ", ".join(f'"{name}"' for name in used) + ".")
        if skipped:
            lines.append("Skipped:")
            lines += [f'  {clock(item.position_ms)} "{item.name or "(no name)"}" - {item.why}' for item in skipped]
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {"source": self.source, "chapters": [item.as_dict() for item in self.chapters],
                "markers": [item.as_dict() for item in self.markers], "note": self.note}


def _field(marker, key: str, default=None):
    return marker.get(key, default) if isinstance(marker, dict) else getattr(marker, key, default)


def _name(marker) -> str:
    return re.sub(r"\s+", " ", str(_field(marker, "name", "") or "")).strip()


def _uncertain(marker) -> bool:
    return bool(_UNCERTAIN_NAME.match(_name(marker)))


def is_chapter_marker(marker) -> bool:
    """A marker made as a chapter: written by Make Chapters (its tag), blue (the chapter colour), or one whose
    comment says "chapter" - never an uncertain verse match ("Possible: ... - check")."""
    comment = str(_field(marker, "comment", "") or "")
    return (not _uncertain(marker) and (MARKER_TAG in comment or str(_field(marker, "color", "") or "") ==
                                        MARKER_COLOR or re.search(r"\bchapter\b", comment, re.IGNORECASE) is not None))


def section_problem(name: str) -> str:
    """"" when a marker's name reads like a section title ("Patience in hardship", "What is taqwa?", "Part two",
    "صبر"); otherwise why not, in plain words: no name, a default name ("Marker 3"), a time, a note to the editor
    ("fix audio", "todo", "check this", "?"), a question to check ("audio ok?") or a whole sentence."""
    name = " ".join(str(name or "").split())
    if not name:
        return "it has no name"
    if not any(char.isalnum() for char in name):
        return "its name is only marks, a note to check"
    if _TIMECODE.match(name) or _DEFAULT_NAME.match(name):
        return "it has a default name, not a title"
    words = [word for word in _NOTE_SPLIT.split(name.casefold()) if word]
    if words and words[0] in NOTE_FIRST_WORDS or (len(words) <= 6 and NOTE_WORDS & set(words)):
        return "its name is a note to the editor, not a title"
    if "??" in name or "?!" in name or "؟؟" in name:
        return "its name asks something to check, not a title"
    if name.endswith(("?", "؟")) and (not words or words[0] not in QUESTION_WORDS):
        return "its name asks something to check, not a title"
    if len(name) > SECTION_MAX_CHARS or len(words) > SECTION_MAX_WORDS or (
            name.endswith(".") and not name.endswith("...") and len(words) >= 6):
        return "its name is a sentence, not a title"
    return ""


def _space(items, duration_ms: int, start_ms: int, notes: dict) -> list[Chapter]:
    """YouTube's rules on (timeline ms, title, kind, why, key) items: shifted by ``start_ms`` (the published part
    starts there), the 0:00 chapter first (a marker in its first second names it, else START_TITLE), each next one
    10 s or more after the one before, the last 10 s or more before the end; fewer than three: none. ``notes``
    {key: MarkerNote} gets the reason of every item left out."""
    duration = int(duration_ms or 0)
    points = []
    for at, title, kind, why, key in items:
        at -= int(start_ms or 0)
        if at < 0:
            notes[key].why = "it is before the part that is published"
        elif at >= duration:
            notes[key].why = "it is after the end of what is published"
        else:
            points.append((at, title, kind, why, key))
    points.sort(key=lambda item: item[0])
    found = [Chapter(0, START_TITLE, "marker", "YouTube needs a chapter at 0:00.")]
    keys: list = [None]
    for at, title, kind, why, key in points:
        if at < START_NAME_MS and keys[0] is None:
            found[0], keys[0] = Chapter(0, title, kind, why), key
        elif at < START_NAME_MS or at - found[-1].start_ms < CHAPTER_MIN_MS:
            notes[key].why = f"it is less than 10 seconds after {clock(found[-1].start_ms)} \"{found[-1].title}\""
        else:
            found.append(Chapter(at, title, kind, why))
            keys.append(key)
    while len(found) > 1 and duration - found[-1].start_ms < CHAPTER_MIN_MS:
        found.pop()
        key = keys.pop()
        if key is not None:
            notes[key].why = "it is less than 10 seconds before the end"
    if len(found) < CHAPTERS_MIN:
        return []
    for key in keys:
        if key is not None:
            notes[key].used, notes[key].why = True, "used as a chapter"
    return found


def from_markers(markers, duration_ms: int, *, start_ms: int = 0) -> Decision:
    """The chapters the markers make (steps 1 and 2 above), with every marker's reason; source "none" when they
    make none (then the transcript decides: decide()). ``markers``: project Marker records or the Publishing
    extension's marker dicts; ``duration_ms`` / ``start_ms``: the length and timeline start of what is published."""
    markers = [marker for marker in markers or [] if marker is not None]
    notes = {index: MarkerNote(int(_field(marker, "position_ms", 0) or 0), _name(marker), False, "")
             for index, marker in enumerate(markers)}
    explicit, sections = [], []
    for index, marker in enumerate(markers):
        name, note = _name(marker), notes[index]
        if _uncertain(marker) or (str(_field(marker, "color", "") or "") == UNCERTAIN_COLOR
                                  and not is_chapter_marker(marker)):
            note.why = "an unsure Quran verse match: check it first"
        elif is_chapter_marker(marker):
            if name:
                explicit.append((note.position_ms, name[:100], "marker", "Your chapter marker.", index))
            else:
                note.why = "it has no name"
        elif str(_field(marker, "comment", "") or "").strip():
            note.why = "it has a note in its comment"
        elif int(_field(marker, "duration_ms", 0) or 0):
            note.why = "it is a range marker (a part to look at), not a start"
        else:
            problem = section_problem(name)
            if problem:
                note.why = problem
            else:
                sections.append((note.position_ms, name[:100], "marker", "Your named marker.", index))
    if explicit:
        found = _space(explicit, duration_ms, start_ms, notes)
        if found:
            for item in sections:
                notes[item[4]].why = "chapter markers are used instead"
            return Decision("chapter markers", found, list(notes.values()),
                            f"The chapters come from your {len(explicit)} chapter marker"
                            f"{'' if len(explicit) == 1 else 's'}.")
    if sections:
        for item in explicit:  # They join the named markers; their reasons are given again below.
            notes[item[4]].why = ""
        found = _space(sorted(explicit + sections), duration_ms, start_ms, notes)
        if found:
            return Decision("named markers", found, list(notes.values()),
                            "There are no chapter markers, so your named markers that look like sections became the "
                            "chapters.")
    for item in explicit + sections:
        notes[item[4]].why = notes[item[4]].why or "the markers do not make three chapters 10 seconds apart"
    return Decision("none", [], list(notes.values()), "")


def _made_by_make_chapters(marker) -> bool:
    return MARKER_TAG in str(_field(marker, "comment", "") or "")


def markers_decide(project) -> bool:
    """True when the owner's own markers make the chapters, so Make Chapters has nothing to write: no marker Make
    Chapters wrote is there (those are re-made from the transcript each time) and the other markers give YouTube's
    three chapters."""
    if any(_made_by_make_chapters(marker) for marker in project.markers):
        return False
    return bool(from_markers(project.markers, int(project.duration_ms)).chapters)


def decide(project, *, markers=None, duration_ms: int | None = None, start_ms: int = 0, most: int | None = None,
           transcript: bool = True) -> Decision:
    """THE chapters of the open sequence (or of its part from ``start_ms``, ``duration_ms`` long): its chapter
    markers, else its named markers that look like sections, else its transcript (from_project; not with
    ``transcript`` False). ``markers`` replaces the project's markers (the Publishing extension's snapshot)."""
    duration = int(project.duration_ms if duration_ms is None else duration_ms)
    decision = from_markers(project.markers if markers is None else markers, duration, start_ms=start_ms)
    if decision.chapters or not transcript:
        if not decision.chapters:
            decision.note = "Your markers do not make chapters." if decision.markers else "There are no markers."
        return decision
    found = from_project(project, most=most)
    notes = {index: MarkerNote(item.start_ms, item.title, False, "") for index, item in enumerate(found)}
    spaced = _space([(item.start_ms, item.title, item.kind, item.why, index) for index, item in enumerate(found)],
                    duration, start_ms, notes) if found else []
    lead = "No markers look like chapters, so " if decision.markers else ""
    if spaced:
        note = (lead or "There are no markers, so ") + "the chapters come from the transcript's topics."
        return Decision("transcript", spaced, decision.markers, note[:1].upper() + note[1:])
    note = (lead[:1].upper() + lead[1:] + "the transcript was read, but " if lead else "") + (
        "YouTube needs at least three chapters, the first at 0:00 and each 10 seconds or longer, and this "
        "sequence does not give that many.")
    return Decision("none", [], decision.markers, note)


# ----------------------------------------------------------------------------- titles with a model (optional)
def title_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["titles"],
            "properties": {"titles": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["id", "title"],
                "properties": {"id": {"type": "integer"}, "title": {"type": "string"}}}}}}


def name_with_model(found, sentences, provider, duration_ms: int, *, cancel_event=None,
                    chars: int = 1200, language: str | None = None) -> tuple[list[Chapter], str]:
    """(chapters, a sentence that says how they were named). The topic chapters get a short title from
    ``provider`` (the window's video_provider: the video's Local / Paid / Mixed mode, consent and budget); a
    recitation keeps its verse reference. Any failure keeps the model-free titles and says why in the sentence.
    ``language``: the video's first title language (R14, VideoLedger.read's "title_languages"[0]); None: the
    talk's own language."""
    from auto_plan import ask
    original = [Chapter(**item.as_dict()) for item in found]
    found = [Chapter(**item.as_dict()) for item in found]
    ends = [item.start_ms for item in found[1:]] + [int(duration_ms)]
    rows = []
    for number, (item, end) in enumerate(zip(found, ends)):
        if item.kind != "topic":
            continue
        text = " ".join(s.text for s in sentences if item.start_ms <= s.start_ms < end)
        text = text if len(text) <= chars else text[:chars].rsplit(" ", 1)[0] + " ..."
        if text:
            rows.append(f"[{number}] {clock(item.start_ms)}: {text}")
    if not rows or provider is None:
        return found, "Named from the topic words: no model was asked."
    name = sf.model_name(provider)
    try:
        answer = ask(provider, title_system(language), "Chapters (id, start, words spoken):\n" + "\n".join(rows) +
                     "\n\nGive each chapter a short title. Answer {\"titles\": [{\"id\", \"title\"}]}.",
                     title_schema(), cancel_event=cancel_event, what="the chapter titles")
        named = 0
        for row in (answer.get("titles") if isinstance(answer, dict) else None) or []:
            if not isinstance(row, dict):
                continue
            try:
                number = int(row.get("id"))
            except (TypeError, ValueError):
                continue
            title = " ".join(str(row.get("title") or "").split()).strip(" .")
            if 0 <= number < len(found) and found[number].kind == "topic" and 0 < len(title) <= TITLE_MAX_CHARS:
                found[number].title = title
                named += 1
        if not named:
            raise ValueError("its answer named none of the chapters")
    except Exception as error:  # noqa: BLE001 - every failure keeps the model-free titles, in words
        return original, (f"{name} could not name the chapters ({error}); they are named from the topic words.")
    return found, f"{name} named {named} chapter{'' if named == 1 else 's'}; recitations keep their verse numbers."


# ----------------------------------------------------------------------------- quotes
def quotes(sentences, *, protected=(), recitations=(), heat=None, limit: int = MAX_QUOTES) -> list[Quote]:
    """A few short whole sentences worth sharing (a quote card, a community post), best first: one complete
    sentence of QUOTE_WORDS words and QUOTE_MS long, that stands on its own (no "this", "and", "that is why" at its
    start), has no open quotation mark, and touches no protected part, verse or Arabic quotation (R17: a verse or a
    quotation is never cut, and verse text is never taken from the transcript). Scored by its topic words (and by
    ``heat`` - a shorts_finder.Heat - when the sound was measured); at least QUOTE_GAP_MS apart."""
    sentences = list(sentences)
    blocked = list(protected) + [(item.start_ms, item.end_ms) for item in recitations]
    blocked += sf.quotation_ranges(sentences)
    seen = Counter(token for s in sentences for token in set(sf._tokens(s.text)))
    total = max(1, len(sentences))
    scored = []
    for index, sentence in enumerate(sentences):
        words, length = sentence.words, sentence.end_ms - sentence.start_ms
        if not sentence.complete or (index > 0 and not sentences[index - 1].complete):
            continue
        if not QUOTE_WORDS[0] <= words <= QUOTE_WORDS[1] or not QUOTE_MS[0] <= length <= QUOTE_MS[1]:
            continue
        if sf.dependent_opening(sentence.text) or sf._quotes_open(sentence.text):
            continue
        if _overlaps(sentence.start_ms, sentence.end_ms, blocked):
            continue
        tokens = sf._tokens(sentence.text)
        if len(tokens) < 3:
            continue
        weight = sum(math.log(1 + total / seen[token]) for token in set(tokens)) / math.sqrt(words)
        why = [f"{len(set(tokens))} topic words in {words} words"]
        if sentence.text.rstrip().endswith(("!", "?", "؟")):
            weight *= 1.15
            why.append("it ends with " + ("a question" if sentence.text.rstrip()[-1] in "?؟" else "feeling"))
        if heat is not None:
            warmth = heat.mean(sentence.start_ms, sentence.end_ms)
            weight *= 0.5 + warmth
            why.append(f"heat {round(warmth * 100)}")
        scored.append((weight, sentence, "; ".join(why) + "."))
    scored.sort(key=lambda item: (-item[0], item[1].start_ms))
    picked: list[Quote] = []
    for _weight, sentence, why in scored:
        if len(picked) >= limit:
            break
        if all(abs(sentence.start_ms - other.start_ms) >= QUOTE_GAP_MS for other in picked):
            picked.append(Quote(sentence.start_ms, sentence.end_ms, " ".join(sentence.text.split()), why))
    return picked


def quotes_of(project, *, limit: int = MAX_QUOTES) -> list[Quote]:
    inputs = sf.gather(project)
    return quotes(inputs.sentences, protected=inputs.protected, recitations=recitations_of(project), limit=limit)


# ----------------------------------------------------------------------------- the markers (one undo)
def chapter_markers(project) -> list:
    """The markers Make Chapters wrote (its tag in the comment)."""
    return [marker for marker in project.markers if MARKER_TAG in str(marker.comment or "")]


def write_markers(editor, found, *, replace: bool = True) -> int:
    """The chapters as blue point markers in ONE undo step; with ``replace`` the markers Make Chapters wrote before
    go first (the owner's own markers stay). Returns the number of markers written."""
    from project import Marker, new_id
    found = list(found)
    if not found:
        raise ValueError("This sequence does not make chapters: YouTube needs at least three, the first at 0:00 and "
                         "each 10 seconds or longer, and the transcript did not give that many topics.")

    def change(project) -> int:
        if replace:
            project.markers = [marker for marker in project.markers if MARKER_TAG not in str(marker.comment or "")]
        for item in found:
            why = f" {item.why}" if item.why else ""
            project.markers.append(Marker(new_id(), int(item.start_ms), item.title[:100], MARKER_COLOR, 0,
                                          f"Chapter ({item.kind}).{why} {MARKER_TAG}"))
        project.markers.sort(key=lambda marker: marker.position_ms)
        return len(found)
    return editor._change(change)


# ----------------------------------------------------------------------------- the commands
def make_chapters(self, replace: bool = True, max_chapters: int = 0, from_transcript: bool = False) -> int:
    """chapters.make: the chapters of the open sequence (topic boundaries of its transcript, each recognised
    recitation its own chapter named by its verse numbers; YouTube's rules) as blue markers, ONE undo. Markers
    Make Chapters wrote before are replaced unless ``replace`` is false; the owner's own markers stay.
    ``max_chapters`` 0: about one per 6 minutes (3 to 15). When the owner's own markers already make the chapters
    (markers_decide: chapter markers, or named markers that look like sections - question 110) nothing is written
    and 0 is returned, unless ``from_transcript``. Returns the number of chapter markers written."""
    if not isinstance(max_chapters, int) or not 0 <= max_chapters <= 100:
        raise ValueError("max_chapters must be 0 (automatic) or 3 to 100.")
    if not from_transcript and markers_decide(self.project):
        return 0
    return write_markers(self, from_project(self.project, most=max_chapters or None), replace=bool(replace))


def chapters_text(self, max_chapters: int = 0, quote_count: int = MAX_QUOTES) -> dict:
    """chapters.text (read-only): {"chapters": [{start_ms, title, kind, why}], "text": the "0:00 Title" lines,
    "quotes": [{start_ms, end_ms, text, why}], "source": "chapter markers" / "named markers" / "transcript" /
    "none", "markers": [{position_ms, name, used, why}], "note": plain words} for the open sequence, decided as
    the Publishing description decides (decide). Changes nothing."""
    if not isinstance(max_chapters, int) or not 0 <= max_chapters <= 100:
        raise ValueError("max_chapters must be 0 (automatic) or 3 to 100.")
    if not isinstance(quote_count, int) or not 0 <= quote_count <= 20:
        raise ValueError("quote_count must be 0 to 20.")
    decision = decide(self.project, most=max_chapters or None)
    picked = quotes_of(self.project, limit=quote_count) if quote_count else []
    return {"chapters": [item.as_dict() for item in decision.chapters], "text": description_text(decision.chapters),
            "quotes": [item.as_dict() for item in picked], "source": decision.source,
            "markers": [item.as_dict() for item in decision.markers], "note": decision.note}


METHODS = {"make_chapters": make_chapters, "chapters_text": chapters_text}


def attach(editor_class) -> None:
    """Give the Editor the chapters.make and chapters.text command methods."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["CHAPTER_RULES", "Chapter", "Decision", "MARKER_COLOR", "MARKER_TAG", "MarkerNote", "Quote", "Recitation",
           "attach", "chapter_markers", "chapters", "chapters_text", "clock", "decide", "description_text",
           "from_markers", "from_project", "is_chapter_marker", "make_chapters", "markers_decide", "name_with_model",
           "quotes", "quotes_of", "recitations_from_matches", "recitations_of", "section_problem", "target_count",
           "title_system", "topic_titles", "write_markers"]
