"""Interchange import (plan v2 Phase C): timelines from other editors into a NEW sequence, with a report.

read_timeline(path) reads OpenTimelineIO JSON (.otio, by hand: the library is not needed), Final Cut Pro 7 XML
(.xml xmeml), FCPXML (.fcpxml, or the Info.fcpxml of a .fcpxmld bundle), CMX 3600 EDL (.edl) and auto-editor's
timeline JSON (.json), and AAF only when the optional pyaaf2 package is importable. It returns a neutral Timeline:
rate, size, tracks of clips (media path, source in, timeline start, duration, speed, enabled, picture / sound),
simple cross dissolves and markers, plus a report: every dropped or approximated thing in a plain sentence.

The files are untrusted: at most MAX_BYTES, XML with no entity declarations or internal DTD (refused before
parsing), depth and item caps, every number checked (no NaN, no negative durations). Media files are never opened
here: import_timeline() asks its probe (the window's, after the owner confirmed) for files that exist, and makes
missing files Media Bin items marked missing, ready for Relink. Relative media paths are resolved against the
timeline file's folder only.

import_timeline(editor, path) builds the new sequence (named after the file, at the file's rate and size, else the
project's) in ONE undo step; Editor.import_timeline is the registered command "sequence.import_timeline".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

MAX_BYTES = 50 * 1024 * 1024
MAX_DEPTH = 64          # Nesting of XML elements / JSON containers.
MAX_NODES = 500_000     # XML elements / JSON values.
MAX_CLIPS = 20_000
MAX_SECONDS = Fraction(7 * 24 * 3600)   # project.MAX_TIME_MS
MAX_SEARCH_FILES = 20_000  # Files looked at when an EDL's reels are searched for in a folder.
FORMAT_NAMES = {"otio": "OpenTimelineIO", "fcp7": "Final Cut Pro 7 XML", "fcpxml": "FCPXML", "edl": "CMX 3600 EDL",
                "auto-editor": "auto-editor JSON", "aaf": "AAF"}
SUFFIXES = {".otio": "otio", ".xml": "fcp7", ".fcpxml": "fcpxml", ".fcpxmld": "fcpxml", ".edl": "edl",
            ".json": "auto-editor", ".aaf": "aaf"}
FILE_FILTER = ("Timelines (*.otio *.xml *.fcpxml *.edl *.json *.aaf);;OpenTimelineIO (*.otio);;"
               "Final Cut Pro XML (*.xml *.fcpxml);;CMX 3600 EDL (*.edl);;auto-editor JSON (*.json);;AAF (*.aaf)")
AAF_MISSING = ("AAF needs the optional pyaaf2 package, which is not installed. Export the timeline from the other "
               "editor as OpenTimelineIO, FCP XML or EDL instead.")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
MARKER_COLORS = ("purple", "red", "orange", "yellow", "green", "cyan", "blue", "pink")
_COLOR_NAMES = {"magenta": "pink", "violet": "purple", "rose": "pink", "lavender": "purple", "mint": "green",
                "sky": "cyan", "fuchsia": "pink", "cocoa": "orange", "sand": "yellow", "lemon": "yellow",
                "forest": "green", "iris": "blue", "caribbean": "cyan"}


class InterchangeError(ValueError):
    """The timeline file was refused or could not be read (the message is plain words for the owner)."""


@dataclass
class TimelineClip:
    kind: str                 # "Video" or "Audio"
    media: str                # The media file's path ("" = unknown)
    name: str
    start: Fraction           # Seconds on the timeline.
    source_in: Fraction       # Seconds into the media file.
    duration: Fraction        # Seconds on the timeline.
    speed: float = 1.0
    enabled: bool = True
    sound: bool = False       # A picture clip that also plays its own sound.
    media_duration: Fraction | None = None
    has_video: bool | None = None
    has_audio: bool | None = None
    width: int = 0
    height: int = 0
    reel: str = ""

    @property
    def end(self) -> Fraction:
        return self.start + self.duration


@dataclass
class TimelineTrack:
    name: str
    kind: str
    clips: list[TimelineClip] = field(default_factory=list)
    dissolves: list[tuple[Fraction, Fraction, str]] = field(default_factory=list)  # (cut, length, alignment)


@dataclass
class TimelineMarker:
    start: Fraction
    duration: Fraction
    name: str
    color: str = "purple"
    comment: str = ""


@dataclass
class Timeline:
    name: str
    format: str
    rate: Fraction | None = None
    width: int = 0
    height: int = 0
    tracks: list[TimelineTrack] = field(default_factory=list)
    markers: list[TimelineMarker] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    effects: list[tuple[str, str]] = field(default_factory=list)   # (effect name, clip description) left out
    base: Path = Path(".")   # The timeline file's folder: relative media paths are resolved against it only.

    def track(self, name: str, kind: str) -> TimelineTrack:
        for track in self.tracks:
            if track.name == name and track.kind == kind:
                return track
        track = TimelineTrack(name, kind)
        self.tracks.append(track)
        return track

    def note(self, sentence: str) -> None:
        if sentence not in self.notes:
            self.notes.append(sentence)

    def left_out_effect(self, effect: str, clip_number: int, clip_name: str) -> None:
        self.effects.append((effect or "an unnamed effect", f"clip {clip_number}" + (f" ({clip_name})" if clip_name
                                                                                      else "")))

    @property
    def clips(self) -> list[TimelineClip]:
        return [clip for track in self.tracks for clip in track.clips]

    def media_files(self) -> list[str]:
        """The distinct media paths the timeline names (none of them has been opened)."""
        seen, files = set(), []
        for clip in self.clips:
            key = os.path.normcase(clip.media)
            if clip.media and key not in seen:
                seen.add(key)
                files.append(clip.media)
        return files

    def report(self) -> list[str]:
        """Plain sentences: what came in, then each thing left out or approximated."""
        clips = self.clips
        tracks = sum(1 for track in self.tracks if track.clips)
        lines = [f"Read {len(clips)} clip{'s' * (len(clips) != 1)} on {tracks} track{'s' * (tracks != 1)} and "
                 f"{len(self.markers)} marker{'s' * (len(self.markers) != 1)} from {FORMAT_NAMES[self.format]}."]
        if self.effects:
            shown = ", ".join(f"{name} on {where}" for name, where in self.effects[:10])
            more = f", and {len(self.effects) - 10} more" if len(self.effects) > 10 else ""
            count = len(self.effects)
            lines.append(f"{count} effect{'s were' if count != 1 else ' was'} left out: {shown}{more}.")
        return lines + list(self.notes)


# ----------------------------------------------------------------------------------------------- safe reading
def _refuse(message: str):
    raise InterchangeError(message)


def _read_text(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError as error:
        _refuse(f"The timeline file could not be read: {error.strerror or error}.")
    if size > MAX_BYTES:
        _refuse(f"The file is {size / 1048576:.0f} MB. Cutroom reads timeline files of up to "
                f"{MAX_BYTES // 1048576} MB; a larger one is not a timeline Cutroom can trust.")
    try:
        data = path.read_bytes()
    except OSError as error:
        _refuse(f"The timeline file could not be read: {error.strerror or error}.")
    if len(data) > MAX_BYTES:
        _refuse(f"The file is larger than {MAX_BYTES // 1048576} MB.")
    for encoding in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


_ENTITY = re.compile(r"<!ENTITY", re.IGNORECASE)
_DOCTYPE_SUBSET = re.compile(r"<!DOCTYPE[^>\[]*\[", re.IGNORECASE)
_DOCTYPE_EXTERNAL = re.compile(r"<!DOCTYPE[^>\[]*\b(SYSTEM|PUBLIC)\b", re.IGNORECASE)


def parse_xml(text: str) -> ET.Element:
    """An XML tree from untrusted text: entity declarations, internal DTDs and external DTDs are refused before
    parsing (a bare <!DOCTYPE xmeml> as FCP 7 writes it is allowed), and depth and element counts are capped."""
    if _ENTITY.search(text) or _DOCTYPE_SUBSET.search(text) or _DOCTYPE_EXTERNAL.search(text):
        _refuse("The XML declares its own entities or document type rules. Cutroom does not read such XML: it can "
                "be used to attack the computer. Export the timeline again from the other editor.")
    parser = ET.XMLPullParser(events=("start", "end"))
    depth = count = 0
    root = None
    try:
        for start in range(0, len(text), 1 << 20):
            parser.feed(text[start:start + (1 << 20)])
            for event, element in parser.read_events():
                if event == "start":
                    depth += 1
                    count += 1
                    if root is None:
                        root = element
                    if depth > MAX_DEPTH:
                        _refuse(f"The XML is nested more than {MAX_DEPTH} levels deep. Cutroom does not read it.")
                    if count > MAX_NODES:
                        _refuse(f"The XML has more than {MAX_NODES} elements. Cutroom does not read it.")
                else:
                    depth -= 1
        parser.close()
        for _event, _element in parser.read_events():
            pass
    except ET.ParseError as error:
        _refuse(f"The XML could not be read: {error}.")
    if root is None:
        _refuse("The XML file is empty.")
    return root


def _bad_constant(name):
    _refuse(f"The file holds the number {name}, which is not a real time. Cutroom does not read it.")


def parse_json(text: str):
    try:
        data = json.loads(text, parse_constant=_bad_constant)
    except RecursionError:
        _refuse(f"The file is nested more than {MAX_DEPTH} levels deep. Cutroom does not read it.")
    except json.JSONDecodeError as error:
        _refuse(f"The file is not valid JSON: {error.msg} (line {error.lineno}).")
    stack, count = [(data, 1)], 0
    while stack:
        value, depth = stack.pop()
        count += 1
        if depth > MAX_DEPTH:
            _refuse(f"The file is nested more than {MAX_DEPTH} levels deep. Cutroom does not read it.")
        if count > MAX_NODES:
            _refuse(f"The file has more than {MAX_NODES} values. Cutroom does not read it.")
        if isinstance(value, dict):
            stack.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            stack.extend((item, depth + 1) for item in value)
    return data


def _number(value, what: str) -> Fraction:
    """A finite number as an exact fraction (text numbers too); anything else is refused in plain words."""
    if isinstance(value, bool):
        _refuse(f"The {what} is not a number.")
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"[-+]?\d+(\.\d+)?(/\d+)?|[-+]?\.\d+", text):
            _refuse(f"The {what} '{value[:40]}' is not a number.")
        try:
            value = Fraction(text)
        except (ValueError, ZeroDivisionError):
            _refuse(f"The {what} '{value[:40]}' is not a number.")
    if isinstance(value, float):
        if not math.isfinite(value):
            _refuse(f"The {what} is not a real number.")
        value = Fraction(value)
    if not isinstance(value, (int, Fraction)):
        _refuse(f"The {what} is not a number.")
    return Fraction(value)


def _time(value, what: str, *, allow_negative: bool = False) -> Fraction:
    seconds = _number(value, what)
    if seconds < 0 and not allow_negative:
        _refuse(f"The {what} is negative. A timeline time cannot be negative, so Cutroom does not read the file.")
    if abs(seconds) > MAX_SECONDS:
        _refuse(f"The {what} is longer than seven days. Cutroom does not read the file.")
    return seconds


def _nice_rate(value) -> Fraction | None:
    """A frame rate as Cutroom keeps it: whole numbers, or the NTSC ratios (30000/1001); None when out of range."""
    try:
        rate = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(rate) or not 1 <= rate <= 120:
        return None
    whole = round(rate)
    if abs(rate - whole) < 1e-3:
        return Fraction(whole)
    if abs(rate - whole * 1000 / 1001) < 0.01:
        return Fraction(whole * 1000, 1001)
    return Fraction(rate).limit_denominator(1001)


def _media_path(text: str, base: Path) -> str:
    """A media path from a file URL or a path; relative paths are resolved against the timeline's folder only.
    Non-file URLs (http and others) give ""."""
    text = (text or "").strip()
    if not text or "\0" in text:
        return ""
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]+://", text) or text.lower().startswith("file:"):
        parsed = urlparse(text)
        if parsed.scheme.lower() != "file":
            return ""
        path = unquote(parsed.path)
        if re.match(r"^/[A-Za-z]:", path):
            path = path[1:]
        elif parsed.netloc and parsed.netloc.lower() != "localhost":
            path = f"//{parsed.netloc}{path}"
        text = path
    path = Path(text)
    if not path.is_absolute():
        path = base / path
    return os.path.normpath(str(path))


def _tag(element) -> str:
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


# ----------------------------------------------------------------------------------------------- entry point
def read_timeline(path, media_folder=None, default_rate=None) -> Timeline:
    """The neutral Timeline of a timeline file (no media file is opened). Raises InterchangeError in plain words.
    ``default_rate`` (the project's) reads a non-drop EDL, which does not state its rate."""
    path = Path(path)
    suffix = path.suffix.lower()
    if path.is_dir():
        if suffix != ".fcpxmld":
            _refuse("Choose a timeline file (.otio, .xml, .fcpxml, .edl, .json or .aaf), not a folder.")
        inner = path / "Info.fcpxml"
        if not inner.is_file():
            _refuse("The .fcpxmld bundle has no Info.fcpxml inside.")
        file, base = inner, path
    else:
        file, base = path, path.parent
    kind = SUFFIXES.get(suffix)
    if kind is None:
        _refuse("Cutroom imports timelines from .otio, .xml (Final Cut Pro 7), .fcpxml, .edl, auto-editor .json "
                "and .aaf files.")
    if kind == "aaf":
        return _read_aaf(path)
    text = _read_text(file)
    name = path.stem or "Imported timeline"
    if kind == "edl":
        timeline = _read_edl(text, name, base, Path(media_folder) if media_folder else None, default_rate)
    elif kind in ("otio", "auto-editor"):
        data = parse_json(text)
        if isinstance(data, dict) and "OTIO_SCHEMA" in data:
            timeline = _read_otio(data, name, base)
        elif kind == "otio":
            _refuse("The .otio file is not an OpenTimelineIO timeline.")
        else:
            timeline = _read_auto_editor(data, name, base)
    else:
        root = parse_xml(text)
        tag = _tag(root)
        if tag == "xmeml":
            timeline = _read_fcp7(root, name, base)
        elif tag == "fcpxml":
            timeline = _read_fcpxml(root, name, base)
        else:
            _refuse("The XML is neither Final Cut Pro 7 XML (xmeml) nor FCPXML.")
    if len(timeline.clips) > MAX_CLIPS:
        _refuse(f"The timeline has more than {MAX_CLIPS} clips. Cutroom does not read it.")
    return timeline


# ----------------------------------------------------------------------------------------------- OTIO
def _schema(obj) -> str:
    return str(obj.get("OTIO_SCHEMA", "")).split(".")[0] if isinstance(obj, dict) else ""


def _otio_rt(obj, what) -> tuple[Fraction, Fraction]:
    """(seconds, rate) of a RationalTime."""
    if not isinstance(obj, dict):
        _refuse(f"The {what} is missing.")
    rate = _number(obj.get("rate"), f"{what} rate")
    if rate <= 0:
        _refuse(f"The {what} has a frame rate of zero or less.")
    return _time(_number(obj.get("value"), what) / rate, what, allow_negative=True), rate


def _otio_range(obj, what, *, negative_start=True):
    """(start seconds, duration seconds, rate) of a TimeRange, or None."""
    if obj is None:
        return None
    if not isinstance(obj, dict):
        _refuse(f"The {what} is not a time range.")
    start, rate = _otio_rt(obj.get("start_time"), f"{what} start")
    duration, _ = _otio_rt(obj.get("duration"), f"{what} duration")
    if duration < 0:
        _refuse(f"The {what} has a negative duration. Cutroom does not read the file.")
    if start < 0 and not negative_start:
        _refuse(f"The {what} starts before zero. Cutroom does not read the file.")
    return start, duration, rate


def _otio_color(value) -> str:
    color = str(value or "").lower()
    return color if color in MARKER_COLORS else _COLOR_NAMES.get(color, "purple")


def _read_otio(data: dict, name: str, base: Path) -> Timeline:
    timeline = Timeline(name, "otio", base=base)
    if _schema(data) == "SerializableCollection":
        found = [item for item in data.get("children", []) if _schema(item) == "Timeline"]
        if not found:
            _refuse("The OpenTimelineIO collection holds no timeline.")
        if len(found) > 1:
            timeline.note(f"The file holds {len(found)} timelines; only the first was imported.")
        data = found[0]
    if _schema(data) != "Timeline":
        _refuse("The .otio file is not an OpenTimelineIO timeline.")
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    cutroom = metadata.get("cutroom") if isinstance(metadata.get("cutroom"), dict) else {}
    if cutroom.get("fps"):
        try:
            timeline.rate = Fraction(str(cutroom["fps"]))
        except (ValueError, ZeroDivisionError):
            timeline.rate = None
    if timeline.rate is None and isinstance(data.get("global_start_time"), dict):
        timeline.rate = _nice_rate(data["global_start_time"].get("rate"))
    for key in ("width", "height"):
        if type(cutroom.get(key)) is int:
            setattr(timeline, key, cutroom[key])
    stack = data.get("tracks")
    if _schema(stack) != "Stack":
        _refuse("The OpenTimelineIO timeline has no tracks.")
    counter = [0]
    numbers = {"Video": 0, "Audio": 0}
    for child in stack.get("children", []) or []:
        if _schema(child) == "Track":
            kind = "Audio" if str(child.get("kind", "Video")) == "Audio" else "Video"
            numbers[kind] += 1
            label = str(child.get("name") or f"{kind[0]}{numbers[kind]}")
            track = timeline.track(f"{label}#{numbers[kind]}", kind)
            track.name = label
            if child.get("enabled") is False:
                timeline.note(f"Track {label} was switched off in the file; its clips came in switched off.")
            _otio_items(timeline, track, child.get("children", []) or [], Fraction(0), counter,
                        enabled=child.get("enabled") is not False)
            _otio_markers(timeline, child.get("markers"), Fraction(0))
        elif _schema(child) == "Stack":
            timeline.note("A nested stack at the top of the timeline was left out.")
        else:
            timeline.note(f"An unknown item ({str(child.get('OTIO_SCHEMA', '?'))[:40]}) was left out.")
    _otio_markers(timeline, stack.get("markers"), Fraction(0))
    return timeline


def _otio_markers(timeline: Timeline, markers, offset: Fraction, source_in=Fraction(0), speed=1.0) -> None:
    for marker in markers or []:
        if _schema(marker) != "Marker":
            continue
        marked = _otio_range(marker.get("marked_range"), "marker time")
        if marked is None:
            continue
        start = offset + (marked[0] - source_in) / Fraction(speed).limit_denominator(10000)
        if start < 0:
            timeline.note("A marker before the start of the timeline was left out.")
            continue
        timeline.markers.append(TimelineMarker(start, marked[1], str(marker.get("name") or "Marker")[:200],
                                               _otio_color(marker.get("color")),
                                               str(marker.get("comment") or "")[:2000]))


def _otio_reference(clip: dict):
    references = clip.get("media_references")
    if isinstance(references, dict) and references:
        key = clip.get("active_media_reference_key", "DEFAULT_MEDIA")
        return references.get(key) or next(iter(references.values()))
    return clip.get("media_reference")


def _otio_items(timeline, track, items, offset, counter, *, enabled=True, window=None) -> Fraction:
    """Lay out a track's children from ``offset``; returns the end. ``window`` (start, end) trims a nested stack."""
    cursor = offset
    for item in items:
        schema = _schema(item)
        if schema == "Transition":
            in_offset = _otio_rt(item.get("in_offset"), "transition length")[0] if item.get("in_offset") else 0
            out_offset = _otio_rt(item.get("out_offset"), "transition length")[0] if item.get("out_offset") else 0
            if in_offset < 0 or out_offset < 0:
                _refuse("A transition has a negative length. Cutroom does not read the file.")
            kind = str(item.get("transition_type", ""))
            if "Dissolve" in kind:
                alignment = "start" if in_offset == 0 else "end" if out_offset == 0 else "center"
                track.dissolves.append((cursor, Fraction(in_offset) + Fraction(out_offset), alignment))
            else:
                timeline.note(f"A {kind or 'custom'} transition at {_clock(cursor)} was left out (a straight cut).")
            continue
        source_range = _otio_range(item.get("source_range"), "clip range")
        if schema == "Gap":
            cursor += source_range[1] if source_range else 0
            continue
        if schema in ("Stack", "Track"):
            if source_range is None:
                timeline.note("A nested stack without a length was left out.")
                continue
            timeline.note(f"A nested stack ('{str(item.get('name') or 'unnamed')[:60]}') was flattened: only its "
                          "top track of the same kind was kept.")
            tracks = [item] if schema == "Track" else [child for child in item.get("children", []) or []
                                                       if _schema(child) == "Track"]
            same = [child for child in tracks if ("Audio" if child.get("kind") == "Audio" else "Video") == track.kind]
            if same:
                inner = TimelineTrack(track.name, track.kind)
                _otio_items(timeline, inner, same[-1].get("children", []) or [], cursor - source_range[0], counter,
                            enabled=enabled)
                low, high = cursor, cursor + source_range[1]
                for clip in inner.clips:
                    if clip.end <= low or clip.start >= high:
                        continue
                    if clip.start < low:
                        cut = low - clip.start
                        clip.source_in += cut * Fraction(clip.speed).limit_denominator(10000)
                        clip.start, clip.duration = low, clip.duration - cut
                    if clip.end > high:
                        clip.duration = high - clip.start
                    track.clips.append(clip)
            cursor += source_range[1]
            continue
        if schema != "Clip":
            timeline.note(f"An unknown item ({str(item.get('OTIO_SCHEMA', '?'))[:40]}) was left out.")
            if source_range:
                cursor += source_range[1]
            continue
        counter[0] += 1
        number = counter[0]
        reference = _otio_reference(item)
        available = _otio_range(reference.get("available_range"), "media range") if isinstance(reference, dict) \
            else None
        if source_range is None:
            source_range = available
        if source_range is None:
            timeline.note(f"Clip {number} has no length and was left out.")
            continue
        start, duration, _rate = source_range
        if timeline.rate is None:
            timeline.rate = _nice_rate(_rate)
        clip_name = str(item.get("name") or "")[:200]
        speed = 1.0
        for effect in item.get("effects", []) or []:
            effect_schema = _schema(effect)
            if effect_schema == "LinearTimeWarp":
                scalar = float(_number(effect.get("time_scalar", 1), "speed"))
                if scalar <= 0:
                    timeline.note(f"Clip {number} plays backwards or is frozen; it came in at normal speed.")
                else:
                    speed *= scalar
            elif effect_schema == "FreezeFrame":
                timeline.left_out_effect("Freeze Frame", number, clip_name)
            else:
                timeline.left_out_effect(str(effect.get("effect_name") or effect.get("name") or effect_schema),
                                         number, clip_name)
        media, media_duration = "", None
        reference_schema = _schema(reference)
        if reference_schema == "ExternalReference":
            media = _media_path(str(reference.get("target_url") or ""), timeline.base)
            if not media:
                timeline.note(f"Clip {number} names media that is not a file on this computer; it was left out.")
                cursor += duration
                continue
        elif reference_schema == "MissingReference":
            ref_name = str(reference.get("name") or clip_name or f"clip {number}")
            media = os.path.normpath(str(timeline.base / re.sub(r'[\\/:*?"<>|]', "_", ref_name)))
            timeline.note(f"Clip {number} has no media file in the timeline; it points at '{ref_name}' in the "
                          "timeline's folder (use Relink if that is wrong).")
        else:
            timeline.note(f"Clip {number} uses {reference_schema or 'unknown'} media, which Cutroom does not "
                          "import; it was left out.")
            cursor += duration
            continue
        if available is not None:
            start -= available[0]
            media_duration = available[1]
            if start < 0:
                start = Fraction(0)
        if start < 0:
            _refuse(f"Clip {number} starts before the beginning of its media. Cutroom does not read the file.")
        clip = TimelineClip(track.kind, media, clip_name, cursor, start, duration, speed,
                            enabled and item.get("enabled") is not False, False, media_duration)
        if track.kind == "Video":
            clip.has_video = True
        else:
            clip.has_audio = True
        if duration > 0:
            track.clips.append(clip)
        _otio_markers(timeline, item.get("markers"), cursor, source_range[0], speed)
        cursor += duration
    return cursor


def _clock(seconds: Fraction) -> str:
    total = int(seconds)
    return f"{total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d}"


# ----------------------------------------------------------------------------------------------- FCP 7 XML
def _text_of(element, path: str, default: str = "") -> str:
    found = element.find(path) if element is not None else None
    return (found.text or "").strip() if found is not None and found.text else default


def _fcp7_rate(element) -> Fraction | None:
    if element is None:
        return None
    base = _text_of(element, "timebase")
    if not base:
        return None
    timebase = _number(base, "timebase")
    if timebase <= 0:
        _refuse("The XML has a frame rate of zero or less.")
    if _text_of(element, "ntsc").upper() == "TRUE":
        return Fraction(round(timebase) * 1000, 1001)
    return timebase


def _int_text(element, path, what, default=None):
    text = _text_of(element, path)
    if not text:
        return default
    value = _number(text, what)
    if value.denominator != 1:
        _refuse(f"The {what} '{text[:20]}' is not a whole number of frames.")
    return int(value)


def _read_fcp7(root, name: str, base: Path) -> Timeline:
    timeline = Timeline(name, "fcp7")
    sequences = [element for element in root.iter() if _tag(element) == "sequence"]
    if not sequences:
        _refuse("The XML holds no sequence.")
    sequence = sequences[0]
    if len(sequences) > 1:
        timeline.note("The XML holds more than one sequence (or a nested one); only the first was imported.")
    timeline.rate = _fcp7_rate(sequence.find("rate")) or Fraction(30)
    sample = sequence.find("media/video/format/samplecharacteristics")
    timeline.width = _int_text(sample, "width", "sequence width", 0) or 0
    timeline.height = _int_text(sample, "height", "sequence height", 0) or 0
    files = {}
    for element in root.iter("file"):
        file_id = element.get("id", "")
        if not file_id or file_id in files or element.find("pathurl") is None and element.find("name") is None:
            continue
        rate = _fcp7_rate(element.find("rate")) or timeline.rate
        frames = _int_text(element, "duration", "media length")
        media = _media_path(_text_of(element, "pathurl"), base) if _text_of(element, "pathurl") else \
            os.path.normpath(str(base / _text_of(element, "name", file_id)))
        video = element.find("media/video")
        files[file_id] = {
            "media": media, "name": _text_of(element, "name"),
            "duration": Fraction(frames) / rate if frames and frames > 0 else None,
            "has_video": video is not None if element.find("media") is not None else None,
            "has_audio": element.find("media/audio") is not None if element.find("media") is not None else None,
            "width": _int_text(video, "samplecharacteristics/width", "media width", 0) or 0 if video is not None else 0,
            "height": _int_text(video, "samplecharacteristics/height", "media height", 0) or 0
            if video is not None else 0}
    rate = timeline.rate
    number = 0
    for kind, tag in (("Video", "video"), ("Audio", "audio")):
        for index, track_element in enumerate(sequence.findall(f"media/{tag}/track"), start=1):
            track = timeline.track(f"{kind[0]}{index}", kind)
            track_on = _text_of(track_element, "enabled", "TRUE").upper() != "FALSE"
            last_cut, last_end = None, Fraction(0)
            children = list(track_element)
            for position, item in enumerate(children):
                item_tag = _tag(item)
                if item_tag == "transitionitem":
                    start = _int_text(item, "start", "transition start", 0)
                    end = _int_text(item, "end", "transition end", 0)
                    if end < start or start < 0:
                        _refuse("A transition ends before it starts. Cutroom does not read the file.")
                    alignment = _text_of(item, "alignment", "center").lower()
                    cut = Fraction(start if alignment == "start" else end if alignment == "end"
                                   else Fraction(start + end, 2)) / rate
                    effect = (_text_of(item, "effect/name") + " " + _text_of(item, "effect/effectid")).strip()
                    if "dissolve" in effect.lower():
                        track.dissolves.append((cut, Fraction(end - start) / rate,
                                                alignment if alignment in ("start", "end") else "center"))
                    else:
                        timeline.note(f"A {effect or 'custom'} transition at {_clock(cut)} was left out "
                                      "(a straight cut).")
                    last_cut = cut
                    continue
                if item_tag in ("generatoritem",):
                    timeline.note(f"A generated item ('{_text_of(item, 'name', 'generator')[:60]}') was left out.")
                    continue
                if item_tag != "clipitem":
                    continue
                number += 1
                clip_name = _text_of(item, "name")[:200]
                file_element = item.find("file")
                if file_element is None:
                    timeline.note(f"Clip {number} ({clip_name or 'unnamed'}) is a nested sequence or has no media; "
                                  "it was left out.")
                    continue
                info = files.get(file_element.get("id", ""))
                if info is None:
                    timeline.note(f"Clip {number} names a media file the XML does not describe; it was left out.")
                    continue
                item_rate = _fcp7_rate(item.find("rate")) or rate
                start = _int_text(item, "start", "clip start", -1)
                end = _int_text(item, "end", "clip end", -1)
                source_in = _int_text(item, "in", "clip in", 0)
                source_out = _int_text(item, "out", "clip out", 0)
                if source_in < 0 or source_out < source_in:
                    _refuse(f"Clip {number} has a negative length or source time. Cutroom does not read the file.")
                speed, reverse = 1.0, False
                for effect in item.findall("filter/effect"):
                    effect_id = _text_of(effect, "effectid").lower()
                    effect_name = _text_of(effect, "name")
                    if effect_id == "timeremap" or effect_name.lower() == "time remap":
                        for parameter in effect.findall("parameter"):
                            key = _text_of(parameter, "parameterid").lower()
                            if key == "speed":
                                value = float(_number(_text_of(parameter, "value", "100"), "speed"))
                                if value <= 0:
                                    timeline.note(f"Clip {number} is frozen; it came in at normal speed.")
                                else:
                                    speed = value / 100
                            elif key == "reverse" and _text_of(parameter, "value").upper() == "TRUE":
                                reverse = True
                            elif key == "variablespeed" and _text_of(parameter, "value") not in ("", "0", "FALSE"):
                                timeline.note(f"Clip {number} has a speed ramp; it came in at one constant speed.")
                    elif effect_id in ("audiolevels",) and not effect.findall("parameter/keyframe"):
                        level = _text_of(effect, "parameter/value", "1")
                        if level not in ("1", "1.0", "0"):
                            timeline.left_out_effect(effect_name or "Audio Levels", number, clip_name)
                    else:
                        timeline.left_out_effect(effect_name or effect_id, number, clip_name)
                if reverse:
                    timeline.note(f"Clip {number} plays backwards in the file; it came in playing forwards.")
                span = Fraction(source_out - source_in) / item_rate
                if start < 0:
                    start_s = last_cut if last_cut is not None else last_end
                else:
                    start_s = Fraction(start) / rate
                if end < 0:
                    nxt = children[position + 1] if position + 1 < len(children) else None
                    if nxt is not None and _tag(nxt) == "transitionitem":
                        t_start = _int_text(nxt, "start", "transition start", 0)
                        t_end = _int_text(nxt, "end", "transition end", 0)
                        alignment = _text_of(nxt, "alignment", "center").lower()
                        end_s = Fraction(t_start if alignment == "start" else t_end if alignment == "end"
                                         else Fraction(t_start + t_end, 2)) / rate
                    else:
                        end_s = start_s + span / Fraction(speed).limit_denominator(10000)
                else:
                    end_s = Fraction(end) / rate
                if end_s < start_s:
                    _refuse(f"Clip {number} ends before it starts. Cutroom does not read the file.")
                last_cut, last_end = None, end_s
                clip = TimelineClip(kind, info["media"], clip_name, start_s, Fraction(source_in) / item_rate,
                                    end_s - start_s, speed,
                                    track_on and _text_of(item, "enabled", "TRUE").upper() != "FALSE",
                                    False, info["duration"], info["has_video"], info["has_audio"],
                                    info["width"], info["height"])
                if clip.name and clip.name == info["name"]:
                    clip.name = ""
                if clip.duration > 0:
                    track.clips.append(clip)
    for marker in sequence.findall("marker"):
        start = _int_text(marker, "in", "marker time", 0)
        end = _int_text(marker, "out", "marker end", -1)
        if start < 0:
            continue
        timeline.markers.append(TimelineMarker(Fraction(start) / rate,
                                               Fraction(end - start) / rate if end > start else Fraction(0),
                                               _text_of(marker, "name", "Marker")[:200] or "Marker",
                                               _otio_color(_text_of(marker, "color")),
                                               _text_of(marker, "comment")[:2000]))
    return timeline


# ----------------------------------------------------------------------------------------------- FCPXML
_RATIONAL = re.compile(r"^\s*(-?\d+)(?:/(\d+))?s\s*$")


def _rt(text, what: str, *, default="0s", allow_negative=False) -> Fraction:
    """Seconds of an FCPXML time ("1001/30000s", "10s")."""
    text = default if text is None else text
    match = _RATIONAL.match(text)
    if not match:
        _refuse(f"The {what} '{str(text)[:30]}' is not an FCPXML time.")
    denominator = int(match.group(2) or 1)
    if denominator <= 0:
        _refuse(f"The {what} divides by zero.")
    return _time(Fraction(int(match.group(1)), denominator), what, allow_negative=allow_negative)


def _read_fcpxml(root, name: str, base: Path) -> Timeline:
    timeline = Timeline(name, "fcpxml")
    formats, assets, effects, compounds = {}, {}, {}, set()
    resources = root.find("resources")
    for element in (resources if resources is not None else []):
        tag, ident = _tag(element), element.get("id", "")
        if tag == "format":
            formats[ident] = element
        elif tag == "asset":
            source = element.get("src") or ""
            rep = element.find("media-rep")
            if not source and rep is not None:
                source = rep.get("src", "")
            assets[ident] = {
                "media": _media_path(source, base) if source else "",
                "name": element.get("name", ""), "start": _rt(element.get("start"), "media start"),
                "duration": _rt(element.get("duration"), "media length") or None,
                "has_video": element.get("hasVideo", "0") == "1", "has_audio": element.get("hasAudio", "0") == "1",
                "format": element.get("format", "")}
        elif tag == "effect":
            effects[ident] = element.get("name", "")
        elif tag == "media":
            compounds.add(ident)
    sequence = None
    for element in root.iter():
        if _tag(element) == "sequence":
            sequence = element
            break
    if sequence is None:
        _refuse("The FCPXML holds no project or sequence.")
    projects = [element for element in root.iter() if _tag(element) == "project"]
    if len(projects) > 1:
        timeline.note(f"The FCPXML holds {len(projects)} projects; only the first was imported.")
    fmt = formats.get(sequence.get("format", ""))
    if fmt is not None:
        frame = fmt.get("frameDuration")
        if frame:
            seconds = _rt(frame, "frame length")
            if seconds > 0:
                timeline.rate = _nice_rate(1 / seconds)
        for key in ("width", "height"):
            value = fmt.get(key)
            if value and value.isdigit():
                setattr(timeline, key, int(value))
    spine = sequence.find("spine")
    if spine is None:
        _refuse("The FCPXML sequence has no spine (no clips).")
    state = {"number": 0}

    def track_for(kind: str, lane: int) -> TimelineTrack:
        if kind == "Video":
            index = lane + 1 if lane >= 0 else 1
            return timeline.track(f"V{index}", "Video")
        return timeline.track(f"A{max(1, abs(lane))}", "Audio")

    def markers_of(element, timeline_start: Fraction, local_start: Fraction) -> None:
        for marker in element:
            tag = _tag(marker)
            if tag not in ("marker", "chapter-marker"):
                continue
            at = timeline_start + _rt(marker.get("start"), "marker time", allow_negative=True) - local_start
            if at < 0:
                continue
            color = "blue" if tag == "chapter-marker" else "red" if marker.get("completed") == "0" else "purple"
            timeline.markers.append(TimelineMarker(at, _rt(marker.get("duration"), "marker length"),
                                                   (marker.get("value") or "Marker")[:200], color,
                                                   (marker.get("note") or "")[:2000]))

    def effects_of(element, number, clip_name) -> None:
        for child in element:
            tag = _tag(child)
            if tag in ("filter-video", "filter-audio"):
                timeline.left_out_effect(child.get("name") or effects.get(child.get("ref", ""), "") or tag, number,
                                         clip_name)
            elif tag.startswith("adjust-") and tag not in ("adjust-volume",):
                timeline.left_out_effect(tag[7:].replace("-", " ").title() + " adjustment", number, clip_name)
            elif tag == "adjust-volume" and child.get("amount", "0dB") not in ("0dB", "0"):
                timeline.left_out_effect("Volume adjustment", number, clip_name)

    def speed_of(element, number) -> float:
        time_map = element.find("timeMap")
        if time_map is None:
            return 1.0
        points = [(_rt(point.get("time"), "speed point"), _rt(point.get("value"), "speed point"))
                  for point in time_map.findall("timept")]
        if len(points) < 2 or points[-1][0] <= points[0][0]:
            timeline.note(f"Clip {number} has a speed change Cutroom could not read; it came in at normal speed.")
            return 1.0
        if len(points) > 2:
            timeline.note(f"Clip {number} has a speed ramp; it came in at one average speed.")
        speed = float((points[-1][1] - points[0][1]) / (points[-1][0] - points[0][0]))
        if speed <= 0:
            timeline.note(f"Clip {number} plays backwards or is frozen; it came in at normal speed.")
            return 1.0
        return speed

    def add_item(element, timeline_start: Fraction, lane: int) -> None:
        tag = _tag(element)
        duration = _rt(element.get("duration"), "clip length")
        local_start = _rt(element.get("start"), "clip start", allow_negative=True)
        state["number"] += 1
        number = state["number"]
        clip_name = (element.get("name") or "")[:200]
        if tag in ("asset-clip", "clip", "video", "audio"):
            asset_ref, media_local, inner = element.get("ref", ""), local_start, element
            audio_only = tag == "audio"
            if tag == "clip":
                inner = next((child for child in element if _tag(child) in ("video", "audio", "asset-clip")), None)
                if inner is None:
                    timeline.note(f"Clip {number} ({clip_name or 'unnamed'}) holds no media; it was left out.")
                    return
                asset_ref = inner.get("ref", "")
                audio_only = _tag(inner) == "audio"
                # Media time at the clip's start: the inner item's own start, moved by where the clip starts in it.
                media_local = _rt(inner.get("start"), "clip start", allow_negative=True) + local_start - \
                    _rt(inner.get("offset"), "clip offset", allow_negative=True)
            asset = assets.get(asset_ref)
            if asset is None:
                kind = "an effect or generator" if asset_ref in effects else "unknown media"
                timeline.note(f"Clip {number} ({clip_name or 'unnamed'}) uses {kind}; it was left out.")
                return
            if not asset["media"]:
                timeline.note(f"Clip {number} names media that is not a file on this computer; it was left out.")
                return
            speed = speed_of(element, number)
            source_in = media_local - asset["start"]
            if source_in < 0:
                source_in = Fraction(0)
            has_video = asset["has_video"] and not audio_only and element.get("srcEnable") != "audio"
            kind = "Video" if has_video else "Audio"
            sound = has_video and asset["has_audio"] and element.get("srcEnable") != "video" and \
                element.get("audioRole", "x") != ""
            clip = TimelineClip(kind, asset["media"], "" if clip_name == asset["name"] else clip_name,
                                timeline_start, source_in, duration, speed, element.get("enabled", "1") != "0",
                                sound, asset["duration"], asset["has_video"], asset["has_audio"])
            if duration > 0:
                track_for(kind, lane).clips.append(clip)
            effects_of(element, number, clip_name)
            markers_of(element, timeline_start, local_start)
        elif tag in ("ref-clip", "mc-clip", "sync-clip", "title", "generator"):
            what = {"ref-clip": "a compound clip", "mc-clip": "a multicam clip", "sync-clip": "a synchronized clip",
                    "title": "a title", "generator": "a generator"}[tag]
            timeline.note(f"Clip {number} ({clip_name or 'unnamed'}) is {what}, which Cutroom does not import yet; "
                          "it was left out.")
        connected(element, timeline_start, local_start)

    def connected(parent, parent_start: Fraction, parent_local: Fraction) -> None:
        for child in parent:
            tag = _tag(child)
            if child.get("lane") is None or tag in ("marker", "chapter-marker"):
                continue
            try:
                lane = int(child.get("lane"))
            except ValueError:
                _refuse("A clip's lane is not a whole number.")
            at = parent_start + _rt(child.get("offset"), "clip offset", allow_negative=True) - parent_local
            if at < 0:
                timeline.note("A connected clip before the start of the timeline was left out.")
                continue
            if tag == "spine":
                walk(child, at, lane, first_offset=None)
            elif tag == "transition":
                continue
            else:
                add_item(child, at, lane)

    def walk(spine, start: Fraction, lane: int, *, first_offset) -> None:
        items = list(spine)
        if first_offset is None:
            offsets = [item.get("offset") for item in items if item.get("offset") is not None and
                       item.get("lane") is None]
            first_offset = _rt(offsets[0], "clip offset", allow_negative=True) if offsets else Fraction(0)
        cursor = start
        for item in items:
            tag = _tag(item)
            if item.get("lane") is not None:
                continue  # Connected to the spine itself: not in FCPXML; ignored.
            if item.get("offset") is not None:
                cursor = start + _rt(item.get("offset"), "clip offset", allow_negative=True) - first_offset
            if cursor < 0:
                _refuse("A clip starts before the beginning of the timeline. Cutroom does not read the file.")
            duration = _rt(item.get("duration"), "clip length")
            if tag == "gap":
                connected(item, cursor, _rt(item.get("start"), "gap start", allow_negative=True))
                markers_of(item, cursor, _rt(item.get("start"), "gap start", allow_negative=True))
            elif tag == "transition":
                name_text = item.get("name") or effects.get(next((c.get("ref", "") for c in item
                                                                   if _tag(c) == "filter-video"), ""), "")
                cut = cursor + duration / 2
                if "dissolve" in name_text.lower():
                    track_for("Video", lane).dissolves.append((cut, duration, "center"))
                else:
                    timeline.note(f"A {name_text or 'custom'} transition at {_clock(cut)} was left out "
                                  "(a straight cut).")
                continue  # A transition overlaps its neighbours: it takes no time of its own.
            else:
                add_item(item, cursor, lane)
            cursor += duration

    tc_start = sequence.get("tcStart")
    walk(spine, Fraction(0), 0, first_offset=_rt(tc_start, "sequence start") if tc_start else None)
    return timeline


# ----------------------------------------------------------------------------------------------- CMX 3600 EDL
_TC = r"(\d{1,2}[:;.]\d{2}[:;.]\d{2}[:;.,]\d{2,3})"
_EVENT = re.compile(r"^\s*(\d{1,6})\s+(\S+)\s+(\S+)\s+(C|D|W\d{3}|KB|K|K\s+O)\s+(\d{1,4})?\s*"
                    + r"\s+".join([_TC] * 4) + r"\s*$", re.IGNORECASE)
_M2 = re.compile(r"^\s*M2\s+(\S+)\s+(-?\d+(?:\.\d+)?)\s+" + _TC, re.IGNORECASE)


def _tc_frames(text: str, base: int, drop: bool) -> int:
    parts = [int(part) for part in re.split(r"[:;.,]", text)]
    hours, minutes, seconds, frames = parts
    if minutes > 59 or seconds > 59 or frames >= base:
        _refuse(f"The timecode {text} is not valid at {base} frames per second.")
    total = ((hours * 60 + minutes) * 60 + seconds) * base + frames
    if drop:
        dropped = 2 * round(base / 30)
        total_minutes = hours * 60 + minutes
        total -= dropped * (total_minutes - total_minutes // 10)
    return total


def _read_edl(text: str, name: str, base: Path, media_folder: Path | None, default_rate=None) -> Timeline:
    timeline = Timeline(name, "edl")
    drop = bool(re.search(r"^\s*FCM:\s*DROP", text, re.MULTILINE | re.IGNORECASE))
    timeline.rate = Fraction(30000, 1001) if drop else None
    events = []          # dicts in file order
    current = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.upper().startswith("TITLE:"):
            continue
        if stripped.upper().startswith("FCM:"):
            continue
        match = _EVENT.match(line)
        if match:
            number, reel, channel, kind, length, s_in, s_out, r_in, r_out = match.groups()
            current = {"number": number, "reel": reel, "channel": channel.upper(), "kind": kind.upper(),
                       "length": int(length) if length else 0, "tc": (s_in, s_out, r_in, r_out), "drop": drop,
                       "clip_name": "", "file": "", "speed": None, "locators": []}
            events.append(current)
            continue
        m2 = _M2.match(line)
        if m2 and current is not None:
            current["speed"] = float(_number(m2.group(2), "speed"))
            continue
        comment = re.match(r"^\*\s*(FROM CLIP NAME|SOURCE FILE|LOC)\s*:\s*(.*)$", stripped, re.IGNORECASE)
        if comment and current is not None:
            key, value = comment.group(1).upper(), comment.group(2).strip()
            if key == "FROM CLIP NAME":
                current["clip_name"] = value[:200]
            elif key == "SOURCE FILE":
                current["file"] = value
            else:
                current["locators"].append(value)
    if not events:
        _refuse("The EDL holds no events Cutroom can read.")
    rate = timeline.rate
    if rate is None:
        rate = Fraction(default_rate) if default_rate else Fraction(30)
        timeline.note(f"The EDL does not say its frame rate; its timecode was read at {float(rate):g} frames per "
                      "second (non-drop), the project's rate. Use Sequence Settings if the original was different.")
        timeline.rate = rate
    tc_base = round(float(rate))
    clips = []
    for event in events:
        s_in, s_out, r_in, r_out = (Fraction(_tc_frames(tc, tc_base, event["drop"])) / rate for tc in event["tc"])
        if s_out < s_in or r_out < r_in:
            _refuse(f"Event {event['number']} ends before it starts. Cutroom does not read the file.")
        event["times"] = (s_in, s_out, r_in, r_out)
    hours = min(int(re.split(r"[:;.,]", event["tc"][2])[0]) for event in events)
    hour = Fraction(_tc_frames(f"{hours:02d}:00:00:00", tc_base, drop)) / rate if hours else Fraction(0)
    if hour:
        timeline.note(f"The record timecode starts at {hours:02d}:00:00:00; the sequence starts at 0.")
    cache = {}
    for event in events:
        s_in, s_out, r_in, r_out = event["times"]
        if r_out == r_in:
            continue  # The outgoing side of a dissolve (no length of its own).
        reel = event["reel"]
        channel = event["channel"]
        if reel.upper() in ("BL", "BLK", "BLACK"):
            continue
        picture = "V" in channel or channel == "B"
        audio_channels = [part for part in re.findall(r"A\d*", channel.replace("AA", "A1A2"))] if "A" in channel \
            else []
        if channel == "B":
            audio_channels = ["A"]
        duration = r_out - r_in
        speed = 1.0
        if event["speed"] is not None:
            if event["speed"] <= 0:
                timeline.note(f"Event {event['number']} plays backwards or is frozen; it came in at normal speed.")
            else:
                speed = event["speed"] / float(rate)
        media = _edl_media(event, base, media_folder, cache, timeline)
        label = event["clip_name"] if event["clip_name"] and Path(event["clip_name"]).name != Path(media).name \
            else ""
        start = r_in - hour
        if picture:
            clip = TimelineClip("Video", media, label, start, s_in, duration, speed, True, bool(audio_channels),
                                has_video=True, has_audio=True if audio_channels else None, reel=reel)
            clips.append(("V", clip))
            if event["kind"] == "D" and event["length"]:
                timeline.track("V", "Video").dissolves.append((start, Fraction(event["length"]) / rate, "start"))
            elif event["kind"].startswith("W") or event["kind"].startswith("K"):
                timeline.note(f"Event {event['number']} has a wipe or key; it came in as a straight cut.")
        else:
            for audio_channel in audio_channels:
                track = "A2" if audio_channel in ("A2",) else "A1" if audio_channel in ("A", "A1") else audio_channel
                clips.append((track, TimelineClip("Audio", media, label, start, s_in, duration, speed, True, False,
                                                  has_audio=True, reel=reel)))
        for locator in event["locators"]:
            loc = re.match(r"^" + _TC + r"\s+(\w+)?\s*(.*)$", locator)
            if loc:
                at = Fraction(_tc_frames(loc.group(1), tc_base, event["drop"])) / rate - hour
                if at >= 0:
                    timeline.markers.append(TimelineMarker(at, Fraction(0), (loc.group(3) or "Marker")[:200]
                                                           or "Marker", _otio_color(loc.group(2))))
    for track_name, clip in clips:
        timeline.track(track_name, "Video" if track_name == "V" else "Audio").clips.append(clip)
    return timeline


def _edl_media(event, base: Path, media_folder: Path | None, cache: dict, timeline: Timeline) -> str:
    """The media file of an EDL event: its SOURCE FILE comment if that file exists, else a search of the chosen
    media folder for the clip name or the reel; a file not found keeps its best-guess path (a missing item)."""
    key = (event["reel"], event["clip_name"], event["file"])
    if key in cache:
        return cache[key]
    named = _media_path(event["file"], base) if event["file"] else ""
    found = named if named and os.path.isfile(named) else ""
    if not found and media_folder is not None:
        found = _search_folder(media_folder, event["clip_name"], event["reel"])
    if not found and event["clip_name"] and os.path.isfile(base / event["clip_name"]):
        found = os.path.normpath(str(base / event["clip_name"]))
    if not found:
        found = named or os.path.normpath(str((media_folder or base) / (event["clip_name"] or event["reel"])))
    cache[key] = found
    return found


def _search_folder(folder: Path, clip_name: str, reel: str) -> str:
    from edl import reel_name
    wanted = Path(clip_name).name.lower() if clip_name else ""
    stems = []
    looked = 0
    for root, _dirs, files in os.walk(folder):
        for file_name in files:
            looked += 1
            if looked > MAX_SEARCH_FILES:
                break
            path = os.path.join(root, file_name)
            if wanted and file_name.lower() == wanted:
                return os.path.normpath(path)
            if reel and (Path(file_name).stem.upper() == reel.upper() or reel_name(file_name) == reel.upper()):
                stems.append(path)
        if looked > MAX_SEARCH_FILES:
            break
    return os.path.normpath(stems[0]) if stems else ""


# ----------------------------------------------------------------------------------------------- auto-editor
def _read_auto_editor(data, name: str, base: Path) -> Timeline:
    """auto-editor's timeline JSON. Version 3 ("v" / "a" layers of {src, start, dur, offset, speed} in frames of
    "timebase") and version 1 ({"source", "chunks": [[start, end, speed]]}) as Cutroom understands them; the schema
    could not be checked against auto-editor itself offline (the report says so)."""
    timeline = Timeline(name, "auto-editor")
    if not isinstance(data, dict):
        _refuse("The JSON is not an auto-editor timeline.")
    timeline.note("auto-editor's format was read as Cutroom understands it (versions 3 and 1); it could not be "
                  "checked against auto-editor itself.")
    version = str(data.get("version", ""))
    sources = data.get("sources") if isinstance(data.get("sources"), dict) else {}
    if version.startswith("1") and "chunks" in data:
        timeline.rate = Fraction(30)
        timeline.note("A version 1 auto-editor file does not give its frame rate; 30 frames per second was used.")
        media = _media_path(str(data.get("source") or ""), base)
        if not media:
            _refuse("The auto-editor file names no source media.")
        cursor = Fraction(0)
        for chunk in data.get("chunks") or []:
            if not isinstance(chunk, list) or len(chunk) != 3:
                _refuse("An auto-editor chunk is not [start, end, speed].")
            start, end = (_time(_number(value, "chunk time"), "chunk time") for value in chunk[:2])
            speed = float(_number(chunk[2], "chunk speed"))
            if end < start:
                _refuse("An auto-editor chunk ends before it starts.")
            if speed <= 0 or speed >= 99999:
                continue
            duration = (end - start) / timeline.rate / Fraction(speed).limit_denominator(10000)
            clip = TimelineClip("Video", media, "", cursor, start / timeline.rate, duration, speed, True, True,
                                has_video=True, has_audio=True)
            if duration > 0:
                timeline.track("V1", "Video").clips.append(clip)
            cursor += duration
        return timeline
    if "v" not in data and "a" not in data:
        _refuse("The JSON is neither an OpenTimelineIO nor an auto-editor timeline.")
    timebase = data.get("timebase", "30/1")
    try:
        timeline.rate = _nice_rate(Fraction(str(timebase))) or Fraction(30)
    except (ValueError, ZeroDivisionError):
        _refuse("The auto-editor timebase is not a frame rate.")
    rate = Fraction(str(timebase)) if "/" in str(timebase) else timeline.rate
    resolution = data.get("resolution")
    if isinstance(resolution, list) and len(resolution) == 2 and all(type(v) is int for v in resolution):
        timeline.width, timeline.height = resolution
    for key, kind in (("v", "Video"), ("a", "Audio")):
        layers = data.get(key) or []
        if not isinstance(layers, list):
            _refuse("An auto-editor layer list is not a list.")
        for index, layer in enumerate(layers, start=1):
            track = timeline.track(f"{kind[0]}{index}", kind)
            for item in layer if isinstance(layer, list) else []:
                if not isinstance(item, dict):
                    continue
                src = str(item.get("src", ""))
                src = str(sources.get(src, src))
                media = _media_path(src, base)
                if not media:
                    timeline.note(f"An auto-editor {kind.lower()} item has no source file; it was left out.")
                    continue
                start = _time(_number(item.get("start", 0), "clip start"), "clip start") / rate
                duration = _time(_number(item.get("dur", 0), "clip length"), "clip length") / rate
                offset = _time(_number(item.get("offset", 0), "clip offset"), "clip offset") / rate
                speed = float(_number(item.get("speed", 1), "clip speed"))
                if speed <= 0:
                    speed = 1.0
                    timeline.note("An auto-editor item had no speed; it came in at normal speed.")
                # "offset" counts timeline frames at the clip's speed in auto-editor 3: media time = offset x speed.
                clip = TimelineClip(kind, media, "", start, offset * Fraction(speed).limit_denominator(10000),
                                    duration, speed, True, False,
                                    has_video=True if kind == "Video" else None,
                                    has_audio=True if kind == "Audio" else None)
                if item.get("volume") not in (None, 1, 1.0):
                    timeline.left_out_effect("Volume", 0, Path(media).name)
                if duration > 0:
                    track.clips.append(clip)
    return timeline


# ----------------------------------------------------------------------------------------------- AAF
def aaf_available() -> bool:
    try:
        import aaf2  # noqa: F401 - optional, MIT licence; never installed by Cutroom
    except ImportError:
        return False
    return True


def _read_aaf(path: Path) -> Timeline:
    if not aaf_available():
        _refuse(AAF_MISSING)
    size = path.stat().st_size
    if size > MAX_BYTES:
        _refuse(f"The file is {size / 1048576:.0f} MB. Cutroom reads timeline files of up to "
                f"{MAX_BYTES // 1048576} MB.")
    import aaf2
    timeline = Timeline(path.stem or "Imported timeline", "aaf")
    timeline.note("AAF was read with pyaaf2: only source clips on the top composition's timeline slots came in.")
    with aaf2.open(str(path), "r") as handle:
        compositions = list(handle.content.toplevel())
        if not compositions:
            _refuse("The AAF holds no top-level composition.")
        composition = compositions[0]
        counts = {"Video": 0, "Audio": 0}
        for slot in composition.slots:
            kind = "Video" if str(getattr(slot, "media_kind", "")).lower() == "picture" else \
                "Audio" if str(getattr(slot, "media_kind", "")).lower() == "sound" else ""
            if not kind:
                continue
            rate = _nice_rate(float(slot.edit_rate)) or Fraction(25)
            timeline.rate = timeline.rate or rate
            counts[kind] += 1
            track = timeline.track(f"{kind[0]}{counts[kind]}", kind)
            segment = slot.segment
            components = list(segment.components) if hasattr(segment, "components") else [segment]
            cursor = Fraction(0)
            for component in components:
                length = Fraction(int(getattr(component, "length", 0) or 0)) / rate
                if length < 0:
                    _refuse("An AAF component has a negative length.")
                if type(component).__name__ == "SourceClip":
                    media = ""
                    try:
                        for locator in component.walk():
                            pass
                    except Exception:  # noqa: BLE001 - pyaaf2 walks vary by version
                        pass
                    try:
                        mob = component.mob
                        descriptor = getattr(mob, "descriptor", None)
                        locators = list(getattr(descriptor, "locator", []) or []) if descriptor is not None else []
                        if locators:
                            media = _media_path(str(locators[0]["URLString"].value), path.parent)
                        name = str(getattr(mob, "name", "") or "")
                    except Exception:  # noqa: BLE001
                        name = ""
                    if not media:
                        media = os.path.normpath(str(path.parent / (name or "missing media")))
                    start = Fraction(int(getattr(component, "start", 0) or 0)) / rate
                    track.clips.append(TimelineClip(kind, media, name[:200], cursor, start, length,
                                                    has_video=kind == "Video" or None,
                                                    has_audio=kind == "Audio" or None))
                elif type(component).__name__ not in ("Filler",):
                    timeline.note(f"An AAF {type(component).__name__} was left out.")
                cursor += length
    return timeline


# ----------------------------------------------------------------------------------------------- into Cutroom
def _canonical_fps(rate: Fraction | None, fallback):
    from frame_rate import canonical_rate
    if rate is None:
        return fallback
    try:
        return canonical_rate(rate.numerator if rate.denominator == 1 else f"{rate.numerator}/{rate.denominator}")
    except ValueError:
        return fallback


def _even(value: int, fallback: int) -> int:
    if type(value) is not int or not 16 <= value <= 7680:
        return fallback
    return value + (value % 2)


def _media_type(path: str, clip_uses) -> str:
    if Path(path).suffix.lower() in IMAGE_SUFFIXES:
        return "Image"
    return "Video" if any(clip.kind == "Video" or clip.has_video for clip in clip_uses) else "Audio"


def merge_linked_sound(timeline: Timeline) -> None:
    """A picture clip and a sound clip of the same media at the same times (within a frame) become one Cutroom clip
    that plays its own sound - how other editors keep linked sound; audio tracks left empty by it are dropped."""
    frame = 1 / (timeline.rate or Fraction(30))
    video = [clip for track in timeline.tracks if track.kind == "Video" for clip in track.clips]
    index = {}
    for clip in video:
        index.setdefault(os.path.normcase(clip.media), []).append(clip)
    emptied = []
    for track in timeline.tracks:
        if track.kind != "Audio" or not track.clips:
            continue
        kept = []
        for clip in track.clips:
            partner = next((other for other in index.get(os.path.normcase(clip.media), [])
                            if not getattr(other, "_merged", False) and abs(other.start - clip.start) <= frame
                            and abs(other.source_in - clip.source_in) <= frame
                            and abs(other.duration - clip.duration) <= frame
                            and abs(other.speed - clip.speed) < 1e-6), None)
            if partner is None:
                kept.append(clip)
                continue
            partner.sound = True
            partner.has_audio = True
            partner._merged = True
        if not kept:
            emptied.append(track)
        track.clips = kept
    timeline.tracks = [track for track in timeline.tracks if track not in emptied]


def build_sequence(project, timeline: Timeline, probed: dict, report: list[str]) -> str:
    """Add the timeline to ``project`` as a new active sequence (the caller's one change). ``probed`` maps a media
    path (normcase) to a probed Source or an error text. Returns the new sequence's name."""
    from project import (MAX_SEQUENCES, MAX_TIME_MS, SEQUENCE_FIELDS, Clip, Marker, Project, Source, Track,
                         new_id, normalized_path)
    title = (timeline.name.strip() or "Imported timeline")[:80].strip()
    names = project.sequence_names
    candidate, number = title, 2
    while candidate in names:
        suffix = f" {number}"
        candidate = title[:80 - len(suffix)] + suffix
        number += 1
    title = candidate
    if len(names) >= MAX_SEQUENCES:
        raise ValueError(f"A project holds at most {MAX_SEQUENCES} sequences.")
    fps = _canonical_fps(timeline.rate, project.fps)
    width, height = _even(timeline.width, project.width), _even(timeline.height, project.height)
    merge_linked_sound(timeline)
    # ---- media
    uses: dict[str, list[TimelineClip]] = {}
    for clip in timeline.clips:
        uses.setdefault(os.path.normcase(clip.media), []).append(clip)
    by_path = {normalized_path(source.path): source for source in project.sources if source.path}
    sources: dict[str, Source | None] = {}
    missing, unreadable = [], []
    for key, clips in uses.items():
        path = clips[0].media
        existing = by_path.get(normalized_path(path))
        if existing is not None:
            sources[key] = existing
            continue
        result = probed.get(key)
        if isinstance(result, Source):
            source = result
            source.id = new_id()
        elif isinstance(result, str):
            unreadable.append(f"{Path(path).name} ({result.rstrip('.')})")
            sources[key] = None
            continue
        else:
            media_type = _media_type(path, clips)
            has_video = media_type == "Image" or (media_type == "Video"
                                                  and any(c.kind == "Video" or c.has_video for c in clips))
            has_audio = media_type != "Image" and any(c.kind == "Audio" or c.sound or c.has_audio for c in clips)
            needed = max((round(c.source_in * 1000) + round(c.duration * Fraction(c.speed).limit_denominator(10000)
                                                              * 1000) for c in clips), default=1)
            known = max((round(c.media_duration * 1000) for c in clips if c.media_duration), default=0)
            source = Source(new_id(), str(Path(path).resolve(strict=False)), Path(path).name, media_type,
                            max(1, needed, known, 5000 if media_type == "Image" else 1), has_video,
                            has_audio or not has_video,
                            max((c.width for c in clips), default=0), max((c.height for c in clips), default=0))
            if not os.path.exists(path):
                source.warning = "Missing: not found when the timeline was imported. Use Relink."
                missing.append(Path(path).name)
        project.sources.append(source)
        by_path[normalized_path(source.path)] = source
        sources[key] = source
    # ---- the new sequence (becomes active), as Editor.add_sequence makes one
    blank = Project.new()
    blank.width, blank.height, blank.fps = width, height, fps
    order = names + [title]
    project.other_sequences[project.sequence_name] = project.sequence_record()
    for key in SEQUENCE_FIELDS:
        setattr(project, key, getattr(blank, key))
    project.sequence_name = title
    project.sequence_order = order
    project.tracks = []
    counts = {"Video": 0, "Audio": 0}
    placed: dict[str, list] = {}
    left_out = {"no media": 0, "kind": 0, "short": 0}

    def new_track(kind: str) -> Track:
        counts[kind] += 1
        track = Track(new_id() if counts[kind] > 2 else f"{kind[0].lower()}{counts[kind]}",
                      f"{kind[0]}{counts[kind]}", kind)
        project.tracks.append(track)
        placed[track.id] = []
        return track

    ordered = [t for t in timeline.tracks if t.kind == "Video"] + [t for t in timeline.tracks if t.kind == "Audio"]
    overflowed = 0
    track_of_clip = {}
    for kind in ("Video", "Audio"):
        own = [t for t in ordered if t.kind == kind]
        if not own:
            new_track(kind)
        for timeline_track in own:
            main = new_track(kind)
            extra: list[Track] = []
            for clip in sorted(timeline_track.clips, key=lambda c: c.start):
                source = sources.get(os.path.normcase(clip.media))
                if source is None:
                    left_out["no media"] += 1
                    continue
                if (kind == "Video" and not source.has_video) or (kind == "Audio" and not source.has_audio):
                    left_out["kind"] += 1
                    continue
                start_ms = round(clip.start * 1000)
                end_ms = round(clip.end * 1000)
                in_ms = round(clip.source_in * 1000)
                speed = float(clip.speed)
                if source.media_type in ("Image", "Graphic"):
                    speed = 1.0
                elif not .25 <= speed <= 4:
                    report.append(f"A clip at {_clock(clip.start)} plays at {speed * 100:.0f} %, outside Cutroom's "
                                  "25-400 %; it came in at 100 %.")
                    speed = 1.0
                speed = round(speed, 4)
                duration = max(1, end_ms - start_ms)
                if source.media_type not in ("Image", "Graphic"):
                    room = source.duration_ms - in_ms
                    if room <= 0:
                        left_out["short"] += 1
                        continue
                    if in_ms + (duration if speed == 1.0 else round(duration * speed)) > source.duration_ms:
                        duration = max(1, int(room / speed))
                        while duration > 1 and in_ms + (duration if speed == 1.0 else round(duration * speed)) > \
                                source.duration_ms:
                            duration -= 1
                if start_ms < 0 or start_ms + duration > MAX_TIME_MS:
                    left_out["short"] += 1
                    continue
                target = main
                for candidate_track in [main, *extra]:
                    clips_here = placed[candidate_track.id]
                    if clips_here and clips_here[-1].end_ms > start_ms:
                        overlap = clips_here[-1].end_ms - start_ms
                        if overlap <= 2 and clips_here[-1].duration_ms > overlap:  # Rounding: a millisecond or two.
                            clips_here[-1].duration_ms -= overlap
                            target = candidate_track
                            break
                        continue
                    target = candidate_track
                    break
                else:
                    target = new_track(kind)
                    extra.append(target)
                    overflowed += 1
                label = clip.name if clip.name and clip.name not in (source.name, Path(source.path).name) else ""
                label = re.sub(r"[\x00-\x1f]", " ", label)[:200]
                result = Clip(new_id(), source.id, target.id, start_ms, in_ms, duration, speed=speed,
                              label=label, enabled=bool(clip.enabled),
                              sound=bool(kind == "Audio" or (clip.sound and source.has_audio)))
                placed[target.id].append(result)
                project.clips.append(result)
                track_of_clip[result.id] = timeline_track
    if not any(t.kind == "Audio" for t in project.tracks):
        new_track("Audio")
    # ---- dissolves (a straight cut when Cutroom's cross dissolve does not fit)
    from transitions import add_transition, MAX_MS, MIN_MS
    for timeline_track in ordered:
        if timeline_track.kind != "Video":
            continue
        for cut, length, alignment in timeline_track.dissolves:
            cut_ms, length_ms = round(cut * 1000), round(length * 1000)
            frame_ms = 1000 / float(timeline.rate or 30)
            outgoing = incoming = None
            for clip in project.clips:
                if track_of_clip.get(clip.id) is not timeline_track:
                    continue
                if abs(clip.end_ms - cut_ms) <= frame_ms:
                    outgoing = clip
                if abs(clip.start_ms - cut_ms) <= frame_ms:
                    incoming = clip
            if outgoing is None or incoming is None or outgoing.track_id != incoming.track_id \
                    or outgoing.end_ms != incoming.start_ms:
                report.append(f"The dissolve at {_clock(cut)} was left as a straight cut: it is not between two "
                              "touching clips.")
                continue
            length_ms = min(MAX_MS, max(MIN_MS, length_ms))
            try:
                add_transition(project, outgoing.id, incoming.id, "cross_dissolve", length_ms, alignment)
            except ValueError as error:
                report.append(f"The dissolve at {_clock(cut)} was left as a straight cut: {error}")
    # ---- markers
    for marker in sorted(timeline.markers, key=lambda m: m.start):
        position = round(marker.start * 1000)
        if not 0 <= position <= MAX_TIME_MS:
            continue
        duration = max(0, min(round(marker.duration * 1000), MAX_TIME_MS - position))
        name = re.sub(r"[\x00]", "", marker.name) or "Marker"
        project.markers.append(Marker(new_id(), position, name, marker.color if marker.color in MARKER_COLORS
                                      else "purple", duration, marker.comment.replace("\0", "")))
    # ---- the report's own lines
    if overflowed:
        report.append(f"{overflowed} clip{'s' * (overflowed != 1)} overlapped others on the same track and went to "
                      "new tracks above.")
    if left_out["kind"]:
        report.append(f"{left_out['kind']} clip{'s' * (left_out['kind'] != 1)} had no picture or sound of the kind "
                      "their track needs and were left out.")
    if left_out["short"]:
        report.append(f"{left_out['short']} clip{'s' * (left_out['short'] != 1)} started past the end of their "
                      "media and were left out.")
    if unreadable:
        report.append(f"{len(unreadable)} media file{'s' * (len(unreadable) != 1)} could not be read and their "
                      f"clips were left out: {', '.join(unreadable[:10])}.")
    if missing:
        report.append(f"{len(missing)} media file{'s were' if len(missing) != 1 else ' was'} not found; "
                      f"{'they are' if len(missing) != 1 else 'it is'} in the Media Bin as missing. Use Relink: "
                      f"{', '.join(missing[:10])}{' ...' if len(missing) > 10 else ''}.")
    return title


def import_timeline(editor, path, media_folder=None, probe=None) -> str:
    """Read ``path`` and add it to the editor's project as a new active sequence in ONE undo step. ``probe(path)``
    (the window's, after the owner confirmed) returns a Source for a media file that exists; without it the media
    is described from the timeline alone. The report's sentences are left in ``editor.last_import_report``.
    Returns the new sequence's name (its id)."""
    timeline = read_timeline(path, media_folder, editor.project.frame_rate)
    probe = probe or getattr(editor, "media_probe", None)
    probed = {}
    if probe is not None:
        for media in timeline.media_files():
            if os.path.isfile(media):
                try:
                    probed[os.path.normcase(media)] = probe(media)
                except Exception as error:  # noqa: BLE001 - one unreadable file never stops the import
                    probed[os.path.normcase(media)] = str(error) or type(error).__name__
    extra: list[str] = []
    name = editor._change(lambda project: build_sequence(project, timeline, probed, extra))
    editor.last_import_report = timeline.report() + extra
    return name


__all__ = ["AAF_MISSING", "FILE_FILTER", "InterchangeError", "MAX_BYTES", "Timeline", "TimelineClip",
           "TimelineMarker", "TimelineTrack", "aaf_available", "build_sequence", "import_timeline",
           "merge_linked_sound", "parse_json", "parse_xml", "read_timeline"]
