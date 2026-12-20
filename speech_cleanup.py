"""Talking-head cleanup candidates for REVIEW: fillers, repeated takes, noise bursts.

Nothing here changes the project. Candidates are timeline ranges (ms) with a
kind and the words involved; the window lists them with tick boxes and only the
ticked ranges are removed (Editor.extract_ranges, one undo), like Find Pauses.

Word timings come from a word-level whisper pass over the clip's own source
range (transcription.transcribe with max_len=1 splits whisper segments at word
boundaries), so every candidate sits where the word was actually spoken.
Noise bursts (coughs, bangs) are loud moments where no word is being spoken,
measured with FFmpeg astats in 50 ms windows; "loud" is judged against the
clip's own speech (BURST_BELOW_SPEECH_DB under the level inside its words), so
a quiet recording's cough is found and a loud recording's breath is not.

Voiced fillers: the recording's speech map (speech_map.py) hears a voice where
the transcript has no word - the "um" / "aa" whisper never writes. Each one is
offered as a "voiced" candidate that starts TICKED (STARTS_TICKED; the owner's
decision 62 of 14 November): the person unticks what to keep.

Protected source ranges (recitation, quotations): no candidate of any kind is
offered inside one - the Editor refuses such a cut, and recitation is voice the
transcript often has no words for.
"""

from __future__ import annotations

import difflib
import re
import subprocess

import media_engine as engine
import proc_guard
from text_fold import fold_script  # Urdu / Arabic spelling variants as one form.

# Conservative fillers; the dialog lets the person add their own words.
FILLERS = {
    "en": ("um", "uh", "er", "erm", "ah", "hmm", "mm", "mhm", "uh-huh"),
    "ur": ("ام", "آں", "اں", "ہاں ہاں", "یعنی"),
    "hi": ("अम", "हम्म", "मतलब", "वो वो"),
}
WORD_CHARS = re.compile(r"[\w؀-ۿऀ-ॿ'’-]+")
PAD_MS = 40                 # Removed ranges stop this far inside the word's edges.
BURST_WINDOW_MS = 50
BURST_LEVEL_DB = -18.0      # Without words to measure the speech by: a window louder than this is a burst.
BURST_BELOW_SPEECH_DB = 6.0  # With words: a window no more than 6 dB under the speech's own level is a burst,
BURST_ABOVE_FLOOR_DB = 15.0  # and always at least 15 dB above the clip's background.
BURST_MIN_MS = 80
BURST_MAX_MS = 900
VOICED_MIN_MS = 150          # A voice heard with no word for 150 ms ...
VOICED_MAX_MS = 1200         # ... to 1.2 s is offered as a filler (longer: speech whisper missed, not an "um").
VOICED_WORD_MARGIN_MS = 80   # Word timings can be a little early or late.
# Which kinds start ticked in the review list: a noise burst is only removed when ticked; a voiced filler starts
# ticked (the owner's decision 62, 14 November; it was unticked before).
STARTS_TICKED = {"filler": True, "repeat": True, "noise": False, "voiced": True}
KIND_LABELS = {"filler": "Filler", "repeat": "Restart", "noise": "Noise burst", "voiced": "Filler heard"}


def normalize(text: str) -> str:
    return " ".join(WORD_CHARS.findall(fold_script(text).casefold()))


def filler_words(languages=("en", "ur", "hi"), extra=()) -> set[str]:
    words = set()
    for code in languages:
        words.update(normalize(word) for word in FILLERS.get(code, ()))
    words.update(normalize(word) for word in extra if normalize(word))
    return {word for word in words if word}


