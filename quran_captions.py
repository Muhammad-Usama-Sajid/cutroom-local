"""Exact Quran verse captions and protection (plan v2 Phase C; decisions X3, X4, R15, R17).

The command quran.captions (Editor.add_quran_captions, attached by attach()) takes recited verses as NUMBERS only -
a sura, its first and last verse, the source time of the recitation and, optionally, the time of each verse and the
first / last recited word of a verse recited in part. It never takes text: every caption shows the verified text
from quran_text.QuranText exactly (a long verse is shown in pieces cut at spaces, so the pieces joined by single
spaces are the verse), and the translation line is Kanzul Iman's line exactly (Editor.quran_translation, set by the
Quran dialog when the owner has the file) - never another translation.

What one call does, as ONE undo step:
- every match's source range joins the media's protected ranges (recitation is never cut);
- a CERTAIN match becomes captions: the Arabic on the "Quran Verses" track and, below it, the Kanzul Iman line with
  the reference ("Al-Baqarah 2:255") on the "Quran Translation" track - the reference alone when the owner has no
  Kanzul Iman file. Captions of a transcript on an ordinary Captions track that fall inside the verse's time are
  removed (they would show a transcription of the verse). Earlier Quran captions in the same time are replaced.
  The verse is drawn in the Quran font Amiri Quran (fonts.QURAN_FONT, OFL, ships with Cutroom; decision 51) - only
  the font, never the words - and the Kanzul Iman line in Noto Nastaliq Urdu (decision 43);
- an UNCERTAIN match becomes an orange range marker "Possible: Al-Fatiha 1:2-4 - check" and nothing is shown.

"Only the recited part" (the owner's decision R22 of 14 November): a verse recited in part shows its WHOLE Kanzul
Iman line by default. Each Kanzul Iman caption records which words of the verified line it shows (Clip.quran_line);
the command quran.keep_words (Editor.keep_quran_words) lets the owner keep only some of them - words are only
removed, never typed or reordered - and the project checks it on every load and change (validate_line_record);
check_lines compares the captions with the owner's Kanzul Iman file.

The two Quran tracks are NOT caption tracks (their names do not start with "Captions"), on purpose: Find and
Replace, spelling variants, Split, Merge and Restyle of the Captions panel can never change a verse.

Only the owner's own actions may show a verse as certain: from a plan, a recipe, Auto Edit, an extension, the
command line or an agent (any command source other than "ui" or a direct call), every match is only marked for the
owner to check. A model choosing verse numbers is a recognition guess like any other.

The second ear (quran_asr; the recitation model): a match may carry "second" (what the recitation model said:
agrees, differs, missing, alone - shown in its marker's note) and "word_times" (one [start_ms, end_ms] per verified
word, media time, as quran_asr.verse_words lists them) - then each verse caption starts at its first word and the
spoken-word highlight follows the reciter word by word. From a plan or an agent the caller's "second" is ignored:
when the Editor has a ``quran_ear`` (quran_asr.command_ear, set when the model is installed) the command asks the
model itself and writes its answer in the marker - the match stays a marker all the same.
"""

from __future__ import annotations

from fractions import Fraction
import logging
import math

import fonts
import quran_text
from quran_match import fold_word

VERSE_TRACK = "Quran Verses"
TRANSLATION_TRACK = "Quran Translation"
OWNER_SOURCES = ("", "direct", "ui")
MARKER_COLOR = "orange"
MAX_MATCHES = 500
MAX_ARABIC_CHARS = 90     # About three lines of the default caption box at 1080p.
MAX_URDU_CHARS = 110
MATCH_KEYS = {"sura", "first", "last", "start_ms", "end_ms", "certain", "confidence", "times", "first_word",
              "last_word", "second", "word_times"}
REQUIRED_KEYS = {"sura", "first", "last", "start_ms", "end_ms"}
SECOND_NOTES = {"agrees": "The recitation model heard the same verses.",
                "differs": "The recitation model heard a different verse here.",
                "missing": "The recitation model did not hear this verse.",
                "alone": "Only the recitation model heard this verse (Whisper did not)."}


