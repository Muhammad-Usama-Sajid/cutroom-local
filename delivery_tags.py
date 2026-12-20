"""Measured delivery tags for the transcript a plan reads (plan version 2, B5: section 6.4 row 1).

The packed transcript (auto_plan.packed_transcript) gives the model one line per stretch of speech. Each stretch
is measured on the recording's speech map (speech_map.py: one cached map per recording, never made twice) and may
carry a tag in braces:

    {energetic}   louder than the speaker's own speech level and / or faster than the talk's middle speech rate
    {subdued}     quieter and / or slower
    {long pause}  a stretch of its own: no voice for LONG_PAUSE_MS or more (the map's pauses, not the transcript's
                  gaps, so whisper's timing does not hide or invent one)

Loudness is the middle level of the stretch's speech frames against the recording's speech level (both measured,
never a fixed dB); the speech rate is words per second of voiced time against the middle rate of the talk's
stretches. One score decides: a point per LOUD_STEP_DB above (or below) the speaker's level plus a point per
RATE_STEP faster (or slower) than the middle rate; TAG_SCORE points or more in one direction tag the stretch. A
stretch with under MIN_SPEECH_MS of voice, or a recording without a map, gets no tag: nothing is guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import statistics

LONG_PAUSE_MS = 1200     # No voice for this long is a long pause (a pause worth cutting starts at 0.7 s).
MIN_SPEECH_MS = 1500     # A stretch needs this much voice to be measured.
LOUD_STEP_DB = 3.0       # One point of the score per 3 dB above the speaker's own speech level...
RATE_STEP = 0.25         # ... and one per 25 % faster than the talk's middle speech rate.
TAG_SCORE = 1.0
MIN_RATED = 3            # Stretches needed to know the talk's middle speech rate.
ENERGETIC, SUBDUED, LONG_PAUSE = "energetic", "subdued", "long pause"


@dataclass
class Stretch:
    """One line of the packed transcript: its timeline start and end (ms), its words, the recording it plays and
    the recording's range (ms), and its measured tags."""
    at: float
    until: float
    text: str
    source_id: str = ""
    source_start: float = 0.0
    source_end: float = 0.0
    tags: list = field(default_factory=list)


def measure(speech_map, start: float, end: float) -> tuple[int, float | None]:
    """(ms of voice, the middle level in dBFS of the voiced frames, None without any) in a recording range."""
    from speech_map import SPEECH
    frame = speech_map.frame_ms
    first = max(0, int(start) // frame)
    last = max(first, min(len(speech_map.classes), -(-int(end) // frame)))
    voiced = speech_map.classes[first:last] == SPEECH
    count = int(voiced.sum())
    if not count:
        return 0, None
    import numpy
    return count * frame, float(numpy.median(speech_map.levels[first:last][voiced]))


def score(level_db: float, speech_level_db: float, rate: float | None, middle_rate: float | None) -> float:
    """The delivery score: + for louder / faster than the speaker's usual, - for quieter / slower."""
    value = (level_db - speech_level_db) / LOUD_STEP_DB
    if rate is not None and middle_rate:
        value += (rate / middle_rate - 1.0) / RATE_STEP
    return value


def tag_stretches(stretches: list[Stretch], speech_map) -> None:
    """Tag the stretches of ONE recording energetic or subdued (their ``tags`` change in place), measured against
    that recording's speech level and the stretches' middle speech rate."""
    if speech_map is None or getattr(speech_map, "speech_level_db", None) is None:
        return
    measured = []
    for stretch in stretches:
        voiced, level = measure(speech_map, stretch.source_start, stretch.source_end)
        words = len(stretch.text.split())
        if voiced < MIN_SPEECH_MS or level is None:
            continue
        measured.append((stretch, level, words / (voiced / 1000)))
    if not measured:
        return
    rates = [rate for _stretch, _level, rate in measured]
    middle = statistics.median(rates) if len(rates) >= MIN_RATED else None
    for stretch, level, rate in measured:
        value = score(level, speech_map.speech_level_db, rate if middle else None, middle)
        if value >= TAG_SCORE and level > speech_map.speech_level_db - 1.0:
            stretch.tags.append(ENERGETIC)
        elif value <= -TAG_SCORE and level < speech_map.speech_level_db + 1.0:
            stretch.tags.append(SUBDUED)


def long_pauses(speech_map, clip, *, minimum_ms: int = LONG_PAUSE_MS) -> list[Stretch]:
    """The long pauses inside a clip as stretches on the timeline (speech_map.pause_spans: no voice for at least
    ``minimum_ms``; where the map hears no voice in the clip at all, its quiet stretches)."""
    if speech_map is None:
        return []
    from speech_map import pause_spans
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    try:
        spans, method = pause_spans(speech_map, clip.in_ms, round(clip.duration_ms * speed), minimum_ms)
    except Exception:  # noqa: BLE001 - a map that cannot be read gives no pauses
        return []
    if not method:
        return []
    result = []
    for start, end, _why in spans:
        stretch = Stretch(clip.start_ms + start / speed, clip.start_ms + end / speed, "", clip.source_id,
                          clip.in_ms + start, clip.in_ms + end, [LONG_PAUSE])
        result.append(stretch)
    return result


__all__ = ["ENERGETIC", "LONG_PAUSE", "LONG_PAUSE_MS", "SUBDUED", "Stretch", "long_pauses", "measure", "score",
           "tag_stretches"]