def filler_candidates(words, fillers) -> list[tuple[int, int, str, str]]:
    """(start_ms, end_ms, "filler", word) for words that are fillers (single or two-word)."""
    found = []
    cleaned = [(start, end, normalize(text)) for start, end, text in words]
    index = 0
    while index < len(cleaned):
        start, end, text = cleaned[index]
        pair = f"{text} {cleaned[index + 1][2]}" if index + 1 < len(cleaned) else ""
        if pair and pair in fillers:
            found.append((start, cleaned[index + 1][1], "filler", pair))
            index += 2
            continue
        if text in fillers:
            found.append((start, end, "filler", text))
        index += 1
    return found


NEGATIONS = frozenset(normalize(word) for word in (
    "not", "no", "never", "don't", "didn't", "doesn't", "isn't", "won't", "can't", "nahi", "nahin", "na", "nhi",
    "نہ", "نہیں", "مت", "نا", "لا", "ما", "لم", "لن", "नहीं", "न", "मत"))


def _negated(words) -> bool:
    return any(word in NEGATIONS for word in words)


def repeat_candidates(words, *, min_words=2, max_words=8) -> list[tuple[int, int, str, str]]:
    """(start_ms, end_ms, "repeat", words) for a run of words immediately spoken again
    (a false start: "I want to | I want to say"); the FIRST occurrence is the candidate."""
    cleaned = [(start, end, normalize(text)) for start, end, text in words if normalize(text)]
    found = []
    index = 0
    while index < len(cleaned):
        best = None
        for length in range(max_words, min_words - 1, -1):
            if index + 2 * length > len(cleaned):
                continue
            first = [w for _s, _e, w in cleaned[index:index + length]]
            second = [w for _s, _e, w in cleaned[index + length:index + 2 * length]]
            if first == second:
                best = length
                break
            # A restart repeats the beginning and changes the tail ("so we will start | so we will begin"); a
            # "not" only one of them has changes the meaning: two statements, no restart (IMG_7232: "... thought
            # about themselves | and did not think about the people").
            if (length >= 3 and first[:2] == second[:2] and _negated(first) == _negated(second)
                    and difflib.SequenceMatcher(None, first, second).ratio() >= 0.74):
                best = length
                break
        if best is None and index + 1 < len(cleaned) and cleaned[index][2] == cleaned[index + 1][2] and len(cleaned[index][2]) > 2:
            best = 1  # A stuttered single word ("the the"), not tiny tokens.
        if best is not None:
            run = cleaned[index:index + best]
            found.append((run[0][0], run[-1][1], "repeat", " ".join(w for _s, _e, w in run)))
            index += best
        else:
            index += 1
    return found


# ----------------------------------------------------------------------------- retakes and fillers from the sound
# His basics (the review of 18 Nov 2026, points 1 and 2). The takes come from the sound (transcription.voice_takes:
# voice between pauses) and their words from a second pass that hears each take on its own
# (transcription.transcribe_takes), so a sentence said again keeps both sayings. A take whose words are the start of
# the next take (or all of it) is an earlier take: it goes, the last complete take stays. Said three or more times
# alike is meant (a dhikr, a refrain) and stays. A voiced stretch or a cough with no word in EITHER pass is a filler;
# when the second pass hears a real word there, whisper dropped it the first time and it stays.
RETAKE_REACH_MS = 6000       # The next take starts at most this long after the earlier one ends.
RETAKE_MIN_WORDS = 2         # An earlier take has at least two words ("so today" | "so today we will...").
RETAKE_RATIO = 0.7           # Its words and the start of the next take this alike (difflib's ratio).
SAME_TAKE_RATIO = 0.9        # Three takes this alike and of one length: said again on purpose.
FILLER_SOUND_MAX_MS = 1200   # A filler or a cough heard in the sound is at most this long ...
FILLER_SOUND_MIN_MS = 120    # ... and at least this long.
FILLER_NEAR_WORD_MS = 2500   # It sits between words: a word at most this far before and after it.
SECOND_WORD_SHARE = 0.3      # A second-pass word covering this share of it (or 80 ms) is a real word: it stays.
# How whisper writes a hum or a held vowel when it writes one: "aaa", "umm", "hmm", "uhh", "آآ", "ہمم".
# Never a real word: "a" and "ہم" (we) are words, so a hum has its letter held (two or more) or its "h" / "m".
HUM = re.compile(r"^(?:a{2,}h*|a+h+|u+[hm]+|e+r+m*|e+m+|h+m+|m{2,}h*|o+h+|[اآ]{2,}|ہ+م{2,}|م{2,})$")


