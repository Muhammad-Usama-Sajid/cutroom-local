"""Style DNA: a learned style's editing settings, editable (the discussion's Style DNA panel; plan version 2, A6;
11 November 2026 research R6 item 11).

A style profile (style_profiles.py) MEASURES a style: cuts per minute, shot lengths, tool usage. Style DNA turns
it into TARGETS the owner can see and change, and that Auto Edit follows:

    pace (0-100)          the typical shot: 0 is about 12 s, 62 about 2.4 s, 100 about 0.9 s
    pauses_ms             pauses longer than this are proposed for removal (350-1500 ms)
    fillers               keep / review / remove
    caption_preset        a saved caption template's name ("" = Brand Kit / default look)
    words_per_line        1-8
    caption_position      lower / middle / upper
    zoom_percent          punch-in amount, 0-30 %
    zooms_per_minute      0-12
    zoom_on               emphasis / sentence
    broll_share           share of the running time covered by B-roll, 0-50 %
    music_level           0-100, mapped to -40 ... -12 dB under speech
    ducking               on / off
    transitions           cut / soft / punchy
    hook                  a hook in the first seconds (Shorts)

Never: B-roll, zooms or music over Quran recitation or a dua - that rule is not a setting (rules_engine and the
protected ranges keep it). The DNA is data only, validated like any other data, and stored with a style version
(StyleProfileStore: saving DNA makes a NEW version, so a style is never changed silently - owner's decision P10).

Written comments win (owner's decision P08): the owner's notes for a style are given to Auto Edit BEFORE the measured
targets, and comment_overrides() finds, on this PC, which targets a note speaks about (pace, pauses, captions,
zooms, B-roll, music, transitions, hook), so the Style DNA editor can mark them "your notes decide". An AI can also
turn the notes into settings (instructions_request / apply_instructions): only the notes leave the PC, never a
measurement, and the request follows the video's Local / Paid / Mixed mode (Q18).
"""

from __future__ import annotations

import math
import re

FIELDS = {  # name: (kind, default, low or choices, high)
    "pace": ("int", 40, 0, 100),
    "pauses_ms": ("int", 700, 350, 1500),
    "fillers": ("choice", "review", ("keep", "review", "remove"), None),
    "caption_preset": ("text", "", None, None),
    "words_per_line": ("int", 4, 1, 8),
    "caption_position": ("choice", "lower", ("lower", "middle", "upper"), None),
    "zoom_percent": ("int", 8, 0, 30),
    "zooms_per_minute": ("int", 2, 0, 12),
    "zoom_on": ("choice", "emphasis", ("emphasis", "sentence"), None),
    "broll_share": ("int", 0, 0, 50),
    "music_level": ("int", 25, 0, 100),
    "ducking": ("bool", True, None, None),
    "transitions": ("choice", "cut", ("cut", "soft", "punchy"), None),
    "hook": ("bool", False, None, None),
}
LABELS = {
    "pace": "Pace", "pauses_ms": "Remove pauses over", "fillers": "Fillers and retakes",
    "caption_preset": "Caption look", "words_per_line": "Words per caption line", "caption_position": "Captions at",
    "zoom_percent": "Zoom amount", "zooms_per_minute": "Zooms per minute", "zoom_on": "Zoom on",
    "broll_share": "B-roll share", "music_level": "Music level", "ducking": "Duck the music",
    "transitions": "Transitions", "hook": "Shorts open with a hook",
}
SLOW_SHOT_MS, FAST_SHOT_MS = 12_000.0, 900.0
MUSIC_DB = (-40.0, -12.0)


def defaults() -> dict:
    return {name: spec[1] for name, spec in FIELDS.items()}


def validate(dna) -> dict:
    """A clean Style DNA: every field present and in range. Unknown fields are refused, missing ones take their
    default (older versions open). Raises ValueError in plain words."""
    if not isinstance(dna, dict):
        raise ValueError("Style DNA must be a set of named settings.")
    unknown = sorted(set(dna) - set(FIELDS))
    if unknown:
        raise ValueError(f"Style DNA does not know these settings: {', '.join(unknown)}.")
    clean = defaults()
    for name, value in dna.items():
        kind, _default, low, high = FIELDS[name]
        label = LABELS[name]
        if kind == "int":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{label} must be a number.")
            if not low <= value <= high:
                raise ValueError(f"{label} must be between {low} and {high}.")
            clean[name] = int(round(value))
        elif kind == "choice":
            if value not in low:
                raise ValueError(f"{label} must be one of: {', '.join(low)}.")
            clean[name] = value
        elif kind == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{label} must be on or off.")
            clean[name] = value
        else:
            if not isinstance(value, str) or len(value) > 80:
                raise ValueError(f"{label} must be a name of at most 80 characters.")
            clean[name] = value.strip()
    return clean


