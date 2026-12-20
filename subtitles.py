"""SRT, WebVTT and ASS/SSA sidecar captions derived from, or imported to, project markers.

Cues are plain stdlib parsing; each imported file becomes a set of timeline
markers through one transactional edit in ``project.Editor``.
"""

from __future__ import annotations

from collections.abc import Iterable
import html
import math
import re
import unicodedata

from project import Project

MILLISECONDS = re.compile(r"^(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})[.,](\d{1,3})$")
TIME_TEXT = r"(?:\d{1,2}:)?\d{1,2}:\d{1,2}[.,]\d{1,3}"
WEBVTT_HEADER = "WEBVTT"
MAX_CUES = 5000
MAX_CUE_TEXT = 2000


def _timestamp(milliseconds: int, separator: str) -> str:
    if type(milliseconds) is not int or milliseconds < 0:
        raise ValueError("Caption times must be non-negative milliseconds.")
    if milliseconds > 35_999_999 + 99 * 60_000:  # > 99:59:59.999 is unreadable.
        raise ValueError("Caption times must stay below 100 hours.")
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return (
        f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{millis:03d}"
    )


def _parse_timestamp(text: str) -> int:
    match = MILLISECONDS.fullmatch(text.strip())
    if not match:
        raise ValueError(
            f"'{text.strip()}' is not an HH:MM:SS.mmm caption timestamp."
        )
    hours, minutes, seconds, millis = match.groups()
    hours = int(hours) if hours else 0
    minutes, seconds = int(minutes), int(seconds)
    if minutes > 59 or seconds > 59:
        raise ValueError(f"Caption timestamp '{text.strip()}' has minutes or seconds above 59.")
    return (hours * 60 + minutes) * 60 * 1000 + seconds * 1000 + int(millis) * 10 ** (
        3 - len(match.group(4))
    )


FORMATS = ("srt", "vtt", "ass")
VOICE_TAG = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]+)>")
VTT_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
SPEAKER_PREFIX = re.compile(r"^\s*(?:-\s*)?(?:\[([^\]]{1,40})\]|([^\W\d_][\w .'-]{0,38}?))\s*:\s+(.+)$", re.UNICODE)


VTT_BLOCK = re.compile(r"^(?:NOTE|STYLE|REGION)(?:[ \t].*)?$")  # WebVTT blocks that are not cues.


def vtt_plain(text: str) -> str:
    """WebVTT cue text without styling tags; a voice span <v Name> becomes 'Name: '. Character references
    (&amp; &lt; &gt; &nbsp; &lrm; ...) become their characters, once; invisible direction marks are dropped."""
    voice = VOICE_TAG.search(text)
    plain = html.unescape(VTT_TAG.sub("", VOICE_TAG.sub("", text))).replace("‎", "").replace("‏", "")
    plain = " ".join(plain.split())
    return f"{voice.group(1).strip()}: {plain}" if voice and plain else plain


def speaker_of(text: str) -> tuple[str, str]:
    """('Speaker', 'words') for 'Speaker: words' or '[Speaker]: words'; ('', text) otherwise.
    Timestamps such as '10:30' are not speakers (a name must start with a letter)."""
    match = SPEAKER_PREFIX.match(text)
    if not match:
        return "", text
    return (match.group(1) or match.group(2)).strip(), match.group(3).strip()


def with_speaker(name: str, text: str) -> str:
    """'Name: words', written so speaker_of reads the name back ('[Name]: words' for a name it would not read
    plainly, such as one starting with a digit); the words alone when there is no name."""
    name = " ".join(str(name).split())
    if not name:
        return text
    plain = f"{name}: {text}"
    if speaker_of(plain)[0] == name:
        return plain
    if len(name) <= 40 and "]" not in name:
        return f"[{name}]: {text}"
    return plain