TAIL_MAX_WORDS = 8          # A take's last words said again at the start of the next: at most this many.
TAKE_WORD_REACH_MS = 150    # A word this near a take (whisper's times are a little early or late) is in it.


def take_words(takes, words) -> list[tuple[int, int, list[tuple[int, int, str]]]]:
    """[(start, end, [(word start, word end, normalized word)])] of each take: the second-pass ``words`` whose
    middle is inside it or within TAKE_WORD_REACH_MS of it, the nearest take for each (sound tags such as "*cough*"
    are no words). IMG_7232 at 51.4 s: whisper put "جس" 20 ms before the take's sound."""
    found = [(int(low), int(high), []) for low, high in takes]
    for start, end, text in words:
        word = normalize(text)
        if not word or _sound_tag(text) or not found:
            continue
        middle = (int(start) + int(end)) // 2
        distance, index = min((max(low - middle, middle - high + 1, 0), index)
                              for index, (low, high, _words) in enumerate(found))
        if distance <= TAKE_WORD_REACH_MS:
            found[index][2].append((int(start), int(end), word))
    return found


def _alike(first, second) -> float:
    return difflib.SequenceMatcher(None, first, second).ratio() if first and second else 0.0


def _earlier_take(first, second) -> int:
    """How many words of ``second`` (words) say ``first`` again - its first word the same (or the words very alike)
    and RETAKE_RATIO alike, one word more or fewer allowed; 0 when ``first`` is no earlier saying of its start."""
    if len(first) < RETAKE_MIN_WORDS or len(second) < len(first) - 1 or _negated(first) != _negated(
            second[:len(first) + 1]):
        return 0
    size, best = max(((size, _alike(first, second[:size]))
                      for size in range(max(1, len(first) - 1), min(len(second), len(first) + 1) + 1)),
                     key=lambda item: item[1], default=(0, 0.0))
    return size if best >= RETAKE_RATIO and (first[0] == second[0] or best >= 0.85) else 0


def _said_again_tail(first, second) -> int:
    """The most last words of ``first`` (2 to TAIL_MAX_WORDS, fewer than all) that ``second`` starts with: a
    restart in the middle of a sentence ("... then this situation | this situation is alarming")."""
    for size in range(min(TAIL_MAX_WORDS, len(first) - 1, len(second)), RETAKE_MIN_WORDS - 1, -1):
        if first[-size:] == second[:size] and len(" ".join(second[:size])) >= 6:
            return size
    return 0


def _alike_run(takes, index: int, words) -> int:
    """How many takes in a row, the take at ``index`` among them, say ``words`` alike (SAME_TAKE_RATIO, one word
    more or fewer): the whole run, before and after it - not only its neighbours."""
    count = 1
    for step in (-1, 1):
        at = index + step
        while 0 <= at < len(takes):
            other = [word for _s, _e, word in takes[at][2]]
            if _alike(other, words) < SAME_TAKE_RATIO or abs(len(other) - len(words)) > 1:
                break
            count, at = count + 1, at + step
    return count


