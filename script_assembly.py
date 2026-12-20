"""Script and multi-take assembly (plan version 2, Phase C "Script and multi-take assembly"; step 17's "Script
planner"): build the edit from a script, with the best take of each line.

The owner pastes or opens a script - one intended line per line, or per paragraph (Urdu, English, Hindi). Every
recording in the Media Bin that has a transcript (or only the selected ones) is searched for each line:

    parse_script(text)               the script's lines
    recordings_of(project, ids)      the recordings with a transcript as the finder reads them, and the media with
                                     sound but no transcript yet (the dialog offers Transcribe for them)
    measure(recordings, ...)         each recording's sound from its file: the peak level per 50 ms (audio_meter)
                                     and where somebody speaks (speech_map); a file that cannot be read stays unknown
    find_takes(text, recordings)     the candidate takes of one line, best first, each with a plain "why"
    plan(lines, recordings)          every line with its ranked takes; a line nobody said says so (never invented)
    assemble(editor, lines, ...)     the chosen takes on the timeline as ONE undo step "Assemble from script"
                                     (the command script.assemble = Editor.assemble_from_script, attached by
                                     attach(); an earlier assembly's clips are replaced in the same step)

How a take is found: the script line and the transcript are compared as words - folded (Urdu / Arabic spelling
variants as one form, text_fold), lower-case, without punctuation, without fillers - and the line is looked for in
the transcript's words by an alignment that forgives whisper's errors: a word that reads nearly the same counts as
the same word, a word whisper dropped or added costs a little. The word times give the take's start and end with a
small handle, never past the words before and after it. A take is ranked by: how well it matches the script, no
filler or restart inside it or right before it (speech_cleanup's rules), a steady level, no clipping (audio_meter's
clip level) and the shortest pause before its first word. A take that would show only part of a protected range
(recitation, quotations) is left out: it could never be placed.

The command only ADDS clips: nothing on the timeline is cut or moved, a start that would cover a clip is refused,
and so is a take with part of a protected range - so a model may be offered it (it cannot break a protected range).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import difflib
from functools import lru_cache
import math
from pathlib import Path
import re
import statistics

import audio_meter
import speech_cleanup
from speech_cleanup import normalize

HANDLE_MS = 150               # A take starts and ends this far outside its words (never past the words beside it).
MAX_TAKES = 5                 # Takes kept per line, best first.
MIN_MATCH = 0.55              # A take must match the script this well (1 = every word the same).
NEAR_WORD = 0.7               # Two words of 4+ letters this alike (difflib, 0-1) are one word misheard.
EXTRA_COST = 0.25             # A transcript word inside the take that the script does not have.
MISSING_COST = 0.5            # A script word the transcript does not have.
LOOK_BACK_MS = 1000           # A restart or filler ending this close before the first word is "just before it".
LEVEL_WINDOW_MS = audio_meter.WINDOW_MS   # The peak level is read per 50 ms (audio_meter.levels).
CLIP_DBFS = audio_meter.CLIP_DBFS         # A peak at or above this is clipping.
FLOOR_DB = audio_meter.FLOOR_DB
STEADY_SPAN_DB = 12.0         # A level whose standard deviation reaches this is as unsteady as it gets.
STEADY_DB = 3.0               # Up to this it is called steady.
PAUSE_SPAN_MS = 3000          # A pause this long before the first word is as slow a start as it gets.
VOICED_BEFORE_MS = speech_cleanup.VOICED_MIN_MS   # A voice this long before the first word: an unwritten "um".
VOICED_LOOK_MS = speech_cleanup.VOICED_MAX_MS     # ... looked for in this much before the word.
WEIGHTS = {"match": 0.55, "clean": 0.20, "steady": 0.10, "clipping": 0.10, "prompt": 0.05}
MAX_TAKES_PER_COMMAND = 500
MAX_GAP_MS = 10000
MAX_LABEL = 60
LABEL = "Assemble from script"
NUMBERING = re.compile(r"^\(?\d{1,3}[.)\]:-]\s+")   # "1. ", "2) ", "3: " at a line's start: the owner's numbering.


@dataclass
class Recording:
    """One recording with a transcript, as the finder reads it: its words in source time, its protected ranges and,
    after measure(), its sound."""
    source_id: str
    name: str
    path: str
    duration_ms: int
    words: list                                   # [(start_ms, end_ms, word)] in order
    protected: list = field(default_factory=list) # [(start_ms, end_ms)] shown whole or not at all
    has_video: bool = True
    levels: list | None = None                    # Peak dBFS per LEVEL_WINDOW_MS from the file's start, or None
    speech_runs: list | None = None               # [(start_ms, end_ms)] where somebody speaks, or None


@dataclass
class Take:
    """One candidate take of a script line in a recording: the clip to place (in_ms / out_ms, with the handle), the
    words themselves (word_start_ms / word_end_ms), how well it matches, its rank score and why in plain words."""
    source_id: str
    source_name: str
    in_ms: int
    out_ms: int
    word_start_ms: int
    word_end_ms: int
    text: str
    match: float
    score: float
    why: str
    flags: list = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return self.out_ms - self.in_ms


@dataclass
class Line:
    """A script line with its ranked takes; ``chosen`` is the index of the take to place (the best by default)."""
    number: int
    text: str
    takes: list = field(default_factory=list)
    chosen: int = 0
    note: str = ""

    @property
    def take(self):
        return self.takes[self.chosen] if 0 <= self.chosen < len(self.takes) else None


# ----------------------------------------------------------------------------- the script
def parse_script(text: str) -> list[str]:
    """The script's lines: with blank lines in the text, one intended line per paragraph (a line broken inside a
    paragraph is joined); without them, one per line. Empty lines go; spaces are tidied; "1." numbering goes."""
    rows = [row.strip() for row in str(text).splitlines()]
    while rows and not rows[0]:
        rows.pop(0)
    while rows and not rows[-1]:
        rows.pop()
    if any(not row for row in rows):
        blocks, current = [], []
        for row in rows + [""]:
            if row:
                current.append(row)
            elif current:
                blocks.append(" ".join(current))
                current = []
    else:
        blocks = rows
    lines = []
    for block in blocks:
        plain = " ".join(NUMBERING.sub("", block, count=1).split())
        if plain:
            lines.append(plain)
    return lines


# ----------------------------------------------------------------------------- the recordings
def words_from_cues(cues) -> list[tuple[int, int, str]]:
    """Word cues from line cues [start, end, text] without word times: each word gets a share of its line's time by
    its length (a guess, good enough to find and cut a take)."""
    out = []
    for start, end, text in cues:
        tokens = str(text).split()
        if not tokens:
            continue
        start, end = int(start), int(end)
        weights = [len(token) + 1 for token in tokens]
        total, cursor = sum(weights), float(start)
        for token, weight in zip(tokens, weights):
            following = cursor + (end - start) * weight / total
            out.append((round(cursor), round(following), token))
            cursor = following
    return out


def recordings_of(project, source_ids=None) -> tuple[list[Recording], list[tuple[str, str]]]:
    """(the recordings with a transcript, the media with sound but no transcript as (id, name)) of the Media Bin,
    or of ``source_ids`` only. Word timings are used when the transcript has them, else the lines' times."""
    chosen = {str(item) for item in source_ids} if source_ids else None
    found, missing = [], []
    for source in project.sources:
        if chosen is not None and source.id not in chosen:
            continue
        if source.media_type not in ("Video", "Audio") or not source.has_audio:
            continue
        words = [(int(start), int(end), str(word)) for start, end, word in (source.transcript_words or [])
                 if str(word).strip()]
        if not words and source.transcript:
            words = words_from_cues(source.transcript)
        if not words:
            missing.append((source.id, source.name))
            continue
        found.append(Recording(source.id, source.name, source.path, int(source.duration_ms or 0), sorted(words),
                               [(int(low), int(high)) for low, high in (source.protected_ranges or [])],
                               bool(source.has_video)))
    return found, missing


