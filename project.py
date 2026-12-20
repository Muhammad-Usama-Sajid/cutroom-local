"""UI-independent project data and reversible Core Editor operations.

Timeline and source positions use integer milliseconds. A sequence's explicit
CFR output rate is separate from a source's (possibly variable) frame rate.
Video clips carry their original sound, so every picture edit also edits it.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from fractions import Fraction
from itertools import chain, compress
import math
from operator import add, and_, attrgetter, is_, is_not, not_
import os
import re
from pathlib import Path
import sys
import unicodedata
from typing import Any, TypeVar
from uuid import uuid4

from colour_management import COLOR_INPUTS
from edit_plan import AutoEditPlan, plan_from_dict, validate_protected_ranges
from frame_rate import canonical_rate, frame_rate
from history_patch import HistoryMismatch, HistoryStep, apply_patch, make_patch
from composition_data import validation_scope
from effects import (
    EFFECT_SPECS, MAX_KEYFRAMES, Effect, Graphic, Keyframe, effect_from_dict, graphic_from_dict,
    new_effect, validate_effects, validate_graphic, effect_value,
)


PROJECT_FORMAT = "cutroom-local-project"
# Schema history. 9: clip speed_interpolation; 10: audio buses; 11: source transcript_words (per-word timings);
# 12: clip subject_mask; 13: project brand_kit (the Brand Kit and version it applied); 14: source sound_type (the
# kind of sound) and the sequence's master_gain_db; 15: marker color, duration_ms and comment; 16: the project's
# islamic_video setting (nasheeds.py); 17: source speakers (speaker turns and names, speakers.py); 18: an
# effect's rig (effect packages, parameter links and baked expressions, effect_packages.py), and the project's
# broll_inserts (each B-roll insert the owner approved, broll.py); 19: a graphic's emphasis_words and
# emphasis_color (key words of a word-by-word caption, caption_emphasis.py); 20: a source's color_input (its input
# colour space chosen in the Media Bin, colour_management.py); 21: a Kanzul Iman caption clip's quran_line (the
# verse, the verified words and the words the owner kept for "Only the recited part", quran_captions.py). Every
# older version opens: a field it lacks takes its default.
SCHEMA_VERSION = 21
ISLAMIC_MODES = ("", "on", "off")  # Project.islamic_video: "" = automatic (nasheeds.is_islamic).
# A marker's colours (Marker.color; ui_theme tokens "marker.<colour>"); the first is the default.
MARKER_COLORS = ("purple", "red", "orange", "yellow", "green", "cyan", "blue", "pink")
# The title-safe margin (rules_engine's starter rule "Text keeps the safe margins"): a share of the frame.
TITLE_SAFE = 0.05
_DEFAULT_XY = (Graphic.x, Graphic.y)  # Where a Graphic is when nobody placed it (effects.Graphic's defaults).


def _title_safe(graphic: Graphic, project) -> Graphic:
    """A new text graphic nobody placed (still at effects.Graphic's default x / y) starts inside the title-safe
    margin of this sequence's size: 80 x 80 px is inside it up to 1600 px, but at 1080p (96 x 54 px) it reached
    into the margin and every such title broke the readability rule. Text placed on purpose is left where it is."""
    if graphic.kind == "text" and (graphic.x, graphic.y) == _DEFAULT_XY:
        safe_x, safe_y = round(float(project.width) * TITLE_SAFE, 1), round(float(project.height) * TITLE_SAFE, 1)
        if graphic.x < safe_x:
            graphic.x = safe_x
        if graphic.y < safe_y:
            graphic.y = safe_y
    return graphic
MAX_MARKER_COMMENT = 2000
SUBJECT_MASK_KEYS = {"key", "in_ms", "duration_ms", "rate", "width", "height"}
SPEED_INTERPOLATIONS = ("sampling", "blend", "flow")  # repeat frames / blend neighbours / motion-compensated
BUS_DEFAULTS = {"gain_db": 0.0, "pan": 0.0, "muted": False}  # An audio bus (submix) between its tracks and the master.
MAX_SEQUENCES = 50
# The per-sequence part of a project; the bin (sources) is shared by every sequence.
SEQUENCE_FIELDS = ("width", "height", "fps", "tracks", "clips", "markers", "timeline_in_ms", "timeline_out_ms",
                   "motion_blur_samples", "motion_blur_angle", "audio_buses", "master_gain_db")
# The kind of sound a media file holds (Source.sound_type; the Sound panel's buttons); "" = not chosen.
SOUND_TYPES = ("", "dialogue", "music", "effects", "ambience")
MASTER_GAIN_DB = (-60.0, 12.0)  # The sequence's master volume (Project.master_gain_db), after the buses.
CLIP_GAIN_DB = (-60.0, 24.0)    # A clip's own gain (Clip.audio_gain_db).
MAX_CAPTION_TEXT = 2000         # The longest caption text (subtitles.MAX_CUE_TEXT).
MAX_TIME_MS = 7 * 24 * 60 * 60 * 1000
MAX_ITEMS = 100_000
_T = TypeVar("_T")


def new_id() -> str:
    return uuid4().hex


def refuse_protected_timing(project, clip, action: str) -> None:
    """Raise ValueError when ``clip`` shows part of a protected source range (recitation, Arabic quotations: Media >
    Protected ranges) - such a part is never sped up, slowed down, ramped or reversed (docs/DECISIONS.md, the
    owner's recitation rule). ``action`` names the refused change in the sentence ("Changing the speed")."""
    source = next((item for item in project.sources if item.id == clip.source_id), None)
    if source is None or getattr(clip, "is_group", False) or not getattr(source, "protected_ranges", None):
        return
    for protected_start, protected_end in source.protected_ranges:
        if protected_start < clip.out_ms and protected_end > clip.in_ms:
            raise ValueError(f"{action} would change the timing of a protected part of {source.name} "
                             f"({protected_start / 1000:g} to {protected_end / 1000:g} s in the media). Protected "
                             "parts (recitation, quotations) keep their timing: split the clip first and change only "
                             "the parts outside them.")


# Protected parts on the timeline (helper BAYAN, the owner's request 109): nothing is put inside a protected part or
# over it - a motion title, a template or a generator is refused there like a motion overlay (motion_overlay.py), and
# an insert, a freeze frame or an intro never splits it, an overwrite never replaces it. The AI's other placements
# (any graphic, a sound effect, a piece of recitation) are held by rules_engine.protected_problems.
def refuse_protected_cover(project, start_ms: int, end_ms: int, what: str) -> None:
    """Raise ValueError when the timeline range [start_ms, end_ms) covers part of a protected part (recitation,
    quotations: broll.protected_spans). ``what`` names the refused thing in the sentence ("The title")."""
    from broll import protected_spans
    for first, last in protected_spans(project):
        if first < end_ms and start_ms < last:
            raise ValueError(f"{what} would cover a protected part (recitation or a quotation, {first / 1000:g} to "
                             f"{last / 1000:g} s on the timeline). Protected parts are never covered. Choose "
                             "another time.")


def refuse_protected_split(project, at_ms: int, what: str) -> None:
    """Raise ValueError when putting something in at ``at_ms`` (everything after it moves later) would split a
    protected part in two."""
    from broll import protected_spans
    for first, last in protected_spans(project):
        if first < at_ms < last:
            raise ValueError(f"{what} would split a protected part (recitation or a quotation, {first / 1000:g} to "
                             f"{last / 1000:g} s on the timeline). Protected parts are never split. Put it before "
                             "or after the part.")


def refuse_protected_overwrite(project, track_id: str, start_ms: int, end_ms: int) -> None:
    """Raise ValueError when overwriting [start_ms, end_ms) on ``track_id`` would replace part of a protected part
    shown by a clip on that track (that is a cut of the recitation)."""
    sources = {source.id: source for source in project.sources}
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if (clip.track_id != track_id or source is None or not source.protected_ranges or clip.is_group
                or not clip.enabled or clip.end_ms <= start_ms or clip.start_ms >= end_ms):
            continue
        speed = clip.speed or 1.0
        low = clip.in_ms + round((max(start_ms, clip.start_ms) - clip.start_ms) * speed)
        high = clip.in_ms + round((min(end_ms, clip.end_ms) - clip.start_ms) * speed)
        for first, last in source.protected_ranges:
            if first < high and last > low:
                raise ValueError(f"That would overwrite a protected part of {source.name} ({first / 1000:g} to "
                                 f"{last / 1000:g} s in the media). Protected parts are never cut or replaced.")


def normalized_path(path: str | os.PathLike[str]) -> str:
    """Use the same resolved, Windows case-normalized identity as the bin."""
    text = os.fspath(path)
    if not isinstance(text, str) or not text or "\0" in text:
        raise ValueError("Invalid source file path.")
    try:
        return os.path.normcase(str(Path(text).resolve(strict=False)))
    except (OSError, ValueError) as error:
        raise ValueError(f"Invalid source file path: {text}") from error


def _integer(value: object, label: str, minimum: int, maximum: int) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}.")


def _text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError(f"{label} must be nonempty text.")


def _validate_speakers(source) -> None:
    """A source's speaker turns and names (schema 17; speakers.py makes them)."""
    data = source.speakers
    if not isinstance(data, dict) or set(data) - {"turns", "names", "method"}:
        raise ValueError("Invalid speaker record.")
    if not data:
        return
    turns, names = data.get("turns", []), data.get("names", [])
    if (not isinstance(turns, list) or len(turns) > 100000 or not isinstance(names, list) or len(names) > 20
            or not isinstance(data.get("method", ""), str) or len(data.get("method", "")) > 80):
        raise ValueError("Invalid speaker record.")
    for name in names:
        if not isinstance(name, str) or not name.strip() or len(name) > 60 or "\0" in name or "\n" in name:
            raise ValueError("A speaker's name is one line of at most 60 characters.")
    for turn in turns:
        if (not isinstance(turn, list) or len(turn) != 4 or any(type(value) is not int for value in turn[:3])
                or not 0 <= turn[0] < turn[1] <= source.duration_ms or not 0 <= turn[2] < len(names)
                or type(turn[3]) not in (int, float) or not 0 <= turn[3] <= 1):
            raise ValueError("Invalid speaker turn.")


BROLL_TEXT_KEYS = ("clip_id", "anchor", "source_id", "asset_id", "name", "origin", "licence", "credit",
                   "method", "approved", "sequence")


def _validate_broll_inserts(inserts) -> None:
    """The project's recorded B-roll inserts (schema 18; broll.apply writes them)."""
    if not isinstance(inserts, list) or len(inserts) > MAX_ITEMS:
        raise ValueError("Invalid B-roll insert list.")
    allowed = set(BROLL_TEXT_KEYS) | {"at_ms", "duration_ms", "score"}
    for item in inserts:
        if not isinstance(item, dict) or set(item) != allowed:
            raise ValueError("Invalid B-roll insert record.")
        if any(not isinstance(item[key], str) or len(item[key]) > 500 or "\0" in item[key]
               for key in BROLL_TEXT_KEYS):
            raise ValueError("Invalid B-roll insert record.")
        if (type(item["at_ms"]) is not int or type(item["duration_ms"]) is not int or item["at_ms"] < 0
                or not 0 < item["duration_ms"] <= MAX_TIME_MS or type(item["score"]) not in (int, float)
                or not math.isfinite(item["score"])):
            raise ValueError("Invalid B-roll insert record.")


def _validate_marker_details(marker) -> None:
    """A marker's colour, length and comment (schema 15)."""
    if marker.color not in MARKER_COLORS:
        raise ValueError(f"A marker's colour must be one of: {', '.join(MARKER_COLORS)}.")
    _integer(marker.duration_ms, "Marker duration", 0, MAX_TIME_MS - marker.position_ms)
    if not isinstance(marker.comment, str) or "\0" in marker.comment or len(marker.comment) > MAX_MARKER_COMMENT:
        raise ValueError(f"A marker's comment must be text of at most {MAX_MARKER_COMMENT} characters.")


def nearest_marker(markers, position_ms: int, forward: bool = True):
    """The first marker after ``position_ms`` (forward) or the last one before it, or None (Shift+M / Ctrl+Shift+M)."""
    if forward:
        later = [marker for marker in markers if marker.position_ms > position_ms]
        return min(later, key=lambda marker: marker.position_ms, default=None)
    earlier = [marker for marker in markers if marker.position_ms < position_ms]
    return max(earlier, key=lambda marker: marker.position_ms, default=None)


_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]+")  # == ASCII isalnum or "_-"
_MASK_KEY = re.compile(r"[0-9a-f]{24}")


def _validate_subject_mask(record: object, source) -> None:
    """Clip.subject_mask: {} or a mask record of a video source (see Clip)."""
    if not isinstance(record, dict):
        raise ValueError("The clip's person mask record is invalid.")
    if not record:
        return
    if set(record) != SUBJECT_MASK_KEYS:
        raise ValueError("The clip's person mask record is incomplete.")
    if source.media_type != "Video":
        raise ValueError("Person masks belong to video clips.")
    if not isinstance(record["key"], str) or not _MASK_KEY.fullmatch(record["key"]):
        raise ValueError("The clip's person mask has an invalid name.")
    _integer(record["in_ms"], "Person mask start", 0, MAX_TIME_MS)
    _integer(record["duration_ms"], "Person mask length", 1, MAX_TIME_MS)
    for name in ("width", "height"):
        _integer(record[name], "Person mask size", 2, 4096)
    if not isinstance(record["rate"], str):
        raise ValueError("The clip's person mask rate is invalid.")
    try:
        rate = Fraction(record["rate"])
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("The clip's person mask rate is invalid.") from error
    if not 1 <= rate <= 480:
        raise ValueError("The clip's person mask rate is invalid.")


def _identifier(value: object, label: str) -> None:
    _text(value, label)
    # A compiled ASCII class replaces a per-character Python loop that cost
    # ~45 ms per edit on a 300-clip project (validate runs on every edit).
    if len(value) > 128 or not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{label} contains invalid characters.")


_SCALARS = frozenset((str, int, float, bool, type(None)))
_FIELD_NAMES: dict[type, tuple[str, ...]] = {}
_FIELD_SETS: dict[type, frozenset] = {}


def plain_data(value: Any) -> Any:
    """Equivalent of dataclasses.asdict() output, without its per-leaf deepcopy.

    asdict() deep-copies every immutable leaf and re-inspects fields for each
    object; to_dict() runs several times per edit (change detection, dirty
    state), measured ~13 ms per call on 300 clips. The produced structure is
    equal to asdict()'s; non-scalar leaves are still deep-copied.
    """
    cls = type(value)
    if cls in _SCALARS:
        return value
    names = _FIELD_NAMES.get(cls)
    if names is None and is_dataclass(value) and not isinstance(value, type):
        names = _FIELD_NAMES[cls] = tuple(item.name for item in fields(value))
    if names is not None:
        return {name: plain_data(getattr(value, name)) for name in names}
    if cls is list:
        return [plain_data(item) for item in value]
    if cls is dict:
        return {plain_data(key): plain_data(item) for key, item in value.items()}
    if cls is tuple:
        return tuple(plain_data(item) for item in value)
    if cls is _CopyOnWriteList:  # A project list while a change runs: read as it is now, nothing copied.
        return [plain_data(item) for item in list.__iter__(value)]
    if cls is _CopyOnWriteDict:
        return {plain_data(key): plain_data(item) for key, item in dict.items(value)}
    if isinstance(value, (list, tuple, dict)):
        return asdict(_Wrapper(value))["value"]  # Rare subclasses: exact asdict path.
    return deepcopy(value)


@dataclass
class _Wrapper:
    value: Any


_ROWS = {list}


def _scalar_rows(value: list) -> bool:
    """Is ``value`` a list of lists of scalars (transcript cues, word timings)? Checked at C speed."""
    return set(map(type, value)) == _ROWS and set(map(type, chain.from_iterable(value))) <= _SCALARS


def clone_data(value: Any) -> Any:
    """Fast equivalent of deepcopy() for project data trees.

    Project data is a tree of dataclasses, lists, dicts, tuples and immutable
    scalars without intentional sharing or cycles. deepcopy() (memo, reduce
    protocol) cost ~55 ms per edit on 300 clips; this rebuilds the same tree.
    Dataclass instances are created without __init__, exactly as deepcopy()
    does. Any other object falls back to deepcopy().
    """
    cls = type(value)
    if cls in _SCALARS:
        return value
    # Scalars are shared, not passed to clone_data again: the same copy, with a function call less per field.
    if cls is list:
        if len(value) > 32 and _scalar_rows(value):  # A transcript's 9 000 word cues: new rows, at C speed.
            return list(map(list, value))
        return [item if type(item) in _SCALARS else clone_data(item) for item in value]
    if cls is dict:
        return {key if type(key) in _SCALARS else clone_data(key): item if type(item) in _SCALARS else clone_data(item)
                for key, item in value.items()}
    if cls is tuple:
        return tuple(clone_data(item) for item in value)
    if cls is _CopyOnWriteList:  # A project list while a change runs (Editor._change): its records as they are now.
        return [clone_data(item) for item in list.__iter__(value)]
    if cls is _CopyOnWriteDict:
        return {key: clone_data(item) for key, item in dict.items(value)}
    names = _FIELD_NAMES.get(cls)
    if names is None and is_dataclass(value) and not isinstance(value, type):
        names = _FIELD_NAMES[cls] = tuple(item.name for item in fields(value))
    if names is not None and hasattr(value, "__dict__"):
        field_set = _FIELD_SETS.get(cls)
        if field_set is None:
            field_set = _FIELD_SETS[cls] = frozenset(names)
        attributes = value.__dict__
        if attributes.keys() <= field_set:
            copy = cls.__new__(cls)
            state = copy.__dict__
            state.update(attributes)  # Every scalar field at once; the other fields are copied below.
            for name in compress(attributes, map(not_, map(_SCALARS.__contains__, map(type, attributes.values())))):
                item = attributes[name]
                kind = type(item)
                if kind is list and not item:
                    state[name] = []
                elif kind is dict and not item:
                    state[name] = {}
                else:
                    state[name] = clone_data(item)
            return copy
        if all(name in field_set or name.startswith("_") for name in attributes):
            # Private attributes (Project's lookup indexes) are caches, not data: not copied.
            copy = cls.__new__(cls)
            copy.__dict__.update({name: item if type(item) in _SCALARS else clone_data(item)
                                  for name, item in attributes.items() if not name.startswith("_")})
            return copy
    return deepcopy(value)


# ----- Copy on write for Editor._change (the slow-path audit of 14 November 2026, item 5) -----
# A change used to copy the whole project first and check the whole result: 137 ms for one clip move with 1 200
# clips. Now the candidate project has its own lists, and a record (source, track, clip, marker) is copied only when
# the operation reaches it - by project.clip(id), an index or a loop. Untouched records stay shared with the
# committed project (which is never changed in place), a copy that ends up the same as its record is put back, and
# only the records the change made are checked again (_validate_change).

_RECORD_LISTS = ("sources", "tracks", "clips", "markers")


class _Fork:
    """The bookkeeping of one change: the committed records and the copy made of each one the operation reached."""
    __slots__ = ("originals", "copies", "lists", "rows")

    def __init__(self) -> None:
        self.originals: set[int] = set()  # id() of every record in the committed project's lists.
        self.copies: dict[int, tuple] = {}  # id(record or row) -> (its copy, the record or row)
        self.lists: list[_CopyOnWriteList] = []
        self.rows: list[tuple] = []  # (record copy, field name): a long list in a record, copied item by item.

    def take(self, items: list, index: int, item):
        pair = self.copies.get(id(item))
        if pair is None:
            pair = self.copies[id(item)] = (self._clone(item), item)
        list.__setitem__(items, index, pair[0])
        return pair[0]

    def copy_of(self, item):
        """The copy of a committed value of a dictionary (made the first time)."""
        pair = self.copies.get(id(item))
        if pair is None:
            pair = self.copies[id(item)] = (clone_data(item), item)
        return pair[0]

    def _clone(self, item):
        """clone_data(item), except that a record's long list (a transcript's 9 000 word cues) becomes a copy-on-write
        list too, its items copied when reached: reading a talk's source does not copy its whole transcript."""
        cls = type(item)
        state = getattr(item, "__dict__", None)
        field_set = _FIELD_SETS.get(cls)
        if state is None or field_set is None or not state.keys() <= field_set:
            return clone_data(item)
        long_lists = [name for name, value in state.items() if type(value) is list and len(value) > 32]
        if not long_lists:
            return clone_data(item)
        copy = cls.__new__(cls)
        copy.__dict__.update({name: value if type(value) in _SCALARS or name in long_lists else clone_data(value)
                              for name, value in state.items()})
        for name in long_lists:
            items = _CopyOnWriteList(state[name])
            items._fork, items._own = self, state[name]
            copy.__dict__[name] = items
            self.rows.append((copy, name))
        return copy


class _CopyOnWriteList(list):
    """A list of the candidate project while a change runs: it holds the committed records until the operation
    reaches one, and then that record's copy, so every way of reading an item hands out the copy (never the shared
    record). _settle puts plain lists in their places."""

    _fork: _Fork | None = None
    _own: list | None = None  # A record's long list: its committed items (else the project's records count).
    _own_ids: set | None = None

    def _originals(self) -> set:
        own = self._own
        if own is None:
            return self._fork.originals
        if self._own_ids is None:  # Made when the list is first reached, not when its record is copied.
            self._own_ids = set(map(id, own))
        return self._own_ids

    def _at(self, index):
        item = list.__getitem__(self, index)
        fork = self._fork
        if fork is None or id(item) not in self._originals():
            return item
        position = index.__index__()
        return fork.take(self, position + len(self) if position < 0 else position, item)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self._at(position) for position in range(*index.indices(len(self)))]
        return self._at(index)

    def __iter__(self):
        if self._fork is None:
            return list.__iter__(self)
        return self._walk()

    def _walk(self):
        fork, item_at, position = self._fork, list.__getitem__, 0
        originals = self._originals()
        while position < len(self):  # As a list's own iterator: items added while looping are reached too.
            item = item_at(self, position)
            yield fork.take(self, position, item) if id(item) in originals else item
            position += 1

    def __reversed__(self):
        return reversed([*self])

    def pop(self, index=-1):
        self._at(index)
        return list.pop(self, index)

    def copy(self):
        return [*self]

    def __add__(self, other):
        return [*self] + other if isinstance(other, list) else NotImplemented

    def __radd__(self, other):
        return [*other, *self] if isinstance(other, list) else NotImplemented

    def __mul__(self, count):
        return [*self] * count

    __rmul__ = __mul__

    def __copy__(self):
        return [*self]

    def __deepcopy__(self, memo):
        return deepcopy([*self], memo)

    def __reduce_ex__(self, protocol):
        return list, ([*self],)


class _CopyOnWriteDict(dict):
    """The candidate's stored sequences while a change runs (each a whole sequence as plain data, as big as the
    talk when a Short is open): a sequence is copied when the operation reaches it. _settle puts a plain
    dictionary in its place. values() and items() give lists."""

    _fork: _Fork | None = None
    _own: dict | None = None  # The committed dictionary.
    _own_ids: set | None = None

    def _value(self, key, value, store: bool = True):
        fork = self._fork
        if fork is None:
            return value
        if self._own_ids is None:
            self._own_ids = set(map(id, self._own.values()))
        if id(value) not in self._own_ids:
            return value
        copy = fork.copy_of(value)
        if store:
            dict.__setitem__(self, key, copy)
        return copy

    def __getitem__(self, key):
        return self._value(key, dict.__getitem__(self, key))

    def __iter__(self):  # The keys, as a dict: defined so that dict(d) and {**d} read the values through d[key].
        return dict.__iter__(self)

    def get(self, key, default=None):
        return self[key] if dict.__contains__(self, key) else default

    def setdefault(self, key, default=None):
        if dict.__contains__(self, key):
            return self[key]
        dict.__setitem__(self, key, default)
        return default

    def pop(self, key, *default):
        if dict.__contains__(self, key):
            value = self[key]
            dict.pop(self, key)
            return value
        return dict.pop(self, key, *default)

    def popitem(self):
        key, value = dict.popitem(self)
        return key, self._value(key, value, store=False)

    def values(self):
        return [self[key] for key in dict.keys(self)]

    def items(self):
        return [(key, self[key]) for key in dict.keys(self)]

    def copy(self):
        return {key: self[key] for key in dict.keys(self)}

    def __or__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        merged = self.copy()
        merged.update(other)
        return merged

    def __ror__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        merged = dict(other)
        merged.update(self.copy())
        return merged

    def __copy__(self):
        return self.copy()

    def __deepcopy__(self, memo):
        return deepcopy(self.copy(), memo)

    def __reduce_ex__(self, protocol):
        return dict, (self.copy(),)


_OPEN = (_CopyOnWriteList, _CopyOnWriteDict)


def _reading(items: list):
    """A loop that only READS a project list (a search, the end of a track): inside a change it walks the records
    as they are without copying each one. Never change a record reached this way (check mode would catch it)."""
    return list.__iter__(items) if type(items) is _CopyOnWriteList else items


def _reading_values(mapping: dict):
    """_reading for the values of a dictionary (the stored sequences)."""
    return dict.values(mapping) if type(mapping) is _CopyOnWriteDict else mapping.values()


def _fork(project: Project) -> tuple[Project, _Fork] | None:
    """The candidate project for a change: its own lists over the committed records (copied when reached), its own
    copy of every other value. None when the project holds something the copy on write does not know."""
    fork = _Fork()
    state = project.__dict__
    names = _FIELD_SETS.get(Project) or frozenset(item.name for item in fields(Project))
    candidate = Project.__new__(Project)
    copy = candidate.__dict__
    for name, value in state.items():
        if name in _RECORD_LISTS and type(value) is list:
            items = _CopyOnWriteList(value)
            items._fork = fork
            fork.lists.append(items)
            fork.originals.update(map(id, value))
            copy[name] = items
        elif name.startswith("_index_"):
            copy[name] = value  # Project._lookup never changes an index in place, and checks each position it uses.
        elif name.startswith("_"):
            continue  # Other caches are not data (as in clone_data).
        elif name not in names:
            return None
        elif name == "other_sequences" and type(value) is dict and value:
            stored = copy[name] = _CopyOnWriteDict(value)
            stored._fork, stored._own = fork, value
            fork.rows.append((candidate, name))
        elif type(value) is list and len(value) > 32:  # A long list of plain data (B-roll inserts): item by item.
            items = copy[name] = _CopyOnWriteList(value)
            items._fork, items._own = fork, value
            fork.rows.append((candidate, name))
        else:
            copy[name] = value if type(value) in _SCALARS else clone_data(value)
    return candidate, fork