def retake_candidates(takes) -> list[tuple]:
    """(start, end, "retake", words, again_start, again_end) for every saying the next take says again (take_words'
    list): [start, end) is the earlier saying - a whole take, or the last words of one (a restart in the middle of a
    sentence) - and [again_start, again_end) the same words at the start of the next take. The earlier saying goes,
    the last complete take stays. Three or more takes alike and of one length are meant (a dhikr): none goes."""
    found = []
    for index in range(len(takes) - 1):
        start, end, timed = takes[index]
        later = takes[index + 1]
        words, next_words = [word for _s, _e, word in timed], [word for _s, _e, word in later[2]]
        if later[0] - end > RETAKE_REACH_MS or not words or not next_words:
            continue
        size = _earlier_take(words, next_words)
        if size:
            if _alike_run(takes, index, words) >= 3:
                continue  # A dhikr, a refrain: said again on purpose.
            found.append((start, end, "retake", " ".join(words), later[2][0][0], later[2][size - 1][1]))
            continue
        tail = _said_again_tail(words, next_words)
        if tail:
            found.append((timed[-tail][0], end, "retake", " ".join(words[-tail:]), later[2][0][0],
                          later[2][tail - 1][1]))
    return found


def _sound_tag(text: str) -> bool:
    """Whisper's tag for a sound, not a word: "*cough*", "[laughs]", "(music)", "♪"."""
    plain = str(text).strip()
    return not plain or plain[0] in "*[(♪♫♬♩" or not normalize(plain)


def _covers(word, start: int, end: int) -> int:
    return max(0, min(int(word[1]), end) - max(int(word[0]), start))


def sound_fillers(sounds, words, second_words, fillers=None) -> list[tuple[int, int, str, str]]:
    """(start, end, "filler", "") for the voiced stretches and noise bursts ``sounds`` [(start, end)] that are fillers
    or coughs: FILLER_SOUND_MIN_MS to FILLER_SOUND_MAX_MS long, between two words of the transcript ``words`` (none
    of them inside), and no real word of the second pass ``second_words`` there - a word the second pass hears
    (SECOND_WORD_SHARE of the stretch, or 80 ms) is a word whisper dropped: it stays. ``second_words`` None (no
    second pass): nothing is proved, nothing is offered."""
    if second_words is None:
        return []
    fillers = filler_words() if fillers is None else fillers
    spoken = sorted((int(start), int(end)) for start, end, *_rest in words)
    second = [(int(start), int(end), normalize(text)) for start, end, text in second_words if not _sound_tag(text)]
    found = []
    for start, end in sorted((int(low), int(high)) for low, high in sounds):
        if not FILLER_SOUND_MIN_MS <= end - start <= FILLER_SOUND_MAX_MS:
            continue
        if any(low < end and start < high for low, high in spoken):
            continue
        before = [high for low, high in spoken if high <= start]
        after = [low for low, high in spoken if low >= end]
        if not before or not after or start - before[-1] > FILLER_NEAR_WORD_MS or after[0] - end > FILLER_NEAR_WORD_MS:
            continue
        heard = [word for word in second if word[2] and word[2] not in fillers and not HUM.match(word[2])
                 and _covers(word, start, end) >= min(80, SECOND_WORD_SHARE * (end - start))]
        if heard:
            continue  # A real word whisper dropped the first time: it stays.
        found.append((start, end, "filler", ""))
    return found


def voiced_without_words(voice, words, *, margin_ms: int = VOICED_WORD_MARGIN_MS) -> list[tuple[int, int]]:
    """[(start, end)] of the parts of ``voice`` (stretches of voice or sound) where ``words`` has no word (each
    widened by ``margin_ms``: word timings can be a little early or late)."""
    spoken = sorted((max(0, int(start) - margin_ms), int(end) + margin_ms) for start, end, *_rest in words)
    found = []
    for run_start, run_end in voice:
        pieces = [(int(run_start), int(run_end))]
        for word_start, word_end in spoken:
            pieces = [part for first, last in pieces
                      for part in ((first, min(last, word_start)), (max(first, word_end), last)) if part[1] > part[0]]
        found += pieces
    return found