def match_arguments(match) -> dict:
    """One quran_match.Match as the command's arguments: Match.as_command (numbers only) and, from the second ear,
    "second" and "word_times" (the verified words' [start_ms, end_ms], never their text)."""
    data = match.as_command()
    if getattr(match, "second", "") in SECOND_NOTES:
        data["second"] = match.second
    times = getattr(match, "word_times", None) or []
    if times:
        data["word_times"] = [[int(entry[0]), int(entry[1])] for entry in times]
    return data


def recited_tokens(quran, sura: int, first: int, last: int, first_word: int = 0, last_word=None,
                   partial: bool = False) -> list[tuple[int, int]]:
    """(verse, token index) of each verified word a match covers, in order - the words quran_asr.verse_words lists
    (and Match.word_times times): from first_word in the first verse to last_word in the last one."""
    out = []
    for verse in range(first, last + 1):
        tokens = quran.verse(sura, verse).split(" ")
        low = first_word if verse == first and partial else 0
        high = last_word + 1 if verse == last and partial and last_word is not None else len(tokens)
        out.extend((verse, index) for index in range(low, high) if tokens[index])
    return out


FIT_SMALLEST = 0.6   # A verse or translation caption's font may shrink to this share to fit its box ...
FIT_STEP = 0.92      # ... in steps of this; past it the box grows upward. A word is never cut.


def fit_in_box(graphic) -> None:
    """Make the whole text of a caption fit its box: a long Kanzul Iman line in a tall Short was cut after two lines
    (Surah Al-Kawthar, 28 Nov 2026 - its last word and the reference never showed). The font shrinks to at most
    FIT_SMALLEST of its size, then the box grows upward (its bottom stays above the Shorts buttons). Needs Qt's
    text layout; without a running app the caption is left as it is (it is fitted when an app places it)."""
    try:
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.instance() is None:
            return
        from graphics_renderer import text_document
    except ImportError:
        return
    smallest = graphic.font_size * FIT_SMALLEST
    while True:
        needed = text_document(graphic)[0].size().height()
        if needed <= graphic.height:
            return
        if graphic.font_size * FIT_STEP >= smallest:
            graphic.font_size = round(graphic.font_size * FIT_STEP, 2)
            continue
        bottom = graphic.y + graphic.height
        graphic.height = float(needed)
        graphic.y = max(0.0, bottom - graphic.height)
        return


SIDE_MARGIN = 0.12   # A tall video's verse box keeps this share of the width free on each side (the buttons rule).


def clear_of_buttons(graphic, project) -> None:
    """In a tall video (a Short) the verse and Kanzul Iman boxes keep off the platform's buttons on the right: the
    default caption box reached 93.6 % of the width, the rule 'Keep out of the platform buttons' allows 88 %, and
    the whole verse step was refused (proof run 3, 2 Dec 2026, IMG_7230: 94:5). The box is centred with
    SIDE_MARGIN on each side; fit_in_box then fits the words in it."""
    if project.height <= project.width:
        return
    margin = float(project.width) * SIDE_MARGIN
    graphic.x = max(float(graphic.x), margin)
    graphic.width = min(float(graphic.width), float(project.width) - 2 * margin)


def split_text(text: str, limit: int) -> list[str]:
    """``text`` in pieces of at most ``limit`` characters, cut only at spaces (a longer word stays whole). A token
    without letters (a pause sign, a full stop) stays with the word before it. " ".join(pieces) == text."""
    tokens = text.split(" ")
    pieces: list[list[str]] = []
    for token in tokens:
        if pieces and (not fold_word(token) or len(" ".join(pieces[-1] + [token])) <= limit):
            pieces[-1].append(token)
        else:
            pieces.append([token])
    return [" ".join(piece) for piece in pieces]


def verse_excerpt(text: str, first_word: int = 0, last_word: int | None = None) -> str:
    """The recited part of a verse: its tokens from ``first_word`` to ``last_word`` (and the signs right after it),
    exactly as in the verified text - a run of whole tokens, so always a part of ``text`` itself."""
    tokens = text.split(" ")
    last = len(tokens) - 1 if last_word is None else last_word
    while last + 1 < len(tokens) and not fold_word(tokens[last + 1]):
        last += 1
    return " ".join(tokens[first_word:last + 1])