def target_shot_ms(pace: int) -> int:
    """The typical shot length a pace asks for: 12 s at 0, about 2.4 s at 62, 0.9 s at 100 (geometric)."""
    return round(SLOW_SHOT_MS * (FAST_SHOT_MS / SLOW_SHOT_MS) ** (pace / 100))


def pace_for_shot(median_ms: float) -> int:
    """The pace whose typical shot is ``median_ms`` (the inverse of target_shot_ms), clamped to 0-100."""
    if not median_ms or median_ms <= 0:
        return FIELDS["pace"][1]
    value = 100 * math.log(median_ms / SLOW_SHOT_MS) / math.log(FAST_SHOT_MS / SLOW_SHOT_MS)
    return int(round(min(100.0, max(0.0, value))))


def music_db(level: int) -> float:
    """Music level 0-100 as dB under speech: 0 is -40 dB, 100 is -12 dB (25 is -33 dB)."""
    low, high = MUSIC_DB
    return round(low + (high - low) * level / 100, 1)


def derive(profile: dict) -> dict:
    """Style DNA from a measured profile: the pace from the median shot; the rest keeps its default until the
    profile measures it (later metrics fill more). The owner edits the result before saving it."""
    dna = defaults()
    shots = (profile or {}).get("shots") or {}
    median = shots.get("median_ms")
    if median:
        dna["pace"] = pace_for_shot(float(median))
    usage = (profile or {}).get("usage") or {}
    if isinstance(usage.get("ducking_tracks"), (int, float)):
        dna["ducking"] = usage["ducking_tracks"] > 0
    if isinstance(usage.get("transitions_per_cut"), (int, float)):
        dna["transitions"] = "soft" if usage["transitions_per_cut"] >= 0.3 else "cut"
    return validate(dna)


def describe(dna: dict) -> str:
    """The DNA in plain words for the planner's prompt and the panel's summary."""
    dna = validate(dna)
    seconds = target_shot_ms(dna["pace"]) / 1000
    lines = [
        f"Pace {dna['pace']}: a typical shot lasts about {seconds:.1f} s (about {60 / seconds:.0f} cuts a minute).",
        f"Remove pauses longer than {dna['pauses_ms']} ms.",
        f"Fillers and retakes: {dna['fillers']}.",
        f"Captions: {dna['words_per_line']} words a line, at the {dna['caption_position']} of the frame"
        + (f", look '{dna['caption_preset']}'." if dna["caption_preset"] else "."),
        (f"Zoom in by {dna['zoom_percent']} % about {dna['zooms_per_minute']} times a minute, on "
         f"{'emphasis' if dna['zoom_on'] == 'emphasis' else 'sentence starts'}." if dna["zoom_percent"]
         and dna["zooms_per_minute"] else "No punch-in zooms."),
        (f"B-roll over about {dna['broll_share']} % of the running time." if dna["broll_share"] else "No B-roll."),
        f"Music at {music_db(dna['music_level']):g} dB under speech"
        + (", lowered under speech (ducking)." if dna["ducking"] else ", not ducked."),
        f"Transitions: {dna['transitions']}.",
        "Shorts start with a hook." if dna["hook"] else "No special hook for Shorts.",
        "Never: B-roll, zooms or music over Quran recitation or a dua.",
    ]
    return "\n".join(lines)