def retime_words(words, second_words) -> list[list]:
    """The transcript's words [start, end, word] re-timed by the second pass (each take heard on its own, so its
    times sit on the takes' own sound): a word both passes heard takes the second pass's times; a run of words only
    the transcript has keeps its times, held between its neighbours; a run only the second pass heard - a saying
    whisper dropped the first time (a retake, a repeat) - is put in. IMG_7232, 18 Nov 2026: the first pass had put
    "ہمیں" over a cough and dropped "تو یہ سچویشن" said again. Unchanged without second-pass words."""
    main = [[int(start), int(end), str(text)] for start, end, text in words]
    second = [[int(start), int(end), str(text)] for start, end, text in second_words or ()]
    if not main or not second:
        return main
    first = [normalize(text) for _start, _end, text in main]
    other = [normalize(text) for _start, _end, text in second]
    out: list[list] = []
    for tag, low, high, other_low, other_high in difflib.SequenceMatcher(None, first, other,
                                                                         autojunk=False).get_opcodes():
        if tag == "equal":
            out += [[second[other_low + offset][0], second[other_low + offset][1], main[low + offset][2]]
                    for offset in range(high - low)]
        elif tag == "replace" and high - low == other_high - other_low:
            out += [[second[other_low + offset][0], second[other_low + offset][1], main[low + offset][2]]
                    for offset in range(high - low)]
        elif tag == "replace":  # Heard differently: the transcript's words over the second pass's time, by letters.
            begin, finish = second[other_low][0], second[other_high - 1][1]
            letters = sum(max(1, len(item[2])) for item in main[low:high])
            at = float(begin)
            for item in main[low:high]:
                until = at + (finish - begin) * max(1, len(item[2])) / letters
                out.append([int(round(at)), int(round(until)), item[2]])
                at = until
        elif tag == "insert":  # Said again, dropped the first time; a sound tag or a hum is no word.
            out += [list(item) for item in second[other_low:other_high]
                    if not _sound_tag(item[2]) and not HUM.match(normalize(item[2]))]
        else:  # Only the transcript has them: its own times.
            out += [list(item) for item in main[low:high]]
    out.sort(key=lambda item: (item[0], item[1]))
    for index in range(1, len(out)):  # Never overlapping: a word starts where the one before ends at the latest.
        if out[index][0] < out[index - 1][1]:
            out[index][0] = min(out[index - 1][1], out[index][1] - 1)
    return [item for item in out if item[1] > item[0]]


# The second pass of each recording, kept for the edit (prepare_takes fills it; edit_compile reads it by the
# media's path). Tests patch it with mock.patch.dict.
TAKES: dict = {}


def known_takes(path):
    """The second pass (transcription.TakePass) made for this media in this session, or None."""
    return TAKES.get(str(path))