def measure(recordings, cancel_event=None, progress=None) -> None:
    """Read each recording's sound from its file: the peak level per LEVEL_WINDOW_MS (audio_meter.levels, the
    louder channel) and where somebody speaks (speech_map). A file that is missing or cannot be read leaves both
    None: the takes are then ranked without them and say so."""
    import media_engine as engine
    for number, recording in enumerate(recordings, start=1):
        engine._check_cancel(cancel_event)
        if progress:
            progress(f"Measuring the sound of {recording.name} ({number} of {len(recordings)})...")
        if not recording.path or not Path(recording.path).is_file():
            continue
        try:
            pairs = audio_meter.levels(recording.path, cancel_event)
            recording.levels = [max(left, right) for left, right in pairs] or None
        except engine.RenderCancelled:
            raise
        except Exception:  # noqa: BLE001 - the level is one signal of five; a take is ranked without it
            recording.levels = None
        try:
            import speech_map
            found = speech_map.get_map(recording.path, cancel_event)
            recording.speech_runs = found.speech_runs() if found is not None else None
        except engine.RenderCancelled:
            raise
        except Exception:  # noqa: BLE001 - as above
            recording.speech_runs = None


# ----------------------------------------------------------------------------- matching
@lru_cache(maxsize=65536)
def word_similarity(a: str, b: str) -> float:
    """How alike two folded words are: 1 when the same; for words of 4+ letters difflib's ratio when it reaches
    NEAR_WORD (whisper's "massage" for "message"); else 0 (a different word)."""
    if a == b:
        return 1.0
    if len(a) < 4 or len(b) < 4:
        return 0.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    return ratio if ratio >= NEAR_WORD else 0.0