def _integer(value, label: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}.")
    return value


def _checked(item, quran, source, clip) -> dict:
    """One match of the command, checked: numbers only, verses that exist, times inside the clip's media."""
    if not isinstance(item, dict) or set(item) - MATCH_KEYS or not REQUIRED_KEYS <= set(item):
        raise ValueError("Each Quran match needs sura, first, last, start_ms and end_ms (numbers only; the verse "
                         "text always comes from the verified Quran text).")
    sura = _integer(item["sura"], "The sura", 1, quran_text.SURA_COUNT)
    count = quran.verse_count(sura)
    first, last = item["first"], item["last"]
    if first == 0 or last == 0:
        if first != 0 or last != 0 or sura in quran_text.NO_BISMILLAH:
            raise ValueError("Verse 0 is the Basmala before a sura (not Al-Fatiha or At-Tawbah), on its own.")
    else:
        _integer(first, "The first verse", 1, count)
        _integer(last, f"The last verse of sura {sura}", first, count)
    start = _integer(item["start_ms"], "start_ms", 0, source.duration_ms)
    end = _integer(item["end_ms"], "end_ms", start + 1, source.duration_ms)
    start, end = max(start, clip.in_ms), min(end, clip.out_ms)
    if end <= start:
        raise ValueError(f"{quran_text.reference(sura, first, last)} is outside the selected clip.")
    certain = item.get("certain", False)
    if not isinstance(certain, bool):
        raise ValueError("certain must be true or false.")
    confidence = item.get("confidence")
    if confidence is not None and (isinstance(confidence, bool) or not isinstance(confidence, (int, float))
                                   or not 0 <= confidence <= 1):
        raise ValueError("confidence must be a number from 0 to 1.")
    verses = list(range(first, last + 1))
    times = item.get("times")
    if times is not None:
        if not isinstance(times, list) or len(times) != len(verses):
            raise ValueError("times needs one [start_ms, end_ms] for each verse.")
        cleaned, previous = [], start
        for pair in times:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("Each verse time is [start_ms, end_ms].")
            low = max(_integer(pair[0], "A verse start", 0, source.duration_ms), previous)
            high = min(_integer(pair[1], "A verse end", 0, source.duration_ms), end)
            low = min(low, end)
            cleaned.append([low, max(low, high)])
            previous = max(low, high)
        times = cleaned
    else:  # No times: each verse gets a share of the range by its length (proportional verse boundaries).
        lengths = [len(quran.verse(sura, verse)) + 1 for verse in verses]
        total, cursor, times = sum(lengths), Fraction(start), []
        for length in lengths:
            span = Fraction(end - start) * length / total
            times.append([round(cursor), round(cursor + span)])
            cursor += span
    first_text = quran.verse(sura, first).split(" ")
    last_text = quran.verse(sura, last).split(" ")
    first_word = _integer(item.get("first_word", 0), "first_word", 0, len(first_text) - 1)
    last_word = item.get("last_word")
    if last_word is not None:
        _integer(last_word, "last_word", first_word if first == last else 0, len(last_text) - 1)
    partial = bool(first_word) or last_word is not None
    second = item.get("second", "")
    if second != "" and second not in SECOND_NOTES:
        raise ValueError(f"second must be one of: {', '.join(SECOND_NOTES)}.")
    word_times = item.get("word_times")
    words: dict[tuple[int, int], list[int]] = {}
    if word_times is not None:
        keys = recited_tokens(quran, sura, first, last, first_word, last_word, partial)
        if not isinstance(word_times, list) or len(word_times) != len(keys):
            raise ValueError(f"word_times needs one [start_ms, end_ms] for each of the {len(keys)} recited words.")
        previous = start
        for key, pair in zip(keys, word_times):
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise ValueError("Each word time is [start_ms, end_ms].")
            low = _integer(pair[0], "A word start", 0, source.duration_ms)
            high = _integer(pair[1], "A word end", low, source.duration_ms)
            low = min(max(low, previous), end)  # Inside the match, in order.
            words[key] = [low, min(max(low, high), end)]
            previous = low
    return {"sura": sura, "first": first, "last": last, "start": start, "end": end, "certain": certain,
            "confidence": confidence, "times": times, "first_word": first_word, "last_word": last_word,
            "partial": partial, "reference": quran_text.reference(sura, first, last, partial=partial),
            "second": second, "words": words}