def speakers(cues) -> list[str]:
    """Distinct speaker names in cue order."""
    seen = []
    for _start, _end, text in cues:
        name = speaker_of(text)[0]
        if name and name not in seen:
            seen.append(name)
    return seen
ASS_TIME = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})[.](\d{2})$")
ASS_OVERRIDE = re.compile(r"(?<!\\)\{[^}]*\}")


def sidecar_format(text: str) -> str:
    """Detect 'srt', 'vtt' or 'ass' from file content."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("The sidecar file is empty.")
    body = text.lstrip("﻿ \t\r\n")
    if body.upper().startswith(WEBVTT_HEADER):
        return "vtt"
    if re.search(r"^\s*\[(script info|events)\]\s*$", body, re.IGNORECASE | re.MULTILINE):
        return "ass"
    return "srt"


def _ass_time(milliseconds: int) -> str:
    _timestamp(milliseconds, ".")  # Same range validation as SRT/VTT.
    centiseconds = (milliseconds + 5) // 10
    hours, rest = divmod(centiseconds, 360_000)
    minutes, rest = divmod(rest, 6000)
    seconds, hundredths = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{hundredths:02d}"


def _parse_ass_time(text: str) -> int:
    match = ASS_TIME.fullmatch(text.strip())
    if not match:
        raise ValueError(f"'{text.strip()}' is not an H:MM:SS.cc ASS timestamp.")
    hours, minutes, seconds, hundredths = (int(value) for value in match.groups())
    if minutes > 59 or seconds > 59:
        raise ValueError(f"ASS timestamp '{text.strip()}' has minutes or seconds above 59.")
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + hundredths * 10


def _ass_text(text: str) -> str:
    r"""Caption text as an ASS event: braces escaped, line breaks as \N."""
    lines = [line.strip() for line in text.replace("\r", "").split("\n") if line.strip()]
    return r"\N".join(line.replace("{", r"\{").replace("}", r"\}") for line in lines)


def cues_to_ass(cues, width: int = 1920, height: int = 1080) -> str:
    """A minimal v4+ script: one bottom-centred Default style sized to the sequence."""
    size, outline, margin = max(8, round(height * 0.055)), max(1, round(height / 360)), max(4, round(height * 0.05))
    lines = ["[Script Info]", "; Written by Cutroom Local", "ScriptType: v4.00+", f"PlayResX: {width}",
             f"PlayResY: {height}", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
             "[V4+ Styles]",
             "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
             "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
             "Alignment, MarginL, MarginR, MarginV, Encoding",
             f"Style: Default,Arial,{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,"
             f"{outline},0,2,{margin},{margin},{margin},1", "",
             "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    for start, end, text in cues:
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{_ass_text(text[:MAX_CUE_TEXT])}")
    return "\n".join(lines) + "\n"


def parse_ass(text: str) -> list[tuple[int, int, str]]:
    r"""Dialogue events of an ASS/SSA script. Style/override tags are dropped;
    \N and \n line breaks are joined like SRT lines; \h is a space."""
    section, columns, cues = "", None, []
    for raw in text.lstrip("﻿").splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().casefold()
            continue
        if section != "events" or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        if key.casefold() == "format":
            columns = [name.strip().casefold() for name in value.split(",")]
            if not {"start", "end", "text"} <= set(columns) or columns[-1] != "text":
                raise ValueError("The ASS [Events] Format line must list Start, End and Text (last).")
            continue
        if key.casefold() != "dialogue":
            continue  # Comment:, Picture:, Sound:, Movie:, Command: carry no caption.
        if columns is None:
            raise ValueError("The ASS file has Dialogue lines before its [Events] Format line.")
        fields = value.split(",", len(columns) - 1)
        if len(fields) != len(columns):
            raise ValueError(f"An ASS Dialogue line has too few fields: {line[:60]}")
        record = dict(zip(columns, fields))
        start_ms, end_ms = _parse_ass_time(record["start"]), _parse_ass_time(record["end"])
        if end_ms < start_ms:
            raise ValueError(f"Cue at {record['start'].strip()} ends before it starts.")
        if re.search(r"(?<!\\)\{[^}]*\\p[1-9]", record["text"]):
            continue  # Vector drawing (\p1..), not readable caption text.
        body = ASS_OVERRIDE.sub("", record["text"])
        body = re.sub(r"\\[Nn]", "\n", body).replace(r"\h", " ").replace(r"\{", "{").replace(r"\}", "}")
        cue_text = " ".join(part.strip() for part in body.split("\n") if part.strip())
        if not cue_text:
            continue  # Drawing/effect-only events have no readable caption.
        if record.get("name", "").strip() and not speaker_of(cue_text)[0]:
            cue_text = f"{record['name'].strip()}: {cue_text}"  # ASS speaker (Name/Actor field)
        if len(cue_text) > MAX_CUE_TEXT:
            raise ValueError("A caption cue is longer than the supported length.")
        cues.append((start_ms, end_ms, cue_text))
        if len(cues) > MAX_CUES:
            raise ValueError("The sidecar has more cues than the supported limit.")
    if not cues:
        raise ValueError("No valid caption cues were found in this ASS file.")
    return sorted(cues, key=lambda cue: (cue[0], cue[1]))


def markers_to_sidecar(project: Project, fmt: str = "srt") -> str:
    """Turn timeline markers into cue text; earlier markers open each cue."""
    if fmt not in FORMATS:
        raise ValueError("Choose the 'srt', 'vtt' or 'ass' sidecar format.")
    duration = project.duration_ms
    cues = []
    ordered = sorted(project.markers, key=lambda m: m.position_ms)
    for index, marker in enumerate(ordered):
        end = ordered[index + 1].position_ms if index + 1 < len(ordered) else duration
        if end <= marker.position_ms:
            end = marker.position_ms + 1000
        name = marker.name.replace("\n", " ").replace("\r", " ").strip() or "Caption"
        cues.append((marker.position_ms, end, name))
    if not cues:
        raise ValueError("This project has no markers to export as captions.")
    return cues_to_sidecar(cues, fmt, width=project.width, height=project.height)


def caption_track_cues(project: Project) -> list[tuple[int, int, str]]:
    """Cues from editable text clips on caption tracks (named "Captions...").

    Multi-line text keeps its line breaks; blank lines (which would end a cue)
    are removed. Ordered by start time.
    """
    tracks = {t.id for t in project.tracks if t.kind == "Video" and t.name.casefold().startswith("caption")}
    cues = []
    for clip in project.clips:
        if clip.track_id not in tracks:
            continue
        source = project.source(clip.source_id)
        if source.graphic is None or source.graphic.kind != "text":
            continue
        lines = [line.strip() for line in source.graphic.text.replace(chr(13), "").split(chr(10)) if line.strip()]
        if lines:
            cues.append((clip.start_ms, clip.end_ms, chr(10).join(lines)))
    return sorted(cues)


def caption_cues_by_track(project: Project) -> dict[str, list[tuple[int, int, str]]]:
    """caption_track_cues for each caption track on its own, by track name ("Captions", "Captions (English)"...):
    a translated track (caption_translate.py) is a sidecar of its own language, never mixed with the original."""
    result: dict[str, list[tuple[int, int, str]]] = {}
    for track in project.tracks:
        if track.kind != "Video" or not track.name.casefold().startswith("caption"):
            continue
        cues = []
        for clip in project.clips:
            if clip.track_id != track.id:
                continue
            source = project.source(clip.source_id)
            if source.graphic is None or source.graphic.kind != "text":
                continue
            lines = [line.strip() for line in source.graphic.text.replace(chr(13), "").split(chr(10)) if line.strip()]
            if lines:
                cues.append((clip.start_ms, clip.end_ms, chr(10).join(lines)))
        result.setdefault(track.name, []).extend(cues)
    return {name: sorted(cues) for name, cues in result.items()}


def sidecar_track_choice(project: Project) -> tuple[dict[str, list[tuple[int, int, str]]], str]:
    """(cues of each caption track that has some, the track to offer first) for Export Captions: one caption track
    a sidecar, so a translation (caption_translate.py) is never mixed with the original. The first is the first
    track that is not a translation ("Captions"), else the first track; "" when no track has cues."""
    from caption_translate import is_translation_track
    by_track = {name: cues for name, cues in caption_cues_by_track(project).items() if cues}
    translated = {track.name for track in project.tracks if is_translation_track(track)}
    first = next((name for name in by_track if name not in translated), next(iter(by_track), ""))
    return by_track, first


def cues_to_sidecar(cues, fmt: str = "srt", *, width: int = 1920, height: int = 1080) -> str:
    if fmt not in FORMATS:
        raise ValueError("Choose the 'srt', 'vtt' or 'ass' sidecar format.")
    if not cues:
        raise ValueError("There are no caption cues to export.")
    if fmt == "ass":
        return cues_to_ass(cues, width, height)
    separator = "," if fmt == "srt" else "."
    lines = [WEBVTT_HEADER, ""] if fmt == "vtt" else []
    for number, (start, end, text) in enumerate(cues, start=1):
        lines.append(str(number))
        lines.append(f"{_timestamp(start, separator)} --> {_timestamp(end, separator)}")
        lines.append(text[:MAX_CUE_TEXT])
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def parse_sidecar(text: str, fmt: str | None = None) -> list[tuple[int, int, str]]:
    """Parse SRT, WebVTT or ASS/SSA text into (start_ms, end_ms, text) cues."""
    fmt = fmt or sidecar_format(text)
    if fmt not in FORMATS:
        raise ValueError("Choose the 'srt', 'vtt' or 'ass' sidecar format.")
    if fmt == "ass":
        return parse_ass(text)
    body = text.lstrip("﻿ \t\r\n")
    if fmt == "vtt":
        if not body.upper().startswith(WEBVTT_HEADER):
            raise ValueError("WebVTT sidecars must begin with 'WEBVTT'.")
        body = body[len(WEBVTT_HEADER):]
    # The time line; WebVTT cue settings may follow it ("align:start position:10%", NASA's "A:middle"), and some
    # SRT writers add "X1:.. Y1:.." there: both are ignored.
    pattern = re.compile(
        rf"^\s*(?:(\d+)\s*\n\s*)?({TIME_TEXT})\s*-->\s*({TIME_TEXT})(?:[ \t]+[^\n]*)?\s*$"
    )
    cues: list[tuple[int, int, str]] = []
    lines = body.splitlines()
    index = 0
    while index < len(lines):
        if fmt == "vtt" and VTT_BLOCK.match(lines[index]):
            while index < len(lines) and lines[index].strip():  # A NOTE / STYLE / REGION block ends at a blank line.
                index += 1
            continue
        match = pattern.match(lines[index])
        if not match:
            index += 1  # Cue identifiers, WebVTT header lines and stray text carry no caption.
            continue
        start_ms = _parse_timestamp(match.group(2))
        end_ms = _parse_timestamp(match.group(3))
        if end_ms < start_ms:
            raise ValueError(f"Cue at {match.group(2)} ends before it starts.")
        index += 1
        text_lines: list[str] = []
        while index < len(lines) and lines[index].strip() and not pattern.match(lines[index]):
            text_lines.append(lines[index].strip())
            index += 1
        cue_text = " ".join(line for line in text_lines if line).strip()
        if fmt == "vtt":
            cue_text = vtt_plain(cue_text)
        if not cue_text:
            continue  # An empty cue (WebVTT allows them; NASA's files open with one) shows nothing: left out.
        if len(cue_text) > MAX_CUE_TEXT:
            raise ValueError("A caption cue is longer than the supported length.")
        cues.append((start_ms, end_ms, cue_text[:MAX_CUE_TEXT]))
        if len(cues) > MAX_CUES:
            raise ValueError("The sidecar has more cues than the supported limit.")
    if not cues:
        raise ValueError("No valid caption cues were found in this sidecar file.")
    return cues


# ----- Caption timing (plan version 2, section 6.2): every number in one place (at least 5/6 s, at most 7 s,
# 2 frames between captions, 2 lines of 42 characters - 32 in a vertical Short; the reading speeds below).
CAPTION_MIN_MS = 833          # The shortest a caption shows (5/6 of a second, the Netflix minimum).
CAPTION_MAX_MS = 7000         # The longest a caption line lasts (transcription.group_words starts a new one).
CAPTION_GAP_FRAMES = 2        # Two captions are at least 2 frames apart and never overlap.
CAPTION_LINGER_MS = 600       # For reading time a caption stays at most 0.6 s after its words are spoken.
# Reading speed (the owner's question 57, docs/research/caption-reading-speed.md, 14 November 2026): comfort targets
# that keep a caption up longer (English 17 - Netflix's English template limit; Hindi 17 - Netflix allows 22 for
# adults; Urdu / Arabic 13, counting base letters only), and the "too fast" warning above the published adult
# maximums (Netflix English 20, Hindi 22, Arabic 20; no Urdu guide exists, so Urdu follows Arabic).
READING_CPS = {"latin": 17.0, "devanagari": 17.0, "arabic": 13.0}
TOO_FAST_CPS = {"latin": 20.0, "devanagari": 22.0, "arabic": 20.0}
CAPTION_LINES = 2             # At most two lines a caption ...
CAPTION_LINE_CHARS = 42       # ... of 42 characters for 16:9 (Netflix English, Arabic and Hindi all use 42) ...
CAPTION_LINE_CHARS_VERTICAL = 32  # ... and about 32 for a vertical Short (derived from the BBC's 68 % of the width).


def caption_line_chars(width=1920, height=1080) -> int:
    """The characters a caption line holds in a frame of this shape: 32 for a vertical (9:16) frame, else 42."""
    try:
        vertical = int(height) > int(width)
    except (TypeError, ValueError):
        vertical = False
    return CAPTION_LINE_CHARS_VERTICAL if vertical else CAPTION_LINE_CHARS


def caption_script(text: str) -> str:
    """"arabic" (Urdu, Arabic, Persian letters), "devanagari" (Hindi) or "latin": the script most letters use."""
    counts = {"latin": 0, "devanagari": 0, "arabic": 0}
    for character in text:
        code = ord(character)
        if 0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F or 0xFB50 <= code <= 0xFDFF or 0xFE70 <= code <= 0xFEFF:
            counts["arabic"] += 1
        elif 0x0900 <= code <= 0x097F:
            counts["devanagari"] += 1
        elif character.isalpha():
            counts["latin"] += 1
    return max(counts, key=lambda name: (counts[name], name == "latin"))


def reading_characters(text: str) -> int:
    """The characters a reader reads in a caption: spaces collapsed; spaces and punctuation count (as Netflix counts
    them). In Arabic script (Urdu, Arabic, Quran text) only base letters count: the harakat and Quran marks
    (Unicode combining marks, about 47 % of the Uthmani text) are skipped. Hindi's vowel signs still count (Netflix's
    Hindi limit assumes they do)."""
    flat = " ".join(str(text).split())
    if caption_script(flat) != "arabic":
        return len(flat)
    return sum(1 for character in flat if not unicodedata.category(character).startswith("M"))


def reading_ms(text: str) -> int:
    """How long a caption needs on screen to be read at its script's READING_CPS."""
    return round(1000 * reading_characters(text) / READING_CPS[caption_script(text)])