def align(script: list[str], window: list[str]) -> list[tuple[int, int]]:
    """The pairs (script index, window index) of the best alignment of the whole script line with a prefix of
    ``window``: a pair scores its words' similarity, a script word left out costs MISSING_COST, a window word left
    out costs EXTRA_COST. Ties prefer the earlier window word, so a stutter stays inside the take."""
    n, m = len(script), len(window)
    none = -1e9
    scores = [[none] * (m + 1) for _ in range(n + 1)]
    back = [[0] * (m + 1) for _ in range(n + 1)]  # 1 pair, 2 script word missing, 3 extra window word
    scores[0][0] = 0.0
    for j in range(1, m + 1):
        scores[0][j], back[0][j] = -EXTRA_COST * j, 3
    for i in range(1, n + 1):
        scores[i][0], back[i][0] = -MISSING_COST * i, 2
        word = script[i - 1]
        row, above = scores[i], scores[i - 1]
        for j in range(1, m + 1):
            best, way = above[j] - MISSING_COST, 2
            left = row[j - 1] - EXTRA_COST
            if left > best:
                best, way = left, 3
            alike = word_similarity(word, window[j - 1])
            if alike > 0.0:
                paired = above[j - 1] + alike
                if paired > best:
                    best, way = paired, 1
            row[j], back[i][j] = best, way
    end = max(range(m + 1), key=lambda j: (scores[n][j], -j))
    pairs = []
    i, j = n, end
    while i > 0 or j > 0:
        way = back[i][j]
        if way == 1:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif way == 2:
            i -= 1
        else:
            j -= 1
    pairs.reverse()
    return pairs