def _as_match(item):
    """A checked match as a quran_match.Match (for the second ear)."""
    from quran_match import Match
    return Match(item["sura"], item["first"], item["last"], item["start"], item["end"], item["confidence"] or 0.0,
                 item["certain"], item["partial"], item["first_word"], item["last_word"],
                 verse_times=[list(pair) for pair in item["times"]])


def _ask_the_ear(editor, clip_id: str, matches, quran) -> dict:
    """{match index: the recitation model's answer} for a command from a plan or an agent, when the Editor has a
    ``quran_ear`` (quran_asr.command_ear); {} without it or when it cannot answer (the command then works as
    before). Nothing in the project changes here."""
    ear = getattr(editor, "quran_ear", None)
    if not callable(ear) or not isinstance(matches, list) or not 1 <= len(matches) <= MAX_MATCHES:
        return {}
    try:
        clip = editor.project.clip(clip_id)
        source = editor.project.source(clip.source_id)
        checked = [_checked(item, quran, source, clip) for item in matches]
        found = ear(source.path, [_as_match(item) for item in checked], duration_ms=source.duration_ms)
    # No answer from the model (missing media, a damaged file): markers as before.
    except Exception as quiet_error:  # noqa: BLE001
        logging.getLogger("cutroom").warning('The recitation model (second ear) gave no answer: %s', quiet_error)
        return {}
    if not isinstance(found, list) or len(found) != len(matches):
        return {}
    return {index: answer for index, answer in enumerate(found) if isinstance(answer, dict)}


def _merge(ranges) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted([int(a), int(b)] for a, b in ranges):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


# ----------------------------------------------------------------------------- "Only the recited part" (R22)
LINE_KEYS = {"sura", "verse", "first", "last", "line", "kept"}
MAX_LINE_WORDS = 2000


def line_record(sura: int, verse: int, first: int, words: list[str]) -> dict:
    """Clip.quran_line of a Kanzul Iman caption showing ``words`` - the verified line's words from number ``first``
    on - whole (kept [] = every word)."""
    return {"sura": int(sura), "verse": int(verse), "first": int(first), "last": int(first) + len(words) - 1,
            "line": " ".join(words), "kept": []}


def shown_words(record: dict) -> str:
    """The words a Kanzul Iman caption shows: its kept words in the verified order (all of them when none were
    chosen)."""
    words = record["line"].split()
    kept = record["kept"] or range(record["first"], record["last"] + 1)
    return " ".join(words[number - record["first"]] for number in kept)


def validate_line_record(record, graphic) -> None:
    """Clip.quran_line, checked when a project is loaded and after every change (project.Project.validate): the
    numbers fit the verified words it holds, the kept words are some of them in their verified order, and the
    caption's first text line is exactly those words - so words are only ever removed, never typed or reordered."""
    problem = "A Kanzul Iman caption's record is damaged."
    if not isinstance(record, dict) or set(record) != LINE_KEYS:
        raise ValueError(problem)
    numbers = [record[key] for key in ("sura", "verse", "first", "last")]
    if any(type(value) is not int for value in numbers) or not isinstance(record["line"], str) \
            or not isinstance(record["kept"], list):
        raise ValueError(problem)
    sura, verse, first, last = numbers
    if not (1 <= sura <= quran_text.SURA_COUNT and 0 <= verse <= 286 and 0 <= first <= last < MAX_LINE_WORDS):
        raise ValueError(problem)
    if len(record["line"].split()) != last - first + 1:
        raise ValueError("A Kanzul Iman caption's words do not match its verified line.")
    kept = record["kept"]
    if any(type(value) is not int for value in kept) or kept != sorted(set(kept)) \
            or any(not first <= value <= last for value in kept):
        raise ValueError("A Kanzul Iman caption keeps words that are not in its verified line, or not in their "
                         "order. Words can only be removed.")
    if graphic is None or graphic.kind != "text" \
            or " ".join(graphic.text.split("\n", 1)[0].split()) != shown_words(record):
        raise ValueError("A Kanzul Iman caption's words were changed. Its words come only from the verified line: "
                         "use Only the Recited Part in Quran Verse Captions to remove words.")