def reading_cps(text: str, duration_ms) -> float:
    """The reading speed a caption asks for: its reading characters a second over ``duration_ms``."""
    return reading_characters(text) * 1000 / max(1, int(duration_ms))


def too_fast(text: str, duration_ms) -> bool:
    """Whether a caption shown for ``duration_ms`` is faster than its script's TOO_FAST_CPS warning limit."""
    return reading_cps(text, duration_ms) > TOO_FAST_CPS[caption_script(text)]


def too_fast_captions(cues) -> list[dict]:
    """The cues [start, end, text, ...] read faster than their script allows: [{"start_ms", "end_ms", "text",
    "cps", "limit"}], in time order, each with a plain message."""
    found = []
    for cue in sorted((list(cue) for cue in cues), key=lambda cue: (int(cue[0]), int(cue[1]))):
        start, end, text = int(cue[0]), int(cue[1]), str(cue[2])
        if not text.strip() or not too_fast(text, end - start):
            continue
        cps, limit = reading_cps(text, end - start), TOO_FAST_CPS[caption_script(text)]
        found.append({"start_ms": start, "end_ms": end, "text": text, "cps": round(cps, 1), "limit": limit,
                      "message": f"The caption at {start / 1000:.1f} s is read at {cps:.1f} characters a second; "
                                 f"above {limit:.0f} is too fast. Show it longer or shorten it."})
    return found