def _spans(script: list[str], folded: list[str]) -> list[tuple[float, int, int, int]]:
    """(match, first, last, extra words) of every place in ``folded`` (a recording's non-filler words) that says
    the script line at MIN_MATCH or better, without overlaps (the best of overlapping places stays); the one entry
    may be below MIN_MATCH, the closest miss, when nothing passes."""
    n = len(script)
    if not n or not folded:
        return []
    width = n + max(3, n // 2)
    needed = max(1, math.ceil(n * 0.3))
    wanted = set(script)
    hits = [0]
    for word in folded:
        hits.append(hits[-1] + (1 if word in wanted else 0))
    first_word = script[0]
    found: list[tuple[float, int, int, int]] = []
    closest: tuple[float, int, int, int] | None = None
    for start in range(len(folded)):
        stop = min(len(folded), start + width)
        if hits[stop] - hits[start] < needed and word_similarity(first_word, folded[start]) == 0.0:
            continue
        pairs = align(script, folded[start:stop])
        if not pairs:
            continue
        first, last = start + pairs[0][1], start + pairs[-1][1]
        matched = sum(word_similarity(script[i], folded[start + j]) for i, j in pairs)
        missing = n - len(pairs)
        extras = (last - first + 1) - len(pairs)
        match = max(0.0, (matched - MISSING_COST * missing - EXTRA_COST * extras) / n)
        if match >= MIN_MATCH:
            found.append((match, first, last, extras))
        elif closest is None or match > closest[0]:
            closest = (match, first, last, extras)
    found.sort(key=lambda item: (-item[0], item[1]))
    kept: list[tuple[float, int, int, int]] = []
    for match, first, last, extras in found:
        if not any(first <= k_last and last >= k_first for _m, k_first, k_last, _x in kept):
            kept.append((match, first, last, extras))
    if not kept and closest is not None:
        kept.append(closest)
    return kept


def _clock(ms: int) -> str:
    seconds = max(0, int(ms // 1000))
    return f"{seconds // 60}:{seconds % 60:02d}"


def _take(recording: Recording, match: float, first: int, last: int, extras: int, fillers) -> Take | None:
    """The take of the words ``first``..``last`` (indices into the recording's words) with ``extras`` words the
    script does not have, ranked and explained; None when it would show only part of a protected range."""
    words = recording.words
    inside = words[first:last + 1]
    word_start, word_end = inside[0][0], max(end for _s, end, _w in inside)
    previous_end = words[first - 1][1] if first > 0 else None
    next_start = words[last + 1][0] if last + 1 < len(words) else None
    in_ms = word_start - HANDLE_MS
    if previous_end is not None:
        in_ms = max(in_ms, (previous_end + word_start) // 2)
    in_ms = max(0, min(in_ms, word_start))
    out_ms = word_end + HANDLE_MS
    if next_start is not None:
        out_ms = min(out_ms, (word_end + next_start) // 2)
    if recording.duration_ms:
        out_ms = min(out_ms, recording.duration_ms)
    out_ms = max(out_ms, word_end, in_ms + 1)
    for low, high in recording.protected:
        if low < out_ms and high > in_ms and not (in_ms <= low and out_ms >= high):
            return None
    flags, problems = [], []
    # Restarts and fillers: inside the take, or just before its first word (the same weight: they belong to the
    # same utterance; the take starts after them, so the cut deserves a listen).
    context = words[max(0, first - 8):last + 1]
    inside_restarts, before_restarts = _split_found(speech_cleanup.repeat_candidates(context), word_start, word_end)
    inside_fillers, before_fillers = _split_found(speech_cleanup.filler_candidates(context, fillers), word_start,
                                                  word_end)
    clean = 1.0 - 0.5 * (len(inside_restarts) + len(before_restarts)) \
        - 0.3 * (len(inside_fillers) + len(before_fillers)) - 0.15 * extras
    if inside_restarts:
        flags.append("restart")
        problems.append(f"A restart inside: {_quoted(inside_restarts)}.")
    if inside_fillers:
        flags.append("filler")
        problems.append(f"A filler inside: {_quoted(inside_fillers)}.")
    if before_restarts:
        flags.append("restart before")
        problems.append(f"A restart just before it ({_quoted(before_restarts)}): the take starts after it, "
                        "check the cut.")
    if before_fillers:
        flags.append("filler before")
        problems.append(f"A filler just before it ({_quoted(before_fillers)}): the take starts after it.")
    if extras:
        flags.append("extra words")
        problems.append(f"{extras} extra word{'' if extras == 1 else 's'} not in the script.")
    # A voice before the first word that whisper wrote nothing for: an "um" or a false start.
    if recording.speech_runs:
        gap_start = max(previous_end or 0, word_start - VOICED_LOOK_MS)
        gap_end = word_start - speech_cleanup.VOICED_WORD_MARGIN_MS
        voiced = sum(max(0, min(gap_end, end) - max(gap_start, start)) for start, end in recording.speech_runs)
        if voiced >= VOICED_BEFORE_MS:
            clean -= 0.3
            flags.append("voice before")
            problems.append("A sound before the first word, maybe an \"um\" whisper did not write.")
    clean = max(0.0, clean)
    # The level inside the words: steady or not, clipping or not.
    steady, steady_db, clipping = 0.5, None, None
    if recording.levels:
        part = recording.levels[word_start // LEVEL_WINDOW_MS:-(-word_end // LEVEL_WINDOW_MS)]
        sounding = [value for value in part if value > FLOOR_DB]
        if sounding:
            clipping = any(value >= CLIP_DBFS for value in part)
            steady_db = statistics.pstdev(sounding) if len(sounding) >= 2 else 0.0
            steady = 1.0 - min(1.0, steady_db / STEADY_SPAN_DB)
    if clipping:
        flags.append("clipping")
    pause_ms = word_start - previous_end if previous_end is not None else word_start
    prompt = 1.0 - min(1.0, max(0, pause_ms) / PAUSE_SPAN_MS)
    score = (WEIGHTS["match"] * match + WEIGHTS["clean"] * clean + WEIGHTS["steady"] * steady
             + WEIGHTS["clipping"] * (0.0 if clipping else 1.0) + WEIGHTS["prompt"] * prompt)
    percent = round(match * 100)
    why = [f"Matches the script {percent} %." if match >= 0.97
           else f"Matches the script {percent} %: some words differ (whisper may have misheard them)."]
    why += problems or ["No filler or restart."]
    if steady_db is None:
        why.append("Level not measured.")
    elif clipping:
        why.append("The sound clips (a peak at 0 dB).")
    elif steady_db <= STEADY_DB:
        why.append("Steady level.")
    else:
        why.append(f"The level changes by {steady_db:.0f} dB.")
    why.append("The first words of the recording." if previous_end is None
               else f"Starts {pause_ms / 1000:.1f} s after the words before it.")
    return Take(recording.source_id, recording.name, in_ms, out_ms, word_start, word_end,
                " ".join(text for _s, _e, text in inside), round(match, 3), round(score, 3), " ".join(why), flags)


def _split_found(found, word_start: int, word_end: int) -> tuple[list[str], list[str]]:
    """(inside the take, just before it) of speech_cleanup candidates (start, end, kind, text)."""
    inside, before = [], []
    for start, end, _kind, text in found:
        if start < word_end and end > word_start:
            inside.append(text)
        elif end <= word_start and end >= word_start - LOOK_BACK_MS:
            before.append(text)
    return inside, before


def _quoted(texts) -> str:
    return ", ".join(f"\"{text}\"" for text in texts[:2]) + (" ..." if len(texts) > 2 else "")


def find_takes(text: str, recordings, *, fillers=None) -> tuple[list[Take], str]:
    """(the takes of a script line in ``recordings``, best first, at most MAX_TAKES; a note) - the note says why
    there is none ("No recording says this line." with the closest miss), or which takes were left out for a
    protected range. Nothing is invented: a line nobody said has no take."""
    if fillers is None:
        fillers = speech_cleanup.filler_words()
    script = normalize(text).split()
    takes, closest, left_out = [], None, 0
    if not script:
        return [], "The line has no words."
    for recording in recordings:
        index_map, folded = [], []
        for position, (_start, _end, word) in enumerate(recording.words):
            plain = normalize(word)
            if plain and plain not in fillers:
                index_map.append(position)
                folded.append(plain)
        for match, first, last, extras in _spans(script, folded):
            if match < MIN_MATCH:
                if closest is None or match > closest[0]:
                    closest = (match, recording.name)
                continue
            take = _take(recording, match, index_map[first], index_map[last], extras, fillers)
            if take is None:
                left_out += 1
            else:
                takes.append(take)
    takes.sort(key=lambda take: (-take.score, take.source_name, take.in_ms))
    notes = []
    if not takes:
        notes.append("No recording says this line.")
        if closest is not None:
            notes.append(f"The closest is {round(closest[0] * 100)} % in {closest[1]}: too different to use.")
    if left_out:
        notes.append(f"{left_out} take{'' if left_out == 1 else 's'} left out: it would show only part of a "
                     "protected range.")
    return takes[:MAX_TAKES], " ".join(notes)


def plan(lines, recordings, *, fillers=None, cancel_event=None, progress=None) -> list[Line]:
    """Every script line (texts, or parse_script's result) with its ranked takes."""
    if fillers is None:
        fillers = speech_cleanup.filler_words()
    import media_engine as engine
    result = []
    for number, text in enumerate(lines, start=1):
        engine._check_cancel(cancel_event)
        if progress:
            progress(f"Looking for line {number} of {len(lines)}...")
        takes, note = find_takes(text, recordings, fillers=fillers)
        result.append(Line(number, text, takes, 0, note))
    return result


# ----------------------------------------------------------------------------- the command
def _checked_takes(takes, project) -> list[tuple[object, int, int, str]]:
    """The command's takes checked: (source, in_ms, out_ms, label) each, refusing a bad shape, unknown media, a
    graphic, times outside the media and a take with only part of a protected range."""
    if not isinstance(takes, (list, tuple)) or not 1 <= len(takes) <= MAX_TAKES_PER_COMMAND:
        raise ValueError(f"Give 1 to {MAX_TAKES_PER_COMMAND} takes, each [source_id, in_ms, out_ms] (and a label).")
    checked = []
    for item in takes:
        if not isinstance(item, (list, tuple)) or len(item) not in (3, 4) or not isinstance(item[0], str):
            raise ValueError("Each take is [source_id, in_ms, out_ms] or [source_id, in_ms, out_ms, label].")
        source = project.source(item[0])
        if source.media_type not in ("Video", "Audio"):
            raise ValueError(f"{source.name} is not a recording: takes come from video or sound media.")
        in_ms, out_ms = item[1], item[2]
        for value, name in ((in_ms, "in_ms"), (out_ms, "out_ms")):
            if type(value) is not int or value < 0:
                raise ValueError(f"A take's {name} is a whole number of milliseconds, 0 or more.")
        if out_ms <= in_ms:
            raise ValueError("A take ends after it starts.")
        if source.duration_ms and out_ms > source.duration_ms:
            raise ValueError(f"The take {in_ms / 1000:g}-{out_ms / 1000:g} s is past the end of {source.name}.")
        label = item[3] if len(item) == 4 else ""
        if not isinstance(label, str):
            raise ValueError("A take's label is text.")
        for low, high in source.protected_ranges or []:
            if low < out_ms and high > in_ms and not (in_ms <= low and out_ms >= high):
                raise ValueError(f"The take {in_ms / 1000:g}-{out_ms / 1000:g} s shows only part of a protected "
                                 f"range of {source.name} ({low / 1000:g} to {high / 1000:g} s). A take holds a "
                                 "protected part whole or leaves it out.")
        checked.append((source, in_ms, out_ms, " ".join(label.split())[:MAX_LABEL]))
    return checked


def assemble_from_script(self, takes: list, track_id: str | None = None, start_ms: int | None = None,
                         gap_ms: int = 0) -> list[str]:
    """Place takes - [source_id, in_ms, out_ms] or [source_id, in_ms, out_ms, label] of media in the Media Bin -
    one after another on the timeline with ``gap_ms`` between them, each a clip of its original recording: video
    on the first unlocked Video track (or ``track_id``), sound-only media on the first unlocked Audio track; from
    ``start_ms``, or after the last clip of those tracks. Nothing already there is cut or moved: a start that would
    cover a clip is refused, and so is a take with only part of a protected range. ONE undo. Returns the clip ids."""
    from project import Clip, new_id

    def change(project) -> list[str]:
        if type(gap_ms) is not int or not 0 <= gap_ms <= MAX_GAP_MS:
            raise ValueError(f"The gap is a whole number of milliseconds from 0 to {MAX_GAP_MS}.")
        if start_ms is not None and (type(start_ms) is not int or start_ms < 0):
            raise ValueError("start_ms is a whole number of milliseconds, 0 or more.")
        chosen = _checked_takes(takes, project)
        kinds = {"Video" if source.has_video else "Audio" for source, _in, _out, _label in chosen}
        tracks: dict[str, object] = {}
        if track_id is not None:
            track = project.track(track_id)
            self._unlocked(project, track.id)
            if track.kind == "Video" and "Audio" in kinds:
                raise ValueError("Sound-only media goes on an Audio track; leave track_id out to place each kind on "
                                 "its own track.")
            if track.kind == "Audio" and "Video" in kinds:
                raise ValueError("Video goes on a Video track; leave track_id out to place each kind on its own "
                                 "track.")
            tracks[track.kind] = track
        for kind in sorted(kinds - set(tracks)):
            track = next((item for item in project.tracks if item.kind == kind and not item.locked), None)
            if track is None:
                raise ValueError(f"No unlocked {kind} track to place the takes on.")
            tracks[kind] = track
        used = {track.id for track in tracks.values()}
        placed = [clip for clip in project.clips if clip.track_id in used and not clip.is_group]
        total = sum(out - low for _s, low, out, _l in chosen) + gap_ms * (len(chosen) - 1)
        if start_ms is None:
            position = max((clip.end_ms for clip in placed), default=0)
        else:
            position = start_ms
            blocking = [clip for clip in placed if clip.start_ms < position + total and clip.end_ms > position]
            if blocking:
                raise ValueError(f"A clip already sits at {blocking[0].start_ms / 1000:g} s on that track; the takes "
                                 f"need {position / 1000:g} to {(position + total) / 1000:g} s free. Nothing on the "
                                 "timeline is cut or moved by this command.")
        ids = []
        for source, low, high, label in chosen:
            track = tracks["Video" if source.has_video else "Audio"]
            clip = Clip(new_id(), source.id, track.id, position, low, high - low, label=label)
            project.clips.append(clip)
            ids.append(clip.id)
            position += high - low + gap_ms
        return ids

    return self._change(change)


METHODS = {"assemble_from_script": assemble_from_script}


def attach(editor_class) -> None:
    """Give the Editor the script.assemble command method (command_catalog registers it)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def take_label(line: Line) -> str:
    """The clip's name on the timeline: the line's number and the start of its words."""
    text = line.text if len(line.text) <= 40 else line.text[:39].rstrip() + "…"
    return f"{line.number}. {text}"


def assemble(editor, lines, *, gap_ms: int = 0, start_ms: int | None = None, replace=(), label: str = LABEL) -> dict:
    """The chosen take of every line of ``lines`` on the timeline as ONE undo step called ``label``; ``replace``:
    the clip ids of an earlier assembly, taken off first when they are still there (the same step). A failure
    undoes everything and drops it (nothing stays on Redo). Returns {"clip_ids", "start_ms", "placed", "skipped"
    (the numbers of the lines with no take)}."""
    import command_layer
    if getattr(editor, "_command_group", ""):
        raise ValueError("A script cannot be assembled inside another undo group.")
    takes, skipped = [], []
    for line in lines:
        take = line.take
        if take is None:
            skipped.append(line.number)
        else:
            takes.append([take.source_id, take.in_ms, take.out_ms, take_label(line)])
    if not takes:
        raise ValueError("No line has a take to place.")
    revision = editor.revision
    try:
        with command_layer.group(editor, label):
            present = {clip.id for clip in editor.project.clips}
            old = [clip_id for clip_id in replace if clip_id in present]
            if old:
                editor.remove_clips(old)
            ids = editor.assemble_from_script(takes, start_ms=start_ms, gap_ms=gap_ms)
    except Exception:
        if editor.revision != revision:
            editor.discard_last_step()
        raise
    first = editor.project.clip(ids[0]).start_ms
    return {"clip_ids": ids, "start_ms": first, "placed": len(ids), "skipped": skipped}


def timeline_position(project, take: Take, prefer=()) -> int | None:
    """Where the take's first word plays on the open timeline (ms), or None when no clip shows it: a clip the
    assembly placed (``prefer``) first, else any enabled clip of the recording that holds that moment."""
    wanted = set(prefer)
    best = None
    for clip in project.clips:
        if clip.source_id != take.source_id or clip.is_group or not clip.enabled:
            continue
        speed = clip.speed or 1.0
        if clip.in_ms <= take.word_start_ms < clip.in_ms + clip.duration_ms * speed:
            position = clip.start_ms + round((take.word_start_ms - clip.in_ms) / speed)
            if clip.id in wanted:
                return position
            if best is None:
                best = position
    return best


__all__ = ["HANDLE_MS", "LABEL", "Line", "MAX_TAKES", "MIN_MATCH", "Recording", "Take", "align", "assemble",
           "assemble_from_script", "attach", "find_takes", "measure", "parse_script", "plan", "recordings_of",
           "take_label", "timeline_position", "word_similarity", "words_from_cues"]