def _same(a, b) -> bool:
    """True when ``a`` and ``b`` hold exactly the same data: the same types all the way down (1, 1.0 and True differ),
    the same list and key order, -0.0 is not 0.0 and NaN is never the same. Underscore attributes are caches."""
    if a is b:
        return True
    cls = type(a)
    if cls is not type(b):
        return False
    if cls is str or cls is int or cls is bool:
        return a == b
    if cls is float:
        return a == b and (a != 0.0 or math.copysign(1.0, a) == math.copysign(1.0, b))
    if cls is list or cls is tuple:
        if len(a) != len(b):
            return False
        if all(map(is_, a, b)):
            return True
        if (cls is list and len(a) > 32 and set(map(type, a)) == _ROWS == set(map(type, b))
                and list(map(len, a)) == list(map(len, b))):
            # Rows (a transcript's cues), at C speed: the very same values, as in a copy nobody changed; or rows of
            # scalars without floats (no -0.0), where equal values of the same types are the same data.
            if all(map(is_, chain.from_iterable(a), chain.from_iterable(b))):
                return True
            leaves = list(chain.from_iterable(a))
            types = list(map(type, leaves))
            if float not in types and set(types) <= _SCALARS:
                others = list(chain.from_iterable(b))
                return types == list(map(type, others)) and leaves == others
        return all(map(_same, a, b))
    if cls is dict:
        return (len(a) == len(b) and all(map(_same, a, b))  # The keys, in order.
                and all(_same(value, b[key]) for key, value in a.items()))
    state_a, state_b = getattr(a, "__dict__", None), getattr(b, "__dict__", None)
    if state_a is not None and state_b is not None and is_dataclass(cls):
        if state_a.keys() == state_b.keys() and state_a == state_b:
            # Equal values (at C speed): only the values that are not the very same objects can still differ, in
            # type (1 and 1.0) or inside. A copy's untouched scalars are the record's own objects.
            for key in compress(state_a, map(is_not, state_a.values(), map(state_b.__getitem__, state_a))):
                value, other = state_a[key], state_b[key]
                kind = type(value)
                if kind is not type(other):
                    return key[:1] == "_" and _same_data(state_a, state_b)
                if (kind is list or kind is dict) and not value:
                    continue  # Equal and empty: both empty.
                if not _same(value, other):
                    return key[:1] == "_" and _same_data(state_a, state_b)
            return True
        return _same_data(state_a, state_b)
    return a == b


def _same_data(state_a: dict, state_b: dict) -> bool:
    """_same for two records' attributes, leaving out the underscore attributes (caches)."""
    if state_a.keys() != state_b.keys() and ({key for key in state_a if key[:1] != "_"}
                                             != {key for key in state_b if key[:1] != "_"}):
        return False
    for key, value in state_a.items():
        if key[:1] != "_":
            other = state_b[key]
            if value is not other and not _same(value, other):
                return False
    return True


class _Delta:
    """What one change made (_settle): per record list, the records that are new objects (made or changed) and the
    committed records that are gone (taken out or replaced); the other fields that changed; ``full`` when only the
    whole validation can judge the result."""
    __slots__ = ("made", "gone", "touched", "fields", "full")

    def __init__(self) -> None:
        self.made: dict[str, list] = {}
        self.gone: dict[str, list] = {}
        self.touched: set[str] = set()
        self.fields: set[str] = set()
        self.full = False


@dataclass
class Source:
    id: str
    path: str
    name: str
    media_type: str
    duration_ms: int
    has_video: bool
    has_audio: bool
    width: int = 0
    height: int = 0
    fps: float = 0.0
    warning: str = ""
    graphic: Graphic | None = None
    source_in_ms: int = 0
    source_out_ms: int | None = None
    protected_ranges: list[list[int]] = field(default_factory=list)
    # Source-time transcript cues [start_ms, end_ms, text] (from SRT/VTT today;
    # a local speech model can fill the same field later).
    transcript: list[list] = field(default_factory=list)
    # Per-word source-time cues [start_ms, end_ms, word] from a word-timed transcription
    # (spoken-word caption highlight); empty when the transcript has no word timings.
    transcript_words: list[list] = field(default_factory=list)
    label: str = ""  # Media label colour (MEDIA_LABELS); "" = none.
    bin: str = ""  # Media Bin folder path, e.g. "Interviews/Day 1"; "" = top level.
    # Picture colour metadata from ffprobe ("" = unknown / SDR). PQ (smpte2084) and
    # HLG (arib-std-b67) sources are tone-mapped to Rec.709 SDR by the shared graph.
    color_transfer: str = ""
    color_primaries: str = ""
    color_space: str = ""
    # The kind of sound (SOUND_TYPES): "dialogue", "music", "effects", "ambience" or "" (not chosen). Only media with
    # sound has one; it is remembered per media, so every clip of the file shows it (schema 14).
    sound_type: str = ""
    # Speaker turns from Detect Speakers (speakers.py; schema 17): {} or {"turns": [[start_ms, end_ms, speaker,
    # confidence], ...] in media time (speaker 0, 1, ...), "names": ["Speaker 1", ...] (renameable), "method": ...}.
    speakers: dict[str, Any] = field(default_factory=dict)
    # The input colour space the owner chose in the Media Bin (colour_management.COLOR_INPUTS; schema 20): "" = the
    # one found in the file's tags. Camera logs (S-Log3, V-Log ...) carry no tag, so they are chosen here.
    color_input: str = ""

    @property
    def is_hdr(self):
        return self.color_transfer in ("smpte2084", "arib-std-b67")

    @property
    def is_composition(self):
        return self.media_type == "Graphic" and self.graphic is not None and self.graphic.kind == "composition"

    @property
    def is_lottie(self):
        """An imported Lottie animation (lottie_import): a Graphic whose file is its path, played at its own length."""
        return self.media_type == "Graphic" and self.graphic is not None and self.graphic.kind == "lottie"

    @property
    def is_still(self):
        return self.media_type in ("Image", "Graphic") and not self.is_composition and not self.is_lottie


@dataclass
class Clip:
    id: str
    source_id: str
    track_id: str
    start_ms: int
    in_ms: int
    duration_ms: int
    effects: list[Effect] = field(default_factory=list)
    effect_offset_ms: int = 0
    audio_gain_db: float = 0.0
    audio_fade_in_ms: int = 0
    audio_fade_out_ms: int = 0
    parent_id: str = ""
    is_group: bool = False
    speed: float = 1.0  # Constant playback speed; source span = duration x speed.
    # Slow motion below 100 %: "sampling" repeats source frames, "blend" mixes the two
    # neighbours, "flow" builds motion-compensated frames in between (export / prepared
    # preview / paused frames; live playback samples).
    speed_interpolation: str = "sampling"
    audio_processing: dict[str, float] = field(default_factory=dict)  # audio_cleanup.LIMITS keys.
    blend_mode: str = "normal"  # How this picture combines with the layers beneath (BLEND_MODES).
    label: str = ""  # Clip instance name shown on the timeline; "" = the media's name.
    enabled: bool = True  # Disabled clips stay on the timeline but are not rendered (picture or sound).
    sound: bool = True  # False after Unlink: the picture clip no longer plays its own sound.
    # Clip volume keyframes [[clock_ms, gain_db], ...] on the animation clock
    # (local time + effect_offset_ms), so splits/trims keep them on the same sound.
    volume_keys: list[list[float]] = field(default_factory=list)
    # Person mask made by Isolate Subject (subject_isolation.mask_record): {} or
    # {"key", "in_ms", "duration_ms", "rate", "width", "height"} - a mask sequence of the
    # source range [in_ms, in_ms + duration_ms) sampled at ``rate`` source frames per
    # second. Splits and trims keep it; the clip's own in_ms selects the frames.
    subject_mask: dict[str, Any] = field(default_factory=dict)
    # A Kanzul Iman caption on the Quran Translation track (quran_captions.py; the owner's decision R22): {} for
    # every other clip, else {"sura", "verse", "first", "last", "line", "kept"} - the verified line's words
    # first..last (whitespace words, numbered from 0) that this caption shows, "line" those words as verified, and
    # "kept" the word numbers the owner kept for "Only the recited part" ([] = the whole line). Words can only be
    # removed: the caption's first text line must be exactly the kept words in the verified order. Older project
    # files have no such key and load with {}.
    quran_line: dict[str, Any] = field(default_factory=dict)

    @property
    def end_ms(self) -> int:
        return self.start_ms + self.duration_ms

    @property
    def out_ms(self) -> int:
        """Source out point (exclusive)."""
        if self.speed == 1.0:
            return self.in_ms + self.duration_ms
        return self.in_ms + round(self.duration_ms * self.speed)


@dataclass
class Track:
    id: str
    name: str
    kind: str
    locked: bool = False
    muted: bool = False
    hidden: bool = False
    gain_db: float = 0.0   # Track level, added to each clip's own gain.
    pan: float = 0.0       # -1 = left .. +1 = right (balance).
    solo: bool = False     # Any soloed track mutes the sound of non-soloed tracks.
    duck_under: str = ""   # Track id whose sound (e.g. dialogue) lowers this track (e.g. music).
    duck_ratio: float = 0.0  # 0 = off; 2-20 compression ratio while the key track sounds.
    # Track matte (video): "" off, or use the video track directly ABOVE as this
    # track's alpha/luma matte (MATTE_MODES); that matte track is never shown.
    matte_mode: str = ""
    bus: str = ""  # Audio bus (submix) name from Project.audio_buses; "" = straight to the master.


@dataclass
class Marker:
    id: str
    position_ms: int
    name: str
    # Schema 15 (UI_GAP row 25): a colour from MARKER_COLORS, a length (0 = a point in time, more = a range that
    # starts at position_ms) and a free comment. Older markers open as a purple point with no comment.
    color: str = "purple"
    duration_ms: int = 0
    comment: str = ""