def check_lines(project, lines) -> list[str]:
    """The Kanzul Iman captions whose words are not the owner's Kanzul Iman file's words (``lines``:
    quran_text.KanzulIman or any object with line(sura, verse)), in plain sentences ([] = all match). The project
    itself is checked on load (validate_line_record); this compares it with the verified file."""
    problems = []
    for clip in project.clips:
        record = getattr(clip, "quran_line", None)
        if not record:
            continue
        try:
            verified = (lines.line(record["sura"], record["verse"]) or "").split()
        except (ValueError, KeyError, TypeError, OSError):
            verified = []
        if verified[record["first"]:record["last"] + 1] != record["line"].split():
            problems.append(f"{clip.label or 'A Kanzul Iman caption'} at {clip.start_ms / 1000:g} s does not match "
                            "your Kanzul Iman file. Apply the verse again to get the verified line.")
    return problems


def keep_quran_words(self, clip_id: str, words: list) -> str:
    """"Only the recited part" (the owner's decision R22): a Kanzul Iman caption on the Quran Translation track keeps
    only ``words`` - numbers of its verified line's words (whitespace words, from 0; Clip.quran_line's first..last)
    - in their verified order; [] shows the whole line again. Words can only be removed: nothing is typed or
    reordered. ONE undo. Returns the words now shown."""
    if not isinstance(words, (list, tuple)) or any(type(value) is not int for value in words):
        raise ValueError("Give the words to keep as their numbers in the verified line (whole numbers).")
    if (getattr(self, "_command_source", "") or "") not in OWNER_SOURCES:
        raise ValueError("Only the owner chooses which words of a verse's translation to keep (Editing Tools > "
                         "Quran Verse Captions > Only the Recited Part).")

    def change(project) -> str:
        clip = project.clip(clip_id)
        record = dict(clip.quran_line or {})
        if not record or project.track(clip.track_id).name != TRANSLATION_TRACK:
            raise ValueError("Choose a Kanzul Iman caption on the Quran Translation track (made by Quran Verse "
                             "Captions with the Kanzul Iman file).")
        self._unlocked(project, clip.track_id, clip)
        first, last = record["first"], record["last"]
        kept = sorted(set(words))
        if any(not first <= value <= last for value in kept):
            raise ValueError(f"This caption shows words {first} to {last} of the verified line; keep only those.")
        record["kept"] = [] if len(kept) == last - first + 1 else kept
        shown = shown_words(record)
        source = project.source(clip.source_id)
        graphic = source.graphic
        reference = graphic.text.split("\n", 1)[1] if "\n" in graphic.text else ""
        graphic.text = f"{shown}\n{reference}" if reference else shown
        graphic.word_times = []
        clip.quran_line = record
        return shown
    return self._change(change)