# ----------------------------------------------------------------------------- written comments win (P08)
_ZOOM = r"\b(zoom\w*|punch[\s-]?ins?)\b"
_MUSIC = r"\b(music|nasheeds?|background\s+(sound|track)|soundtrack)\b"
OVERRIDE_WORDS = {  # field: the words of a note that speak about it (case is ignored)
    "pace": r"\b(pace|pacing|fast(er)?|quick(er)?\s+cuts?|slow(er)?|calm(er)?|rhythm|cut\s+(every|each|on)|"
            r"jump[\s-]*cuts?|shots?\s+(of|last|lasting|longer|shorter)|let\s+(the\s+)?shots?\s+breathe|"
            r"cuts?\s+(per|a)\s+minute)\b",
    "pauses_ms": r"\b(pauses?|silences?|silent\s+parts?|gaps?|dead\s+air)\b",
    "fillers": r"\b(fillers?|filler\s+words?|u+m+|u+h+|retakes?|stumbles?|false\s+starts?)\b",
    "caption_preset": r"\b(fonts?|typeface)\b|\b(captions?|subtitles?)\b[^.\n]*\b(colou?rs?|yellow|white|black|red|"
                      r"green|blue|bold|outline|box|look|style)\b",
    "words_per_line": r"\bwords?\s+(a|per|each|in\s+a)\s+line\b|\bone\s+word\s+at\s+a\s+time\b|"
                      r"\b(one|two|three|\d)\s+lines?\b",
    "caption_position": r"\b(captions?|subtitles?)\b[^.\n]*\b(top|bottom|middle|centre|center|upper|lower)\b|"
                        r"\b(top|bottom|middle|centre|center|upper|lower)\b[^.\n]*\b(captions?|subtitles?)\b",
    "zoom_percent": _ZOOM,
    "zooms_per_minute": _ZOOM,
    "zoom_on": _ZOOM,
    "broll_share": r"\bb[\s-]?roll\b|\bstock\s+(footage|video|clips?)\b|\bcutaways?\b|\boverlay\s+footage\b",
    "music_level": _MUSIC,
    "ducking": _MUSIC + r"|\bduck(ing|ed)?\b",
    "transitions": r"\b(transitions?|dissolves?|fades?|cross[\s-]?fades?|whips?|wipes?|straight\s+cuts?)\b",
    "hook": r"\bhook\b|\bfirst\s+(\d+|two|three|five|few)\s+seconds?\b|\bopen(s|ing)?\s+with\b",
}
_SENTENCE = re.compile(r"[^.!?\n۔]+[.!?۔]?")


def comment_overrides(notes: str) -> dict[str, str]:
    """{field: the note's sentence that speaks about it}: the targets the owner's written notes decide (they win
    over what the videos show - P08). Found on this PC by plain word rules (OVERRIDE_WORDS); a note about
    something else marks nothing."""
    found: dict[str, str] = {}
    for match in _SENTENCE.finditer(notes or ""):
        sentence = match.group(0).strip()
        if not sentence:
            continue
        for field, pattern in OVERRIDE_WORDS.items():
            if field not in found and re.search(pattern, sentence, re.IGNORECASE):
                found[field] = sentence[:200]
    return {field: found[field] for field in FIELDS if field in found}


def instructions_request(notes: str) -> tuple[str, str, dict]:
    """(system, prompt, schema) asking an AI which settings the owner's written instructions set. Only the notes
    and the settings' names and ranges are sent - never a measurement of the reference videos (Q18)."""
    properties, lines = {}, []
    for name, (kind, _default, low, high) in FIELDS.items():
        if kind == "int":
            properties[name] = {"type": "integer", "minimum": low, "maximum": high}
            lines.append(f"- {name} ({LABELS[name]}): a whole number {low}-{high}")
        elif kind == "choice":
            properties[name] = {"type": "string", "enum": list(low)}
            lines.append(f"- {name} ({LABELS[name]}): one of {', '.join(low)}")
        elif kind == "bool":
            properties[name] = {"type": "boolean"}
            lines.append(f"- {name} ({LABELS[name]}): true or false")
        else:
            properties[name] = {"type": "string", "maxLength": 80}
            lines.append(f"- {name} ({LABELS[name]}): the name of a saved caption look")
    schema = {"type": "object", "properties": {
        "settings": {"type": "object", "properties": properties, "additionalProperties": False},
        "why": {"type": "object", "additionalProperties": {"type": "string"}}},
        "required": ["settings"], "additionalProperties": False}
    system = ("You turn a video editor's written instructions for an editing style into settings. Set ONLY the "
              "settings the instructions clearly speak about; leave every other setting out. Pace: 0 means shots of "
              "about 12 s, 62 about 2.4 s, 100 about 0.9 s. Music level: 0 is -40 dB and 100 is -12 dB under "
              "speech. In 'why', give for each setting you set the words of the instructions it comes from.")
    prompt = "Settings:\n" + "\n".join(lines) + "\n\nThe editor's instructions:\n" + (notes or "").strip()[:8000]
    return system, prompt, schema


def apply_instructions(dna: dict, answer) -> tuple[dict, dict[str, str]]:
    """(the DNA with the settings the AI read from the notes, {field: why}). Each value is checked like any other
    (a value out of range or an unknown setting is left out, not guessed)."""
    clean = validate(dna)
    settings = answer.get("settings") if isinstance(answer, dict) else None
    why = answer.get("why") if isinstance(answer, dict) and isinstance(answer.get("why"), dict) else {}
    changed: dict[str, str] = {}
    for name, value in (settings or {}).items():
        if name not in FIELDS:
            continue
        try:
            clean[name] = validate({name: value})[name]
        except ValueError:
            continue
        changed[name] = str(why.get(name) or "Your written instructions.")[:200]
    return clean, changed