@dataclass
class Project:
    id: str = field(default_factory=new_id)
    name: str = "Untitled"
    width: int = 1920
    height: int = 1080
    fps: int | str = 30
    sources: list[Source] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    clips: list[Clip] = field(default_factory=list)
    markers: list[Marker] = field(default_factory=list)
    auto_edit_plan: AutoEditPlan | None = None
    timeline_in_ms: int = 0
    timeline_out_ms: int | None = None
    motion_blur_samples: int = 1
    motion_blur_angle: int = 180
    # Several sequences share one bin: the active one lives in the fields above;
    # the others are kept as plain records (SEQUENCE_FIELDS) until switched to.
    sequence_name: str = "Sequence 1"
    sequence_order: list[str] = field(default_factory=list)   # [] means just the active one.
    other_sequences: dict[str, dict] = field(default_factory=dict)
    # Audio buses (submixes): name -> {"gain_db", "pan", "muted"}; tracks route to one by name.
    audio_buses: dict[str, dict] = field(default_factory=dict)
    # The Brand Kit this project applied (brand_kit.py): {} or {"id", "name", "version"}. A newer kit version is
    # offered to the project, never applied silently (owner's addendum r3 section 6).
    brand_kit: dict[str, Any] = field(default_factory=dict)
    # The sequence's master volume in dB (MASTER_GAIN_DB), applied to the whole mix after the buses, in preview and
    # export alike (schema 14; each sequence keeps its own).
    master_gain_db: float = 0.0
    # "Islamic video" (schema 16, decisions R15 / Q14 / X13 / 27): "on", "off" or "" = automatic (on when the bin
    # holds a protected range, for a Bayan / Quran goal or skill: nasheeds.is_islamic). While it is on, ordinary
    # music is not offered automatically and placing it gives a warning.
    islamic_video: str = ""
    # Each B-roll insert the owner approved (schema 18, broll.py): {"clip_id", "anchor" (the word it shows),
    # "at_ms", "duration_ms", "source_id", "asset_id", "name", "origin", "licence", "credit", "score",
    # "method", "approved", "sequence"}, so an export or a report can list them (broll.inserts_report).
    broll_inserts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def sequence_names(self) -> list[str]:
        return list(self.sequence_order) if self.sequence_order else [self.sequence_name]

    @classmethod
    def new(cls, name: str = "Untitled") -> Project:
        return cls(
            name=name,
            tracks=[
                Track("v1", "V1", "Video"),
                Track("v2", "V2", "Video"),
                Track("a1", "A1", "Audio"),
                Track("a2", "A2", "Audio"),
            ],
        )

    @property
    def frame_rate(self):
        return frame_rate(self.fps)

    @property
    def duration_ms(self) -> int:
        return max((clip.end_ms for clip in self.clips), default=0)

    def _lookup(self, name: str, items: list, item_id: str, message: str):
        """O(1) lookup by id with a verified position index (``_index_<name>`` in
        __dict__, outside the dataclass fields, so copies, equality and plain_data
        ignore it). A stale position is detected by comparing the id at that
        position, so plain list mutations stay safe; a miss rebuilds the index.
        A linear scan per call made every per-clip lookup O(n): with 900 clips a
        paused frame or validation walked ~800 000 comparisons."""
        key = f"_index_{name}"
        index = self.__dict__.get(key)
        if index is not None:
            position = index.get(item_id)
            if position is not None and position < len(items) and items[position].id == item_id:
                return items[position]
        # list.__iter__: while a change runs, reading the ids must not copy every record (_CopyOnWriteList).
        ids = list(map(_ID, list.__iter__(items) if isinstance(items, list) else items))
        # Filled from the end, so the first of two equal ids keeps its place, as the scan returned.
        index = dict(zip(reversed(ids), range(len(ids) - 1, -1, -1)))
        self.__dict__[key] = index
        position = index.get(item_id)
        if position is None:
            raise ValueError(message)
        return items[position]

    def source(self, source_id: str) -> Source:
        return self._lookup("sources", self.sources, source_id, "The source file is no longer in this project.")

    def track(self, track_id: str) -> Track:
        return self._lookup("tracks", self.tracks, track_id, "The track is no longer in this project.")

    def clip(self, clip_id: str) -> Clip:
        return self._lookup("clips", self.clips, clip_id, "The clip is no longer in this project.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": PROJECT_FORMAT,
            "schema_version": SCHEMA_VERSION,
            "timebase": "milliseconds",
            **plain_data(self),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Project:
        if not isinstance(data, dict) or data.get("format") != PROJECT_FORMAT:
            raise ValueError("This is not a Cutroom Local project.")
        if type(data.get("schema_version")) is not int or data["schema_version"] not in range(1, SCHEMA_VERSION + 1):
            raise ValueError("Unsupported project version. Open it with a compatible Cutroom Local version.")
        if data.get("timebase") != "milliseconds":
            raise ValueError("Unsupported project timebase.")

        def records(key: str, record_type: type[_T]) -> list[_T]:
            values = data.get(key, [] if key == "markers" else None)
            if not isinstance(values, list) or len(values) > MAX_ITEMS:
                raise ValueError(f"Invalid project {key} list.")
            allowed = {item.name for item in fields(record_type)}
            result = []
            for value in values:
                if not isinstance(value, dict) or set(value) - allowed:
                    raise ValueError(f"Invalid project {key} record.")
                record = deepcopy(value)
                if record_type is Source and record.get("graphic") is not None:
                    record["graphic"] = graphic_from_dict(record["graphic"], validate_nested=False)
                if record_type is Clip and "effects" in record:
                    if not isinstance(record["effects"], list):
                        raise ValueError("Invalid clip effects list.")
                    record["effects"] = [effect_from_dict(effect) for effect in record["effects"]]
                try:
                    result.append(record_type(**record))
                except TypeError as error:
                    raise ValueError(f"Incomplete project {key} record.") from error
            return result

        try:
            project = cls(
                id=data["id"], name=data["name"], width=data["width"],
                height=data["height"], fps=data["fps"],
                sources=records("sources", Source), tracks=records("tracks", Track),
                clips=records("clips", Clip), markers=records("markers", Marker),
                auto_edit_plan=plan_from_dict(data["auto_edit_plan"]) if data.get("auto_edit_plan") is not None else None,
                timeline_in_ms=data.get("timeline_in_ms", 0), timeline_out_ms=data.get("timeline_out_ms"),
                motion_blur_samples=data.get("motion_blur_samples", 1), motion_blur_angle=data.get("motion_blur_angle", 180),
                sequence_name=data.get("sequence_name", "Sequence 1"),
                sequence_order=deepcopy(data.get("sequence_order", [])),
                other_sequences=deepcopy(data.get("other_sequences", {})),
                audio_buses=deepcopy(data.get("audio_buses", {})),
                brand_kit=deepcopy(data.get("brand_kit", {})),
                master_gain_db=data.get("master_gain_db", 0.0),  # Older projects: the mix as it was (0 dB).
                islamic_video=data.get("islamic_video", ""),  # Older projects: automatic.
                broll_inserts=deepcopy(data.get("broll_inserts", [])),  # Older projects: none.
            )
        except KeyError as error:
            raise ValueError(f"Project is missing {error.args[0]}.") from error
        project.validate()
        return project

    # ----- several sequences in one project -----
    def sequence_record(self) -> dict[str, Any]:
        """The active sequence as a plain record (SEQUENCE_FIELDS), bin excluded."""
        return {key: plain_data(getattr(self, key)) for key in SEQUENCE_FIELDS}

    def load_sequence_record(self, name: str, record: dict[str, Any]) -> None:
        """Make ``record`` the active sequence (validated through from_dict with the shared bin)."""
        if not isinstance(record, dict) or set(record) - set(SEQUENCE_FIELDS):
            raise ValueError("Invalid sequence record.")
        # A sequence stored before schema 14 has no master volume of its own: 0 dB, not the active sequence's.
        record = {"master_gain_db": 0.0, **record}
        data = {**self.to_dict(), **record, "sequence_name": name, "sequence_order": [], "other_sequences": {}}
        loaded = Project.from_dict(data)
        for key in SEQUENCE_FIELDS:
            setattr(self, key, getattr(loaded, key))
        self.sequence_name = name

    @validation_scope
    def validate(self) -> None:
        # The checks of one record are functions (_check_source, _check_clip ...) so that Editor._change can run
        # them on just the records a change made (_validate_change); here every record is checked, in order.
        _check_head(self)
        source_ids: set[str] = set()
        source_paths: set[str] = set()
        for source in self.sources:
            _check_source(source, source_ids, source_paths)
        track_ids: set[str] = set()
        for track in self.tracks:
            _check_track(self, track, track_ids)
        _check_mix(self)

        for track in self.tracks:
            if track.duck_under and (track.duck_under == track.id or track.duck_under not in track_ids):
                raise ValueError("A track can only duck under another existing track.")
        source_map = {source.id: source for source in self.sources}
        _check_plan(self, source_map)
        track_map = {track.id: track for track in self.tracks}
        clip_ids: set[str] = set()
        track_clips: dict[str, list[Clip]] = {track.id: [] for track in self.tracks}
        for clip in self.clips:
            track_clips[_check_clip(clip, clip_ids, source_map, track_map)].append(clip)
        from layer_groups import ancestors
        parent_index = {clip.id: clip for clip in self.clips}
        for clip in self.clips:
            list(ancestors(self, clip, parent_index))  # Validates parent types, cycles and depth.
        for clips in track_clips.values():
            _check_no_overlap(clips)

        marker_ids: set[str] = set()
        for marker in self.markers:
            _check_marker(marker, marker_ids)
        _check_brand_kit(self)


def _check_head(project: Project) -> None:
    """Project.validate: the project's own fields and the list of sequences."""
    _identifier(project.id, "Project ID")
    _text(project.name, "Project name")
    _integer(project.width, "Sequence width", 16, 7680)
    _integer(project.height, "Sequence height", 16, 7680)
    if project.width % 2 or project.height % 2:
        raise ValueError("Sequence dimensions must be even for H.264 export.")
    frame_rate(project.fps)
    if type(project.motion_blur_samples) is not int or project.motion_blur_samples not in (1, 2, 4, 8):
        raise ValueError("Motion blur quality must be Off, 2, 4 or 8 samples.")
    if type(project.motion_blur_angle) is not int or project.motion_blur_angle not in (90, 180, 360):
        raise ValueError("Motion blur shutter must be 90, 180 or 360 degrees.")
    _integer(project.timeline_in_ms, "Timeline In", 0, MAX_TIME_MS)
    if project.timeline_out_ms is not None:
        _integer(project.timeline_out_ms, "Timeline Out", 1, MAX_TIME_MS)
        if project.timeline_out_ms <= project.timeline_in_ms:
            raise ValueError("Timeline Out must be after Timeline In.")
    for key, values in (("sources", project.sources), ("tracks", project.tracks), ("clips", project.clips),
                        ("markers", project.markers)):
        if not isinstance(values, list) or len(values) > MAX_ITEMS:
            raise ValueError(f"Invalid project {key} list.")
    _text(project.sequence_name, "Sequence name")
    if len(project.sequence_name) > 80:
        raise ValueError("Sequence names are at most 80 characters.")
    if not isinstance(project.sequence_order, list) or not isinstance(project.other_sequences, dict):
        raise ValueError("Invalid sequence list.")
    if project.sequence_order or project.other_sequences:
        names = project.sequence_order
        if (len(names) > MAX_SEQUENCES or len(set(names)) != len(names) or project.sequence_name not in names
                or set(names) != {project.sequence_name, *project.other_sequences}):
            raise ValueError("The sequence list does not match the sequences in the project.")
        for name, record in project.other_sequences.items():
            _text(name, "Sequence name")
            if not isinstance(record, dict) or set(record) - set(SEQUENCE_FIELDS):
                raise ValueError(f"Invalid stored sequence '{name}'.")
            for key in ("tracks", "clips", "markers"):
                if not isinstance(record.get(key, []), list) or len(record.get(key, [])) > MAX_ITEMS:
                    raise ValueError(f"Invalid stored sequence '{name}'.")


def _check_source(source, source_ids: set, source_paths: set) -> None:
    """Project.validate: one source; its id and path are added to the sets of those seen so far."""
    if not isinstance(source, Source):
        raise ValueError("Invalid source record.")
    _identifier(source.id, "Source ID")
    if source.id in source_ids:
        raise ValueError("Duplicate source ID in project.")
    source_ids.add(source.id)
    if source.is_lottie:
        # An imported Lottie animation keeps its file as the path (the bin, duplicates, relinking).
        if source.has_audio or not source.has_video:
            raise ValueError("A Lottie animation has a picture and no sound.")
        _text(source.path, "Source path")
        path_key = normalized_path(source.path)
        if path_key in source_paths:
            raise ValueError("Duplicate source path in project.")
        source_paths.add(path_key)
        validate_graphic(source.graphic)
    elif source.media_type == "Graphic":
        if source.path != "" or (source.has_audio and not source.is_composition) or not source.has_video:
            raise ValueError("Generated graphics must have no file path or audio stream.")
        validate_graphic(source.graphic)
    else:
        if source.graphic is not None:
            raise ValueError("Only a generated graphic can contain graphic data.")
        _text(source.path, "Source path")
        path_key = normalized_path(source.path)
        if path_key in source_paths:
            raise ValueError("Duplicate source path in project.")
        source_paths.add(path_key)
    _text(source.name, "Source name")
    if source.media_type not in ("Video", "Audio", "Image", "Graphic"):
        raise ValueError("Invalid source media type.")
    _integer(source.duration_ms, "Source duration", 1, MAX_TIME_MS)
    if source.label not in MEDIA_LABELS:
        raise ValueError("Unknown media label colour.")
    validate_bin_path(source.bin)
    validate_protected_ranges(source.protected_ranges, source.duration_ms)
    if not isinstance(source.transcript, list) or len(source.transcript) > 20000:
        raise ValueError("Invalid source transcript.")
    for cue in source.transcript:
        if (not isinstance(cue, list) or len(cue) != 3 or type(cue[0]) is not int or type(cue[1]) is not int
                or not 0 <= cue[0] < cue[1] or not isinstance(cue[2], str) or len(cue[2]) > 2000):
            raise ValueError("Invalid transcript cue.")
    if not isinstance(source.transcript_words, list) or len(source.transcript_words) > 200000:
        raise ValueError("Invalid source word timings.")
    for cue in source.transcript_words:
        if (not isinstance(cue, list) or len(cue) != 3 or type(cue[0]) is not int or type(cue[1]) is not int
                or not 0 <= cue[0] <= cue[1] or not isinstance(cue[2], str) or len(cue[2]) > 200):
            raise ValueError("Invalid transcript word cue.")
    if type(source.has_video) is not bool or type(source.has_audio) is not bool:
        raise ValueError("Invalid source stream flags.")
    if not source.has_video and not source.has_audio:
        raise ValueError("Source must have a picture or sound stream.")
    if source.media_type == "Image" and not source.has_video:
        raise ValueError("An image source must contain a picture.")
    _integer(source.width, "Source width", 0, 65536)
    _integer(source.height, "Source height", 0, 65536)
    if type(source.fps) not in (int, float) or not math.isfinite(source.fps) or not 0 <= source.fps <= 1000:
        raise ValueError("Invalid source frame rate.")
    if not isinstance(source.warning, str):
        raise ValueError("Invalid source warning.")
    for name in ("color_transfer", "color_primaries", "color_space"):
        value = getattr(source, name)
        if not isinstance(value, str) or len(value) > 40 or "\0" in value:
            raise ValueError("Invalid source colour metadata.")
    if source.color_input not in COLOR_INPUTS:
        raise ValueError("Invalid source colour space.")
    if source.color_input and (source.media_type not in ("Video", "Image") or not source.has_video):
        raise ValueError("Only a video or a picture has a colour space.")
    if source.sound_type not in SOUND_TYPES:
        raise ValueError("The kind of sound is dialogue, music, effects, ambience or none.")
    if source.sound_type and (source.media_type == "Graphic" or not source.has_audio):
        raise ValueError("Only media with sound has a kind of sound.")
    _validate_speakers(source)
    _integer(source.source_in_ms, "Selected source in", 0, MAX_TIME_MS)
    if source.source_out_ms is not None:
        _integer(source.source_out_ms, "Selected source out", 1, MAX_TIME_MS)
        if not source.source_in_ms < source.source_out_ms <= source.duration_ms:
            raise ValueError("Selected source range must be inside the source duration.")
    elif source.source_in_ms >= source.duration_ms:
        raise ValueError("Selected source in point must be before the source end.")


def _check_track(project: Project, track, track_ids: set) -> None:
    """Project.validate: one track; its id is added to the set of those seen so far."""
    if not isinstance(track, Track):
        raise ValueError("Invalid track record.")
    _identifier(track.id, "Track ID")
    if track.id in track_ids:
        raise ValueError("Duplicate track ID in project.")
    track_ids.add(track.id)
    _text(track.name, "Track name")
    if track.kind not in ("Video", "Audio"):
        raise ValueError("Invalid track type.")
    if any(type(flag) is not bool for flag in (track.locked, track.muted, track.hidden, track.solo)):
        raise ValueError("Invalid track controls.")
    if type(track.gain_db) not in (int, float) or not -60 <= track.gain_db <= 24:
        raise ValueError("Track gain must be between -60 and +24 dB.")
    if type(track.pan) not in (int, float) or not -1 <= track.pan <= 1:
        raise ValueError("Track pan must be between -1 (left) and 1 (right).")
    if not isinstance(track.duck_under, str) or type(track.duck_ratio) not in (int, float):
        raise ValueError("Invalid ducking settings.")
    if track.duck_ratio and not 2 <= track.duck_ratio <= 20:
        raise ValueError("Ducking amount must be off or a ratio from 2 to 20.")
    if track.matte_mode not in ("", *MATTE_MODES) or (track.matte_mode and track.kind != "Video"):
        raise ValueError("Track mattes are alpha, alpha_inverted, luma or luma_inverted on a video track.")
    if not isinstance(track.bus, str) or (track.bus and track.bus not in project.audio_buses):
        raise ValueError("A track can only route to an existing audio bus.")


def _check_mix(project: Project) -> None:
    """Project.validate: the audio buses, the master volume, the Islamic video switch and the B-roll list."""
    if not isinstance(project.audio_buses, dict) or len(project.audio_buses) > 64:
        raise ValueError("Audio buses must be a mapping of up to 64 names.")
    for name, settings in project.audio_buses.items():
        if not isinstance(name, str) or not 1 <= len(name) <= 40 or name.strip() != name or name == "Master":
            raise ValueError("Audio bus names are 1-40 characters, not 'Master'.")
        if not isinstance(settings, dict) or set(settings) != set(BUS_DEFAULTS):
            raise ValueError("Audio bus settings need gain_db, pan and muted.")
        if (type(settings["gain_db"]) not in (int, float) or isinstance(settings["gain_db"], bool)
                or not -60 <= settings["gain_db"] <= 24):
            raise ValueError("Bus gain must be between -60 and +24 dB.")
        if (type(settings["pan"]) not in (int, float) or isinstance(settings["pan"], bool)
                or not -1 <= settings["pan"] <= 1):
            raise ValueError("Bus pan must be between -1 and 1.")
        if type(settings["muted"]) is not bool:
            raise ValueError("Bus mute must be on or off.")
    gain = project.master_gain_db
    if (type(gain) not in (int, float) or not math.isfinite(gain)
            or not MASTER_GAIN_DB[0] <= gain <= MASTER_GAIN_DB[1]):
        raise ValueError("The master volume must be between -60 and +12 dB.")
    if project.islamic_video not in ISLAMIC_MODES:
        raise ValueError('"Islamic video" is "on", "off" or "" (automatic).')
    _validate_broll_inserts(project.broll_inserts)


def _check_plan(project: Project, source_map: dict) -> None:
    """Project.validate: the Auto Edit approval record and its source."""
    if project.auto_edit_plan is not None:
        if not isinstance(project.auto_edit_plan, AutoEditPlan):
            raise ValueError("Invalid Auto Edit approval record.")
        project.auto_edit_plan.validate()
        if project.auto_edit_plan.source_id not in source_map:
            raise ValueError("The Auto Edit approval refers to an unknown source.")


def _check_clip(clip, clip_ids: set, source_map: dict, track_map: dict) -> str:
    """Project.validate: one clip with its source and track; its id is added to the set of those seen so far.
    Returns its track id."""
    if not isinstance(clip, Clip):
        raise ValueError("Invalid clip record.")
    _identifier(clip.id, "Clip ID")
    _identifier(clip.source_id, "Clip source ID")
    _identifier(clip.track_id, "Clip track ID")
    if clip.id in clip_ids:
        raise ValueError("Duplicate clip ID in project.")
    clip_ids.add(clip.id)
    source = source_map.get(clip.source_id)
    track = track_map.get(clip.track_id)
    if source is None or track is None:
        raise ValueError("A clip references an unknown source or track.")
    _integer(clip.start_ms, "Clip start", 0, MAX_TIME_MS)
    _integer(clip.in_ms, "Source in point", 0, MAX_TIME_MS)
    _integer(clip.duration_ms, "Clip duration", 1, MAX_TIME_MS)
    if clip.end_ms > MAX_TIME_MS:
        raise ValueError("Timeline exceeds the maximum supported duration.")
    if clip.out_ms > MAX_TIME_MS:
        raise ValueError("Clip source range exceeds the maximum supported duration.")
    if clip.blend_mode not in BLEND_MODES:
        raise ValueError("Unsupported blend mode.")
    if type(clip.enabled) is not bool or (clip.is_group and not clip.enabled):
        raise ValueError("Clip enable must be on or off (visual groups are always enabled).")
    if (not isinstance(clip.label, str) or len(clip.label) > 200
            or any(ord(ch) < 32 for ch in clip.label)):
        raise ValueError("A clip name is one line of at most 200 characters.")
    if type(clip.sound) is not bool:
        raise ValueError("Clip sound must be on or off.")
    if not isinstance(clip.volume_keys, list) or len(clip.volume_keys) > 500:
        raise ValueError("Clip volume keys must be a short list.")
    previous_key = None
    for key in clip.volume_keys:
        if (not isinstance(key, list) or len(key) != 2 or type(key[0]) is not int
                or type(key[1]) not in (int, float) or isinstance(key[1], bool)
                or not math.isfinite(key[1]) or not -60 <= key[1] <= 24):
            raise ValueError("Each volume key needs a whole-ms time and a gain from -60 to +24 dB.")
        if previous_key is not None and key[0] <= previous_key:
            raise ValueError("Volume keys must be in time order without duplicates.")
        previous_key = key[0]
    if clip.blend_mode != "normal" and (clip.parent_id or clip.is_group):
        raise ValueError("Blend modes apply to top-level layers (not inside groups) in this version.")
    from audio_cleanup import validate as validate_audio
    validate_audio(clip.audio_processing)
    if type(clip.speed) not in (int, float) or not .25 <= clip.speed <= 4:
        raise ValueError("Clip speed must be between 25% and 400%.")
    if clip.speed != 1.0 and (clip.is_group or source.media_type in ("Image", "Graphic") or source.is_composition):
        raise ValueError("Speed applies to video and audio clips only.")
    if clip.speed_interpolation not in SPEED_INTERPOLATIONS:
        raise ValueError("Speed interpolation must be sampling, blend or flow.")
    _validate_subject_mask(clip.subject_mask, source)
    if clip.quran_line != {}:  # {} for every clip but a Kanzul Iman caption.
        from quran_captions import validate_line_record
        validate_line_record(clip.quran_line, source.graphic)
    if source.media_type not in ("Image", "Graphic") and clip.out_ms > source.duration_ms:
        raise ValueError("Clip extends beyond its source file.")
    if track.kind == "Video" and not source.has_video:
        raise ValueError("Video tracks require a video or image source.")
    if track.kind == "Audio" and not source.has_audio:
        raise ValueError("Audio tracks require a source with sound.")
    _integer(clip.effect_offset_ms, "Animation offset", -MAX_TIME_MS, MAX_TIME_MS)
    if type(clip.audio_gain_db) is not float or not -60.0 <= clip.audio_gain_db <= 24.0:
        raise ValueError("Clip audio gain must be between -60.0 and +24.0 dB.")
    _integer(clip.audio_fade_in_ms, "Audio fade-in length", 0, MAX_TIME_MS)
    _integer(clip.audio_fade_out_ms, "Audio fade-out length", 0, MAX_TIME_MS)
    validate_effects(clip.effects)
    if not isinstance(clip.parent_id, str) or type(clip.is_group) is not bool:
        raise ValueError("Invalid layer parent/group flags.")
    if clip.parent_id and track.kind != "Video":
        raise ValueError("Visual parenting requires a video layer.")
    if clip.is_group and (source.media_type != "Graphic" or source.graphic.kind != "null"):
        raise ValueError("A visual group requires a null-layer source.")
    if source.media_type == "Graphic" and source.graphic.kind == "null" and not clip.is_group:
        raise ValueError("Null-layer sources belong to visual group clips.")
    return track.id


def _check_no_overlap(clips: list) -> None:
    """Project.validate: the clips of one track."""
    ordered = sorted(clips, key=lambda item: item.start_ms)
    if any(left.end_ms > right.start_ms for left, right in zip(ordered, ordered[1:])):
        raise ValueError("Clips cannot overlap on the same track. Move the clip to free space or another track.")


def _check_marker(marker, marker_ids: set) -> None:
    """Project.validate: one marker; its id is added to the set of those seen so far."""
    if not isinstance(marker, Marker):
        raise ValueError("Invalid marker record.")
    _identifier(marker.id, "Marker ID")
    if marker.id in marker_ids:
        raise ValueError("Duplicate marker ID.")
    marker_ids.add(marker.id)
    _integer(marker.position_ms, "Marker position", 0, MAX_TIME_MS)
    _text(marker.name, "Marker name")
    _validate_marker_details(marker)


def _check_brand_kit(project: Project) -> None:
    """Project.validate: the Brand Kit record."""
    kit = getattr(project, "brand_kit", {})
    if not isinstance(kit, dict) or (kit and (set(kit) != {"id", "name", "version"} or not isinstance(kit["id"], str)
                                              or not isinstance(kit["name"], str) or type(kit["version"]) is not int
                                              or kit["version"] < 1)):
        raise ValueError("Invalid Brand Kit record (expected its id, name and version).")


_ABSENT = object()


def _settle(candidate: Project, before: Project, fork: _Fork) -> _Delta:
    """End a change's copy on write: the candidate's lists become plain lists, each copy that is still exactly its
    committed record is replaced by that record (shared again), and the result says what the change made."""
    delta = _Delta()
    state, old_state = candidate.__dict__, before.__dict__
    for record, name in fork.rows:  # A long list or the stored sequences: plain again.
        rows = record.__dict__.get(name)
        if type(rows) is _CopyOnWriteList:
            record.__dict__[name] = list.copy(rows)
        elif type(rows) is _CopyOnWriteDict:
            record.__dict__[name] = dict.copy(rows)
    copy_of = {id(pair[0]): pair[1] for pair in fork.copies.values()}
    kinds = {"sources": Source, "tracks": Track, "clips": Clip, "markers": Marker}
    for name in _RECORD_LISTS:
        value, old = state.get(name, _ABSENT), old_state.get(name, _ABSENT)
        if type(value) is _CopyOnWriteList:
            value = state[name] = list.copy(value)
        if type(value) is not list or type(old) is not list:
            delta.full = True
            continue
        ids = list(map(id, value))
        if copy_of:
            for position in list(compress(range(len(ids)), map(copy_of.__contains__, ids))):
                original = copy_of[ids[position]]
                if _same(value[position], original):
                    value[position] = original
                    ids[position] = id(original)
        old_ids = list(map(id, old))
        if ids == old_ids:
            continue
        delta.touched.add(name)
        present, kept = set(ids), set(old_ids)
        made = list(compress(value, map(not_, map(kept.__contains__, ids))))
        for record in made:
            record_state = getattr(record, "__dict__", None)
            if record_state is not None and not set(map(type, record_state.values())).isdisjoint(_OPEN):
                for field_name, field_value in list(record_state.items()):
                    if type(field_value) is _CopyOnWriteList:
                        record_state[field_name] = list.copy(field_value)
                    elif type(field_value) is _CopyOnWriteDict:
                        record_state[field_name] = dict.copy(field_value)
        delta.made[name] = made
        delta.gone[name] = list(compress(old, map(not_, map(present.__contains__, old_ids))))
        kind = kinds[name]
        if len(present) != len(ids) or any(not isinstance(item, kind) or type(item.id) is not str for item in made):
            delta.full = True  # One record twice, or something the record checks would refuse: the whole check says.
    for name in list(state):
        if name in _RECORD_LISTS or name[:1] == "_":
            continue
        value, old = state[name], old_state.get(name, _ABSENT)
        if value is old:
            continue
        if type(value) is _CopyOnWriteList:  # A working list put here by the operation: a plain list.
            value = state[name] = list.copy(value)
        elif type(value) is _CopyOnWriteDict:
            value = state[name] = dict.copy(value)
        if old is not _ABSENT and _same(value, old):
            state[name] = old
            continue
        delta.fields.add(name)
    if "id" in delta.fields or any(name not in state for name in old_state if name[:1] != "_"):
        delta.full = True
    return delta


def _is_composition(source) -> bool:
    graphic = getattr(source, "graphic", None)
    return isinstance(graphic, Graphic) and graphic.kind == "composition"


def _validate_change(project: Project, before: Project, delta: _Delta) -> None:
    """Project.validate for ``project``, made by one change from ``before`` (a valid project), in time that follows
    the change: each record the change made or replaced gets every check of its own, and each rule that ties records
    together (unique ids and paths, a clip's source and track, overlaps, groups, buses, ducking) is checked where the
    change can break it. A change this cannot judge (a new project id, a source taken out or given a new id, other
    tracks, a composition) gets the whole validation."""
    if delta.full:
        project.validate()
        return
    sources_made, sources_gone = delta.made.get("sources", []), delta.gone.get("sources", [])
    if sources_made or sources_gone:
        made_ids = {source.id for source in sources_made}
        if (any(source.id not in made_ids for source in sources_gone)
                or any(map(_is_composition, sources_made)) or any(map(_is_composition, sources_gone))):
            project.validate()
            return
    if "tracks" in delta.touched and ([(track.id, track.kind) for track in project.tracks]
                                      != [(track.id, track.kind) for track in before.tracks]):
        project.validate()
        return
    _check_head(project)
    if sources_made:
        made = set(map(id, sources_made))
        kept = [source for source in project.sources if id(source) not in made]
        source_ids = {source.id for source in kept}
        source_paths: set[str] = set()
        if any(source.media_type != "Graphic" or getattr(source.graphic, "kind", None) == "lottie"
               for source in sources_made):  # Only files and Lottie animations have a path to compare.
            source_paths = {normalized_path(source.path) for source in kept
                            if source.media_type != "Graphic" or source.is_lottie}
        for source in sources_made:
            _check_source(source, source_ids, source_paths)
    track_ids: set[str] = set()
    for track in project.tracks:
        _check_track(project, track, track_ids)
    _check_mix(project)
    for track in project.tracks:
        if track.duck_under and (track.duck_under == track.id or track.duck_under not in track_ids):
            raise ValueError("A track can only duck under another existing track.")
    clips_made, clips_gone = delta.made.get("clips", []), delta.gone.get("clips", [])
    changed_sources = {source.id for source in sources_made}
    sources = project.sources
    source_map = dict(zip(map(_ID, sources), sources)) if clips_made or changed_sources else {}
    if "auto_edit_plan" in delta.fields:
        _check_plan(project, source_map or dict(zip(map(_ID, sources), sources)))
    track_map = {track.id: track for track in project.tracks}
    made = set(map(id, clips_made))
    clips = project.clips
    if clips_made:
        ids = list(map(_ID, clips))
        # No id twice anywhere: nothing to compare the new clips' ids with. Otherwise the exact search of validate.
        clip_ids = set() if len(set(ids)) == len(ids) else {clip.id for clip in clips if id(clip) not in made}
        for clip in clips_made:
            _check_clip(clip, clip_ids, source_map, track_map)
    if changed_sources:  # The clips of a changed source: its streams, length and graphic decide what they may be.
        for clip in compress(clips, map(changed_sources.__contains__, map(_SOURCE_ID, clips))):
            if id(clip) not in made:
                _check_clip(clip, set(), source_map, track_map)
    if clips_made or clips_gone:
        from layer_groups import ancestors
        if any(clip.is_group for clip in clips_made) or any(clip.is_group for clip in clips_gone):
            parent_index = {clip.id: clip for clip in project.clips}
            for clip in project.clips:
                list(ancestors(project, clip, parent_index))
        elif any(clip.parent_id for clip in clips_made):
            parent_index = {clip.id: clip for clip in project.clips}
            for clip in clips_made:
                list(ancestors(project, clip, parent_index))
    if clips_made:
        _check_new_overlaps(clips, clips_made)
    if "markers" in delta.touched:
        marker_ids: set[str] = set()
        for marker in project.markers:
            _check_marker(marker, marker_ids)
    _check_brand_kit(project)


_ID, _SOURCE_ID, _TRACK_ID = attrgetter("id"), attrgetter("source_id"), attrgetter("track_id")
_START, _DURATION, _IS_GROUP = attrgetter("start_ms"), attrgetter("duration_ms"), attrgetter("is_group")


def _check_new_overlaps(clips: list, made: list) -> None:
    """_check_no_overlap for the tracks of the clips a change made (checked clips, whole-ms times): the other clips
    of a track did not overlap before, so a new overlap has one of the made clips in it. At C speed."""
    tracks = list(map(_TRACK_ID, clips))
    for track_id in dict.fromkeys(map(_TRACK_ID, made)):
        members = list(compress(clips, map(track_id.__eq__, tracks)))
        starts = list(map(_START, members))
        ends = list(map(add, starts, map(_DURATION, members)))
        for clip in made:
            if clip.track_id == track_id and sum(map(and_, map(clip.end_ms.__gt__, starts),
                                                     map(clip.start_ms.__lt__, ends))) > 1:  # Itself and another.
                raise ValueError("Clips cannot overlap on the same track. Move the clip to free space or another "
                                 "track.")


def _holds_open_list(value) -> bool:
    """Check mode: does ``value`` hold a _CopyOnWriteList or _CopyOnWriteDict (a change's working list that went
    into the project's data)?"""
    cls = type(value)
    if cls in _SCALARS:
        return False
    if cls is _CopyOnWriteList or cls is _CopyOnWriteDict:
        return True
    if cls is list or cls is tuple:
        return any(map(_holds_open_list, value))
    if cls is dict:
        return any(map(_holds_open_list, value.values()))
    state = getattr(value, "__dict__", None)
    if state is not None and is_dataclass(cls):
        return any(_holds_open_list(item) for name, item in state.items() if name[:1] != "_")
    return False


def _check_fork(before: Project, snapshot: Project, candidate: Project, delta: _Delta) -> None:
    """Check mode: the committed project is exactly as it was (the change worked on copies only), and no list of
    the change went into the result."""
    if before != snapshot and _exact_text(before) != _exact_text(snapshot):
        raise AssertionError("A change altered the committed project in place: the copy on write was bypassed.")
    records = [item for name in _RECORD_LISTS for item in delta.made.get(name, ())]
    if delta.full:
        records = [candidate]
    others = [value for name, value in candidate.__dict__.items() if name not in _RECORD_LISTS and name[:1] != "_"]
    if any(map(_holds_open_list, records)) or any(map(_holds_open_list, others)):
        raise AssertionError("A change put one of its working lists into the project's data.")


def validate_bin_path(path) -> None:
    """'' or up to 6 folder names joined by '/', each 1-60 characters, no control characters."""
    if not isinstance(path, str):
        raise ValueError("A bin path is text.")
    if not path:
        return
    parts = path.split("/")
    if len(parts) > 6 or any(not part.strip() or part != part.strip() or len(part) > 60
                             or any(ord(ch) < 32 or ch in '\\:*?"<>|' for ch in part) for part in parts):
        raise ValueError("Bins are up to 6 folder names separated by '/', e.g. 'Interviews/Day 1'.")


def normalize_bin_path(path: str) -> str:
    return "/".join(part.strip() for part in str(path).replace("\\", "/").split("/") if part.strip())


MEDIA_LABELS = {"": "None", "red": "#c0392b", "orange": "#d9822b", "yellow": "#c9a227", "green": "#3f9b4a",
                "blue": "#2e6fc0", "purple": "#8e44ad", "gray": "#7f8c8d"}
MATTE_MODES = ("alpha", "alpha_inverted", "luma", "luma_inverted")
BLEND_MODES = ("normal", "multiply", "screen", "overlay", "addition", "lighten", "darken", "difference")

_HISTORY_NAMES = {"_change": "Edit", "change": "Edit", "transform": "Extension edit"}


def _exact_text(project) -> str:
    import json
    return json.dumps(plain_data(project), default=repr, ensure_ascii=False)


def _check_restored(restored, expected, label: str) -> None:
    """Check mode (Editor.check_history): an undo or redo must give exactly the project the step was made from,
    list and key order included."""
    if restored == expected and _exact_text(restored) == _exact_text(expected):
        return
    names = [item.name for item in fields(expected)
             if getattr(restored, item.name, None) != getattr(expected, item.name, None)]
    raise HistoryMismatch(f"History step {label!r} did not restore the project exactly "
                          f"({', '.join(names) or 'order of items'}).")


def _history_label() -> str:
    """Name the Editor operation that called _change (e.g. 'Set clip speed'): the method the owner or a command
    called, not a private helper between it and _change (a helper's name was the label before; review item C7)."""
    import sys
    frame = sys._getframe(2)

    def helper(candidate) -> bool:
        name = candidate.f_code.co_name
        return (name in ("<lambda>", "_change")
                or (name.startswith("_") and candidate.f_back is not None
                    and candidate.f_back.f_code.co_name != "<module>"))
    while frame is not None and helper(frame):
        frame = frame.f_back
    name = frame.f_code.co_name if frame is not None else "edit"
    if name in _HISTORY_NAMES:
        return _HISTORY_NAMES[name]
    if frame is not None and frame.f_back is not None and frame.f_back.f_code.co_name not in ("<module>",):
        outer = frame.f_back.f_code.co_name
        if name in {"add", "change", "split", "trim", "move", "reorder", "place", "slip", "roll", "slide", "relink"} and not outer.startswith("_"):
            name = outer
    return name.replace("_", " ").strip().capitalize() or "Edit"


def _word_spans(text: str) -> list[tuple[int, int]]:
    """Where each word of a caption's text starts and ends (character offsets). The words are exactly what
    str.split() gives, so they line up one to one with Graphic.word_times."""
    spans, start = [], None
    for index, character in enumerate(text):
        if character.isspace():
            if start is not None:
                spans.append((start, index))
                start = None
        elif start is None:
            start = index
    if start is not None:
        spans.append((start, len(text)))
    return spans


def _time_at(position, spans, times, *, end: bool) -> float:
    """The spoken time (graphic time, ms) at a character position of a caption's text, from its word timings.
    Inside a word it is that word's share of its own time. Between words it is the next word's start, or for the
    end of a piece of text the previous word's end."""
    for (first, last), (start, stop) in zip(spans, times):
        if (first < position <= last) if end else (first <= position < last):
            return start + (position - first) / (last - first) * (stop - start)
    if end:
        earlier = [stop for (first, last), (start, stop) in zip(spans, times) if last <= position]
        return earlier[-1] if earlier else times[0][0]
    later = [start for (first, last), (start, stop) in zip(spans, times) if first >= position]
    return later[0] if later else times[-1][1]


def _mapped_word_times(old_text: str, times, new_text: str, pieces) -> list[list[int]]:
    """Word timings for ``new_text``, made from ``old_text`` by replacing the pieces (old_start, old_end, new_start,
    new_end), in order. A word that did not change keeps its timing; a changed word takes the time of the words it
    replaced, shared out by characters when one word became several."""
    spans = _word_spans(old_text)

    def old_position(position, end):
        shift = 0
        for old_start, old_end, new_start, new_end in pieces:
            # Where text was deleted, a word's start lies after the deleted text and its end before it.
            if position < new_start or (position == new_start and (end or new_end > new_start)):
                break
            if position < new_end:
                return old_start + (position - new_start) * (old_end - old_start) / (new_end - new_start)
            shift = old_end - new_end
        return position + shift
    result, previous = [], 0
    for first, last in _word_spans(new_text):
        start = max(previous, round(_time_at(old_position(first, False), spans, times, end=False)))
        stop = max(start, round(_time_at(old_position(last, True), spans, times, end=True)))
        result.append([start, stop])
        previous = start
    return result


def _shared_word_times(text: str, duration_ms: int) -> list[list[int]]:
    """The words sharing ``duration_ms`` by their length, as the spoken-word highlight shares a caption without word
    timings (graphics_renderer.word_windows)."""
    words = text.split()
    total = sum(len(word) + 1 for word in words)
    times, cursor = [], 0.0
    for word in words:
        span = duration_ms * (len(word) + 1) / total
        times.append([round(cursor), round(cursor + span)])
        cursor += span
    return times


def _caption_name(text: str) -> str:
    """A caption's name in the Media Bin: its first line of text, or "Caption" while it has none."""
    line = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return line[:80] or "Caption"


def loudness_probe(project: Project, clip_id: str) -> Project:
    """What audio.match_loudness (Editor.match_loudness) expects to be measured for one clip: a small copy of the
    sequence holding only that clip, at its start, at 0 dB clip gain and with nothing after its cleanup chain (no
    volume keys, sound fades, track gain or pan, bus, ducking, mute, solo or master volume). Render its sound, for
    example media_engine.render_project(probe, "clip.wav", picture=False, audio_codec="wav"), and measure it with
    media_engine.analyze_loudness: the integrated LUFS is the clip's value in ``measured``. Nothing is changed."""
    probe = clone_data(project)
    clip = probe.clip(clip_id)
    source = probe.source(clip.source_id)
    if clip.is_group or not source.has_audio or not clip.sound:
        raise ValueError(f"The clip of {source.name} plays no sound, so there is no loudness to measure.")
    track = probe.track(clip.track_id)
    track.gain_db, track.pan, track.muted, track.solo, track.locked = 0.0, 0.0, False, False, False
    track.duck_under, track.duck_ratio, track.bus, track.matte_mode = "", 0.0, "", ""
    clip.start_ms, clip.parent_id, clip.enabled, clip.effects = 0, "", True, []
    clip.audio_gain_db, clip.volume_keys, clip.audio_fade_in_ms, clip.audio_fade_out_ms = 0.0, [], 0, 0
    probe.tracks, probe.clips, probe.sources, probe.markers = [track], [clip], [source], []
    probe.width, probe.height = 64, 36  # The picture is not measured: the smallest frame keeps the render cheap.
    probe.audio_buses, probe.master_gain_db, probe.auto_edit_plan = {}, 0.0, None
    probe.timeline_in_ms, probe.timeline_out_ms = 0, None
    probe.sequence_order, probe.other_sequences = [], {}
    probe.validate()
    return probe


def _brand_source(project: Project, record: dict) -> Source:
    """The project's source for a Brand Kit media record (brand_kit.media_record), reusing one already in the bin."""
    path = str(Path(record["file"]).resolve(strict=False))
    key = normalized_path(path)
    for source in project.sources:
        if source.path and normalized_path(source.path) == key:
            return source
    source = Source(new_id(), path, str(record.get("name") or Path(path).name), record["media_type"],
                    int(record["duration_ms"]), bool(record.get("has_video", True)), bool(record.get("has_audio", False)),
                    int(record.get("width") or 0), int(record.get("height") or 0), float(record.get("fps") or 0.0))
    project.sources.append(source)
    return source


class Editor:
    """Transactional operations shared by the UI and future edit planners."""

    # Undo history is built on the commands (history_patch.py): each step keeps only the inverse of what its
    # command changed. With CUTROOM_CHECK_UNDO=1 (tests, Self-Test) every step also keeps the whole project it
    # leads to and each undo and redo is compared with it, list and key order included (owner's decision 59).
    check_history = os.environ.get("CUTROOM_CHECK_UNDO", "") == "1"
    HISTORY_LIMIT = 100
    # Content policy (content_policy.py): called with each source a change newly puts on the timeline; raises a
    # ValueError for a blocked or unconfirmed held file, so the change is refused like any other. Set by the app.
    content_gate: Callable | None = None
    # The owner's nasheed library (nasheeds.NasheedLibrary), set by the window: AI plans in an Islamic video may
    # place a nasheed but not ordinary music (auto_plan.ordinary_music_ids). None = unknown, nothing is refused.
    nasheed_library = None
    # The template library (template_format.TemplateStore), set by the window and the CLI like vidu_default; the
    # "templates" fixture gives each command example an instance attribute with its own temporary library.
    template_store = None
    # True only while Auto Edit builds a derived sequence - a Short (auto_plan.apply_plan sets it for its one undo
    # group, and the dry runs of such a plan on their scratch copies): there extract_ranges may take a protected part
    # out completely, and the builder refuses a result that shows one in part (project_validator.protected_cuts).
    # For every other caller - Find Pauses, Clean Up Speech, Cut by Transcript, the Transcript panel's Delete -
    # extract_ranges refuses any cut into a protected part, as before.
    derived_build = False
    # nasheeds.keep_background (set by nasheeds.attach): after a change of the talk, a long talk's background nasheed
    # is laid again inside the same change - the same undo step (decision 51). None: nothing is kept up to date.
    background_keeper: Callable | None = None
    # Copy on write (_fork, _settle, _validate_change): a change copies only the records it reaches and checks only
    # what it made, so its cost follows the change, not the project's size (one clip move with 1 200 clips: 137 ms
    # before). False: every change copies and validates the whole project, the classic way (the A/B benchmark
    # benchmarks/editor_command_cost.py and the equivalence tests use it).
    fast_changes = True
    # Check mode of the copy on write: each change is validated in full as well (the two verdicts must agree), and
    # the committed project must be exactly as it was (nothing may change it in place). On in tests (unittest or
    # pytest loaded), with CUTROOM_CHECK_CHANGES=1 or CUTROOM_CHECK_UNDO=1, and for an editor with check_history.
    check_changes = (os.environ.get("CUTROOM_CHECK_CHANGES", "") == "1" or check_history
                     or "unittest" in sys.modules or "pytest" in sys.modules)

    def __init__(self, project: Project | None = None) -> None:
        # clone_data, not deepcopy: the same independent tree (every change already relies on it) at a quarter of
        # the cost - a scratch editor for a dry run on the 1-hour project took ~230 ms to copy with deepcopy.
        self.project = clone_data(project) if project is not None else Project.new()
        self.project.validate()
        self.revision = 0
        self._undo: list[HistoryStep] = []
        self._redo: list[HistoryStep] = []
        self._saved_state: dict[str, Any] | None = self.project.to_dict()
        self._saved_project: Project | None = clone_data(self.project)
        # Command layer (command_layer.py): executed commands; the command running now (it names the history
        # step its changes go into); an open group's label and its one undo step.
        self.command_history: list = []
        self._active_command = ""
        self._command_serial = 0
        self._command_group = ""
        self._group_step: HistoryStep | None = None

    def begin_group(self, label: str) -> None:
        if self._command_group:
            # Groups never overlap: an open one closes whole first (its patch worked out, its snapshot released);
            # otherwise its step would stay with no patch and keep the whole starting project alive.
            self.end_group()
        self._command_group = label or "Edit"
        self._group_step = None

    def end_group(self) -> None:
        """Close the group: its step's patch is worked out once, from the group's start to its end. A group (an Auto
        Edit plan, a recipe) that changed the project is validated in full once more at its end, beside the quick
        check of each of its changes; a result that fails is taken back whole and refused."""
        step = self._group_step
        closed = None
        if step is not None and step.patch is None and self._undo and self._undo[-1] is step:
            step.patch = make_patch(step.snapshot, self.project)
            if not self.check_history:
                step.snapshot = None
            closed = step
        self._command_group = ""
        self._group_step = None
        if closed is not None and self.fast_changes:
            try:
                self.project.validate()
            except ValueError:
                if self._undo and self._undo[-1] is closed:
                    self.discard_last_step()
                raise

    @property
    def _undo_labels(self) -> list[str]:
        return [step.label for step in self._undo]

    @property
    def _redo_labels(self) -> list[str]:
        return [step.label for step in self._redo]

    @property
    def dirty(self) -> bool:
        # Dataclass equality over the saved copy: the same answer as comparing to_dict()
        # outputs (both walk the fields) without serializing 900 clips per window refresh.
        return self._saved_project is None or self.project != self._saved_project

    def history(self) -> tuple[list[str], int]:
        """(labels, current index): index 0 = start of the available history."""
        labels = ["Start of history", *(step.label for step in self._undo),
                  *(step.label for step in reversed(self._redo))]
        return labels, len(self._undo)

    def history_commands(self) -> list[list[str]]:
        """The registered commands each History entry holds, parallel to history()'s labels."""
        return [[], *(list(step.commands) for step in self._undo),
                *(list(step.commands) for step in reversed(self._redo))]

    def note_commands(self, commands) -> None:
        """Name commands that ran in a scratch editor (an extension's edit) on the step their change became."""
        if self._undo and commands:
            self._undo[-1].commands.extend(commands)

    def go_to_history(self, index: int) -> None:
        """Jump to a History entry by repeated undo/redo (each step reversible)."""
        labels, current = self.history()
        if type(index) is not int or not 0 <= index < len(labels):
            raise ValueError("That history entry is no longer available.")
        while current > index:
            self.undo()
            current -= 1
        while current < index:
            self.redo()
            current += 1

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def mark_saved(self) -> None:
        self._saved_state = self.project.to_dict()
        self._saved_project = clone_data(self.project)

    def reset(self, project: Project, saved: bool = True) -> None:
        project.validate()
        self.project = deepcopy(project)
        self._undo.clear()
        self._redo.clear()
        self._group_step = None
        self._saved_state = self.project.to_dict() if saved else None
        self._saved_project = clone_data(self.project) if saved else None
        self.revision += 1

    def _change(self, operation: Callable[[Project], _T]) -> _T:
        before = self.project
        forked = _fork(before) if self.fast_changes else None
        if forked is None:  # The classic way: the whole project copied, the whole result validated.
            candidate, made_clips = clone_data(before), None
            result = self._operate(operation, candidate)
            candidate.validate()
        else:
            candidate, fork = forked
            checking = self.check_changes or self.check_history
            snapshot = clone_data(before) if checking else None
            result = self._operate(operation, candidate)
            delta = _settle(candidate, before, fork)
            if checking:
                _check_fork(before, snapshot, candidate, delta)
            self._validate_quickly(candidate, before, delta, checking)
            made_clips = None if delta.full else delta.made.get("clips", [])
        gate = self.content_gate
        if gate is not None:  # Every path that places media goes through here (one path for every change).
            # Clips of the other sequences count as placed too: switching to a sequence rebuilds the active one
            # from its record, and a held clip placed there earlier (an older project) must not make that sequence
            # impossible to open (found by the review, item P3); a NEW placement of a held file is still refused.
            # After a copy-on-write change only the clips it made can be new placements (the others are the
            # committed clips themselves).
            clips = candidate.clips if made_clips is None else made_clips
            if clips:
                committed = self.project.clips
                placed = set(zip(map(_ID, committed), map(_SOURCE_ID, committed)))
                for record in self.project.other_sequences.values():
                    placed.update((clip.get("id"), clip.get("source_id")) for clip in record.get("clips", []))
                sources = dict(zip(map(_ID, candidate.sources), candidate.sources))
                for clip in clips:
                    if (clip.id, clip.source_id) not in placed and clip.source_id in sources:
                        gate(sources[clip.source_id])
        group = self._command_group
        step = self._group_step if group else None
        if step is not None and self._undo and self._undo[-1] is step:
            # A group's later changes join its one step; its patch is worked out when the group closes.
            changed = candidate != self.project  # Field-wise dataclass equality, without to_dict().
        elif group:
            changed = candidate != self.project
            if changed:  # The group's first change: keep where it started until it closes.
                step = self._group_step = HistoryStep(group, None, self.project)
        else:
            patch = make_patch(self.project, candidate)  # Empty exactly when the projects are equal.
            changed = bool(patch)
            if changed:
                step = HistoryStep(_history_label(), patch, self.project if self.check_history else None)
        if changed:
            if not self._undo or self._undo[-1] is not step:
                self._undo.append(step)
                del self._undo[:-self.HISTORY_LIMIT]
            if self._active_command and step.serial != self._command_serial:
                step.commands.append(self._active_command)  # Each command run is listed once per step.
                step.serial = self._command_serial
            self._redo.clear()
            self.project = candidate
            self.revision += 1
        return result

    def _operate(self, operation: Callable[[Project], _T], candidate: Project) -> _T:
        """Run a change on the candidate, then what follows every change: the background nasheed kept up to date and
        the visual groups' spans."""
        result = operation(candidate)
        keeper = self.background_keeper
        if keeper is not None:  # Cheap without a Background Nasheed track (nasheeds.keep_background).
            keeper(self, self.project, candidate)
        clips = candidate.clips
        # Looking for groups must not copy every clip of a copy-on-write list.
        if any(map(_IS_GROUP, list.__iter__(clips) if isinstance(clips, list) else clips)):
            from layer_groups import reconcile_spans
            reconcile_spans(candidate)
        return result

    @staticmethod
    def _validate_quickly(candidate: Project, before: Project, delta: _Delta, checking: bool) -> None:
        """_validate_change; in check mode the whole validation runs too, and the two must agree."""
        try:
            _validate_change(candidate, before, delta)
            quick = None
        except ValueError as error:
            quick = error
        if checking:
            try:
                candidate.validate()
                full = None
            except ValueError as error:
                full = error
            if (quick is None) != (full is None):
                raise AssertionError(f"The quick check of a change ({quick!r}) disagrees with the whole validation "
                                     f"({full!r}).")
            if full is not None:
                raise full
        elif quick is not None:
            raise quick

    @staticmethod
    def _unlocked(project: Project, track_id: str, clip=None, parent_index=None) -> None:
        if project.track(track_id).locked:
            raise ValueError("This track is locked. Unlock it before editing.")
        if clip is not None and clip.parent_id:
            from layer_groups import ancestors
            if any(project.track(parent.track_id).locked for parent in ancestors(project, clip, parent_index)):
                raise ValueError("A parent group track is locked. Unlock it before editing its children.")

    def _restore(self, step: HistoryStep) -> tuple[Project, dict]:
        """The project ``step`` leads to, and the patch that leads back to the current one. Nothing changes
        until both exist, so a step that cannot be rebuilt leaves the project and the history as they were."""
        if step.patch is None:  # A group that is still open: its starting project.
            return step.snapshot, make_patch(self.project, step.snapshot)
        restored, back = apply_patch(self.project, step.patch)
        if self.check_history and step.snapshot is not None:
            _check_restored(restored, step.snapshot, step.label)
        return restored, back

    def undo(self) -> None:
        if self._undo:
            step = self._undo[-1]
            restored, back = self._restore(step)
            self._undo.pop()
            self._redo.append(HistoryStep(step.label, back, self.project if self.check_history else None,
                                          step.commands))
            self.project = restored
            self.revision += 1

    def redo(self) -> None:
        if self._redo:
            step = self._redo[-1]
            restored, back = self._restore(step)
            self._redo.pop()
            self._undo.append(HistoryStep(step.label, back, self.project if self.check_history else None,
                                          step.commands))
            self.project = restored
            self.revision += 1

    def discard_last_step(self) -> None:
        """Undo the newest history step and drop it: it does not go onto Redo. A plan or a recipe that failed
        half-way rolls back with this, so its partial changes are gone for good (undo() alone would keep them one
        Redo away). Nothing happens when the history is empty."""
        if not self._undo:
            return
        self.undo()
        self._redo.pop()

    def restore_checkpoint(self, project: Project) -> None:
        """Bring the whole project back to ``project``, a checkpoint Auto Edit saved before one of its edits
        (ai_checkpoints.py): every sequence and the Media Bin as they were then. One undo step, so the restore can
        be undone like any edit, and the history before it stays. Another project's checkpoint is refused."""
        def restore(current: Project) -> None:
            if not isinstance(project, Project):
                raise ValueError("A checkpoint holds a whole project.")
            if project.id != current.id:
                raise ValueError("This checkpoint belongs to another project.")
            current.__dict__.clear()  # The lookup indexes too: they belong to the lists being replaced.
            current.__dict__.update(clone_data(project).__dict__)
        self._change(restore)

    def add_source(self, source: Source) -> str:
        if source.media_type == "Graphic" and not source.is_lottie:
            raise ValueError("Create generated media with Add Graphic instead of importing a file.")
        path_key = normalized_path(source.path)
        for existing in self.project.sources:
            if existing.path and normalized_path(existing.path) == path_key:
                return existing.id

        def add(project: Project) -> str:
            value = deepcopy(source)
            value.path = str(Path(value.path).resolve(strict=False))
            if value.is_lottie:
                value.graphic.lottie["path"] = value.path  # The renderer reads the file from the graphic alone.
            project.sources.append(value)
            return value.id
        return self._change(add)

    def add_clip(
        self, source_id: str, track_id: str, start_ms: int | None = None,
        in_ms: int | None = None, duration_ms: int | None = None,
    ) -> str:
        def add(project: Project) -> str:
            self._unlocked(project, track_id)
            source = project.source(source_id)
            source_in = source.source_in_ms if in_ms is None else in_ms
            start = start_ms
            if start is None:
                start = max((clip.end_ms for clip in _reading(project.clips) if clip.track_id == track_id), default=0)
            duration = duration_ms
            if duration is None:
                source_out = source.source_out_ms or source.duration_ms
                duration = 5000 if source.is_still and in_ms is None and source.source_out_ms is None else source_out - source_in
            clip = Clip(new_id(), source_id, track_id, start, source_in, duration)
            project.clips.append(clip)
            return clip.id
        return self._change(add)

    def insert_edit(self, source_id: str, track_id: str, position_ms: int) -> str:
        """Insert the source's In/Out at the playhead, rippling later clips (one undo)."""
        from three_point import insert_edit
        _integer(position_ms, "Insert position", 0, MAX_TIME_MS)

        def change(project: Project) -> str:
            refuse_protected_split(project, position_ms, "The insert")  # Never inside recitation (request 109).
            return insert_edit(project, source_id, track_id, position_ms, editor_cls=Editor, new_id=new_id,
                               clip_cls=Clip)
        return self._change(change)

    def overwrite_edit(self, source_id: str, track_id: str, position_ms: int) -> str:
        """Place the source's In/Out at the playhead over what is there (one undo)."""
        from three_point import _source_range, overwrite_edit
        _integer(position_ms, "Overwrite position", 0, MAX_TIME_MS)

        def change(project: Project) -> str:
            _source, _in_ms, length = _source_range(project, source_id)  # Never over recitation (request 109).
            refuse_protected_overwrite(project, track_id, position_ms, position_ms + length)
            return overwrite_edit(project, source_id, track_id, position_ms, editor_cls=Editor, new_id=new_id,
                                  clip_cls=Clip)
        return self._change(change)

    def freeze_frame(self, clip_id: str, position_ms: int, image_source: Source, hold_ms: int = 2000) -> str:
        """Insert a still hold of the frame at the playhead (adds the still to the bin; one undo)."""
        from three_point import freeze_frame

        def change(project: Project) -> str:
            refuse_protected_split(project, position_ms, "The freeze frame")  # Request 109.
            return freeze_frame(project, clip_id, position_ms, deepcopy(image_source), hold_ms, editor_cls=Editor,
                                new_id=new_id, clip_cls=Clip)
        return self._change(change)

    def add_sources_at(self, source_ids: list[str], track_id: str, start_ms: int) -> list[str]:
        """Place several bin sources sequentially from a drop as one undoable edit."""
        def place(project: Project) -> list[str]:
            self._unlocked(project, track_id)
            track = project.track(track_id)
            _integer(int(start_ms), "Drop start", 0, MAX_TIME_MS)
            if not isinstance(source_ids, list) or not source_ids:
                raise ValueError("The drop contained no usable media.")
            cursor = start_ms
            created: list[str] = []
            for source_id in source_ids:
                source = project.source(source_id)
                if track.kind == "Video" and not source.has_video:
                    raise ValueError(
                        f"{source.name} has no picture and cannot be placed on {track.name}."
                    )
                if track.kind == "Audio" and not source.has_audio:
                    raise ValueError(
                        f"{source.name} has no sound and cannot be placed on {track.name}."
                    )
                selected_in = source.source_in_ms
                selected_out = source.source_out_ms
                if source.is_still and not selected_out and not selected_in:
                    duration = 5000
                else:
                    duration = (selected_out or source.duration_ms) - selected_in
                if duration <= 0:
                    raise ValueError(f"{source.name} has no selected media to place on the timeline.")
                if source.media_type not in ("Image", "Graphic") and selected_in + duration > source.duration_ms:
                    raise ValueError(f"{source.name}'s selected range extends beyond the source file.")
                overlap = any(
                    other.track_id == track_id
                    and cursor < other.end_ms and other.start_ms < cursor + duration
                    for other in project.clips
                )
                if overlap:
                    raise ValueError(
                        f"{source.name} would overlap an existing clip on {track.name}. "
                        "Drop on free space or another compatible track."
                    )
                clip = Clip(new_id(), source_id, track_id, cursor, selected_in, duration)
                project.clips.append(clip)
                cursor += duration
                created.append(clip.id)
            return created
        return self._change(place)

    def split_clip(self, clip_id: str, position_ms: int) -> str:
        def split(project: Project) -> str:
            clip = project.clip(clip_id)
            if clip.is_group:
                raise ValueError("Split child layers inside a visual group.")
            self._unlocked(project, clip.track_id, clip)
            _integer(position_ms, "Split position", 0, MAX_TIME_MS)
            if not clip.start_ms < position_ms < clip.end_ms:
                raise ValueError("Place the playhead inside the selected clip to split it.")
            offset = position_ms - clip.start_ms
            self._anchor_fades(clip)
            right = deepcopy(clip)
            right.id = new_id()
            right.start_ms = position_ms
            right.in_ms += offset if clip.speed == 1.0 else round(offset * clip.speed)
            right.duration_ms -= offset
            right.effect_offset_ms += offset
            clip.duration_ms = offset
            project.clips.append(right)
            return right.id
        return self._change(split)

    def trim_clip(self, clip_id: str, in_ms: int, out_ms: int, *, keep_end: bool = False) -> None:
        def trim(project: Project) -> None:
            clip = project.clip(clip_id)
            if clip.is_group:
                raise ValueError("Trim child layers; the visual group's span follows its content.")
            self._unlocked(project, clip.track_id, clip)
            _integer(in_ms, "Source in point", 0, MAX_TIME_MS)
            _integer(out_ms, "Source out point", 1, MAX_TIME_MS)
            if getattr(clip, "speed", 1.0) != 1.0:
                raise ValueError("Reset this clip's speed to 100% before using this trim tool.")
            if out_ms <= in_ms:
                raise ValueError("The source out point must be after the in point.")
            self._anchor_fades(clip)
            clip.effect_offset_ms += in_ms - clip.in_ms
            if keep_end:
                clip.start_ms += in_ms - clip.in_ms
            clip.in_ms = in_ms
            clip.duration_ms = out_ms - in_ms
        self._change(trim)

    def move_clip(self, clip_id: str, start_ms: int, track_id: str | None = None, snap_ms: int = 0) -> None:
        def move(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            target_track = track_id or clip.track_id
            self._unlocked(project, target_track)
            _integer(start_ms, "Clip start", 0, MAX_TIME_MS)
            _integer(snap_ms, "Snap distance", 0, MAX_TIME_MS)
            start = start_ms
            if snap_ms:
                edges = {0}
                for other in project.clips:
                    if other.id != clip_id:
                        edges.update((other.start_ms, other.end_ms))
                options = {edge for edge in edges} | {edge - clip.duration_ms for edge in edges}
                nearby = [option for option in options if option >= 0 and abs(option - start) <= snap_ms]
                if nearby:
                    start = min(nearby, key=lambda option: (abs(option - start), option))
            if clip.is_group:
                from layer_groups import descendants
                delta = start-clip.start_ms
                parent_index = {c.id: c for c in project.clips}
                for child in descendants(project, clip.id):
                    self._unlocked(project, child.track_id, child, parent_index)
                    child.start_ms += delta
            clip.start_ms = start
            clip.track_id = target_track
        self._change(move)

    def set_clip_blend_mode(self, clip_id: str, mode: str) -> None:
        """Blend mode of a picture layer over the layers beneath (one undo)."""
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("Blend modes apply to picture layers.")
            clip.blend_mode = mode
        self._change(change)

    def set_clip_audio_processing(self, clip_id: str, values: dict) -> None:
        """Noise reduction / rumble / gate / EQ / compressor / limiter for one clip (one undo). A clip that is mostly
        protected recitation in an Islamic video is cleaned with the Recitation profile (decision 62)."""
        from audio_cleanup import LIMITS, recitation_cleanup, validate as validate_audio
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            cleaned = {k: (round(float(v), 2) if not isinstance(v, bool) else v) for k, v in dict(values).items()
                       if k in LIMITS and v != LIMITS[k][0]}
            validate_audio(cleaned)
            cleaned = recitation_cleanup(project, clip, cleaned)
            clip.audio_processing = cleaned
        self._change(change)

    def set_clip_speed(self, clip_id: str, speed: float, interpolation: str | None = None) -> None:
        """Constant speed (25-400 %), keeping the same source span: the clip's
        timeline duration becomes span / speed; ``interpolation`` (sampling /
        blend / flow) says how slow motion fills the frames in between. One
        undoable change."""
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if type(speed) not in (int, float) or not .25 <= speed <= 4:
                raise ValueError("Clip speed must be between 25% and 400%.")
            if float(speed) != 1.0:
                refuse_protected_timing(project, clip, "Changing the speed")
            if interpolation is not None:
                if interpolation not in SPEED_INTERPOLATIONS:
                    raise ValueError("Speed interpolation must be sampling, blend or flow.")
                clip.speed_interpolation = interpolation
            span = clip.out_ms - clip.in_ms
            self._anchor_fades(clip)
            clip.speed = round(float(speed), 4)
            clip.duration_ms = max(1, round(span / clip.speed))
            if clip.out_ms > clip.in_ms + span:  # Rounding must never read past the old Out.
                clip.duration_ms -= 1
        self._change(change)

    def nudge_clip(self, clip_id: str, frames: int) -> int:
        """Move a clip by whole sequence frames (manual sync offset). One undo; refused
        if it would start before 0 or overlap. Returns the new start."""
        def change(project: Project) -> int:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if type(frames) is not int or frames == 0 or abs(frames) > 10_000:
                raise ValueError("Nudge by a whole number of frames.")
            rate = project.frame_rate
            index = round(clip.start_ms * rate / 1000) + frames  # From the clip's nearest frame.
            start = round(index * 1000 / rate)
            if start < 0:
                raise ValueError("The clip is already at the start of the timeline.")
            delta = start - clip.start_ms
            if clip.is_group:
                from layer_groups import descendants
                for child in descendants(project, clip.id):
                    child.start_ms += delta
            clip.start_ms = start
            return start
        return self._change(change)

    def move_clips(self, moves) -> None:
        """Move several clips together (timeline multi-selection drag): one undo;
        refused as a whole when any clip is on a locked track or would overlap."""
        def move(project: Project) -> None:
            if not isinstance(moves, list) or not moves:
                raise ValueError("Select clips to move.")
            from layer_groups import descendants
            parent_index = {c.id: c for c in project.clips}
            for clip_id, start_ms, track_id in moves:
                clip = project.clip(clip_id)
                self._unlocked(project, clip.track_id, clip, parent_index)
                target_track = track_id or clip.track_id
                self._unlocked(project, target_track)
                _integer(start_ms, "Clip start", 0, MAX_TIME_MS)
                delta = start_ms - clip.start_ms
                if clip.is_group:
                    for child in descendants(project, clip.id):
                        self._unlocked(project, child.track_id, child, parent_index)
                        child.start_ms += delta
                clip.start_ms = start_ms
                clip.track_id = target_track
        self._change(move)

    def remove_clips(self, clip_ids) -> None:
        """Delete several clips (no ripple) in one undo; visual groups take their layers."""
        def remove(project: Project) -> None:
            ids = list(dict.fromkeys(clip_ids))
            if not ids:
                raise ValueError("Select clips to delete.")
            from layer_groups import descendants
            parent_index = {c.id: c for c in project.clips}
            removed = set()
            for clip_id in ids:
                clip = project.clip(clip_id)
                self._unlocked(project, clip.track_id, clip, parent_index)
                removed.add(clip.id)
                if clip.is_group:
                    for child in descendants(project, clip.id):
                        self._unlocked(project, child.track_id, child, parent_index)
                        removed.add(child.id)
            project.clips = [c for c in project.clips if c.id not in removed]
        self._change(remove)

    def copy_clips(self, clip_ids) -> list[dict]:
        """Plain records of the selected top-level clips (effects, keyframes, sound settings
        included) for a later paste, ordered by start; relative timing is kept by the
        records' start_ms. Groups and their layers are not copied."""
        ids = list(dict.fromkeys(clip_ids))
        if not ids:
            raise ValueError("Select clips to copy.")
        records = []
        for clip_id in ids:
            clip = self.project.clip(clip_id)
            if clip.is_group or clip.parent_id:
                raise ValueError("Copy top-level clips; nested layers are copied with their composition.")
            records.append(plain_data(clip))
        records.sort(key=lambda record: record["start_ms"])
        return records

    def paste_clips(self, records, position_ms: int, *, track_id: str | None = None) -> list[str]:
        """Paste copied clip records so the earliest starts at ``position_ms``, each on its
        own original track (or all on ``track_id``), as new clips with new ids; one undo.
        Refused as a whole on a locked track, a missing source or an overlap."""
        def paste(project: Project) -> list[str]:
            if not isinstance(records, list) or not records or not all(isinstance(r, dict) for r in records):
                raise ValueError("Nothing to paste: copy clips first.")
            _integer(position_ms, "Paste position", 0, MAX_TIME_MS)
            first = min(int(record.get("start_ms", 0)) for record in records)
            created = []
            track_ids = {track.id for track in project.tracks}
            source_ids = {source.id for source in project.sources}
            for record in records:
                clip = Clip(**{key: clone_data(value) for key, value in record.items()
                               if key in {item.name for item in fields(Clip)}})
                clip.effects = [effect_from_dict(plain_data(effect)) if isinstance(effect, dict) else effect
                                for effect in record.get("effects", [])]
                clip.id = new_id()
                clip.parent_id, clip.is_group = "", False
                clip.start_ms = position_ms + (int(record.get("start_ms", 0)) - first)
                if track_id:
                    clip.track_id = track_id
                if clip.track_id not in track_ids:
                    raise ValueError("The copied clip's track no longer exists; paste onto a track.")
                if clip.source_id not in source_ids:
                    raise ValueError("The copied clip's media is not in this project's Media Bin.")
                self._unlocked(project, clip.track_id)
                project.clips.append(clip)
                created.append(clip.id)
            return created
        return self._change(paste)

    def duplicate_clips(self, clip_ids) -> list[str]:
        """Copies of the selected clips placed right after the selection's end, on the same
        tracks, keeping their relative timing (one undo)."""
        records = self.copy_clips(clip_ids)
        end = max(int(record["start_ms"]) + int(record["duration_ms"]) for record in records)
        return self.paste_clips(records, end)

    def nudge_clips(self, clip_ids, frames: int) -> None:
        """Move several clips by whole sequence frames in one undo (refused as a whole on overlap)."""
        def change(project: Project) -> None:
            ids = list(dict.fromkeys(clip_ids))
            if not ids:
                raise ValueError("Select clips to nudge.")
            if type(frames) is not int or frames == 0 or abs(frames) > 10_000:
                raise ValueError("Nudge by a whole number of frames.")
            from layer_groups import descendants
            rate = project.frame_rate
            for clip_id in ids:
                clip = project.clip(clip_id)
                self._unlocked(project, clip.track_id, clip)
                index = round(clip.start_ms * rate / 1000) + frames
                start = round(index * 1000 / rate)
                if start < 0:
                    raise ValueError("A selected clip is already at the start of the timeline.")
                delta = start - clip.start_ms
                if clip.is_group:
                    for child in descendants(project, clip.id):
                        child.start_ms += delta
                clip.start_ms = start
        self._change(change)

    def speed_ramp(self, clip_id: str, start_speed: float, end_speed: float, steps: int = 6) -> list[str]:
        """Stepped speed ramp: split the clip into ``steps`` equal SOURCE parts whose
        constant speeds step linearly from start to end, packed end to end from the
        clip's start (each part keeps its source span; pitch-preserving audio).
        One undo step. Returns the piece ids in order."""
        def change(project: Project) -> list[str]:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if clip.is_group or clip.parent_id:
                raise ValueError("Speed ramps apply to top-level clips.")
            for value in (start_speed, end_speed):
                if type(value) not in (int, float) or not .25 <= value <= 4:
                    raise ValueError("Ramp speeds must be between 25% and 400%.")
            if type(steps) is not int or not 2 <= steps <= 24:
                raise ValueError("A speed ramp uses 2 to 24 steps.")
            span = clip.out_ms - clip.in_ms
            if span < steps * 40:
                raise ValueError("The clip is too short for that many ramp steps.")
            inner = Editor(project)  # Reuse the exact split logic (effects, fades, keys, audio fades).
            pieces, current = [clip.id], clip.id
            for step in range(1, steps):
                boundary = clip.start_ms + round(span * step / steps / clip.speed)
                current = inner.split_clip(current, boundary)
                pieces.append(current)
            result = inner.project
            cursor = clip.start_ms
            for index, piece_id in enumerate(pieces):
                piece = result.clip(piece_id)
                piece_span = piece.out_ms - piece.in_ms
                speed = start_speed + (end_speed - start_speed) * index / (steps - 1)
                self._anchor_fades(piece)
                piece.speed = round(float(speed), 4)
                piece.duration_ms = max(1, round(piece_span / piece.speed))
                if piece.out_ms > piece.in_ms + piece_span:
                    piece.duration_ms -= 1
                piece.start_ms = cursor  # Animation clock unchanged, as for Clip Speed.
                cursor += piece.duration_ms
            project.clips = result.clips
            project.sources = result.sources
            return pieces
        return self._change(change)

    def reorder_clip(self, clip_id: str, direction: int) -> None:
        def reorder(project: Project) -> None:
            if type(direction) is not int or direction not in (-1, 1):
                raise ValueError("Reorder direction must be -1 or 1.")
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            ordered = sorted((item for item in project.clips if item.track_id == clip.track_id), key=lambda item: item.start_ms)
            index = next(index for index, item in enumerate(ordered) if item.id == clip_id)
            neighbor_index = index + direction
            if not 0 <= neighbor_index < len(ordered):
                raise ValueError("The clip is already at this end of the track.")
            left, right = sorted((clip, ordered[neighbor_index]), key=lambda item: item.start_ms)
            first_start = left.start_ms
            gap = right.start_ms - left.end_ms
            left.start_ms = first_start + right.duration_ms + gap
            right.start_ms = first_start
        self._change(reorder)

    def remove_clip(self, clip_id: str, ripple: bool = False) -> None:
        def remove(project: Project) -> None:
            selected = project.clip(clip_id)
            self._unlocked(project, selected.track_id, selected)
            if selected.is_group:
                if ripple:
                    raise ValueError("Ripple delete children individually, or delete the visual group without ripple.")
                from layer_groups import descendants
                members = list(descendants(project, selected.id))
                parent_index = {c.id: c for c in project.clips}
                for child in members:
                    self._unlocked(project, child.track_id, child, parent_index)
                removed = {selected.id, *(child.id for child in members)}
                project.clips = [c for c in project.clips if c.id not in removed]
                return
            if not ripple:
                project.clips.remove(selected)
                return
            self._delete_range(project, selected.start_ms, selected.end_ms)
        self._change(remove)

    def add_track(self, kind: str) -> str:
        def add(project: Project) -> str:
            if kind not in ("Video", "Audio"):
                raise ValueError("Choose a Video or Audio track.")
            number = 1 + sum(track.kind == kind for track in project.tracks)
            track = Track(new_id(), f"{'V' if kind == 'Video' else 'A'}{number}", kind)
            project.tracks.append(track)
            return track.id
        return self._change(add)

    def set_sequence_settings(
        self, *, width: int, height: int, fps: int | str, name: str | None = None,
    ) -> None:
        fps = canonical_rate(fps)  # A whole number or an exact ratio ("60000/1001"); anything else: plain words.

        def change(project: Project) -> None:
            project.width = width
            project.height = height
            project.fps = fps
            if name is not None:
                project.name = name
        self._change(change)

    def set_timeline_range(self, start_ms: int = 0, end_ms: int | None = None):
        def change(project):
            project.timeline_in_ms, project.timeline_out_ms = start_ms, end_ms
        self._change(change)

    # ----- several sequences per project (one bin) -----
    @staticmethod
    def _sequence_title(project: Project, name) -> str:
        if not isinstance(name, str) or not name.strip() or "\0" in name or len(name.strip()) > 80:
            raise ValueError("Give the sequence a name of up to 80 characters.")
        name = name.strip()
        if name in project.sequence_names:
            raise ValueError(f"A sequence called '{name}' already exists.")
        return name

    def add_sequence(self, name: str, *, width: int | None = None, height: int | None = None,
                     fps: int | str | None = None, switch: bool = True) -> None:
        """A new empty sequence (default tracks) sharing the bin; becomes active when ``switch``."""
        def change(project: Project) -> None:
            title = self._sequence_title(project, name)
            if len(project.sequence_names) >= MAX_SEQUENCES:
                raise ValueError(f"A project holds at most {MAX_SEQUENCES} sequences.")
            blank = Project.new()
            blank.width, blank.height = width or project.width, height or project.height
            blank.fps = canonical_rate(fps) if fps is not None else project.fps
            order = project.sequence_names + [title]
            if switch:
                project.other_sequences[project.sequence_name] = project.sequence_record()
                for key in SEQUENCE_FIELDS:
                    setattr(project, key, getattr(blank, key))
                project.sequence_name = title
            else:
                project.other_sequences[title] = blank.sequence_record()
            project.sequence_order = order
        self._change(change)

    def switch_sequence(self, name: str) -> None:
        """Make another sequence of the project the active timeline (one undo)."""
        def change(project: Project) -> None:
            if name == project.sequence_name:
                return
            if name not in project.other_sequences:
                raise ValueError(f"There is no sequence called '{name}'.")
            record = project.other_sequences.pop(name)
            project.other_sequences[project.sequence_name] = project.sequence_record()
            order = project.sequence_names
            project.load_sequence_record(name, record)
            project.sequence_order = order
        self._change(change)

    def duplicate_sequence(self, name: str) -> str:
        """A copy of the active sequence (made unique: "Name 2", ...), which becomes active. The clips keep their
        ids, so a plan made for the original applies to the copy (Auto Edit applies into a new sequence); titles,
        captions and other generated graphics get their own copies in the bin, so changing them in one sequence
        leaves the other unchanged. One undo. Returns the new sequence's name."""
        def change(project: Project) -> str:
            base = self._sequence_title(project, name) if name.strip() not in project.sequence_names else name.strip()
            title = base
            for number in range(2, 100):
                if title not in project.sequence_names:
                    break
                title = f"{base[:76]} {number}"
            else:
                raise ValueError(f"Choose another name: '{base}' is used many times.")
            if len(project.sequence_names) >= MAX_SEQUENCES:
                raise ValueError(f"A project holds at most {MAX_SEQUENCES} sequences.")
            record = project.sequence_record()
            sources = {source.id: source for source in project.sources}
            copies: dict[str, str] = {}
            for clip in record["clips"]:
                source = sources.get(clip["source_id"])
                if source is not None and source.media_type == "Graphic":
                    if source.id not in copies:
                        copy = clone_data(source)
                        copy.id = new_id()
                        project.sources.append(copy)
                        copies[source.id] = copy.id
                    clip["source_id"] = copies[source.id]
            order = project.sequence_names + [title]
            project.other_sequences[project.sequence_name] = project.sequence_record()
            project.load_sequence_record(title, record)
            project.sequence_order = order
            return title
        return self._change(change)

    def import_timeline(self, path: str, media_folder: str = "") -> str:
        """A timeline from another editor (OTIO, FCP 7 XML, FCPXML, CMX EDL, auto-editor JSON; AAF with pyaaf2) as
        a NEW active sequence named after the file, in one undo (interchange_import.py). ``media_folder`` is where
        an EDL's reels are searched for. The report of what was left out is in ``last_import_report``. Returns the
        new sequence's name."""
        from interchange_import import import_timeline
        return import_timeline(self, path, media_folder or None)

    def rename_sequence(self, old: str, new: str) -> None:
        def change(project: Project) -> None:
            if old not in project.sequence_names:
                raise ValueError(f"There is no sequence called '{old}'.")
            title = self._sequence_title(project, new)
            order = [title if item == old else item for item in project.sequence_names]
            if old == project.sequence_name:
                project.sequence_name = title
            else:
                project.other_sequences[title] = project.other_sequences.pop(old)
            project.sequence_order = order
        self._change(change)

    def delete_sequence(self, name: str) -> None:
        """Remove a sequence; the project always keeps at least one. Deleting the
        active one switches to its neighbour first."""
        def change(project: Project) -> None:
            names = project.sequence_names
            if name not in names:
                raise ValueError(f"There is no sequence called '{name}'.")
            if len(names) == 1:
                raise ValueError("A project keeps at least one sequence.")
            if name == project.sequence_name:
                index = names.index(name)
                neighbour = names[index - 1] if index else names[1]
                record = project.other_sequences.pop(neighbour)
                project.load_sequence_record(neighbour, record)
            else:
                project.other_sequences.pop(name)
            project.sequence_order = [item for item in names if item != name]
        self._change(change)

    def _range_for_lift(self, project: Project, start_ms, end_ms) -> tuple[int, int]:
        start = project.timeline_in_ms if start_ms is None else start_ms
        end = (project.timeline_out_ms if project.timeline_out_ms is not None else None) if end_ms is None else end_ms
        if end is None or (start_ms is None and end_ms is None and not project.timeline_in_ms
                           and project.timeline_out_ms is None):
            raise ValueError("Mark Timeline In and Out (I / O) around the part to remove.")
        _integer(start, "Range start", 0, MAX_TIME_MS)
        _integer(end, "Range end", 1, MAX_TIME_MS)
        if end <= start:
            raise ValueError("Timeline Out must be after Timeline In.")
        for clip in project.clips:
            if (clip.is_group or clip.parent_id) and clip.start_ms < end and clip.end_ms > start:
                raise ValueError("The range crosses a visual group; ungroup it or move the range first.")
        return start, end

    def lift_range(self, start_ms: int | None = None, end_ms: int | None = None) -> int:
        """Remove everything between Timeline In/Out on unlocked tracks, leaving a gap.
        Locked tracks are untouched. Returns the number of clips affected."""
        def change(project: Project) -> int:
            start, end = self._range_for_lift(project, start_ms, end_ms)
            remaining, affected = [], 0
            for clip in project.clips:
                if clip.end_ms <= start or clip.start_ms >= end or project.track(clip.track_id).locked:
                    remaining.append(clip)
                    continue
                affected += 1
                Editor._anchor_fades(clip)
                original = deepcopy(clip)
                if original.start_ms < start:
                    clip.duration_ms = start - original.start_ms
                    remaining.append(clip)
                if original.end_ms > end:
                    right = deepcopy(original)
                    right.id = new_id() if original.start_ms < start else original.id
                    offset = end - original.start_ms
                    right.start_ms = end
                    right.in_ms += offset if original.speed == 1.0 else round(offset * original.speed)
                    right.effect_offset_ms += offset
                    right.duration_ms = original.end_ms - end
                    remaining.append(right)
            if not affected:
                raise ValueError("Nothing to lift between Timeline In and Out on unlocked tracks.")
            project.clips = remaining
            project.timeline_in_ms, project.timeline_out_ms = 0, None
            return affected
        return self._change(change)

    def extract_range(self, start_ms: int | None = None, end_ms: int | None = None) -> None:
        """Remove Timeline In/Out from every track and close the gap (ripple)."""
        def change(project: Project) -> None:
            start, end = self._range_for_lift(project, start_ms, end_ms)
            if not any(c.start_ms < end and c.end_ms > start for c in project.clips) and not any(
                    c.start_ms >= end for c in project.clips):
                raise ValueError("Nothing to extract between Timeline In and Out.")
            self._delete_range(project, start, end)
            project.timeline_in_ms, project.timeline_out_ms = 0, None
        self._change(change)

    def extract_ranges(self, ranges) -> int:
        """Remove several timeline ranges from every unlocked track and close the gaps
        (like Extract, applied from the last range backwards). One undo. Returns the ms removed. A range that would
        take away part of a protected source range (recitation, quotations) is refused with a sentence naming it:
        the pauses, fillers and transcript lines these ranges come from are found automatically. Only while Auto
        Edit builds a derived sequence (derived_build) is that left to the builder, which lets a protected part go
        completely and never in part."""
        def change(project: Project) -> int:
            cleaned = sorted((int(a), int(b)) for a, b in ranges)
            if not cleaned:
                raise ValueError("Tick at least one range to remove.")
            previous_end = -1
            for start, end in cleaned:
                if start < 0 or end <= start or start < previous_end:
                    raise ValueError("Ranges must be positive, in order and not overlapping.")
                previous_end = end
                self._range_for_lift(project, start, end)
                if not self.derived_build:
                    self._refuse_protected_cut(project, start, end)
            for start, end in reversed(cleaned):
                self._delete_range(project, start, end)
            return sum(end - start for start, end in cleaned)
        return self._change(change)

    def set_volume_key(self, clip_id: str, local_ms: int, gain_db: float) -> None:
        """Add/replace a clip volume keyframe at a clip-local time (one undo)."""
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if not project.source(clip.source_id).has_audio or clip.is_group:
                raise ValueError("This clip has no sound to keyframe.")
            _integer(local_ms, "Volume key time", 0, clip.duration_ms)
            if not isinstance(gain_db, (int, float)) or isinstance(gain_db, bool) or not -60 <= gain_db <= 24:
                raise ValueError("Volume key gain must be between -60 and +24 dB.")
            clock = local_ms + clip.effect_offset_ms
            keys = [key for key in clip.volume_keys if key[0] != clock]
            keys.append([clock, round(float(gain_db), 2)])
            clip.volume_keys = sorted(keys, key=lambda key: key[0])
        self._change(change)

    def clear_volume_keys(self, clip_id: str) -> None:
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if not clip.volume_keys:
                raise ValueError("This clip has no volume keys.")
            clip.volume_keys = []
        self._change(change)

    def unlink_audio(self, clip_id: str) -> str:
        """Split a video clip's own sound onto an Audio track as a separate,
        synced clip (one undo). Trim either side afterwards for J/L cuts."""
        def change(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            source = project.source(clip.source_id)
            if clip.is_group or clip.parent_id or project.track(clip.track_id).kind != "Video":
                raise ValueError("Select a top-level clip on a Video track to unlink its sound.")
            if not source.has_audio or not clip.sound:
                raise ValueError("This clip has no linked sound to unlink.")
            target = next((track for track in project.tracks if track.kind == "Audio" and not track.locked
                           and not any(other.track_id == track.id and other.start_ms < clip.end_ms
                                       and other.end_ms > clip.start_ms for other in _reading(project.clips))), None)
            if target is None:
                number = 1 + sum(track.kind == "Audio" for track in project.tracks)
                target = Track(new_id(), f"A{number}", "Audio")
                project.tracks.append(target)
            sound = Clip(new_id(), clip.source_id, target.id, clip.start_ms, clip.in_ms, clip.duration_ms,
                         audio_gain_db=clip.audio_gain_db, audio_fade_in_ms=clip.audio_fade_in_ms,
                         audio_fade_out_ms=clip.audio_fade_out_ms, speed=clip.speed,
                         audio_processing=deepcopy(clip.audio_processing),
                         effect_offset_ms=clip.effect_offset_ms, volume_keys=deepcopy(clip.volume_keys))
            clip.sound = False
            project.clips.append(sound)
            return sound.id
        return self._change(change)

    def link_audio(self, video_clip_id: str, audio_clip_id: str) -> None:
        """Re-join an unlinked sound clip to its picture when both are still in sync."""
        def change(project: Project) -> None:
            picture, sound = project.clip(video_clip_id), project.clip(audio_clip_id)
            for clip in (picture, sound):
                self._unlocked(project, clip.track_id, clip)
            if picture.sound or project.track(picture.track_id).kind != "Video" or project.track(sound.track_id).kind != "Audio":
                raise ValueError("Select an unlinked picture clip and an Audio-track clip.")
            if (picture.source_id, picture.start_ms, picture.in_ms, picture.duration_ms, picture.speed) != (
                    sound.source_id, sound.start_ms, sound.in_ms, sound.duration_ms, sound.speed):
                raise ValueError("Picture and sound are no longer the same span (J/L cut or moved); "
                                 "line them up before linking.")
            picture.sound = True
            picture.audio_gain_db, picture.audio_fade_in_ms, picture.audio_fade_out_ms = (
                sound.audio_gain_db, sound.audio_fade_in_ms, sound.audio_fade_out_ms)
            picture.audio_processing = deepcopy(sound.audio_processing)
            project.clips.remove(sound)
        self._change(change)

    def create_layer_group(self, name, clip_ids):
        from layer_groups import create_group
        return self._change(lambda project: create_group(project, name, clip_ids))

    def add_transition(self, outgoing_id, incoming_id, kind, duration_ms, alignment="center"):
        """Cross dissolve / dip / slide / push / wipe at a cut, as one undoable change."""
        from transitions import add_transition
        return self._change(lambda project: add_transition(project, outgoing_id, incoming_id, kind, duration_ms,
                                                           alignment))

    def nest_layers(self, name, clip_ids):
        from composition_data import create_composition
        return self._change(lambda project: create_composition(project, name, clip_ids))

    def set_motion_blur(self, samples, angle):
        def change(project):
            project.motion_blur_samples, project.motion_blur_angle = samples, angle
        self._change(change)

    def insert_motion_title(self, payload, start_ms):
        from motion_templates import insert_title

        def change(project: Project):
            made = insert_title(project, payload, start_ms)
            clip = next((item for item in project.clips if item.id == made), None) if isinstance(made, str) else None
            if clip is not None:  # Never over recitation (request 109).
                refuse_protected_cover(project, clip.start_ms, clip.end_ms, "The title")
            return made
        return self._change(change)

    def apply_transition_template(self, clip_id, payload):
        from motion_templates import apply_transition
        self._change(lambda project: apply_transition(project, clip_id, payload))

    def insert_caption_template(self, payload, cues):
        from motion_templates import insert_captions
        return self._change(lambda project: insert_captions(project, payload, cues))

    # ----- Templates, format version 2 (order of work step 11; template_format.py). The library is
    # Editor.template_store; an instance is an ordinary composition clip whose Graphic.template records the
    # template's id and the values it was made with, so its values can be changed later.
    def _template_library(self):
        store = getattr(self, "template_store", None)
        if store is None:
            raise ValueError("The template library is not open here.")
        return store

    @staticmethod
    def _template_kit(store, project: Project):
        """The resolved Brand Kit the project applied, when the library can find kits (TemplateStore.kit_lookup)."""
        record = getattr(project, "brand_kit", {}) or {}
        lookup = getattr(store, "brand_kit", None)
        return lookup(record.get("id", "")) if callable(lookup) and record.get("id") else None

    def insert_template(self, template_id: str, values: dict | None = None, start_ms: int | None = None,
                        track_id: str | None = None, aspect: str = "") -> str:
        """An instance of a library template: a composition clip carrying Graphic.template, on a new track (or on
        ``track_id``) at ``start_ms`` (0 when not given; the window passes the playhead), made for the sequence's
        shape (or ``aspect``) and fitted to its canvas. Its values are the template's defaults, then the project's
        Brand Kit roles, then ``values``. One undo. Returns the clip id."""
        from composition_data import checked_project
        from template_format import aspect_of, bind_brand_kit, check_values, defaults, instance_record, instantiate
        store = self._template_library()
        template = store.get(template_id)
        given = check_values(template, values or {})
        start = 0 if start_ms is None else start_ms
        _integer(start, "The template's position", 0, MAX_TIME_MS)

        def insert(project: Project) -> str:
            merged = defaults(template)
            kit = self._template_kit(store, project)
            if kit:
                merged = bind_brand_kit(template, merged, kit)
            merged.update(given)
            chosen = aspect or aspect_of(project.width, project.height)
            data = instantiate(template, merged, chosen, size=(project.width, project.height))
            child = checked_project(data)
            graphic = Graphic(kind="composition", text="", composition=data,
                              template=instance_record(template, merged, chosen))
            source = Source(new_id(), "", template["name"], "Graphic", child.duration_ms, True, True, child.width,
                            child.height, float(child.frame_rate), graphic=graphic)
            if track_id is None:
                track = Track(new_id(), template["name"], "Video")
                project.tracks.append(track)
            else:
                track = project.track(track_id)
                self._unlocked(project, track.id)
                if track.kind != "Video":
                    raise ValueError("A template instance goes on a video track.")
            clip = Clip(new_id(), source.id, track.id, start, 0, child.duration_ms)
            refuse_protected_cover(project, clip.start_ms, clip.end_ms,  # Never over recitation (request 109).
                                   f"The graphic '{template['name']}'")
            project.sources.append(source)
            project.clips.append(clip)
            return clip.id
        return self._change(insert)

    def set_template_values(self, clip_id: str, values: dict) -> None:
        """Re-make a template instance from its library template with new values (keys left out keep the
        instance's values). The composition is rebuilt, so hand edits inside the instance are replaced. Refused
        with a clear message when the template has left the library. One undo."""
        from composition_data import checked_project
        from template_format import TemplateError, check_values, defaults, instance_record, instantiate
        store = self._template_library()
        if not isinstance(values, dict):
            raise ValueError("Template values are an object {key: value}.")

        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            source = project.source(clip.source_id)
            record = source.graphic.template if source.graphic is not None else None
            if not record:
                raise ValueError("This clip is not a template instance; only instances have template values.")
            try:
                template = store.get(record["id"])
            except TemplateError as error:
                raise ValueError(f"The template '{record['id']}' has left the library, so its values cannot be "
                                 "changed; the instance stays an editable composition (open its layers to edit "
                                 "them).") from error
            known = {parameter["key"] for parameter in template["parameters"]}
            stored = {key: value for key, value in record.get("values", {}).items() if key in known}
            merged = {**defaults(template), **check_values(template, {**stored, **values})}
            aspect = record.get("aspect") or ""
            current = checked_project(source.graphic.composition)
            data = instantiate(template, merged, aspect, size=(current.width, current.height))
            child = checked_project(data)
            source.graphic.composition = data
            source.graphic.template = instance_record(template, merged, aspect)
            source.duration_ms = max(1, child.duration_ms)
            for other in project.clips:  # The instance's length follows its duration value.
                if other.source_id == source.id and not other.is_group:
                    other.duration_ms = child.duration_ms
        self._change(change)

    def save_template(self, template: dict, assets: dict | None = None) -> str:
        """Save a template (template_format) into the library: validated (every problem reported at once), its id
        assigned when missing, the pictures in ``assets`` {file name: path} copied in, its preview rendered. The
        library's own data: no history step. Returns the template id."""
        store = self._template_library()
        if assets is not None and not isinstance(assets, dict):
            raise ValueError("Template assets are an object {file name: path}.")
        return store.save(template, assets={name: Path(str(path)) for name, path in (assets or {}).items()})

    def delete_template(self, template_id: str) -> str:
        """Take a template out of the library; its instances stay editable compositions. Returns the id."""
        self._template_library().delete(template_id)
        return template_id

    def list_templates(self) -> list:
        """The ids of the templates in the library (read-only)."""
        return [item["id"] for item in self._template_library().list()]

    # ----- Brand Kit (owner's addendum r3 section 6; brand_kit.py). Commands take the kit as plain data with
    # absolute file paths (BrandKitStore.resolved), so plans, recipes and the Self-Test can run them.
    def apply_brand_kit(self, kit: dict) -> int:
        """Record the kit (id, name, version) on the project and give its text the kit's styles: captions (on
        "Captions..." tracks), lower thirds (named so) and titles take their style's font and colours - text
        graphics and starter / motion titles (compositions, styled inside) alike. One undo. Returns how many
        graphics changed."""
        from brand_kit import composition_role, graphic_role, style_composition, style_graphic, validate
        validate(kit)

        def change(project: Project) -> int:
            project.brand_kit = {"id": kit["id"], "name": kit["name"], "version": kit["version"]}
            tracks = {track.id: track.name for track in project.tracks}
            sources = {source.id: source for source in project.sources}
            styled = set()
            for clip in project.clips:
                source = sources.get(clip.source_id)
                if source is None or source.id in styled or source.graphic is None or clip.track_id not in tracks:
                    continue
                name = clip.label or source.name
                if source.graphic.kind == "text":
                    style_graphic(kit, source.graphic, graphic_role(tracks[clip.track_id], name))
                elif source.graphic.kind == "composition":
                    # A starter or motion title keeps its text inside an embedded project.
                    source.graphic.composition = style_composition(kit, source.graphic.composition,
                                                                   composition_role(tracks[clip.track_id], name))
                else:
                    continue
                styled.add(source.id)
            return len(styled)
        return self._change(change)

    def insert_brand_intro(self, kit: dict, aspect: str = "", at_ms: int = 0) -> str:
        """The kit's intro (for the sequence's shape, or ``aspect`` 16:9 / 9:16) at the start of the first video
        track - or at ``at_ms``, after a Short's hook (Vidu's starter rule) - and everything after it moves later on
        every unlocked track. One undo. Returns the new clip id."""
        return self._change(self._brand_media(kit, "intro", aspect, at_ms))

    def insert_brand_outro(self, kit: dict, aspect: str = "") -> str:
        """The kit's outro after the end of the sequence on the first video track. One undo. Returns the clip id."""
        return self._change(self._brand_media(kit, "outro", aspect))

    def _brand_media(self, kit: dict, group: str, aspect: str, at_ms: int = 0) -> Callable[[Project], str]:
        """The change that places a kit's intro or outro (each command calls _change itself: its own undo name)."""
        from brand_kit import ASPECTS, aspect_of, validate
        from three_point import insert_edit, overwrite_edit
        validate(kit)
        _integer(at_ms, "The intro's position", 0, MAX_TIME_MS)
        if at_ms > self.project.duration_ms:
            raise ValueError("The intro's position is after the end of the sequence.")
        aspect = aspect or aspect_of(self.project.width, self.project.height)
        if aspect not in ASPECTS:
            raise ValueError("Choose the 16:9 or the 9:16 version.")
        record = kit[group].get(aspect)
        if record is None:
            raise ValueError(f"The Brand Kit '{kit['name']}' has no {group} for {aspect}.")

        def change(project: Project) -> str:
            source = _brand_source(project, record)
            track = next((t for t in project.tracks if t.kind == "Video" and not t.locked), None)
            if track is None:
                raise ValueError("An unlocked video track is needed.")
            if group == "outro":
                return overwrite_edit(project, source.id, track.id, project.duration_ms, editor_cls=Editor,
                                      new_id=new_id, clip_cls=Clip)
            refuse_protected_split(project, at_ms, "The intro")  # Never inside recitation (request 109).
            return insert_edit(project, source.id, track.id, at_ms, editor_cls=Editor, new_id=new_id, clip_cls=Clip)
        return change

    def add_brand_watermark(self, kit: dict) -> str:
        """The kit's watermark logo over the whole sequence on a new top video track, in the kit's corner, size,
        opacity and margin (a picture graphic, so nothing around the logo hides the video). One undo. Returns the
        clip id."""
        from brand_kit import validate, watermark_box
        from effects import Graphic
        validate(kit)
        length = self.project.duration_ms
        if length <= 0:
            raise ValueError("Add clips first: the watermark covers the whole sequence.")
        record, x, y, box_w, box_h, opacity = watermark_box(kit, self.project.width, self.project.height)
        graphic = Graphic(kind="image", text=str(Path(record["file"]).resolve(strict=False)), x=x, y=y,
                          width=box_w, height=box_h)

        validate_graphic(graphic)

        def change(project: Project) -> str:
            # The records themselves (the same shape add_track / add_graphic / add_effect make), on the one copy
            # _change holds: a scratch Editor made about seven full copies of the project here (review item P10).
            number = 1 + sum(track.kind == "Video" for track in project.tracks)
            track = Track(new_id(), f"V{number}", "Video")
            project.tracks.append(track)
            source = Source(new_id(), "", f"{kit['name']} watermark", "Graphic", length, True, False,
                            project.width, project.height, graphic=deepcopy(graphic))
            project.sources.append(source)
            clip = Clip(new_id(), source.id, track.id, 0, 0, length)
            if opacity < 1.0:
                effect = new_effect("transform")
                effect.params["opacity"] = opacity
                clip.effects.append(effect)
            project.clips.append(clip)
            return clip.id
        return self._change(change)

    def restyle_captions(self, from_clip_id: str) -> int:
        """Copy one caption's look (everything but its text, word timings and emphasised key words) to every text
        clip on caption tracks (tracks named "Captions..."). One undo. Returns the count."""
        def change(project: Project) -> int:
            model = project.clip(from_clip_id)
            source = project.source(model.source_id)
            if source.graphic is None or source.graphic.kind != "text":
                raise ValueError("Select a caption (text) clip whose look should be copied.")
            tracks = {t.id for t in project.tracks if t.kind == "Video" and t.name.casefold().startswith("caption")}
            if model.track_id not in tracks:
                raise ValueError("The selected clip is not on a caption track.")
            # caption_restyle: each caption keeps its words, word times, key words, its script's font (Urdu stays
            # Nastaliq) and, when it was moved on its own (off a face), its own height.
            from caption_restyle import moved_alone, restyled
            from caption_styles import refit_box
            others = [clip for clip in project.clips if clip.track_id in tracks and clip.id != model.id
                      and not clip.is_group and project.source(clip.source_id).graphic is not None
                      and project.source(clip.source_id).graphic.kind == "text"]
            keep = {}
            for track_id in tracks:
                lane = [clip for clip in others if clip.track_id == track_id]
                keep.update(zip((clip.id for clip in lane), moved_alone(
                    [project.source(clip.source_id).graphic for clip in lane], project.height)))
            changed = 0
            for clip in others:
                self._unlocked(project, clip.track_id, clip)
                other = project.source(clip.source_id)
                if any(c.id != clip.id and c.source_id == other.id for c in project.clips):
                    other = deepcopy(other)  # Shared source: give this clip its own copy.
                    other.id = new_id()
                    project.sources.append(other)
                    clip.source_id = other.id
                other.graphic = restyled(source.graphic, other.graphic, keep_y=keep.get(clip.id, False))
                refit_box(other.graphic, project)  # The model's box fitted to THIS caption's own words.
                changed += 1
            if not changed:
                raise ValueError("There are no other captions to restyle.")
            return changed
        return self._change(change)

    def update_composition(self, source_id, child):
        from composition_data import update_composition
        self._change(lambda project: update_composition(project, source_id, child))

    def set_layer_parent(self, clip_id, parent_id="", *, keep_world=False):
        from layer_groups import set_parent
        self._change(lambda project: set_parent(project, clip_id, parent_id, keep_world=keep_world))

    def ungroup_layer(self, group_id):
        from layer_groups import ungroup
        self._change(lambda project: ungroup(project, group_id))

    def move_track_order(self, track_id, direction):
        def move(project):
            self._unlocked(project, track_id)
            if type(direction) is not int or direction not in (-1, 1):
                raise ValueError("Track direction must be -1 or 1.")
            index = next(i for i, track in enumerate(project.tracks) if track.id == track_id)
            target = max(0, min(len(project.tracks)-1, index+direction))
            project.tracks.insert(target, project.tracks.pop(index))
        self._change(move)

    def remove_track(self, track_id: str) -> None:
        """Delete an EMPTY track (no clips, not the last of its kind, not another track's
        ducking key or matte source). One undo."""
        def remove(project: Project) -> None:
            track = project.track(track_id)
            self._unlocked(project, track_id)
            if any(clip.track_id == track_id for clip in project.clips):
                raise ValueError("Delete or move the clips on this track first.")
            if sum(other.kind == track.kind for other in project.tracks) <= 1:
                raise ValueError(f"Keep at least one {track.kind.lower()} track.")
            if any(getattr(other, "duck_under", "") == track_id for other in project.tracks):
                raise ValueError("Another track ducks under this one; turn that off first.")
            index = next(i for i, other in enumerate(project.tracks) if other.id == track_id)
            above = project.tracks[index + 1] if index + 1 < len(project.tracks) else None
            if above is not None and getattr(above, "matte_mode", "") and above.kind == "Video":
                raise ValueError("The track above uses this track as its matte; turn that off first.")
            project.tracks.pop(index)
        self._change(remove)

    def rename_track(self, track_id: str, name: str) -> None:
        """A new track name (1-40 characters). One undo."""
        def rename(project: Project) -> None:
            track = project.track(track_id)
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 or "\0" in name:
                raise ValueError("Track names are 1-40 characters.")
            track.name = name.strip()
        self._change(rename)

    def set_track_state(
        self, track_id: str, locked: bool | None = None,
        muted: bool | None = None, hidden: bool | None = None, solo: bool | None = None,
        gain_db: float | None = None, pan: float | None = None,
        duck_under: str | None = None, duck_ratio: float | None = None,
    ) -> None:
        def change(project: Project) -> None:
            track = project.track(track_id)
            for name, value in (("locked", locked), ("muted", muted), ("hidden", hidden), ("solo", solo)):
                if value is not None:
                    if type(value) is not bool:
                        raise ValueError("Track controls must be on or off.")
                    setattr(track, name, value)
            if gain_db is not None:
                track.gain_db = round(float(gain_db), 2)
            if pan is not None:
                track.pan = round(float(pan), 3)
            if duck_under is not None:
                track.duck_under = duck_under
            if duck_ratio is not None:
                track.duck_ratio = float(duck_ratio)
        self._change(change)

    def add_audio_bus(self, name: str) -> None:
        """A new audio bus (submix) with unity gain, centre pan, unmuted. One undo."""
        def change(project: Project) -> None:
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 or name.strip() == "Master":
                raise ValueError("Give the bus a name of 1-40 characters (not 'Master').")
            if name.strip() in project.audio_buses:
                raise ValueError("A bus with that name already exists.")
            project.audio_buses[name.strip()] = dict(BUS_DEFAULTS)
        self._change(change)

    def remove_audio_bus(self, name: str) -> None:
        """Remove a bus; its tracks go straight to the master again. One undo."""
        def change(project: Project) -> None:
            if name not in project.audio_buses:
                raise ValueError("That bus no longer exists.")
            del project.audio_buses[name]
            for track in project.tracks:
                if track.bus == name:
                    track.bus = ""
        self._change(change)

    def set_bus_state(self, name: str, gain_db: float | None = None, pan: float | None = None,
                      muted: bool | None = None) -> None:
        """Bus fader / pan / mute (the project validation bounds them). One undo."""
        def change(project: Project) -> None:
            if name not in project.audio_buses:
                raise ValueError("That bus no longer exists.")
            settings = project.audio_buses[name]
            if gain_db is not None:
                settings["gain_db"] = round(float(gain_db), 2)
            if pan is not None:
                settings["pan"] = round(float(pan), 3)
            if muted is not None:
                if type(muted) is not bool:
                    raise ValueError("Bus mute must be on or off.")
                settings["muted"] = muted
        self._change(change)

    def set_track_bus(self, track_id: str, bus: str) -> None:
        """Route a track's sound through a bus ("" = straight to the master). One undo."""
        def change(project: Project) -> None:
            track = project.track(track_id)
            if bus and bus not in project.audio_buses:
                raise ValueError("Add the bus first (Audio Mixer > Add Bus).")
            track.bus = bus
        self._change(change)

    def set_track_matte(self, track_id: str, mode: str) -> None:
        """Use the video track directly above as this track's matte ("" = off). One undo."""
        def change(project: Project) -> None:
            track = project.track(track_id)
            self._unlocked(project, track_id)
            if track.kind != "Video":
                raise ValueError("Track mattes apply to video tracks.")
            if mode not in ("", *MATTE_MODES):
                raise ValueError("Choose an alpha, inverted alpha, luma or inverted luma matte.")
            if mode and any(c.track_id == track_id and (c.parent_id or c.is_group) for c in project.clips):
                raise ValueError("Track mattes apply to top-level layers (not inside visual groups) in this version.")
            track.matte_mode = mode
        self._change(change)

    def normalize_loudness(self, measured_lufs: float, target_lufs: float) -> float:
        """Shift every sound-carrying track's gain by (target - measured) in ONE
        undo step, keeping the relative mix. Returns the applied offset in dB."""
        import math
        for value, label in ((measured_lufs, "Measured loudness"), (target_lufs, "Target loudness")):
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                raise ValueError(f"{label} must be a finite LUFS number (is the timeline silent?).")
        if not -36.0 <= float(target_lufs) <= -6.0:
            raise ValueError("Target loudness must be between -36 and -6 LUFS.")
        offset = round(float(target_lufs) - float(measured_lufs), 2)

        def change(project: Project) -> None:
            audible = {clip.track_id for clip in project.clips
                       if not clip.is_group and clip.sound and getattr(project.source(clip.source_id), "has_audio", False)}
            if not audible:
                raise ValueError("The timeline has no clips with sound to normalize.")
            if abs(offset) < 0.05:
                raise ValueError("The timeline is already at the target loudness.")
            for track in project.tracks:
                if track.id in audible:
                    gain = round(track.gain_db + offset, 2)
                    if not -60.0 <= gain <= 24.0:
                        raise ValueError(f"Track {track.name} would need {gain:+.1f} dB (allowed -60 to +24 dB). "
                                         "Adjust clip gain first.")
                    track.gain_db = gain
        self._change(change)
        return offset

    def replace_clip_media(self, clip_id: str, new_source: Source) -> str:
        """Point one clip at new media that holds exactly its range (render-and-replace,
        e.g. stabilized): the new source is added to the bin, the clip plays it from 0;
        timing, effects and keys stay; the old media stays in the bin. One undo."""
        def change(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if new_source.duration_ms + 50 < clip.duration_ms:
                raise ValueError("The new media is shorter than the clip.")
            source = deepcopy(new_source)
            if any(s.id == source.id for s in project.sources):
                source.id = new_id()
            project.sources.append(source)
            clip.source_id = source.id
            clip.in_ms = 0
            clip.duration_ms = min(clip.duration_ms, source.duration_ms)
            return source.id
        return self._change(change)

    def retime_clip_media(self, clip_id: str, new_source: Source, duration_ms: int) -> str:
        """Point one clip at re-timed new media (e.g. a smooth speed ramp) and give it
        the new media's length: plays from 0 at 100 %; start, effects and keys stay
        (animation clock unchanged, as for Clip Speed); fades stay anchored to the
        ends. The old media stays in the bin. One undo."""
        def change(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if clip.is_group or clip.parent_id:
                raise ValueError("Re-timed media applies to top-level clips.")
            if type(duration_ms) is not int or not 1 <= duration_ms <= new_source.duration_ms + 50:
                raise ValueError("The new length must fit inside the new media.")
            source = deepcopy(new_source)
            if any(s.id == source.id for s in project.sources):
                source.id = new_id()
            project.sources.append(source)
            self._anchor_fades(clip)
            clip.source_id = source.id
            clip.in_ms = 0
            clip.speed = 1.0
            clip.duration_ms = duration_ms
            return source.id
        return self._change(change)

    def relink_source(self, source_id: str, new_source: Source) -> None:
        def relink(project: Project) -> None:
            previous = project.source(source_id)
            if previous.media_type == "Graphic":
                raise ValueError("Generated graphics are edited in the graphic inspector, not relinked.")
            if previous.media_type != new_source.media_type:
                raise ValueError("Choose a replacement with the same media type.")
            key = normalized_path(new_source.path)
            if any(source.id != source_id and source.path and normalized_path(source.path) == key for source in project.sources):
                raise ValueError("That file is already a different source in this project.")
            replacement = deepcopy(new_source)
            replacement.id = source_id
            replacement.path = str(Path(replacement.path).resolve(strict=False))
            if previous.name != Path(previous.path).name:
                replacement.name = previous.name
            replacement.source_in_ms = previous.source_in_ms
            replacement.source_out_ms = previous.source_out_ms
            if replacement.has_audio:  # The kind of sound belongs to the media, wherever its file moved.
                replacement.sound_type = previous.sound_type
            project.sources[project.sources.index(previous)] = replacement
        self._change(relink)

    @staticmethod
    def _anchor_fades(clip: Clip) -> None:
        for effect in clip.effects:
            if effect.kind == "fade" and not effect.params.get("end_ms", 0):
                effect.params["end_ms"] = clip.duration_ms + clip.effect_offset_ms

    @staticmethod
    def _delete_range(project: Project, start: int, end: int, excluded: str | None = None) -> None:
        removed_duration = end - start
        for clip in project.clips:
            if clip.id != excluded and clip.end_ms > start and project.track(clip.track_id).locked:
                raise ValueError("Ripple editing would change a locked track. Unlock it or use a non-ripple edit.")
        remaining = []
        for clip in project.clips:
            if clip.id == excluded or clip.end_ms <= start:
                remaining.append(clip)
            elif clip.start_ms >= end:
                clip.start_ms -= removed_duration
                remaining.append(clip)
            else:
                Editor._anchor_fades(clip)
                original = deepcopy(clip)
                if original.start_ms < start:
                    clip.duration_ms = start - original.start_ms
                    remaining.append(clip)
                if original.end_ms > end:
                    right = deepcopy(original)
                    right.id = new_id() if original.start_ms < start else original.id
                    right.start_ms = start
                    offset = end - original.start_ms
                    right.in_ms += offset if original.speed == 1.0 else round(offset * original.speed)
                    right.effect_offset_ms += offset
                    right.duration_ms = original.end_ms - end
                    remaining.append(right)
        project.clips = remaining
        for marker in project.markers:
            if marker.position_ms >= end:
                marker.position_ms -= removed_duration
            elif marker.position_ms > start:
                marker.position_ms = start

    @staticmethod
    def _effect(project: Project, clip_id: str, effect_id: str) -> tuple[Clip, Effect]:
        clip = project.clip(clip_id)
        Editor._unlocked(project, clip.track_id, clip)
        for effect in clip.effects:
            if effect.id == effect_id:
                return clip, effect
        raise ValueError("The selected effect is no longer on this clip.")

    def add_effect(self, clip_id: str, kind: str) -> str:
        def add(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("Picture effects require a Video track.")
            effect = new_effect(kind)
            if kind == "fade":
                effect.params["end_ms"] = clip.duration_ms + clip.effect_offset_ms
            clip.effects.append(effect)
            return effect.id
        return self._change(add)

    def apply_effect_preset(
        self, clip_id: str, kind: str, params: dict, keyframes: dict,
    ) -> str:
        """Add an effect from a preset (values + animation) in ONE undoable edit."""
        def apply(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("Picture effects require a Video track.")
            if kind not in EFFECT_SPECS:
                raise ValueError("Unknown effect preset kind.")
            trial = effect_from_dict({"id": "apply-check", "kind": kind,
                                      "params": deepcopy(params),
                                      "keyframes": deepcopy(keyframes)})
            effect = new_effect(kind)
            effect.params = deepcopy(trial.params)
            effect.keyframes = deepcopy(trial.keyframes)
            if kind == "fade":
                effect.params["end_ms"] = clip.duration_ms + clip.effect_offset_ms
            clip.effects.append(effect)
            return effect.id
        return self._change(apply)

    def update_effect(self, clip_id: str, effect_id: str, params: dict) -> None:
        def update(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            if not isinstance(params, dict):
                raise ValueError("Effect parameters must be a data mapping.")
            effect.params.update(deepcopy(params))
        self._change(update)

    def set_effect_values(
        self, clip_id: str, effect_id: str, values: dict,
        *, keyframe_times: dict[str, int] | None = None, interpolation: str = "linear",
    ) -> None:
        """Commit one inspector gesture, auto-keying already animated values."""
        def update(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            self._apply_values(effect, values, keyframe_times, interpolation)
        self._change(update)

    @staticmethod
    def _apply_values(effect: Effect, values: dict, keyframe_times: dict | None, interpolation: str) -> None:
        if not isinstance(values, dict) or not isinstance(keyframe_times or {}, dict):
            raise ValueError("Effect values must be a data mapping.")
        times = keyframe_times or {}
        for parameter, value in values.items():
            if parameter not in EFFECT_SPECS[effect.kind]["defaults"]:
                raise ValueError("This effect parameter is not supported.")
            keys = effect.keyframes.get(parameter, [])
            if keys:
                if parameter not in times:
                    raise ValueError("Place the playhead inside the selected clip to edit its animation.")
                time_ms = times[parameter]
                _integer(time_ms, "Keyframe time", -MAX_TIME_MS, MAX_TIME_MS)
                existing = next((key for key in keys if key.time_ms == time_ms), None)
                if existing:
                    existing.value = value
                else:
                    keys.append(Keyframe(time_ms, value, interpolation))
                    keys.sort(key=lambda key: key.time_ms)
            else:
                effect.params[parameter] = deepcopy(value)

    def set_transform_values(
        self, clip_id: str, values: dict, *, effect_id: str | None = None,
        keyframe_times: dict[str, int] | None = None, interpolation: str = "linear",
    ) -> None:
        """Monitor gestures (move / scale / rotate): set Transform values, creating
        the effect when the clip has none, in ONE undoable edit."""
        def update(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("Picture effects require a Video track.")
            effect = next((e for e in clip.effects if e.id == effect_id), None) if effect_id else None
            if effect is None:
                effect = next((e for e in clip.effects if e.enabled and e.kind == "transform"), None)
            if effect is None:
                effect = new_effect("transform")
                clip.effects.append(effect)
            self._apply_values(effect, values, keyframe_times, interpolation)
        self._change(update)

    def clear_property_animation(
        self, clip_id: str, effect_id: str, parameter: str, time_ms: int,
    ) -> None:
        """Turn animation off, retaining its evaluated value in one undo step."""
        def clear(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            if parameter not in EFFECT_SPECS[effect.kind]["animatable"]:
                raise ValueError("This parameter does not support animation.")
            _integer(time_ms, "Keyframe time", -MAX_TIME_MS, MAX_TIME_MS)
            effect.params[parameter] = effect_value(effect, parameter, time_ms)
            effect.keyframes.pop(parameter, None)
        self._change(clear)

    def set_clip_framing(self, clip_id: str, mode: str) -> None:
        """Fit/fill/reset the saved transform without changing viewer zoom."""
        def frame(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if mode not in ("fit", "fill", "reset"):
                raise ValueError("Choose Fit to Canvas, Fill Canvas, or Reset Transform.")
            source = project.source(clip.source_id)
            if not source.has_video or project.track(clip.track_id).kind != "Video":
                raise ValueError("Canvas framing requires a picture clip on a Video track.")
            width, height = (project.width, project.height) if source.media_type == "Graphic" else (source.width, source.height)
            if width <= 0 or height <= 0:
                raise ValueError("Source dimensions are unavailable for framing.")
            scale = 1.0
            if mode == "fill":
                ratios = (project.width / width, project.height / height)
                scale = max(ratios) / min(ratios)
            transforms = [effect for effect in clip.effects if effect.kind == "transform"]
            if not transforms:
                transforms.append(new_effect("transform"))
                clip.effects.append(transforms[0])
            target = next((effect for effect in transforms if effect.enabled), transforms[0])
            framing = {"x", "y", "scale", "rotation", "anchor_x", "anchor_y"}
            defaults = EFFECT_SPECS["transform"]["defaults"]
            for effect in transforms:
                for parameter in defaults if mode == "reset" else framing:
                    effect.params[parameter] = defaults[parameter]
                    effect.keyframes.pop(parameter, None)
            target.enabled = True
            target.params["scale"] = scale
        self._change(frame)

    def set_clip_audio(
        self, clip_id: str, *,
        gain_db: float | None = None, fade_in_ms: int | None = None, fade_out_ms: int | None = None,
    ) -> None:
        """Adjust one clip's own sound; each call is one reversible edit."""
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if gain_db is None and fade_in_ms is None and fade_out_ms is None:
                raise ValueError("Choose a gain or fade length to change.")
            if gain_db is not None and (
                not isinstance(gain_db, (int, float)) or isinstance(gain_db, bool)
            ):
                raise ValueError("Audio gain must be a decibel number.")
            if not project.source(clip.source_id).has_audio:
                raise ValueError("This clip has no sound to adjust.")
            if gain_db is not None:
                if not -60.0 <= float(gain_db) <= 24.0:
                    raise ValueError("Audio gain must be between -60.0 and +24.0 dB.")
                clip.audio_gain_db = float(gain_db)
            labels = {"fade_in_ms": "Audio fade-in length", "fade_out_ms": "Audio fade-out length"}
            for name, value in (("fade_in_ms", fade_in_ms), ("fade_out_ms", fade_out_ms)):
                if value is None:
                    continue
                _integer(int(value), labels[name], 0, MAX_TIME_MS)
                setattr(clip, "audio_" + name, int(value))
        self._change(change)

    def fade_audio_cuts(self, fade_ms: int = 10) -> int:
        """Short fades where two sounds meet at a cut (Vidu's starter rule "short fades at every audio cut"): the
        clips on both sides get at least ``fade_ms`` of fade, so a cut never clicks; longer fades stay as they are.
        Clips on locked tracks are left alone. One undo. Returns how many cuts were faded - 0, and no history step,
        when every cut already has one (Vidu adds this step for its rule after a plan's cuts; when the owner unticks
        those cuts, the step must not fail the whole apply)."""
        _integer(fade_ms, "Fade length", 1, 2000)

        def change(project: Project) -> int:
            by_track: dict[str, list[Clip]] = {}
            for clip in project.clips:
                if clip.is_group or clip.parent_id or not getattr(clip, "enabled", True):
                    continue
                track = project.track(clip.track_id)
                source = project.source(clip.source_id)
                if track.locked or not source.has_audio or (track.kind == "Video" and not clip.sound):
                    continue
                by_track.setdefault(track.id, []).append(clip)
            faded = 0
            for clips in by_track.values():
                clips.sort(key=lambda item: item.start_ms)
                for first, second in zip(clips, clips[1:]):
                    if abs(second.start_ms - first.end_ms) > 1:
                        continue  # A gap or an overlap: not a cut between two sounds.
                    changed = False
                    if first.audio_fade_out_ms < fade_ms:
                        first.audio_fade_out_ms = min(fade_ms, first.duration_ms)
                        changed = True
                    if second.audio_fade_in_ms < fade_ms:
                        second.audio_fade_in_ms = min(fade_ms, second.duration_ms)
                        changed = True
                    faded += changed
            return faded
        return self._change(change)

    def set_effect_enabled(self, clip_id: str, effect_id: str, enabled: bool) -> None:
        def change(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            effect.enabled = enabled
        self._change(change)

    def remove_effect(self, clip_id: str, effect_id: str) -> None:
        def remove(project: Project) -> None:
            clip, effect = self._effect(project, clip_id, effect_id)
            clip.effects.remove(effect)
        self._change(remove)

    def move_effect(self, clip_id: str, effect_id: str, direction: int) -> None:
        def move(project: Project) -> None:
            clip, effect = self._effect(project, clip_id, effect_id)
            if type(direction) is not int or direction not in (-1, 1):
                raise ValueError("Effect direction must be -1 or 1.")
            index = clip.effects.index(effect)
            target = index + direction
            if not 0 <= target < len(clip.effects):
                raise ValueError("This effect is already at that end of the stack.")
            clip.effects[index], clip.effects[target] = clip.effects[target], clip.effects[index]
        self._change(move)

    def set_keyframe(
        self, clip_id: str, effect_id: str, parameter: str, time_ms: int,
        value: float, interpolation: str = "linear", curve: list[float] | None = None,
    ) -> None:
        def change(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            if parameter not in EFFECT_SPECS[effect.kind]["animatable"]:
                raise ValueError("This parameter does not support animation.")
            _integer(time_ms, "Keyframe time", -MAX_TIME_MS, MAX_TIME_MS)
            values = effect.keyframes.setdefault(parameter, [])
            previous = next((key for key in values if key.time_ms == time_ms), None)
            handles = deepcopy(curve if curve is not None else previous.curve if previous else [.25, .1, .25, 1.0])
            values[:] = [key for key in values if key.time_ms != time_ms]
            values.append(Keyframe(time_ms, value, interpolation, handles))
            values.sort(key=lambda key: key.time_ms)
        self._change(change)

    def remove_keyframe(self, clip_id: str, effect_id: str, parameter: str, time_ms: int) -> None:
        def remove(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            values = effect.keyframes.get(parameter, [])
            if not any(key.time_ms == time_ms for key in values):
                raise ValueError("No keyframe exists at that time.")
            effect.keyframes[parameter] = [key for key in values if key.time_ms != time_ms]
        self._change(remove)

    def replace_keyframes(self, clip_id: str, effect_id: str, keyframes: dict, interpolation: str = "linear") -> None:
        """Whole keyframe lists for several parameters at once (motion tracking), one undo."""
        def change(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            spec = EFFECT_SPECS[effect.kind]
            if not isinstance(keyframes, dict) or not keyframes:
                raise ValueError("Nothing to key.")
            for parameter, points in keyframes.items():
                if parameter not in spec["animatable"]:
                    raise ValueError("This parameter does not support animation.")
                if not isinstance(points, list) or not points or len(points) > MAX_KEYFRAMES:
                    raise ValueError(f"Keyframe lists must hold 1 to {MAX_KEYFRAMES} keys.")
                keys = {}
                for time_ms, value in points:
                    _integer(time_ms, "Keyframe time", -MAX_TIME_MS, MAX_TIME_MS)
                    keys[int(time_ms)] = Keyframe(int(time_ms), float(value), interpolation)
                effect.keyframes[parameter] = [keys[time] for time in sorted(keys)]
        self._change(change)

    def reframe_clip(self, clip_id: str, values: dict, *, remove_effect_id: str | None = None,
                     lower_values: dict | None = None) -> str:
        """Reframe (fill the canvas and follow a subject): the clip's Transform - added when
        missing - takes ``values`` {name: [(time_ms, value)]} as constants (one entry) or
        keyframes, anchored at the centre; an optional effect (the tracking mask) is
        removed. One undo. Returns the Transform's id.

        ``lower_values`` makes the two-speaker stack (plan v2 B5): the clip shows the top half of the frame
        (``values``; a Crop and Reframe right after its Transform hides the bottom half) and a silent copy of it on
        a new video track shows the bottom half with ``lower_values`` - each half follows its own face. Two
        ordinary clips, so either half can be edited, moved or deleted on its own."""
        spec = EFFECT_SPECS["transform"]

        def framed(clip, points_by_name) -> Effect:
            if not isinstance(points_by_name, dict) or not points_by_name:
                raise ValueError("Nothing to reframe.")
            transform = next((e for e in clip.effects if e.kind == "transform"), None)
            if transform is None:
                transform = Effect(new_id(), "transform", params=dict(spec["defaults"]))
                clip.effects.insert(0, transform)
            transform.enabled = True
            transform.params["anchor_x"], transform.params["anchor_y"] = 0.5, 0.5
            for name, points in points_by_name.items():
                if name not in spec["animatable"] or not isinstance(points, list) or not points or len(points) > MAX_KEYFRAMES:
                    raise ValueError("Reframe values are keyframe lists of Transform parameters.")
                keys = {}
                for time_ms, value in points:
                    _integer(time_ms, "Keyframe time", -MAX_TIME_MS, MAX_TIME_MS)
                    low, high = spec["ranges"][name]
                    keys[int(time_ms)] = Keyframe(int(time_ms), float(max(low, min(high, float(value)))), "linear")
                if len(keys) == 1:
                    transform.params[name] = next(iter(keys.values())).value
                    transform.keyframes.pop(name, None)
                else:
                    transform.keyframes[name] = [keys[time] for time in sorted(keys)]
            return transform

        def halved(clip, transform: Effect, half: str) -> None:
            """The Crop and Reframe right after the Transform (in frame coordinates) keeps one half."""
            at = clip.effects.index(transform) + 1
            crop = clip.effects[at] if at < len(clip.effects) and clip.effects[at].kind == "crop" else None
            if crop is None:
                crop = Effect(new_id(), "crop", params=dict(EFFECT_SPECS["crop"]["defaults"]))
                clip.effects.insert(at, crop)
            crop.enabled = True
            crop.params.update({"left": 0.0, "right": 0.0, "top": 0.5 if half == "bottom" else 0.0,
                                "bottom": 0.5 if half == "top" else 0.0})

        def change(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if clip.is_group:
                raise ValueError("Reframe a picture clip, not a group.")
            if lower_values is not None and clip.parent_id:
                raise ValueError("Take the clip out of its group before stacking two speakers.")
            transform = framed(clip, values)
            if remove_effect_id:
                clip.effects = [e for e in clip.effects if e.id != remove_effect_id]
            if lower_values is not None:
                halved(clip, transform, "top")
                lower = deepcopy(clip)
                lower.id, lower.sound = new_id(), False  # The sound plays once, from the top half's clip.
                for effect in lower.effects:
                    effect.id = new_id()
                number = 1 + sum(track.kind == "Video" for track in project.tracks)
                track = Track(new_id(), f"V{number}", "Video")
                project.tracks.append(track)
                lower.track_id = track.id
                halved(lower, framed(lower, lower_values), "bottom")
                project.clips.append(lower)
            return transform.id
        return self._change(change)

    def move_keyframe(
        self, clip_id: str, effect_id: str, parameter: str,
        old_time_ms: int, new_time_ms: int,
    ) -> None:
        """Move one key without replacing another key or changing its mode."""
        def move(project: Project) -> None:
            _clip, effect = self._effect(project, clip_id, effect_id)
            _integer(new_time_ms, "Keyframe time", -MAX_TIME_MS, MAX_TIME_MS)
            keys = effect.keyframes.get(parameter, [])
            key = next((key for key in keys if key.time_ms == old_time_ms), None)
            if key is None:
                raise ValueError("No keyframe exists at that time.")
            if new_time_ms != old_time_ms and any(other.time_ms == new_time_ms for other in keys):
                raise ValueError("A keyframe already exists at the proposed time.")
            key.time_ms = new_time_ms
            keys.sort(key=lambda key: key.time_ms)
        self._change(move)

    def copy_effects(self, clip_id: str) -> list[Effect]:
        return deepcopy(self.project.clip(clip_id).effects)

    def paste_effects(self, clip_id: str, effects: list[Effect]) -> None:
        def paste(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("Picture effects require a Video track.")
            validate_effects(effects)
            for effect in deepcopy(effects):
                effect.id = new_id()
                if effect.kind == "fade":
                    effect.params["end_ms"] = clip.duration_ms + clip.effect_offset_ms
                clip.effects.append(effect)
        self._change(paste)

    def add_graphic(
        self, graphic: Graphic, track_id: str, start_ms: int | None = None,
        duration_ms: int = 5000, name: str = "Title",
    ) -> str:
        def add(project: Project) -> str:
            self._unlocked(project, track_id)
            if project.track(track_id).kind != "Video":
                raise ValueError("Generated graphics require a Video track.")
            validate_graphic(graphic)
            source = Source(new_id(), "", name, "Graphic", duration_ms, True, graphic.kind == "composition",
                            project.width, project.height, graphic=_title_safe(deepcopy(graphic), project))
            project.sources.append(source)
            start = start_ms
            if start is None:
                start = max((clip.end_ms for clip in _reading(project.clips) if clip.track_id == track_id), default=0)
            clip = Clip(new_id(), source.id, track_id, start, 0, duration_ms)
            project.clips.append(clip)
            return clip.id
        return self._change(add)

    def isolate_subject(self, clip_id: str, record: dict, params: dict | None = None) -> str:
        """Attach a person mask (subject_isolation.mask_record) to a video clip and add or
        update its Subject Isolation effect - first in the list, since it is applied first.
        Returns the effect id. One undo step."""
        def isolate(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if clip.is_group:
                raise ValueError("Isolate the subject of a video clip, not a group.")
            clip.subject_mask = deepcopy(record)
            effect = next((e for e in clip.effects if e.kind == "subject"), None)
            if effect is None:
                effect = new_effect("subject")
                clip.effects.insert(0, effect)
            else:
                clip.effects.remove(effect)
                clip.effects.insert(0, effect)
            effect.enabled = True
            for name, value in (params or {}).items():
                if name not in EFFECT_SPECS["subject"]["defaults"]:
                    raise ValueError(f"Unknown subject isolation setting: {name}.")
                effect.params[name] = value
            return effect.id
        return self._change(isolate)

    def remove_subject_isolation(self, clip_id: str) -> None:
        """Remove a clip's person mask and its Subject Isolation effect (one undo step)."""
        def remove(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            clip.subject_mask = {}
            clip.effects = [e for e in clip.effects if e.kind != "subject"]
        self._change(remove)

    def add_adjustment_layer(self, start_ms: int, duration_ms: int = 5000) -> str:
        """New top video track holding an adjustment clip: its effects change
        every layer below it, only while it lasts. One undo step."""
        def add(project: Project) -> str:
            if type(start_ms) is not int or type(duration_ms) is not int or start_ms < 0 or duration_ms < 1:
                raise ValueError("Choose a start and a positive duration for the adjustment layer.")
            number = 1 + sum(1 for t in project.tracks if t.name.startswith("Adjustment"))
            track = Track(new_id(), f"Adjustment {number}", "Video")
            last_video = max((i for i, t in enumerate(project.tracks) if t.kind == "Video"), default=-1)
            project.tracks.insert(last_video + 1, track)
            source = Source(new_id(), "", "Adjustment Layer", "Graphic", duration_ms, True, False,
                            project.width, project.height,
                            graphic=Graphic(kind="adjustment", text="", x=0, y=0, width=1, height=1))
            project.sources.append(source)
            clip = Clip(new_id(), source.id, track.id, start_ms, 0, duration_ms)
            project.clips.append(clip)
            return clip.id
        return self._change(add)

    def update_graphic(self, clip_id: str, graphic: Graphic, *, name: str | None = None) -> None:
        def update(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            source = project.source(clip.source_id)
            if source.media_type != "Graphic":
                raise ValueError("The selected clip is not an editable graphic.")
            validate_graphic(graphic)
            if any(other.id != clip_id and other.source_id == source.id for other in _reading(project.clips)):
                source = deepcopy(source)
                source.id = new_id()
                clip.source_id = source.id
                project.sources.append(source)
            source.graphic = deepcopy(graphic)
            if name is not None:
                _text(name, "Graphic name")
                source.name = name
        self._change(update)

    def apply_color_match(self, clip_id: str, params: dict) -> str:
        """Insert a 'matched' Color Wheels effect FIRST in the clip's stack (one undo)."""
        def change(project: Project) -> str:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("Colour matching applies to picture clips.")
            effect = new_effect("color_wheels")
            effect.params.update(params)
            clip.effects.insert(0, effect)
            validate_effects(clip.effects)
            return effect.id
        return self._change(change)

    def set_clips_enabled(self, clip_ids, enabled: bool) -> None:
        """Enable/disable clips (disabled = kept on the timeline, not rendered). One undo."""
        def change(project: Project) -> None:
            if type(enabled) is not bool or not clip_ids:
                raise ValueError("Select clips to enable or disable.")
            for clip_id in clip_ids:
                clip = project.clip(clip_id)
                self._unlocked(project, clip.track_id, clip)
                if clip.is_group:
                    raise ValueError("Visual groups cannot be disabled; disable their layers instead.")
                clip.enabled = enabled
        self._change(change)

    def cut_to_angle(self, track_id: str, at_ms: int, *, picture_only: bool = False) -> list[str]:
        """Multicam: from ``at_ms`` until each angle clip's end, show only the angle on
        ``track_id``. Every video clip under the playhead (the stacked angles) is split
        there; pieces from the playhead on are enabled only for the chosen angle.
        ``picture_only`` also silences all angle pieces from the playhead (sound from
        audio tracks). One undo. Returns the ids of the pieces from the playhead."""
        def change(project: Project) -> list[str]:
            _integer(at_ms, "Playhead", 0, MAX_TIME_MS)
            angles = [c for c in project.clips if not c.is_group and not c.parent_id
                      and project.track(c.track_id).kind == "Video" and c.start_ms <= at_ms < c.end_ms
                      and project.source(c.source_id).media_type != "Graphic"]
            if track_id not in {c.track_id for c in angles}:
                raise ValueError("The chosen angle has no clip under the playhead.")
            if len(angles) < 2:
                raise ValueError("Stack two or more synced camera angles on video tracks first.")
            inner = Editor(project)
            pieces = []
            for clip in angles:
                piece = inner.split_clip(clip.id, at_ms) if clip.start_ms < at_ms else clip.id
                pieces.append(piece)
            result = inner.project
            for piece_id in pieces:
                piece = result.clip(piece_id)
                self._unlocked(result, piece.track_id, piece)
                piece.enabled = piece.track_id == track_id
                if picture_only:
                    piece.sound = False
            project.clips = result.clips
            project.sources = result.sources
            return pieces
        return self._change(change)

    def move_to_bin(self, source_ids, path: str) -> str:
        """Put media in a Media Bin folder ('' = top level), creating it implicitly. One undo."""
        def change(project: Project) -> str:
            folder = normalize_bin_path(path)
            validate_bin_path(folder)
            if not source_ids:
                raise ValueError("Select media to move into a bin.")
            for source_id in source_ids:
                project.source(source_id).bin = folder
            return folder
        return self._change(change)

    def set_source_label(self, source_ids, label: str) -> None:
        """Colour label for one or more media items ("" clears). One undo."""
        def change(project: Project) -> None:
            if label not in MEDIA_LABELS:
                raise ValueError("Choose one of the label colours.")
            if not source_ids:
                raise ValueError("Select media to label.")
            for source_id in source_ids:
                project.source(source_id).label = label
        self._change(change)

    def apply_story(self, style: str, clips: list, score: str = "", score_ms: int = 0, islamic: bool = False,
                    score_db: float = -16.0, over_captions: bool = False) -> dict:
        """story.apply: put a rendered story (story_maker.make_story) on the timeline in ONE undo step - each clip
        at its time on a new "Story" video track over the pictures (below the captions, or over them with
        over_captions: full-screen beats that show the words themselves), the score quiet on its own "Story sound"
        track, ducked under his voice (in an Islamic video never over recitation); every clip named "Story: <style>
        - <words>" so the whole group can be deleted. Refused over a protected part. Returns the new ids."""
        import story_maker
        return self._change(lambda project: story_maker.place(project, style=style, clips=clips, score=score,
                                                              score_ms=score_ms, islamic=islamic,
                                                              score_db=score_db, over_captions=over_captions))

    def rename_clip(self, clip_id: str, name: str) -> None:
        """Name this clip instance on the timeline ("" = use the media name). One undo;
        other clips of the same media and the media itself keep their names."""
        def change(project: Project) -> None:
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if not isinstance(name, str):
                raise ValueError("A clip name is text.")
            clip.label = name.strip()
        self._change(change)

    def rename_source(self, source_id: str, name: str) -> None:
        def rename(project: Project) -> None:
            _text(name, "Media name")
            project.source(source_id).name = name
        self._change(rename)

    def set_source_range(self, source_id: str, in_ms: int, out_ms: int) -> None:
        def change(project: Project) -> None:
            source = project.source(source_id)
            source.source_in_ms = in_ms
            source.source_out_ms = out_ms
        self._change(change)

    def replace_font(self, old_family: str, new_family: str) -> int:
        """Swap a (missing) font family on every text layer, incl. nested (one undo)."""
        from font_check import replace_font
        return self._change(lambda project: replace_font(project, old_family, new_family))

    def set_source_transcript(self, source_id: str, cues, words=None) -> None:
        """Attach source-time transcript cues (one undo). Cues past the media end are dropped.
        ``words``: per-word [start, end, word] cues of the same transcript (spoken-word
        captions); omitted = none, so a transcript without word timings never keeps stale ones."""
        def change(project: Project) -> None:
            source = project.source(source_id)
            if source.media_type == "Graphic":
                raise ValueError("Transcripts attach to video or audio media.")
            kept = [[int(start), int(min(end, source.duration_ms)), str(text)] for start, end, text in cues
                    if 0 <= start < min(end, source.duration_ms) and str(text).strip()]
            source.transcript = sorted(kept)
            source.transcript_words = sorted(
                [int(start), int(min(max(start, end), source.duration_ms)), " ".join(str(text).split())]
                for start, end, text in (words or []) if 0 <= start <= source.duration_ms and str(text).strip())
        self._change(change)

    def set_source_protected_ranges(self, source_id: str, ranges) -> None:
        """Store source-level Auto Edit protection in one reversible operation. Its clips that are now mostly
        protected recitation get the Recitation sound profile in the same step (decision 62; never the timing)."""
        from audio_cleanup import apply_recitation_profile
        def change(project: Project) -> None:
            source = project.source(source_id)
            if source.media_type not in ("Video", "Audio") or not source.has_audio:
                raise ValueError("Protected ranges are for a recording with sound (a video or a sound file).")
            checked = validate_protected_ranges(ranges, source.duration_ms)
            source.protected_ranges = [list(interval) for interval in checked]
            apply_recitation_profile(project, source.id)
        self._change(change)

    def add_marker(self, position_ms: int, name: str, color: str = "purple", duration_ms: int = 0,
                   comment: str = "") -> str:
        def add(project: Project) -> str:
            marker = Marker(new_id(), position_ms, name, color, duration_ms, comment)
            project.markers.append(marker)
            return marker.id
        return self._change(add)

    def update_marker(self, marker_id: str, name: str | None = None, color: str | None = None,
                      duration_ms: int | None = None, comment: str | None = None) -> None:
        """Change a marker's name, colour, length (0 = a point) and comment in ONE undoable edit; None keeps a value."""
        def change(project: Project) -> None:
            marker = next((item for item in project.markers if item.id == marker_id), None)
            if marker is None:
                raise ValueError("The marker no longer exists.")
            for key, value in (("name", name), ("color", color), ("duration_ms", duration_ms), ("comment", comment)):
                if value is not None:
                    setattr(marker, key, value)
        self._change(change)

    def add_markers_from_cues(self, cues: list[tuple[int, int, str]]) -> int:
        """Import sidecar caption cues as timeline markers in ONE undoable edit."""
        def add(project: Project) -> int:
            if not cues:
                raise ValueError("The sidecar contained no caption cues to import.")
            if len(project.markers) + len(cues) > MAX_ITEMS:
                raise ValueError("This import would exceed the supported marker count.")
            for start_ms, _end_ms, text in cues:
                if type(start_ms) is not int or not 0 <= start_ms <= MAX_TIME_MS:
                    raise ValueError("A caption cue has a start time outside the project range.")
                _text(text, "Caption text")
                project.markers.append(Marker(new_id(), start_ms, text))
            return len(cues)
        return self._change(add)

    def remove_marker(self, marker_id: str) -> None:
        def remove(project: Project) -> None:
            for marker in project.markers:
                if marker.id == marker_id:
                    project.markers.remove(marker)
                    return
            raise ValueError("The marker no longer exists.")
        self._change(remove)

    def slip_clip(self, clip_id: str, delta_ms: int) -> None:
        def slip(project: Project) -> None:
            clip = project.clip(clip_id)
            if getattr(clip, "speed", 1.0) != 1.0:
                raise ValueError("Reset this clip's speed to 100% before using this trim tool.")
            self._unlocked(project, clip.track_id, clip)
            _integer(delta_ms, "Slip amount", -MAX_TIME_MS, MAX_TIME_MS)
            clip.in_ms += delta_ms
        self._change(slip)

    def roll_edit(self, clip_id: str, boundary_ms: int) -> None:
        def roll(project: Project) -> None:
            left = project.clip(clip_id)
            self._unlocked(project, left.track_id)
            right = next((clip for clip in project.clips if clip.track_id == left.track_id and clip.start_ms == left.end_ms), None)
            if right is None:
                raise ValueError("Roll requires an adjacent next clip on the same track.")
            if left.speed != 1.0 or right.speed != 1.0:
                raise ValueError("Reset both clips' speed to 100% before a roll edit.")
            _integer(boundary_ms, "Roll boundary", 0, MAX_TIME_MS)
            delta = boundary_ms - left.end_ms
            self._anchor_fades(left)
            self._anchor_fades(right)
            left.duration_ms += delta
            right.start_ms += delta
            right.in_ms += delta
            right.duration_ms -= delta
            right.effect_offset_ms += delta
        self._change(roll)

    def slide_clip(self, clip_id: str, delta_ms: int) -> None:
        def slide(project: Project) -> None:
            clip = project.clip(clip_id)
            if getattr(clip, "speed", 1.0) != 1.0:
                raise ValueError("Reset this clip's speed to 100% before using this trim tool.")
            self._unlocked(project, clip.track_id, clip)
            _integer(delta_ms, "Slide amount", -MAX_TIME_MS, MAX_TIME_MS)
            left = next((other for other in project.clips if other.track_id == clip.track_id and other.end_ms == clip.start_ms), None)
            right = next((other for other in project.clips if other.track_id == clip.track_id and other.start_ms == clip.end_ms), None)
            if left is None or right is None:
                raise ValueError("Slide requires adjacent clips on both sides on the same track.")
            self._anchor_fades(left)
            self._anchor_fades(right)
            left.duration_ms += delta_ms
            clip.start_ms += delta_ms
            right.start_ms += delta_ms
            right.in_ms += delta_ms
            right.duration_ms -= delta_ms
            right.effect_offset_ms += delta_ms
        self._change(slide)

    def ripple_trim(self, clip_id: str, new_in: int, new_out: int) -> None:
        def trim(project: Project) -> None:
            clip = project.clip(clip_id)
            if getattr(clip, "speed", 1.0) != 1.0:
                raise ValueError("Reset this clip's speed to 100% before using this trim tool.")
            self._unlocked(project, clip.track_id, clip)
            _integer(new_in, "Source in point", 0, MAX_TIME_MS)
            _integer(new_out, "Source out point", 1, MAX_TIME_MS)
            if new_out <= new_in:
                raise ValueError("Source out point must follow the in point.")
            old_end = clip.end_ms
            delta = new_out - new_in - clip.duration_ms
            self._anchor_fades(clip)
            clip.effect_offset_ms += new_in - clip.in_ms
            clip.in_ms = new_in
            clip.duration_ms = new_out - new_in
            if delta < 0:
                self._delete_range(project, old_end + delta, old_end, excluded=clip_id)
            elif delta > 0:
                additions = []
                for other in project.clips:
                    if other.id == clip_id or other.end_ms <= old_end:
                        continue
                    self._unlocked(project, other.track_id)
                    if other.start_ms >= old_end:
                        other.start_ms += delta
                    else:
                        self._anchor_fades(other)
                        right = deepcopy(other)
                        right.id = new_id()
                        offset = old_end - other.start_ms
                        right.start_ms = old_end + delta
                        right.in_ms += offset
                        right.effect_offset_ms += offset
                        right.duration_ms -= offset
                        other.duration_ms = offset
                        additions.append(right)
                project.clips.extend(additions)
                for marker in project.markers:
                    if marker.position_ms >= old_end:
                        marker.position_ms += delta
        self._change(trim)

    # ----- Keys for cutting talks (step 16, row 10; docs/STEP16_DAILY_TOOLS.md): Q / W, Delete on a gap, Close All
    # Gaps and Cut All Tracks. Each is one undo step, and none of them ever cuts a protected source range.
    @staticmethod
    def _half_frame(project: Project) -> Fraction:
        """Half a frame of the sequence rate in ms: a cut nearer than this to the playhead is on the playhead's
        frame (at 29.97 fps a frame starts at a fraction of a ms, so the ms values of one cut can differ by one)."""
        return Fraction(500) / project.frame_rate

    @staticmethod
    def _target_tracks(project: Project, track_ids) -> set[str]:
        """The unlocked tracks among ``track_ids`` (every unlocked track when None)."""
        if track_ids is None:
            chosen = [track.id for track in project.tracks]
        else:
            if not isinstance(track_ids, (list, tuple)) or not track_ids:
                raise ValueError("Choose at least one track.")
            if not all(isinstance(track_id, str) for track_id in track_ids):
                raise ValueError("Tracks are named by their ids.")
            chosen = [project.track(track_id).id for track_id in track_ids]
        targets = {track_id for track_id in chosen if not project.track(track_id).locked}
        if not targets:
            raise ValueError("Every chosen track is locked. Unlock one before editing.")
        return targets

    @staticmethod
    def _refuse_protected_timing(project: Project, clip, action: str) -> None:
        """Refuse changing the speed or direction of a clip that shows part of a protected source range (recitation,
        quotations: the owner's rule is that a protected part is never cut, sped up, slowed down or reversed)."""
        refuse_protected_timing(project, clip, action)

    @staticmethod
    def _refuse_protected_cut(project: Project, start: int, end: int) -> None:
        """Refuse removing the timeline range [start, end) from the clips that show it when that takes away part of
        a protected source range (recitation, quotations: Media > Protected ranges)."""
        sources = {source.id: source for source in project.sources}
        for clip in project.clips:
            source = sources.get(clip.source_id)
            if (source is None or not source.protected_ranges or clip.is_group or not clip.enabled
                    or clip.end_ms <= start or clip.start_ms >= end):
                continue
            first, last = max(start, clip.start_ms) - clip.start_ms, min(end, clip.end_ms) - clip.start_ms
            low, high = clip.in_ms + round(first * clip.speed), clip.in_ms + round(last * clip.speed)
            for protected_start, protected_end in source.protected_ranges:
                if protected_start < high and protected_end > low:
                    raise ValueError(f"That would cut a protected part of {source.name} ({protected_start / 1000:g}"
                                     f" to {protected_end / 1000:g} s in the media). Protected parts are never cut.")

    def ripple_trim_to_playhead(self, side: str, track_ids: list[str] | None = None, *, at_ms: int) -> int:
        """Q and W. Side "start" (Q) removes from the cut before the playhead to the playhead; side "end" (W) from
        the playhead to the next cut. The cuts are the clip edges on the targeted unlocked tracks (every unlocked
        track when none are named), and there must be a clip under the playhead on one of them. The part goes from
        every track and everything after it moves left, so linked picture and sound (and captions) trim together
        and stay in sync; a locked track that would have to change refuses the edit. One undo. Returns the ms
        removed."""
        def change(project: Project) -> int:
            if side not in ("start", "end"):
                raise ValueError('Side must be "start" (Q: the part before the playhead) or "end" (W: the part '
                                 'after it).')
            _integer(at_ms, "Playhead", 0, MAX_TIME_MS)
            targets = self._target_tracks(project, track_ids)
            clips = [clip for clip in project.clips if clip.track_id in targets]
            half = self._half_frame(project)
            for clip in clips:
                if abs(clip.start_ms - at_ms) < half or abs(clip.end_ms - at_ms) < half:
                    raise ValueError(f"The playhead is on a cut (track {project.track(clip.track_id).name}). Move "
                                     "it into the clip, to the edge of the part to remove.")
            if not any(clip.start_ms < at_ms < clip.end_ms for clip in clips):
                raise ValueError("There is no clip under the playhead on the targeted tracks.")
            edges = {edge for clip in clips for edge in (clip.start_ms, clip.end_ms)}
            if side == "start":
                start, end = max(edge for edge in edges if edge < at_ms), at_ms
            else:
                start, end = at_ms, min(edge for edge in edges if edge > at_ms)
            self._range_for_lift(project, start, end)  # Refuses a range that crosses a visual group.
            self._refuse_protected_cut(project, start, end)
            self._delete_range(project, start, end)
            return end - start
        return self._change(change)

    @staticmethod
    def _sync_partners(project: Project, clip: Clip, half: Fraction) -> list[Clip]:
        """The clips linked to ``clip``: a picture whose sound was separated (Unlink) and that sound on an Audio
        track - the same media at the same speed, overlapping and in sync (the starter rule "Picture and sound stay
        together"). A video clip that still carries its own sound has no partner: the two are one clip."""
        tracks = {track.id: track for track in project.tracks}
        source = project.source(clip.source_id)
        kind = tracks[clip.track_id].kind
        if clip.is_group or not source.has_audio or (kind == "Video" and clip.sound):
            return []
        partners = []
        for other in project.clips:
            other_kind = tracks[other.track_id].kind
            if (other.source_id != clip.source_id or other.is_group or other_kind == kind or other.speed != clip.speed
                    or other.start_ms >= clip.end_ms or other.end_ms <= clip.start_ms
                    or (other_kind == "Video" and other.sound)):
                continue
            speed = Fraction(clip.speed)
            offset = (clip.start_ms - Fraction(clip.in_ms) / speed) - (other.start_ms - Fraction(other.in_ms) / speed)
            if abs(offset) < half:
                partners.append(other)
        return partners

    def remove_gap(self, at_ms: int, track_id: str) -> int:
        """Delete on a gap: the empty space on the track at ``at_ms`` goes and the clips after it on that track move
        left. A clip linked to one of them (a picture and its separated sound) moves the same way, with the clips
        after it on its own track, when its track has the same gap; when it has not, the edit is refused, because
        picture and sound would go out of sync. Other tracks stay where they are. One undo. Returns the ms
        removed."""
        def change(project: Project) -> int:
            _integer(at_ms, "Gap time", 0, MAX_TIME_MS)
            self._unlocked(project, track_id)
            name = project.track(track_id).name
            lane = [clip for clip in project.clips if clip.track_id == track_id]
            if any(clip.start_ms <= at_ms < clip.end_ms for clip in lane):
                raise ValueError(f"There is a clip on {name} at that time, not a gap.")
            start = max((clip.end_ms for clip in lane if clip.end_ms <= at_ms), default=0)
            end = min((clip.start_ms for clip in lane if clip.start_ms > at_ms), default=None)
            if end is None:
                raise ValueError(f"Nothing comes after this empty space on {name}, so there is no gap to close.")
            half = self._half_frame(project)
            tracks, moving, pending = {track_id}, {}, [track_id]
            while pending:  # The gap's track, then the tracks of the clips linked to what moves, and so on.
                current = pending.pop()
                for clip in project.clips:
                    if clip.track_id != current or clip.start_ms < end or clip.id in moving:
                        continue
                    if clip.is_group or clip.parent_id:
                        raise ValueError("A visual group comes after this gap. Move the group to close it.")
                    moving[clip.id] = clip
                    for partner in self._sync_partners(project, clip, half):
                        if partner.track_id not in tracks:
                            tracks.add(partner.track_id)
                            pending.append(partner.track_id)
            for other in sorted(tracks - {track_id}, key=lambda item: project.track(item).name):
                track = project.track(other)
                if track.locked:
                    raise ValueError(f"Closing this gap would put linked picture and sound out of sync: their other "
                                     f"track {track.name} is locked.")
                if any(clip.track_id == other and clip.start_ms < end and clip.end_ms > start
                       for clip in project.clips):
                    raise ValueError(f"Closing this gap would put linked picture and sound out of sync: their other "
                                     f"track {track.name} has no gap there.")
            for clip in moving.values():
                clip.start_ms -= end - start
            return end - start
        return self._change(change)

    def close_gaps(self, track_ids: list[str] | None = None) -> int:
        """Sequence > Close All Gaps: every stretch where all the targeted tracks are empty (every unlocked track
        when none are named), the one before the first clip included, goes and what follows moves left, in one
        step. Clips on other tracks lose the same stretch, so everything stays in sync; a locked track that would
        have to change refuses the edit. With no gap nothing changes. Returns the ms removed."""
        def change(project: Project) -> int:
            targets = self._target_tracks(project, track_ids)
            gaps, position = [], 0
            for start, end in sorted((clip.start_ms, clip.end_ms) for clip in project.clips
                                     if clip.track_id in targets):
                if start > position:
                    gaps.append((position, start))
                position = max(position, end)
            for start, end in gaps:
                self._range_for_lift(project, start, end)  # Refuses a gap that crosses a visual group.
                self._refuse_protected_cut(project, start, end)
            for start, end in reversed(gaps):
                self._delete_range(project, start, end)
            return sum(end - start for start, end in gaps)
        return self._change(change)

    def cut_all(self, at_ms: int) -> list[str]:
        """Cut All Tracks: every clip under the playhead on the unlocked, visible tracks is split there. Locked and
        hidden tracks are left alone, and so is a clip whose cut would fall inside a protected source range or leave
        a piece shorter than half a frame. One undo. Returns the ids of the new pieces after the cut."""
        def change(project: Project) -> list[str]:
            _integer(at_ms, "Playhead", 0, MAX_TIME_MS)
            from layer_groups import ancestors
            half = self._half_frame(project)
            by_id = {clip.id: clip for clip in project.clips}
            pieces, protected = [], False
            for clip in list(project.clips):
                track = project.track(clip.track_id)
                if (clip.is_group or track.locked or track.hidden or at_ms - clip.start_ms < half
                        or clip.end_ms - at_ms < half):
                    continue
                if any(project.track(parent.track_id).locked or project.track(parent.track_id).hidden
                       for parent in ancestors(project, clip, by_id)):
                    continue
                offset = at_ms - clip.start_ms
                source_ms = clip.in_ms + (offset if clip.speed == 1.0 else round(offset * clip.speed))
                if clip.enabled and any(start < source_ms < end
                                        for start, end in project.source(clip.source_id).protected_ranges):
                    protected = True
                    continue
                self._anchor_fades(clip)
                right = deepcopy(clip)
                right.id = new_id()
                right.start_ms = at_ms
                right.in_ms = source_ms
                right.duration_ms -= offset
                right.effect_offset_ms += offset
                clip.duration_ms = offset
                project.clips.append(right)
                pieces.append(right.id)
            if not pieces:
                if protected:
                    raise ValueError("The playhead is inside a protected part of the media (recitation or a "
                                     "quotation). Protected parts are never cut.")
                raise ValueError("There is no clip under the playhead on an unlocked, visible track.")
            return pieces
        return self._change(change)

    # ----- Captions, the kind of sound and the master volume (step 16, batch 2; docs/STEP16_BATCH2.md section 1).
    # A caption is a text graphic clip on a Video track named "Captions..." (subtitles.caption_track_cues). Its
    # Graphic.word_times are in graphic time (from the clip's In point), one [start, end] per word of the text; every
    # command here keeps each word's timing with its word. Each is one undo step.
    @staticmethod
    def _caption_tracks(project: Project) -> list[Track]:
        return [track for track in project.tracks
                if track.kind == "Video" and track.name.casefold().startswith("caption")]

    @classmethod
    def _caption(cls, project: Project, clip_id: str) -> tuple[Clip, Source]:
        """The caption clip and its source, refused when the clip is not a caption or its track is locked."""
        clip = project.clip(clip_id)
        source = project.source(clip.source_id)
        if (clip.is_group or clip.track_id not in {track.id for track in cls._caption_tracks(project)}
                or source.graphic is None or source.graphic.kind != "text"):
            raise ValueError("Choose a caption: a text clip on a Captions track.")
        cls._unlocked(project, clip.track_id, clip)
        return clip, source

    @staticmethod
    def _caption_times(source: Source) -> list[list[int]]:
        """The caption's stored word timings, or [] when it has none (its words then share its time)."""
        graphic = source.graphic
        words = graphic.text.split()
        return [list(pair) for pair in graphic.word_times] if words and len(graphic.word_times) == len(words) else []

    @staticmethod
    def _own_caption_source(project: Project, clip: Clip) -> Source:
        """The clip's own source. When another clip (in any sequence) shows the same one, the clip gets a copy
        first, so changing the words changes only this caption."""
        source = project.source(clip.source_id)
        shared = any(other.id != clip.id and other.source_id == source.id for other in _reading(project.clips)) or any(
            item.get("source_id") == source.id for record in _reading_values(project.other_sequences)
            for item in record.get("clips", []))
        if shared:
            source = clone_data(source)
            source.id = new_id()
            project.sources.append(source)
            clip.source_id = source.id
        return source

    @staticmethod
    def _set_caption_text(source: Source, text: str) -> None:
        """New words for a caption; a name that was made from the old words follows them."""
        old = source.graphic.text
        if source.name in (old[:80], _caption_name(old)):
            source.name = _caption_name(text)
        source.graphic.text = text

    @staticmethod
    def _frame(project: Project) -> Fraction:
        return Fraction(1000) / project.frame_rate

    @staticmethod
    def _on_frame(project: Project, ms) -> int:
        """The start (whole ms) of the frame nearest to ``ms``, as the playhead lands on frames (timecode.frame_of
        and ms_of: an exact half goes to the even frame)."""
        rate = project.frame_rate
        frame = round(Fraction(ms) * rate / 1000)
        return (2 * frame * 1000 * rate.denominator + rate.numerator) // (2 * rate.numerator)

    @staticmethod
    def _seconds(ms: int) -> str:
        return f"{ms / 1000:.3f}".rstrip("0").rstrip(".") + " s"

    def add_caption(self, at_ms: int, text: str = "", duration_ms: int = 2000) -> str:
        """A caption at ``at_ms`` on the first caption track (a Video track named "Captions..."). When there is
        none, a "Captions" track is made above the other picture tracks and the caption gets the default caption
        look (motion_templates.default_caption); otherwise it takes the look of the caption before it (or after it).
        It is shortened to end where the next caption starts, and refused when less than a frame is left. Returns
        the new clip's id."""
        def change(project: Project) -> str:
            _integer(at_ms, "Caption start", 0, MAX_TIME_MS)
            _integer(duration_ms, "Caption length", 1, MAX_TIME_MS)
            if not isinstance(text, str) or len(text) > MAX_CAPTION_TEXT or "\0" in text:
                raise ValueError(f"A caption's text is at most {MAX_CAPTION_TEXT} characters.")
            tracks = self._caption_tracks(project)
            if tracks:
                track = tracks[0]
                self._unlocked(project, track.id)
            else:
                track = Track(new_id(), "Captions", "Video")
                last_video = max((index for index, item in enumerate(project.tracks) if item.kind == "Video"),
                                 default=-1)
                project.tracks.insert(last_video + 1, track)
            lane = sorted((clip for clip in project.clips if clip.track_id == track.id),
                          key=lambda clip: (clip.start_ms, clip.id))
            covering = next((clip for clip in lane if clip.start_ms <= at_ms < clip.end_ms), None)
            if covering is not None:
                raise ValueError(f"There is already a caption on {track.name} at {self._seconds(at_ms)}. Move the "
                                 "playhead to an empty place, or split that caption.")
            end = min([at_ms + duration_ms, *(clip.start_ms for clip in lane if clip.start_ms > at_ms)])
            if Fraction(end - at_ms) < self._frame(project):
                raise ValueError(f"There is no room for a caption at {self._seconds(at_ms)}: the next caption "
                                 f"starts {end - at_ms} ms later, and a caption lasts at least one frame.")
            texts = [clip for clip in lane if project.source(clip.source_id).graphic is not None
                     and project.source(clip.source_id).graphic.kind == "text"]
            model = next((clip for clip in reversed(texts) if clip.end_ms <= at_ms), None) or next(
                (clip for clip in texts if clip.start_ms > at_ms), None)
            if model is not None:
                graphic = clone_data(project.source(model.source_id).graphic)
            else:
                from motion_templates import default_caption
                graphic = graphic_from_dict(default_caption(project)["graphic"])
            graphic.text, graphic.word_times = text, []
            source = Source(new_id(), "", _caption_name(text), "Graphic", end - at_ms, True, False,
                            project.width, project.height, graphic=graphic)
            project.sources.append(source)
            clip = Clip(new_id(), source.id, track.id, at_ms, 0, end - at_ms)
            project.clips.append(clip)
            return clip.id
        return self._change(change)

    def split_caption(self, clip_id: str, at_char: int, at_ms: int | None = None) -> str:
        """Split a caption's text at a character offset (the text cursor) into two captions. The first keeps the
        start; the second starts at ``at_ms``, or by default where its first word is spoken (from the word timings)
        or, without word timings, at the share of the characters, on a frame. Each word keeps its timing in its
        own part. Returns the new (second) caption's clip id."""
        def change(project: Project) -> str:
            clip, source = self._caption(project, clip_id)
            text = source.graphic.text
            if type(at_char) is not int or not 0 < at_char < len(text):
                raise ValueError("Put the text cursor inside the caption's text to split it there.")
            first, second = text[:at_char].rstrip(), text[at_char:].lstrip()
            if not first or not second:
                raise ValueError("Put the text cursor between words: both parts of the caption need some text.")
            spans, times = _word_spans(text), self._caption_times(source)
            frame = self._frame(project)

            def fits(cut) -> bool:
                return Fraction(cut - clip.start_ms) >= frame and Fraction(clip.end_ms - cut) >= frame
            if at_ms is not None:
                _integer(at_ms, "Split time", 0, MAX_TIME_MS)
                cut = at_ms
            else:
                cut = None
                if times:
                    spoken = clip.start_ms + round(_time_at(at_char, spans, times, end=False)) - clip.in_ms
                    cut = self._on_frame(project, spoken)
                if cut is None or not fits(cut):
                    cut = self._on_frame(project, clip.start_ms + Fraction(clip.duration_ms * at_char, len(text)))
            if not fits(cut):
                raise ValueError(f"The caption cannot be split at {self._seconds(cut)}: each part needs at least "
                                 "one frame, inside the caption.")
            own = self._own_caption_source(project, clip)
            self._anchor_fades(clip)
            offset = cut - clip.start_ms
            graphic_cut = clip.in_ms + offset  # The cut in the first caption's graphic time.
            right = clone_data(clip)
            right.id = new_id()
            right.start_ms, right.in_ms = cut, 0
            right.duration_ms = clip.end_ms - cut
            right.effect_offset_ms += offset
            clip.duration_ms = offset
            later = clone_data(own)
            later.id = new_id()
            later.duration_ms = right.duration_ms
            right.source_id = later.id
            self._set_caption_text(own, first)
            self._set_caption_text(later, second)
            # A word the cursor is inside goes into both parts (each part shows its piece).
            own.graphic.word_times = [[min(start, graphic_cut), min(stop, graphic_cut)]
                                      for (begin, _end), (start, stop) in zip(spans, times) if begin < at_char]
            later.graphic.word_times = [[max(0, start - graphic_cut), max(0, stop - graphic_cut)]
                                        for (_begin, finish), (start, stop) in zip(spans, times) if finish > at_char]
            own.duration_ms = clip.in_ms + clip.duration_ms
            project.sources.append(later)
            project.clips.append(right)
            return right.id
        return self._change(change)

    def merge_caption(self, clip_id: str) -> str:
        """Join a caption to the next one on its track: the texts are joined with a space, the end becomes the
        next caption's end, and every word keeps its spoken time. The next caption goes (and its text graphic
        leaves the Media Bin when nothing else shows it). Refused for the last caption on its track. Returns the
        joined caption's clip id."""
        def change(project: Project) -> str:
            clip, source = self._caption(project, clip_id)
            track = project.track(clip.track_id)
            later = [other for other in project.clips
                     if other.track_id == clip.track_id and other.id != clip.id and other.start_ms >= clip.end_ms]
            if not later:
                raise ValueError(f"This is the last caption on {track.name}: there is no next caption to merge it "
                                 "with.")
            following = min(later, key=lambda other: (other.start_ms, other.id))
            try:
                _clip, next_source = self._caption(project, following.id)
            except ValueError:
                raise ValueError(f"The next clip on {track.name} is not a caption, so the two cannot be merged.") \
                    from None
            words = []
            for item, item_source in ((clip, source), (following, next_source)):
                text = item_source.graphic.text.strip()
                times = self._caption_times(item_source)
                if not times and text:  # The words share the time, as the highlight shows them now.
                    span = item_source.duration_ms if item_source.duration_ms > 0 else item.in_ms + item.duration_ms
                    times = _shared_word_times(text, span)
                shift = item.start_ms - item.in_ms - clip.start_ms + clip.in_ms  # Into the joined graphic time.
                words.append((text, [[max(0, start + shift), max(0, stop + shift)] for start, stop in times],
                              bool(self._caption_times(item_source))))
            joined = " ".join(text for text, _times, _stored in words if text)
            own = self._own_caption_source(project, clip)
            self._set_caption_text(own, joined)
            if any(stored for _text, _times, stored in words):
                merged, previous = [], 0
                for start, stop in words[0][1] + words[1][1]:
                    start = max(previous, start)
                    merged.append([start, max(start, stop)])
                    previous = start
                own.graphic.word_times = merged
            else:
                own.graphic.word_times = []
            clip.duration_ms = following.end_ms - clip.start_ms
            own.duration_ms = clip.in_ms + clip.duration_ms
            project.clips.remove(following)
            used = any(other.source_id == next_source.id for other in _reading(project.clips)) or any(
                item.get("source_id") == next_source.id for record in _reading_values(project.other_sequences)
                for item in record.get("clips", []))
            if not used:
                project.sources.remove(next_source)
            return clip.id
        return self._change(change)

    @staticmethod
    def _is_word_character(character: str) -> bool:
        """Part of a word: letters, digits and "_", the vowel signs and marks written on letters (Urdu zer and
        zabar, Hindi matras), and the zero-width joiners Urdu and Hindi words use."""
        return (character.isalnum() or character == "_" or character in "\u200c\u200d"
                or unicodedata.category(character) in ("Mn", "Mc", "Me"))

    def replace_caption_text(self, find: str, replace: str, match_case: bool = False,
                             whole_words: bool = False) -> int:
        """Find and replace in every caption on the caption tracks, in one undo step. Unless ``match_case``,
        letters are matched without regard to capitals and Urdu / Arabic words across their spelling variants
        (Arabic or Urdu yeh, kaf and heh, with or without harakat: text_fold.variant_pattern - so one replace
        fixes every spelling); with ``match_case`` the text is compared exactly as written. Hindi is compared
        as written. ``whole_words`` matches only where the text is not part of a longer
        word, counting Urdu and Hindi vowel signs as part of their word. Word timings follow their words. Returns
        the number of captions changed; refused when no caption contains the text."""
        def change(project: Project) -> int:
            if not isinstance(find, str) or not find or "\0" in find:
                raise ValueError("Type the text to find.")
            if not isinstance(replace, str) or "\0" in replace:
                raise ValueError("The replacement must be text.")
            if type(match_case) is not bool or type(whole_words) is not bool:
                raise ValueError("Match case and whole words are on or off.")
            if match_case:
                pattern = re.compile(re.escape(find))
            else:
                from text_fold import variant_pattern
                folded = variant_pattern(find)
                if not folded:
                    raise ValueError("Type the text to find.")
                pattern = re.compile(folded, re.IGNORECASE)
            word = self._is_word_character
            check_before, check_after = whole_words and word(find[0]), whole_words and word(find[-1])
            tracks = {track.id for track in self._caption_tracks(project)}
            changed = 0
            for clip in sorted(project.clips, key=lambda item: (item.start_ms, item.id)):
                source = project.source(clip.source_id)
                if (clip.track_id not in tracks or clip.is_group or source.graphic is None
                        or source.graphic.kind != "text"):
                    continue
                text = source.graphic.text
                pieces, parts, position, written = [], [], 0, 0
                match = pattern.search(text, 0)
                while match is not None:
                    start, end = match.span()
                    if ((check_before and start > 0 and word(text[start - 1]))
                            or (check_after and end < len(text) and word(text[end]))):
                        match = pattern.search(text, start + 1)
                        continue
                    parts.append(text[position:start])
                    written += start - position
                    pieces.append((start, end, written, written + len(replace)))
                    parts.append(replace)
                    written += len(replace)
                    position = end
                    match = pattern.search(text, end if end > start else end + 1)
                parts.append(text[position:])
                updated = "".join(parts)
                if not pieces or updated == text:
                    continue
                if len(updated) > MAX_CAPTION_TEXT:
                    raise ValueError(f"A caption would be longer than {MAX_CAPTION_TEXT} characters.")
                self._unlocked(project, clip.track_id, clip)
                times = self._caption_times(source)
                own = self._own_caption_source(project, clip)
                self._set_caption_text(own, updated)
                own.graphic.word_times = _mapped_word_times(text, times, updated, pieces) if times else []
                changed += 1
            if not changed:
                raise ValueError(f'No caption contains "{find}".')
            return changed
        return self._change(change)

    def set_caption_times(self, clip_id: str, start_ms: int, end_ms: int) -> None:
        """Set one caption's In and Out on the timeline together (the Captions panel's two time fields). Its look
        and animation follow the caption's new start and end; its word timings stay where the words are spoken.
        Refused when it would overlap a neighbour on its track or last less than a frame."""
        def change(project: Project) -> None:
            clip, source = self._caption(project, clip_id)
            _integer(start_ms, "Caption In", 0, MAX_TIME_MS)
            _integer(end_ms, "Caption Out", 1, MAX_TIME_MS)
            if Fraction(end_ms - start_ms) < self._frame(project):
                raise ValueError("A caption's Out must be at least one frame after its In.")
            track = project.track(clip.track_id)
            for other in sorted(project.clips, key=lambda item: (item.start_ms, item.id)):
                if other.track_id != clip.track_id or other.id == clip.id:
                    continue
                if other.start_ms < end_ms and other.end_ms > start_ms:
                    other_source = project.source(other.source_id)
                    words = other_source.graphic.text.strip() if other_source.graphic is not None else ""
                    named = f' ("{words[:40]}")' if words else ""
                    where = (f"which ends at {self._seconds(other.end_ms)}" if other.start_ms < clip.start_ms
                             else f"which starts at {self._seconds(other.start_ms)}")
                    raise ValueError(f"That would overlap the clip on {track.name}{named}, {where}. Choose times "
                                     "between its neighbours.")
            shift = clip.start_ms - start_ms
            times = self._caption_times(source)
            if (start_ms, end_ms) == (clip.start_ms, clip.end_ms):
                return
            own = self._own_caption_source(project, clip)
            clip.start_ms, clip.duration_ms = start_ms, end_ms - start_ms
            if times:  # They stay at their spoken time in the sequence (a word before the new In: at the In).
                moved, previous = [], 0
                for start, stop in times:
                    start = max(previous, start + shift, 0)
                    moved.append([start, max(start, stop + shift)])
                    previous = start
                own.graphic.word_times = moved
            own.duration_ms = clip.in_ms + clip.duration_ms
        self._change(change)

    def set_source_sound_type(self, source_ids: list[str], kind: str) -> None:
        """Record the kind of sound of media files: "dialogue", "music", "effects", "ambience", or "" for none. It
        is kept with the media (Source.sound_type), so every clip of the file shows it and the Sound panel opens the
        right tools. Refused for a generated graphic or media without sound."""
        def change(project: Project) -> None:
            if kind not in SOUND_TYPES:
                raise ValueError('The kind of sound is "dialogue", "music", "effects", "ambience" or "" (none).')
            if not isinstance(source_ids, (list, tuple)) or not source_ids:
                raise ValueError("Choose the media whose kind of sound to set.")
            for source_id in dict.fromkeys(source_ids):
                if not isinstance(source_id, str):
                    raise ValueError("Media are named by their ids.")
                source = project.source(source_id)
                if source.media_type == "Graphic":
                    raise ValueError(f"{source.name} is a generated graphic. Only media with sound has a kind of "
                                     "sound.")
                if not source.has_audio:
                    raise ValueError(f"{source.name} has no sound, so it has no kind of sound.")
                source.sound_type = kind
        self._change(change)

    def set_source_color_input(self, source_ids: list[str], color_input: str) -> None:
        """The input colour space of video or picture media (colour_management.COLOR_INPUTS): "" = found in the
        file's tags, or a camera log ("slog3", "vlog", "logc3", "applelog", "dlog" ...), "rec2020", HDR "pq" / "hlg"
        (natural look) or "pq_aces" / "hlg_aces" (ACES 2.0 film look), "rec709", "srgb". Every clip of the media is
        changed to Rec.709 the same way in the Monitor and the export. One undo; refused for an unknown value."""
        def change(project: Project) -> None:
            if not isinstance(color_input, str) or color_input not in COLOR_INPUTS:
                known = ", ".join(f'"{key}"' for key in COLOR_INPUTS[1:])
                raise ValueError(f'Cutroom does not know this colour space. Use "" (found in the file) or one of: '
                                 f"{known}.")
            if not isinstance(source_ids, (list, tuple)) or not source_ids:
                raise ValueError("Choose the media whose colour space to set.")
            for source_id in dict.fromkeys(source_ids):
                if not isinstance(source_id, str):
                    raise ValueError("Media are named by their ids.")
                source = project.source(source_id)
                if source.media_type not in ("Video", "Image") or not source.has_video:
                    raise ValueError(f"{source.name} has no picture of its own, so it has no colour space.")
                source.color_input = color_input
        self._change(change)

    def set_master_gain(self, gain_db: float) -> float:
        """The sequence's master volume in dB, applied to the whole mix after the buses, in preview and export
        alike. Values beyond -60 to +12 dB are clamped. Returns the volume set."""
        if (isinstance(gain_db, bool) or not isinstance(gain_db, (int, float))
                or not math.isfinite(gain_db)):
            raise ValueError("The master volume must be a number of dB.")
        value = float(min(MASTER_GAIN_DB[1], max(MASTER_GAIN_DB[0], gain_db)))

        def change(project: Project) -> None:
            project.master_gain_db = value
        self._change(change)
        return value

    def set_islamic_video(self, mode: str) -> None:
        """The project's "Islamic video" setting: "on", "off", or "" (automatic: on when the Media Bin holds a
        protected range, or for a Bayan / Quran goal or skill). While it is on, ordinary music is not offered
        automatically and placing it gives a warning; nothing is ever blocked."""
        def change(project: Project) -> None:
            if mode not in ISLAMIC_MODES:
                raise ValueError('"Islamic video" is "on", "off" or "" (automatic).')
            project.islamic_video = mode
        self._change(change)

    def fit_nasheed(self, clip_ids: list[str], under_speech_db: float = -12.0) -> dict:
        """Set each nasheed (or music) clip's volume keys for the talk around it, in one undo step: about
        ``under_speech_db`` (presets -6, -12, -18) while someone speaks, silent (-60 dB) under every protected range
        (Quran recitation, quotations) as it lies on the timeline, and its own level where nobody speaks. The
        clip's earlier volume keys are replaced. Returns {clip id: number of volume keys}."""
        from nasheeds import UNDER_SPEECH_RANGE, nasheed_keys

        def change(project: Project) -> dict:
            if (isinstance(under_speech_db, bool) or not isinstance(under_speech_db, (int, float))
                    or not math.isfinite(under_speech_db)
                    or not UNDER_SPEECH_RANGE[0] <= under_speech_db <= UNDER_SPEECH_RANGE[1]):
                raise ValueError("The level under speech must be between -40 and 0 dB (for example -12).")
            if not isinstance(clip_ids, (list, tuple)) or not clip_ids:
                raise ValueError("Choose the nasheed clips to fit.")
            counts = {}
            for clip_id in dict.fromkeys(clip_ids):
                if not isinstance(clip_id, str):
                    raise ValueError("Clips are named by their ids.")
                clip = project.clip(clip_id)
                source = project.source(clip.source_id)
                self._unlocked(project, clip.track_id, clip)
                if clip.is_group or not source.has_audio or not clip.sound:
                    raise ValueError(f"The clip of {source.name} plays no sound, so it has no level to fit.")
                clip.volume_keys = nasheed_keys(project, clip, float(under_speech_db))
                counts[clip_id] = len(clip.volume_keys)
            return counts
        return self._change(change)

    def match_loudness(self, clip_ids: list[str], target_lufs: float, measured: dict) -> dict:
        """Set each clip's gain so its sound reaches ``target_lufs`` (-16 LUFS for talks, -14 for Shorts).
        ``measured`` maps each clip id to the clip's integrated loudness in LUFS at 0 dB clip gain: its media over
        the clip's range, after its cleanup chain (the window measures it in the background; this command never
        measures). The clip gain comes after the cleanup chain, so the gain is target - measured, clamped to -60 to
        +24 dB, whatever the clip's gain was before. Returns {clip id: gain in dB}."""
        def change(project: Project) -> dict:
            if (isinstance(target_lufs, bool) or not isinstance(target_lufs, (int, float))
                    or not math.isfinite(target_lufs) or not -36.0 <= target_lufs <= -6.0):
                raise ValueError("The target loudness must be between -36 and -6 LUFS.")
            if not isinstance(clip_ids, (list, tuple)) or not clip_ids:
                raise ValueError("Choose the clips with sound whose loudness to match.")
            if not isinstance(measured, dict):
                raise ValueError("Give the measured loudness of each clip.")
            gains = {}
            for clip_id in dict.fromkeys(clip_ids):
                if not isinstance(clip_id, str):
                    raise ValueError("Clips are named by their ids.")
                clip = project.clip(clip_id)
                source = project.source(clip.source_id)
                self._unlocked(project, clip.track_id, clip)
                if clip.is_group or not source.has_audio or not clip.sound:
                    raise ValueError(f"The clip of {source.name} plays no sound, so its loudness cannot be matched.")
                if clip_id not in measured:
                    raise ValueError(f"The loudness of the clip of {source.name} was not measured. Measure it, then "
                                     "match it.")
                value = measured[clip_id]
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f"The measured loudness of the clip of {source.name} is not a number.")
                if value < -70.0:
                    raise ValueError(f"The clip of {source.name} is silent or too quiet to measure (below -70 "
                                     "LUFS), so its loudness cannot be matched.")
                gain = float(round(min(CLIP_GAIN_DB[1], max(CLIP_GAIN_DB[0], target_lufs - value)), 2))
                clip.audio_gain_db = gain
                gains[clip_id] = gain
            return gains
        return self._change(change)