def add_quran_captions(self, clip_id: str, matches: list, translation: bool = True) -> int:
    """Quran verse captions and protection for recited verses in a clip's media (numbers only; see the module).
    ``matches``: [{"sura", "first", "last", "start_ms", "end_ms", "certain", optional "confidence", "times" (one
    [start_ms, end_ms] per verse, media time), "first_word" / "last_word" (token indices of a verse recited in
    part)}]. Certain matches become captions with the verified text, uncertain ones an orange marker to check; every
    range is protected. With ``translation`` the Kanzul Iman line is added when the owner has the file. ONE undo.
    Returns the number of caption clips added."""
    from edit_plan import validate_protected_ranges
    from effects import graphic_from_dict
    from motion_templates import default_caption
    from project import Clip, Marker, Source, Track, new_id
    quran = quran_text.load()
    owner = (getattr(self, "_command_source", "") or "") in OWNER_SOURCES
    lines = getattr(self, "quran_translation", None) if translation else None
    # From a plan or an agent the caller's "second" is not taken: the model is asked here (outside the change).
    ears = {} if owner else _ask_the_ear(self, clip_id, matches, quran)

    def change(project) -> int:
        if not isinstance(matches, list) or not 1 <= len(matches) <= MAX_MATCHES:
            raise ValueError(f"Give 1 to {MAX_MATCHES} Quran matches.")
        clip = project.clip(clip_id)
        source = project.source(clip.source_id)
        if clip.is_group or source.media_type not in ("Video", "Audio") or not source.has_audio:
            raise ValueError("Choose the clip of the recitation: a video or sound clip with sound.")
        checked = []
        for index, item in enumerate(matches):
            entry = _checked(item, quran, source, clip)
            if not owner:
                entry["second"] = str(ears.get(index, {}).get("second", ""))
            checked.append(entry)
        checked.sort(key=lambda item: item["start"])
        speed = clip.speed or 1.0

        def at(ms: int) -> int:  # media time -> timeline time on this clip
            ms = min(max(ms, clip.in_ms), clip.out_ms)
            return clip.start_ms + round((ms - clip.in_ms) / speed)

        frame = math.ceil(1000 / float(project.frame_rate))
        protected = list(source.protected_ranges) + [[item["start"], item["end"]] for item in checked]
        source.protected_ranges = [list(pair) for pair in validate_protected_ranges(_merge(protected),
                                                                                     source.duration_ms)]
        shown = [item for item in checked if item["certain"] and owner]
        for item in checked:
            if any(item is chosen for chosen in shown):
                continue
            start, end = at(item["start"]), at(item["end"])
            why = ("Chosen outside the Quran dialog (a plan, recipe, agent or extension): only the owner shows a "
                   "verse as certain." if item["certain"] else "Not certain enough to show by itself.")
            score = "" if item["confidence"] is None else f" Confidence {round(item['confidence'] * 100)} %."
            heard = f" {SECOND_NOTES[item['second']]}" if item["second"] in SECOND_NOTES else ""
            project.markers.append(Marker(
                new_id(), start, f"Possible: {item['reference']} - check", MARKER_COLOR, max(0, end - start),
                f"{why}{score}{heard} Listen, then correct or confirm it in Editing Tools > Quran Verse Captions... "
                "The recitation is protected from cuts."))
        if not shown:
            return 0
        base = graphic_from_dict(default_caption(project)["graphic"])

        def track(name: str):
            found = next((item for item in project.tracks if item.kind == "Video" and item.name == name), None)
            if found is None:
                found = Track(new_id(), name, "Video")
                last_video = max((index for index, item in enumerate(project.tracks) if item.kind == "Video"),
                                 default=-1)
                project.tracks.insert(last_video + 1, found)
            self._unlocked(project, found.id)
            return found

        verse_track, translation_track = track(VERSE_TRACK), track(TRANSLATION_TRACK)
        # (track id, start, end, text, name, each word's [start, end] in timeline time or None, the Kanzul Iman
        # line record of a translation caption (Clip.quran_line) or {})
        planned: list[tuple[str, int, int, str, str, list | None, dict]] = []

        def pieces(track_id: str, start: int, end: int, texts: list[str], name: str, suffix: str = "",
                   line_of: tuple[int, int] | None = None) -> None:
            if end - start < frame * len(texts) and len(texts) > 1:
                texts = [" ".join(texts)]  # Too short to show in turns: the whole text at once (split_text joins).
            weights = [len(text) + 1 for text in texts]
            records, first_word = [], 0
            for text in texts:  # Which words of the verified Kanzul Iman line each piece shows (decision R22).
                words = text.split()
                records.append(line_record(line_of[0], line_of[1], first_word, words) if line_of and words else {})
                first_word += len(words)
            texts = [text + suffix for text in texts]
            total, cursor = sum(weights), Fraction(start)
            for text, weight, record in zip(texts, weights, records):
                span = Fraction(end - start) * weight / total
                low, high = round(cursor), round(cursor + span)
                cursor += span
                planned.append((track_id, low, max(high, low + frame), text, name, None, record))

        def timed_pieces(track_id: str, start: int, end: int, texts: list[str], words: list, name: str) -> None:
            """Pieces of a verse whose words have their times: each piece starts at its first word, so the text
            changes as the reciter reaches it, and keeps its words' times for the spoken-word highlight."""
            if end - start < frame * len(texts) and len(texts) > 1:
                texts = [" ".join(texts)]
            counts = [len(text.split(" ")) for text in texts]
            cursor, edges = 0, []
            for count in counts:
                edges.append(words[cursor:cursor + count])
                cursor += count
            for number, (text, own) in enumerate(zip(texts, edges)):
                low = start if number == 0 else max(start, own[0][0])
                high = end if number == len(texts) - 1 else max(low, edges[number + 1][0][0])
                planned.append((track_id, low, max(high, low + frame), text, name, own, {}))

        def word_spans(item, verse: int, first_token: int, count: int, fallback: int) -> list[list[int]]:
            """Timeline [start, end] of ``count`` tokens of a verse from ``first_token``; a token without a time of
            its own (a pause sign after the last recited word) takes the end of the word before it."""
            out, previous = [], fallback
            for index in range(first_token, first_token + count):
                pair = item["words"].get((verse, index))
                if pair is None:
                    out.append([previous, previous])
                    continue
                low, high = at(pair[0]), at(pair[1])
                low = max(low, out[-1][0] if out else low)
                out.append([low, max(low, high)])
                previous = max(low, high)
            return out

        for item in shown:
            verses = list(range(item["first"], item["last"] + 1))
            timed: dict[int, list[list[int]]] = {}
            if item["words"]:
                for index, verse in enumerate(verses):
                    text = quran.verse(item["sura"], verse)
                    part_first = item["first_word"] if index == 0 else 0
                    part_last = item["last_word"] if index == len(verses) - 1 else None
                    excerpt = verse_excerpt(text, part_first, part_last)
                    first_time = next((pair for (v, _i), pair in sorted(item["words"].items()) if v == verse), None)
                    fallback = at(first_time[0]) if first_time else at(item["start"])
                    timed[verse] = word_spans(item, verse, part_first, len(excerpt.split(" ")), fallback)
            for index, verse in enumerate(verses):
                text = quran.verse(item["sura"], verse)
                part_first = item["first_word"] if index == 0 else 0
                part_last = item["last_word"] if index == len(verses) - 1 else None
                excerpt = verse_excerpt(text, part_first, part_last) if (part_first or part_last is not None) \
                    else text
                partial = excerpt != text
                name = quran_text.reference(item["sura"], verse, partial=partial)
                if timed:  # The reciter's own timing: a verse from its first word to the next verse's first word.
                    start = timed[verse][0][0]
                    end = timed[verses[index + 1]][0][0] if index + 1 < len(verses) else at(item["end"])
                    end = max(end, start)
                else:
                    start, end = (at(value) for value in item["times"][index])
                if end <= start:
                    continue
                if timed:
                    timed_pieces(verse_track.id, start, end, split_text(excerpt, MAX_ARABIC_CHARS), timed[verse],
                                 name)
                else:
                    pieces(verse_track.id, start, end, split_text(excerpt, MAX_ARABIC_CHARS), name)
                line = lines.line(item["sura"], verse) if lines is not None else None
                if line:
                    # The WHOLE Kanzul Iman line, also for a verse recited in part (R22: "Only the recited part"
                    # is the owner's own choice afterwards, quran.keep_words).
                    pieces(translation_track.id, start, end, split_text(line, MAX_URDU_CHARS), name, f"\n{name}",
                           (item["sura"], verse))
                else:
                    pieces(translation_track.id, start, end, [name], name)
        # Make room: earlier Quran captions under the new ones go; a transcript's captions inside a verse's time
        # (Captions tracks) go too - they would show a transcription of the verse beside the verified text.
        spans = [(at(item["start"]), at(item["end"])) for item in shown]
        caption_tracks = {item.id for item in self._caption_tracks(project) if not item.locked}
        removed = set()
        for other in project.clips:
            if other.is_group or other.parent_id:
                continue
            if other.track_id in (verse_track.id, translation_track.id):
                if any(t == other.track_id and low < other.end_ms and high > other.start_ms
                       for t, low, high, _text, _name, _words, _line in planned):
                    removed.add(other.id)
            elif other.track_id in caption_tracks:
                middle = (other.start_ms + other.end_ms) / 2
                if any(low <= middle < high for low, high in spans):
                    removed.add(other.id)
        project.clips = [other for other in project.clips if other.id not in removed]
        planned.sort(key=lambda entry: (entry[0], entry[1]))
        verse_look = graphic_from_dict(default_caption(project)["graphic"])
        verse_look.y = max(0.0, base.y - base.height)
        verse_font = fonts.quran_family()
        added, last_end = 0, {}
        for track_id, low, high, text, name, words, line_of in planned:
            low = max(low, last_end.get(track_id, low))  # Never two captions at once on a track.
            if high - low < frame:
                continue
            word_times, previous = [], 0
            for first, last in words or []:  # Timeline time -> the caption's own time, in order, inside it.
                first = min(max(first - low, previous), high - low)
                word_times.append([first, min(max(last - low, first), high - low)])
                previous = first
            if len(word_times) != len(text.split()):
                word_times = []
            graphic = graphic_from_dict(default_caption(project)["graphic"])
            if track_id == verse_track.id:
                graphic.x, graphic.y, graphic.width, graphic.height = (verse_look.x, verse_look.y, verse_look.width,
                                                                       verse_look.height)
                graphic.font_family = verse_font  # Only the font: the words stay the verified Uthmani text.
            else:
                graphic.font_size = round(base.font_size * 0.8, 2)
                # Kanzul Iman's Urdu in Nastaliq (the reference after it, "Al-Baqarah 2:255", is not counted).
                graphic.font_family = fonts.default_family(graphic.font_family, text.split("\n")[0])
            graphic.text, graphic.word_times, graphic.alignment = text, word_times, "center"
            clear_of_buttons(graphic, project)
            fit_in_box(graphic)  # Only the size: the words stay exactly as verified.
            caption_source = Source(new_id(), "", name, "Graphic", high - low, True, False, project.width,
                                    project.height, graphic=graphic)
            project.sources.append(caption_source)
            project.clips.append(Clip(new_id(), caption_source.id, track_id, low, 0, high - low, label=name,
                                      quran_line=dict(line_of)))
            last_end[track_id] = high
            added += 1
        return added

    return self._change(change)