def prepare_takes(project, model, *, cancel_event=None, progress=None, language="auto", paths=None) -> dict:
    """The second, repeat-keeping pass (transcription.transcribe_takes) of every talk on the timeline - a source
    with sound and a transcript - (or of ``paths``) kept in TAKES for the edit. {path: TakePass}; a recording that
    cannot be heard is left out (the edit then cuts repeats from the transcript text only, as before)."""
    import logging
    import transcription
    paths = [str(path) for path in paths] if paths is not None else []
    for clip in project.clips if project is not None and not paths else ():
        if getattr(clip, "is_group", False):
            continue
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            continue
        if source.has_audio and source.transcript_words and source.path not in paths:
            paths.append(source.path)
    made = {}
    for number, path in enumerate(paths):
        if str(path) in TAKES:
            made[str(path)] = TAKES[str(path)]
            continue
        try:
            found = transcription.transcribe_takes(
                path, model, language=language, cancel_event=cancel_event,
                progress=(lambda value, number=number: progress((100 * number + value) // len(paths)))
                if progress else None)
        except engine.RenderCancelled:
            raise
        except (engine.MediaError, OSError, ValueError) as error:
            logging.getLogger("cutroom").info("The second word pass of %s was not made: %s", path, error)
            continue
        TAKES[str(path)] = made[str(path)] = found
    return made


def loudness_windows(path, in_ms: int, duration_ms: int, cancel_event=None, *,
                     window_ms: int = BURST_WINDOW_MS) -> list[float]:
    """RMS level (dBFS) per ``window_ms`` window of the source range, in order (transcription measures 10 ms
    windows for word edges and silence)."""
    ffmpeg, _ffprobe = engine.discover_tools()
    result = proc_guard.run(
        [ffmpeg, "-hide_banner", "-nostdin", "-ss", engine._seconds(in_ms), "-t", engine._seconds(duration_ms),
         "-i", str(path), "-map", "0:a:0", "-af",
         f"aformat=sample_rates=16000:channel_layouts=mono,asetnsamples=n={16000 * int(window_ms) // 1000}:p=0,"
         "astats=metadata=1:reset=1,ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-",
         "-f", "null", "-"], capture_output=True, text=True, timeout=1800, **engine._process_options())
    engine._check_cancel(cancel_event)
    if result.returncode != 0:
        raise engine.MediaError("Could not measure the sound for noise bursts.")
    levels = []
    for line in result.stdout.splitlines():
        if "RMS_level=" in line:
            value = line.split("=", 1)[1].strip()
            try:
                levels.append(float(value))
            except ValueError:
                levels.append(-99.0)
    return levels


def burst_level(levels, words, *, window_ms: int = BURST_WINDOW_MS) -> float:
    """The level (dBFS) above which a window with no word is a noise burst, judged against the speech: at most
    BURST_BELOW_SPEECH_DB under the middle level of the windows inside words, and at least BURST_ABOVE_FLOOR_DB
    above the background (the quietest tenth of the windows). BURST_LEVEL_DB when there are too few words."""
    inside = []
    for start, end, _text in words:
        first, last = max(0, int(start) // window_ms), min(len(levels), -(-int(end) // window_ms))
        inside += [level for level in levels[first:last] if level > -95.0]
    real = sorted(level for level in levels if level > -95.0)
    if len(inside) < 3 or not real:
        return BURST_LEVEL_DB
    inside.sort()
    speech = inside[len(inside) // 2]
    return max(speech - BURST_BELOW_SPEECH_DB, real[len(real) // 10] + BURST_ABOVE_FLOOR_DB)


def burst_candidates(levels, words, *, level_db=None) -> list[tuple[int, int, str, str]]:
    """(start_ms, end_ms, "noise", "") for loud moments (clip-local ms) outside any spoken word; "loud" is
    burst_level (relative to the speech) unless ``level_db`` is given."""
    if level_db is None:
        level_db = burst_level(levels, words)
    spoken = [(max(0, start - 100), end + 100) for start, end, _text in words]
    found = []
    current = None
    for index, level in enumerate(levels):
        start, end = index * BURST_WINDOW_MS, (index + 1) * BURST_WINDOW_MS
        loud = level > level_db and not any(a < end and start < b for a, b in spoken)
        if loud and current is None:
            current = [start, end]
        elif loud:
            current[1] = end
        elif current is not None:
            found.append(current)
            current = None
    if current is not None:
        found.append(current)
    return [(a, b, "noise", "") for a, b in found if BURST_MIN_MS <= b - a <= BURST_MAX_MS]


def voiced_candidates(speech_runs, words, *, min_ms: int = VOICED_MIN_MS,
                      max_ms: int = VOICED_MAX_MS) -> list[tuple[int, int, str, str]]:
    """(start_ms, end_ms, "voiced", "") for the parts of the speech map's voice (``speech_runs``, clip-local ms)
    where the transcript has no word (``words`` widened by VOICED_WORD_MARGIN_MS): the "um" / "aa" whisper never
    writes. Only ``min_ms`` to ``max_ms`` long; a longer one is speech whisper missed, not a filler."""
    spoken = sorted((max(0, int(start) - VOICED_WORD_MARGIN_MS), int(end) + VOICED_WORD_MARGIN_MS)
                    for start, end, _text in words)
    found = []
    for run_start, run_end in speech_runs:
        pieces = [(int(run_start), int(run_end))]
        for word_start, word_end in spoken:
            if word_start >= run_end:
                break
            if word_end <= run_start:
                continue
            pieces = [part for first, last in pieces
                      for part in ((first, min(last, word_start)), (max(first, word_end), last))
                      if part[1] > part[0]]
        found += [(first, last, "voiced", "") for first, last in pieces if min_ms <= last - first <= max_ms]
    return found


def outside_protected(candidates, protected_ranges, in_ms: int) -> list[tuple[int, int, str, str]]:
    """``candidates`` (clip-local source ms, 0 = the clip's In point ``in_ms``) without any that touches a
    protected source range (media ms): recitation and quotations are never offered for cutting."""
    ranges = [(int(start), int(end)) for start, end in (protected_ranges or ())]
    return [candidate for candidate in candidates
            if not any(candidate[0] + in_ms < end and candidate[1] + in_ms > start for start, end in ranges)]


def to_timeline(clip, candidates) -> list[tuple[int, int, str, str]]:
    """Clip-local source-time candidates -> timeline ranges inside the clip, padded inwards."""
    speed = getattr(clip, "speed", 1.0)
    ranges = []
    for start, end, kind, text in candidates:
        first = clip.start_ms + round((start + PAD_MS) / speed)
        last = clip.start_ms + round((end - PAD_MS) / speed)
        first, last = max(clip.start_ms, first), min(clip.end_ms, last)
        if last - first >= 60:
            ranges.append((first, last, kind, text))
    ranges.sort()
    return ranges


def clip_words(project, clip_id: str, model, *, language="auto", cancel_event=None, progress=None):
    """Word-level cues of the clip's source range (clip-local source ms)."""
    from transcription import transcribe
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if clip.is_group or not source.has_audio or source.media_type == "Graphic":
        raise ValueError("Select a talking clip with sound.")
    if getattr(clip, "speed", 1.0) != 1.0:
        raise ValueError("Clean up speech on clips at 100% speed.")
    words = transcribe(source.path, model, language=language, cancel_event=cancel_event, progress=progress,
                       max_len=1, in_ms=clip.in_ms, duration_ms=clip.duration_ms)
    return [(start, end, text) for start, end, text in words if normalize(text)]


def find_candidates(project, clip_id: str, model, *, language="auto", extra_fillers=(), cancel_event=None,
                    progress=None) -> list[tuple[int, int, str, str]]:
    """All cleanup candidates for the clip as timeline ranges, sorted; nothing is changed."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    words = clip_words(project, clip_id, model, language=language, cancel_event=cancel_event,
                       progress=(lambda value: progress(value * 80 // 100)) if progress else None)
    candidates = filler_candidates(words, filler_words(extra=extra_fillers)) + repeat_candidates(words)
    levels = loudness_windows(source.path, clip.in_ms, clip.duration_ms, cancel_event)
    voiced = []
    import speech_map
    found = speech_map.get_map(source.path, cancel_event)  # None when it cannot be made: no voiced fillers then.
    if found is not None and found.has_voice(clip.in_ms, clip.duration_ms):
        voiced = voiced_candidates(found.speech_runs(clip.in_ms, clip.duration_ms), words)
    # A sound the map calls a voice is a filler, not a noise burst.
    candidates += [burst for burst in burst_candidates(levels, words)
                   if not any(start < burst[1] and burst[0] < end for start, end, _kind, _text in voiced)]
    candidates += voiced
    candidates = outside_protected(candidates, getattr(source, "protected_ranges", None), clip.in_ms)
    if progress:
        progress(100)
    return to_timeline(clip, candidates)