def tidy_caption_timing(cues, fps=30) -> list[list]:
    """Caption cues [start, end, text, (word timings)] with readable timing, in time order:
    - each shows for at least CAPTION_MIN_MS; longer when its text needs more reading time (reading_ms), but the
      reading time adds at most CAPTION_LINGER_MS after its words end (the cue's own end);
    - two captions are at least CAPTION_GAP_FRAMES frames of ``fps`` apart and never overlap: a caption ends early
      for the next one (a caption whose speech runs into the next keeps at least one frame, and the next starts
      after it).
    Starts never move earlier; extra items (word timings) are kept. Times are whole ms."""
    from frame_rate import frame_rate
    try:
        frame_ms = 1000 / float(frame_rate(fps))
    except (TypeError, ValueError, ZeroDivisionError):
        frame_ms = 1000 / 30
    gap, one_frame = math.ceil(CAPTION_GAP_FRAMES * frame_ms - 1e-9), max(1, round(frame_ms))
    ordered = sorted((list(cue) for cue in cues), key=lambda cue: (int(cue[0]), int(cue[1])))
    result: list[list] = []
    for position, cue in enumerate(ordered):
        start, end = int(cue[0]), int(cue[1])
        if result:
            start = max(start, result[-1][1] + gap)
        end = max(end, start + 1)
        want = max(end, start + CAPTION_MIN_MS, min(start + reading_ms(str(cue[2])), int(cue[1]) + CAPTION_LINGER_MS))
        if position + 1 < len(ordered):
            room = int(ordered[position + 1][0]) - gap
            want = min(want, room) if room > start else min(want, start + one_frame)
        cue[0], cue[1] = start, max(start + 1, want)
        result.append(cue)
    return result


def sidecar_statistics(cues: Iterable[tuple[int, int, str]]) -> dict[str, float]:
    """Count, characters and reading speeds (reading_characters a second: base letters only in Arabic script) of
    sidecar cues; ``too_fast``: how many are above their script's warning limit (TOO_FAST_CPS)."""
    counts = list(cues)
    if not counts:
        return {"count": 0, "characters": 0, "cps_min": 0.0, "cps_mean": 0.0, "cps_max": 0.0, "too_fast": 0}
    rates = [reading_cps(text, end - start) for start, end, text in counts]
    return {
        "count": len(counts),
        "characters": sum(len(text) for _, _, text in counts),
        "cps_min": round(min(rates), 1),
        "cps_mean": round(sum(rates) / len(rates), 1),
        "cps_max": round(max(rates), 1),
        "too_fast": len(too_fast_captions(counts)),
    }