METHODS = {"add_quran_captions": add_quran_captions, "keep_quran_words": keep_quran_words}


def attach(editor_class) -> None:
    """Give the Editor the quran.captions command method and its ``quran_translation`` (None until the Quran dialog
    sets the owner's Kanzul Iman file)."""
    if "quran_translation" not in editor_class.__dict__:
        editor_class.quran_translation = None
    if "quran_ear" not in editor_class.__dict__:
        editor_class.quran_ear = None  # quran_asr.command_ear(data_dir) when the recitation model is installed
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def captions_of(project) -> list[tuple[int, int, str, str]]:
    """(start, end, track name, text) of the Quran captions on the timeline, in order (tests and the dialog)."""
    names = {track.id: track.name for track in project.tracks if track.name in (VERSE_TRACK, TRANSLATION_TRACK)}
    result = []
    for clip in project.clips:
        if clip.track_id in names:
            graphic = project.source(clip.source_id).graphic
            result.append((clip.start_ms, clip.end_ms, names[clip.track_id], graphic.text if graphic else ""))
    return sorted(result)


def line_captions(project, start_ms: int = 0, end_ms: int | None = None) -> list:
    """The Kanzul Iman captions (clips with a quran_line) in a timeline range, in time order (the dialog's list)."""
    return sorted((clip for clip in project.clips if getattr(clip, "quran_line", None)
                   and clip.end_ms > start_ms and (end_ms is None or clip.start_ms < end_ms)),
                  key=lambda clip: (clip.start_ms, clip.id))


__all__ = ["LINE_KEYS", "MAX_ARABIC_CHARS", "MAX_URDU_CHARS", "METHODS", "OWNER_SOURCES", "SECOND_NOTES",
           "TRANSLATION_TRACK", "VERSE_TRACK", "add_quran_captions", "attach", "captions_of", "check_lines",
           "keep_quran_words", "line_captions", "line_record", "match_arguments", "recited_tokens", "shown_words",
           "split_text", "validate_line_record", "verse_excerpt"]
