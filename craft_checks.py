"""Craft checks: does an edit look finished and professional? (task CRAFT, 15 Nov 2026; research notes r11
"critic", r5 "playbook" Part 6, r7 "gaps" item 7).

rules_engine's other checks guard safety and compliance (captions, loudness, faces, protected ranges). These
measure the craft of the edit from the timeline itself:

    pace_norm           the typical (median) shot length against the video type or its learned style (Style DNA)
    long_static         the longest stretch with no visual change (cut, zoom, graphic in or out)
    rhythm_spread       how even or wild the shot lengths are in a 60 s window (log spread)    - advisory
    dead_air            silence inside the edit (no words, no other sound)
    overlay_load        graphics on screen at once, and the share of the picture they cover
    text_density        words on screen at once (captions and titles)
    fonts               how many font families the text uses (Urdu / Arabic and Latin text count apart)
    text_styles         text colours outside the Brand Kit and caption styles
    motion_consistency  transition kinds, title entrance moves, easing families, lower-third heights - advisory
    hook                speech or text by the start, the first visual change soon after
    opening_fade        no fade from black at the very start
    silent_final        a finished video with no sound at all                                  - advisory
    weak_shot           a blurred, shaking or black shot kept (cached frame measures only)    - advisory
    repeated_layout     the same graphic layout again and again in a row                       - advisory

A motion overlay or a composition card is a clip the size of the frame: overlay_load and repeated_layout measure
what its layers draw (drawn_boxes: the plan's or the card's own geometry over its time), not its clip.

Tiers (research r11): everything here is T0 (timeline data only, milliseconds on a 1 200-clip project) except
weak_shot (T1: the vision cache only, nothing is decoded). Every finding carries ``measured``, ``target`` and, where
one existing command does it, a ``fix`` ({cmd, args, reason}).

The video type decides the limits: "talk" (a Bayan), "life" (a lifestyle / family moment), "short" (vertical or a
Short goal) and "mg" (a motion-graphics edit). The craft rules keep one number per type (``max_ms_talk``,
``max_ms_short``...); values marked "guess" in their basis are first guesses that the owner's own decisions tune
(CraftLog / propose below; never automatic - each change is a suggestion card he approves). Recitation and other
protected ranges are exempt from pace, dead air and the static check; the pause after a verse is never dead air.

All craft rules are preferences: the validator never refuses a step for them; the critic counts what a plan made
worse and asks for a fix (Cutroom's own safe fixes first: own_fixes). Advisory checks only report when the caller
asks for the review (ctx["craft_review"], as scorecard() does), so they never block and never cost a model round.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import threading
import time

TYPES = ("talk", "life", "short", "mg")
TYPE_WORDS = {"talk": "a talk", "life": "a lifestyle video", "short": "a Short", "mg": "a motion-graphics edit"}
TYPE_PLURAL = {"talk": "talks", "life": "lifestyle videos", "short": "Shorts", "mg": "motion-graphics edits"}
GOAL_TYPES = {"clean_talk": "talk", "captions": "talk", "documentary": "talk", "podcast": "talk",
              "daily_short": "short"}
SPEECH_SHARE = 0.30        # Words over this share of the runtime: a talk.
SHORT_MAX_MS = 180000      # A vertical video this long or shorter is a Short.
MG_PER_MINUTE = 4.0        # Graphics (not captions) per minute from which a video without talk is a motion edit.
RUN_JOIN_MS = 300          # Words closer than this are one run of speech (no dead-air limit is under 0.4 s).
MIN_STRETCH_MS = 300       # Overloads shorter than this are a crossfade between two items, not clutter.
FRAME_GAP_MS = 1           # A join whose source gap is at most this is one continuous shot (a split, not a cut).
QURAN_TRACKS = ("quran verses", "quran translation")
QURAN_FONTS = ("amiri quran",)
FLOW_KINDS = ("particles", "noise")  # Graphics that cover the picture lightly: counted, never as area.
COMPOUND_KINDS = ("composition", "motion_overlay")  # Clips the size of the frame that draw only their layers.
ADVISORY = ("rhythm_spread", "motion_consistency", "silent_final", "weak_shot", "repeated_layout")
BLURRED_SHARPNESS = 21.4   # vision._scored calls a frame "blurred" below this Laplacian variance (log10(1+s)/3 < .45).
_ARABIC = re.compile("[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")


# ----------------------------------------------------------------------------- the starter rules (area "Craft")
def _rule(rule_id, kind, name, description, action, basis, *, priority=45):
    return {"id": rule_id, "name": name, "description": description, "kind": kind, "area": "Craft",
            "scope": {"type": "all"}, "condition": {}, "action": {**action, "needs": "craft"}, "priority": priority,
            "source": "starter", "basis": basis}


def _per_type(name: str, talk, life, short, mg) -> dict:
    return {f"{name}_talk": talk, f"{name}_life": life, f"{name}_short": short, f"{name}_mg": mg}


GUESS = ("The numbers are first guesses (research note r11, 15 Nov 2026) until your own videos tune them: Cutroom "
         "proposes a change in the Rules inbox after 10 of your decisions, never by itself.")


def starter_rules() -> list[dict]:
    """The craft rules for rules_engine.STARTER. "needs": "craft" keeps them out of the model's prompt (the critic
    tells the model what a plan made worse; prompt_line() gives a one-line summary when a planner wants it)."""
    return [
        _rule("starter.craft.pace", "preference", "Pace fits the video",
              "The typical (median) shot is as long as the video's type or learned style asks: a talk 3.6-19 s, a "
              "lifestyle video 1.5-6.4 s, a Short 0.7-3 s, a motion-graphics edit 0.9-4.8 s. Recitation does not "
              "count; in a talk a removed pause is not a new shot.",
              {"check": "pace_norm", **_per_type("min_ms", 3600, 1500, 720, 900),
               **_per_type("max_ms", 19200, 6400, 3000, 4800), "min_shots": 4, "min_duration_ms": 20000,
               "tight_ms": 3000},
              "Shot lengths are skewed, so the median counts, not the mean (Salt; Cutting et al., 'Quicker, Faster, "
              "Darker'). The ranges are 0.6 to 1.6 times the research targets (talk 6-12 s, lifestyle 2.5-4 s, "
              "Short 1.2-2.5 s, motion graphics 1.5-3 s); a Style DNA pace replaces them. " + GUESS),
        _rule("starter.craft.long_static", "preference", "The picture does not stand still too long",
              "Something changes on screen (a cut, a zoom, a B-roll picture or a graphic) at least every 30 s in a "
              "talk, 8 s in a lifestyle video, 2 s in a Short (the 55 professional Shorts of his training batch: "
              "about every 1.1 s, never still longer than about 1.5 s) and 5 s in a motion-graphics edit. "
              "Recitation is "
              "exempt.", {"check": "long_static", **_per_type("max_ms", 30000, 8000, 2000, 5000)},
              "Long-form dips at the same picture held past about 40 s (AIR 2026); Shorts change about every 3 s "
              "(Dost & Huang 2026). " + GUESS),
        _rule("starter.craft.rhythm", "preference", "The rhythm varies",
              "Shot lengths are neither all the same (a metronome) nor wildly mixed: the spread of their logarithm "
              "in any 60 s stays between the limits of the video type. Shown in the review only.",
              {"check": "rhythm_spread", **_per_type("min_spread", 0.15, 0.2, 0.2, 0.15),
               **_per_type("max_spread", 1.2, 1.0, 0.9, 0.9), "window_ms": 60000, "min_shots": 4},
              "Editors vary the rhythm around the average (playbook P5). Advisory: it never blocks. " + GUESS),
        _rule("starter.craft.dead_air", "preference", "No dead air",
              "No silence (no words and no other sound) longer than 1.5 s in a talk, 1 s in a lifestyle video, "
              "0.4 s in a Short and 0.6 s in a motion-graphics edit. Recitation and the pause after a verse are "
              "never dead air.", {"check": "dead_air", **_per_type("max_ms", 1500, 1000, 400, 600),
                                  "after_verse_ms": 3000, "keep_ms": 150},
              "About 2 s of dead air is a typical dip cause (AIR 2026); Shorts tighten pauses over 0.4 s (playbook "
              "C1); never shorten a pause that follows Arabic words (bayan-etiquette). " + GUESS),
        _rule("starter.craft.overlay_load", "preference", "Not too many graphics at once",
              "At most 2 graphics on screen at once covering at most 20 % of the picture in a talk; 3 and 30 % in "
              "a lifestyle video; 3 and 40 % in a Short; 5 in a motion-graphics edit. Captions do not count.",
              {"check": "overlay_load", **_per_type("max_items", 2, 3, 3, 5),
               **_per_type("max_area", 0.20, 0.30, 0.40, 1.0)},
              "Clutter grows with the number of layers and the area they cover (Rosenholtz, Feature Congestion); "
              "'never two graphics at once, captions excepted' (playbook Part 6). " + GUESS),
        _rule("starter.craft.text_density", "preference", "Not too many words on screen",
              "At most 14 words on screen at once (captions and titles together) in a talk, 10 in a lifestyle "
              "video, 7 in a Short and 8 in a motion-graphics edit. Quran verse cards are exempt.",
              {"check": "text_density", **_per_type("max_words", 14, 10, 7, 8)},
              "Two caption lines of 42 characters hold about 14 words (Netflix); Shorts are read on a phone. "
              + GUESS),
        _rule("starter.craft.fonts", "preference", "Few fonts",
              "At most 2 font families for Latin text and 2 for Urdu / Arabic text (3 each in a motion-graphics "
              "edit). Quran verse fonts are not counted. The fix gives the odd text the most used font.",
              {"check": "fonts", **_per_type("max_fonts", 2, 2, 2, 3)},
              "'At most 2 font families' (playbook Part 6, amateur sign X3). " + GUESS),
        _rule("starter.craft.text_styles", "preference", "One look for text",
              "At most 3 text colours besides the Brand Kit's (4 in a lifestyle video, 5 in a motion-graphics "
              "edit), and one caption style per language.",
              {"check": "text_styles", **_per_type("max_colours", 3, 4, 3, 5), "max_caption_styles": 1},
              "'1 accent colour, 1 entrance style' (playbook Part 6); 3+ colours in a line is a tired look. "
              + GUESS),
        _rule("starter.craft.motion", "preference", "Motion stays consistent",
              "Few transition kinds and title moves: at most 2 transition kinds and 2 title entrances in a talk, 3 "
              "and 3 in lifestyle videos and Shorts, 3 and 4 in a motion-graphics edit; at most 3 easing families; "
              "lower thirds at one height. Shown in the review only.",
              {"check": "motion_consistency", **_per_type("max_transitions", 2, 3, 3, 3),
               **_per_type("max_moves", 2, 3, 3, 4), "max_easings": 3, "max_y_spread": 0.02},
              "'One motion personality' (playbook C9); transitions as decoration are an amateur sign (X4). "
              "Advisory. " + GUESS),
        _rule("starter.craft.hook", "preference", "The start hooks",
              "Speech or on-screen text starts by 0.5 s in a Short, 1 s in a motion-graphics edit and 10 s in a "
              "talk; the picture first changes by 3 s in a Short or a lifestyle video and by 1 s in a "
              "motion-graphics edit. 0 means not checked.",
              {"check": "hook", **_per_type("max_speech_ms", 10000, 0, 500, 1000),
               **_per_type("max_change_ms", 0, 3000, 3000, 1000), "min_duration_ms": 5000},
              "First word within 0.5 s, the point by 3 s in short form (playbook H2-H4; TikTok's 3 s figure); a "
              "long talk needs its topic by 10 s. " + GUESS),
        _rule("starter.craft.opening_fade", "preference", "No fade from black at the start",
              "The video does not open with a fade from black: the first frame shows the subject. The fix takes "
              "the fade-in away.", {"check": "opening_fade"},
              "'Frame 0 shows the subject, not black' (playbook H1 and Part 6)."),
        _rule("starter.craft.silent", "preference", "The finished video has sound",
              "A finished video longer than 3 seconds is not completely silent: add natural sound or, for an "
              "Islamic video, a nasheed. Shown in the review only.", {"check": "silent_final", "min_duration_ms": 3000},
              "A silent picture video feels unfinished (research r7, gap 9). Advisory."),
        _rule("starter.craft.weak_shot", "preference", "No weak shot kept",
              "A shot whose frames are blurred, shaking or black is not kept (from the frame measures Cutroom "
              "already has; nothing new is read). Shown in the review only.",
              {"check": "weak_shot", "min_sharpness": BLURRED_SHARPNESS, "max_motion": 16.0, "min_luma": 16.0,
               "min_ms": 1000},
              "The same limits as the thumbnail scores (vision._scored: 'blurred', 'motion blur', 'black'). "
              "Advisory. " + GUESS),
        _rule("starter.craft.repeated_layout", "preference", "Layouts vary",
              "The same graphic layout (kind, place and size) does not come more than 3 times in a row in a talk "
              "or 2 times in other videos. Lower thirds are exempt. Shown in the review only.",
              {"check": "repeated_layout", **_per_type("max_repeat", 3, 2, 2, 2)},
              "Template sameness is an amateur sign and a monetisation risk (playbook X10). Advisory. " + GUESS),
    ]


# ----------------------------------------------------------------------------- the timeline facts (computed once)
class _Item:
    """A graphic on screen. ``box`` is where it draws: a plain graphic's own box; for a motion overlay or a
    composition card (COMPOUND_KINDS) the box round what its layers draw in the middle of its time (``drawing``:
    what it draws over its time, worked out on first use)."""
    __slots__ = ("clip", "graphic", "role", "start", "end", "words", "kind", "script", "_box", "_drawing", "_known")

    def __init__(self, clip, graphic, role, box, known=None):
        self.clip, self.graphic, self.role, self._box = clip, graphic, role, box
        self.start, self.end = clip.start_ms, clip.start_ms + clip.duration_ms
        self.kind = graphic.kind
        text = graphic.text if graphic.kind == "text" else ""
        self.words = len(text.split())
        self.script = "arabic" if _ARABIC.search(text) else "latin"
        self._drawing, self._known = None, known if graphic.kind in COMPOUND_KINDS else None

    @property
    def drawing(self):
        """The Drawing of a motion overlay or a composition card; None for a plain graphic (its box is all)."""
        if self._known is None:
            return None
        if self._drawing is None:
            known = self._known
            self._drawing = drawing_of(known.project, self.clip, known.sources.get(self.clip.source_id))
            boxes = self._drawing.settled(self.start, self.end)
            self._box = _envelope(boxes) if boxes else (0.0, 0.0, 0.0, 0.0)
        return self._drawing

    @property
    def box(self) -> tuple[float, float, float, float]:
        if self._known is not None:
            self.drawing  # noqa: B018 - works out the drawn box once
        return self._box

    @property
    def flow(self) -> bool:
        """It covers the picture only lightly (particles, noise, see-through light): counted, never as area."""
        drawing = self.drawing
        return self.kind in FLOW_KINDS if drawing is None else drawing.flow

    @property
    def kinds(self) -> frozenset:
        drawing = self.drawing
        return frozenset((self.kind,)) if drawing is None else drawing.kinds

    def boxes_at(self, ms: int) -> tuple:
        drawing = self.drawing
        return (self._box,) if drawing is None else drawing.at(ms)


_RUNS: dict = {}            # id(words list) -> (the list, merged runs [(start, end)]) - small, bounded.
_RUNS_LOCK = threading.Lock()


def _word_runs(words) -> list[tuple[int, int]]:
    """A source's words merged into runs of speech (words closer than RUN_JOIN_MS), cached by the list itself."""
    with _RUNS_LOCK:
        known = _RUNS.get(id(words))
        if known is not None and known[0] is words:
            return known[1]
    runs: list[list[int]] = []
    for item in sorted((int(word[0]), int(word[1])) for word in words if len(word) >= 2):
        if runs and item[0] - runs[-1][1] <= RUN_JOIN_MS:
            runs[-1][1] = max(runs[-1][1], item[1])
        else:
            runs.append([item[0], item[1]])
    result = [(start, end) for start, end in runs]
    with _RUNS_LOCK:
        if len(_RUNS) > 64:
            _RUNS.clear()
        _RUNS[id(words)] = (words, result)
    return result


def _merge(spans) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _overlap(start: int, end: int, spans) -> int:
    return sum(max(0, min(end, b) - max(start, a)) for a, b in spans if a < end and b > start)


class Facts:
    """What the craft checks read, worked out once per project (inside facts_scope: once per rules_engine.findings
    call, however many craft rules run)."""

    def __init__(self, project):
        from brand_kit import graphic_role
        self.project = project
        self.width, self.height = float(project.width or 1), float(project.height or 1)
        sources = {source.id: source for source in project.sources}
        tracks = {track.id: track for track in project.tracks}
        self.sources, self.tracks = sources, tracks
        self.pictures, self.items, self.audible = [], [], []
        duration = 0
        for clip in project.clips:
            duration = max(duration, clip.start_ms + clip.duration_ms)
            if clip.is_group or not getattr(clip, "enabled", True):
                continue
            source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
            if source is None or track is None:
                continue
            if track.kind == "Video" and not track.hidden:
                graphic = source.graphic
                if graphic is not None:
                    name = (track.name or "").casefold()
                    if name in QURAN_TRACKS or getattr(clip, "quran_line", None):
                        role = "quran"
                    elif name.startswith("caption"):
                        role = "caption"
                    elif graphic.kind == "text":
                        role = graphic_role(track.name, getattr(clip, "label", "") or source.name)
                    else:
                        role = "graphic"
                    if role != "quran" and graphic.kind == "text" and graphic.font_family.casefold() in QURAN_FONTS:
                        role = "quran"
                    self.items.append(_Item(clip, graphic, role, self._box(graphic), self))
                elif source.media_type in ("Video", "Image"):
                    self.pictures.append((clip, source, track))
            if (source.has_audio and getattr(clip, "sound", True) and not track.muted
                    and track.kind in ("Video", "Audio")):
                self.audible.append((clip, source))
        self.duration = duration
        self._cache: dict = {}

    def _box(self, graphic) -> tuple[float, float, float, float]:
        x0, y0 = max(0.0, float(graphic.x)), max(0.0, float(graphic.y))
        x1 = min(self.width, float(graphic.x) + float(graphic.width))
        y1 = min(self.height, float(graphic.y) + float(graphic.height))
        return (x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))

    def _cached(self, key, make):
        if key not in self._cache:
            self._cache[key] = make()
        return self._cache[key]

    # ----- protected ranges, picture changes and shots
    def protected(self) -> list[tuple[int, int]]:
        def make():
            from rules_engine import _protected_spans
            return _merge((start, end) for start, end, _clip in _protected_spans(self.project))
        return self._cached("protected", make)

    def joins(self) -> dict[int, int | None]:
        """Every picture edit point inside the sequence -> the source gap of a join of one file on one track (the
        pause a cut removed), None for a real change of picture. A join with no gap is no cut at all (a split)."""
        def make():
            ends: dict[int, list] = {}
            starts: dict[int, list] = {}
            for clip, _source, _track in self.pictures:
                if clip.start_ms > 0:
                    starts.setdefault(clip.start_ms, []).append(clip)
                end = clip.start_ms + clip.duration_ms
                if end < self.duration:
                    ends.setdefault(end, []).append(clip)
            points: dict[int, int | None] = {}
            for point in set(starts) | set(ends):
                before, after = ends.get(point, []), starts.get(point, [])
                gap = None
                if len(before) == 1 and len(after) == 1:
                    first, second = before[0], after[0]
                    if (first.track_id == second.track_id and first.source_id == second.source_id
                            and float(first.speed or 1.0) == float(second.speed or 1.0)):
                        gap = int(second.in_ms - first.out_ms)
                        gap = gap if gap >= 0 else None
                if gap is not None and gap <= FRAME_GAP_MS:
                    continue  # One continuous shot split in two: nothing changes on screen.
                points[point] = gap
            return points
        return self._cached("joins", make)

    def zooms(self) -> list[int]:
        """Timeline times where a picture's scale starts to change (a punch-in or a push)."""
        def make():
            points = set()
            for clip, _source, _track in self.pictures:
                for effect in clip.effects:
                    if not effect.enabled or effect.kind != "transform":
                        continue
                    keys = sorted(effect.keyframes.get("scale", []), key=lambda key: key.time_ms)
                    for first, second in zip(keys, keys[1:]):
                        if abs(float(first.value) - float(second.value)) > 0.005:
                            at = clip.start_ms + int(first.time_ms) - int(clip.effect_offset_ms)
                            if clip.start_ms <= at < clip.start_ms + clip.duration_ms:
                                points.add(at)
            return sorted(points)
        return self._cached("zooms", make)

    def changes(self) -> list[int]:
        """Every visual change: cuts (removed pauses too), zooms, a graphic coming or going (not captions)."""
        def make():
            points = set(self.joins()) | set(self.zooms())
            for item in self.items:
                if item.role not in ("caption", "quran"):
                    points.update((item.start, item.end))
            return sorted(point for point in points if 0 < point < self.duration)
        return self._cached("changes", make)

    def shots(self, tight_ms: int = 0) -> list[tuple[int, int]]:
        """(start, end) of the shots between picture cuts; a join of one file with a source gap up to ``tight_ms``
        (a removed pause in a talk) is not a new shot when tight_ms > 0. Shots inside recitation are left out."""
        def make():
            points = sorted(point for point, gap in self.joins().items()
                            if not (tight_ms and gap is not None and gap <= tight_ms))
            if not self.pictures:
                return []
            edges = [0] + points + [self.duration]
            spans = [(a, b) for a, b in zip(edges, edges[1:]) if b > a]
            protected = self.protected()
            return [(a, b) for a, b in spans if _overlap(a, b, protected) < (b - a)]
        return self._cached(("shots", tight_ms), make)

    # ----- sound
    def speech(self) -> list[tuple[int, int]]:
        """Timeline spans where words are spoken (the words of audible clips)."""
        def make():
            spans = []
            for clip, source in self.audible:
                words = source.transcript_words
                if not words:
                    continue
                runs = _word_runs(words)
                speed = float(clip.speed or 1.0) or 1.0
                low, high = clip.in_ms, clip.in_ms + clip.duration_ms * speed
                index = max(0, bisect_right(_starts(runs), low) - 1)
                for position in range(index, len(runs)):
                    start, end = runs[position]
                    if start >= high:
                        break
                    a, b = max(start, low), min(end, high)
                    if b > a:
                        spans.append((clip.start_ms + round((a - clip.in_ms) / speed),
                                      clip.start_ms + round((b - clip.in_ms) / speed)))
            return _merge(spans)
        return self._cached("speech", make)

    def has_words(self) -> bool:
        return any(source.transcript_words for _clip, source in self.audible)

    def sound(self) -> list[tuple[int, int]]:
        """Every audible span: words, plus the whole of any clip whose sound has no words (music, natural sound,
        or a file never transcribed - its silence is not known, so it counts as sound)."""
        def make():
            spans = list(self.speech())
            for clip, source in self.audible:
                if not source.transcript_words:
                    spans.append((clip.start_ms, clip.start_ms + clip.duration_ms))
            return _merge(spans)
        return self._cached("sound", make)

    def speech_share(self) -> float:
        def make():
            total = sum(end - start for start, end in self.speech())
            return total / self.duration if self.duration else 0.0
        return self._cached("speech_share", make)

    def graphics_per_minute(self) -> float:
        count = sum(1 for item in self.items if item.role not in ("caption", "quran"))
        return count * 60000.0 / self.duration if self.duration else 0.0

    def kind(self) -> str:
        """talk / mg / life from this video alone (video_type() asks it of the video before the plan)."""
        def make():
            if self.speech_share() >= SPEECH_SHARE:
                return "talk"
            return "mg" if self.graphics_per_minute() >= MG_PER_MINUTE else "life"
        return self._cached("kind", make)

    # ----- graphics on screen over time
    def segments(self, wanted) -> list[tuple[int, int, list]]:
        """(start, end, [items]) of the stretches where the set of ``wanted`` items on screen stays the same."""
        items = [item for item in self.items if wanted(item) and item.end > item.start]
        events = sorted({point for item in items for point in (item.start, item.end)})
        if not events:
            return []
        starts = sorted(items, key=lambda item: item.start)
        result, active, index = [], [], 0
        for a, b in zip(events, events[1:]):
            active = [item for item in active if item.end > a]
            while index < len(starts) and starts[index].start <= a:
                if starts[index].end > a:
                    active.append(starts[index])
                index += 1
            if active:
                result.append((a, b, list(active)))
        return result


_STARTS: dict = {}


def _starts(runs) -> list[int]:
    known = _STARTS.get(id(runs))
    if known is None or known[0] is not runs:
        if len(_STARTS) > 64:
            _STARTS.clear()
        known = (runs, [run[0] for run in runs])
        _STARTS[id(runs)] = known
    return known[1]


_SCOPE = threading.local()


@contextmanager
def facts_scope():
    """Inside it, facts(project) is worked out once per project object (rules_engine.findings opens one per call:
    the project does not change while its rules are checked)."""
    outer = getattr(_SCOPE, "facts", None)
    if outer is None:
        _SCOPE.facts = {}
    try:
        yield
    finally:
        if outer is None:
            _SCOPE.facts = None


def facts(project) -> Facts:
    scope = getattr(_SCOPE, "facts", None)
    if scope is None:
        return Facts(project)
    known = scope.get(id(project))
    if known is None or known.project is not project:
        known = scope[id(project)] = Facts(project)
    return known


# ----------------------------------------------------------------------------- what a graphic really draws
# A motion overlay (motion_overlay.py: ThorVG layers on a canvas the size of the sequence) and a composition card
# (title.insert_motion: a clip of a small project the size of the frame) are clips as big as the frame, but they
# draw only their layers. Their drawn area comes from the layers themselves, sampled over the clip's time:
#   motion overlay   each layer's box from its plan (shape size or path, the icon / picture / Lottie size, the
#                    text's shaped outline), moved by its keyframed transform (anchor, x / y, scale, rotation),
#                    widened by its stroke and its glow; hidden while it is out of its time or see-through.
#   composition card each graphic of the card's own project (its box, moved by its clip's Transform), a card
#                    inside a card or an overlay inside a card the same way; then the card clip's own Transform.
# A turned layer is measured as STRIPS horizontal strips, not one box round it. A layer that only adds light
# (a screen-blended light picture, a fill more than half see-through) covers the picture lightly, like particles.
# Where the plan cannot say a layer's size, a few frames of that layer alone are drawn and their visible pixels
# measured (rendered_boxes); when even that fails, the layer counts as the whole frame (the old measure).
SAMPLE_MS = 200            # An animated graphic is looked at every 200 ms ...
MAX_SAMPLES = 60           # ... and at most 60 times (a longer clip is looked at less often).
SEEN_OPACITY = 0.02        # A layer more see-through than this is not drawn.
FAINT_ALPHA = 128          # A fill whose every colour is less opaque than this (of 255) only adds light.
STRIPS = 16
RENDER_FRAMES = 3          # Frames drawn for a layer whose size the plan does not give.
MAX_NESTING = 8
SAME_LAYOUT_OVERLAP = 0.5  # Two cards with the same kinds of layers whose drawn boxes overlap this much (IoU).
_DRAWN: dict = {}          # (kind, SHA-256 of the plan's or card's data as JSON) -> what was worked out (bounded).
_DRAWN_LOCK = threading.Lock()


class Drawing:
    """What a graphic clip draws over its time. ``frames`` [(timeline ms, (box, ...))]: the boxes (x, y, w, h in
    the sequence's pixels, inside the frame) hold from that time until the next frame's; nothing before the first.
    ``kinds``: the kinds of the layers it draws; ``flow``: it never covers an area (only light, or nothing)."""
    __slots__ = ("frames", "times", "kinds", "flow", "_areas")

    def __init__(self, frames, kinds, flow: bool):
        self.frames, self.kinds, self.flow = frames, frozenset(kinds), bool(flow)
        self.times = [at for at, _boxes in frames]
        self._areas = None

    def at(self, ms) -> tuple:
        index = bisect_right(self.times, ms) - 1
        return self.frames[index][1] if index >= 0 else ()

    def most_area(self, start: int, end: int) -> float:
        """The most area (pixels) it covers at any moment from ``start`` to ``end``."""
        if self._areas is None:
            self._areas = [_union_area(boxes) for _at, boxes in self.frames]
        first = max(0, bisect_right(self.times, start) - 1)
        last = bisect_left(self.times, end)
        return max(self._areas[first:last], default=0.0)

    def settled(self, start: int, end: int) -> tuple:
        """The boxes in the middle of the clip's time (the layout once it has come in), else every box it draws."""
        boxes = self.at(start + (end - start) // 2)
        if boxes:
            return boxes
        every = [box for _at, found in self.frames for box in found]
        return (_envelope(every),) if every else ()


def _envelope(boxes) -> tuple[float, float, float, float]:
    x0, y0 = min(box[0] for box in boxes), min(box[1] for box in boxes)
    x1, y1 = max(box[0] + box[2] for box in boxes), max(box[1] + box[3] for box in boxes)
    return (x0, y0, x1 - x0, y1 - y0)


def _remembered(kind: str, data, make):
    """make() once per content of ``data`` (a plan or a card's project data; copies of it share the result)."""
    key = (kind, hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest())
    with _DRAWN_LOCK:
        if key in _DRAWN:
            return _DRAWN[key]
    value = make()
    with _DRAWN_LOCK:
        if len(_DRAWN) > 512:
            _DRAWN.clear()
        _DRAWN[key] = value
    return value


def drawn_boxes(project, clip, source=None) -> list[tuple[int, tuple]]:
    """[(timeline ms, (box, ...))]: where a graphic clip draws over its time (boxes x, y, w, h in the sequence's
    pixels, inside the frame), each entry holding until the next one's. A plain graphic: its own box for the whole
    clip; a motion overlay or a composition card: its layers' boxes, looked at every SAMPLE_MS."""
    return drawing_of(project, clip, source).frames


def drawing_of(project, clip, source=None) -> Drawing:
    """The Drawing of a graphic clip (drawn_boxes). Never raises: a graphic whose layers cannot be read counts as
    the whole frame."""
    source = source if source is not None else project.source(clip.source_id)
    graphic = source.graphic
    width, height = float(project.width or 1), float(project.height or 1)
    if graphic is None or graphic.kind not in COMPOUND_KINDS:
        kind = graphic.kind if graphic is not None else source.media_type
        if graphic is not None and kind in FLOW_KINDS:
            return Drawing([(clip.start_ms, ())], (kind,), True)
        box = ((float(graphic.x), float(graphic.y), float(graphic.width), float(graphic.height)) if graphic
               is not None else (0.0, 0.0, width, height))
        found = _boxes([(box[0], box[1]), (box[0] + box[2], box[1]), (box[0] + box[2], box[1] + box[3]),
                        (box[0], box[1] + box[3])], 0.0, width, height)
        return Drawing([(clip.start_ms, found)], (kind,), not found)
    try:
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        key = {"data": graphic.overlay if graphic.kind == "motion_overlay" else graphic.composition,
               "kind": graphic.kind, "size": [width, height], "effects": repr(getattr(clip, "effects", [])),
               "clip": [clip.start_ms, clip.in_ms, clip.duration_ms, speed, getattr(clip, "effect_offset_ms", 0)]}
        return _remembered("drawing", key, lambda: _compound_drawing(project, clip, graphic, width, height))
    except Exception:  # noqa: BLE001 - a card or plan that cannot be read: the whole frame, as before
        return Drawing([(clip.start_ms, ((0.0, 0.0, width, height),))], (graphic.kind,), False)


def _compound_drawing(project, clip, graphic, width: float, height: float) -> Drawing:
    end = clip.start_ms + clip.duration_ms
    step = max(SAMPLE_MS, math.ceil(clip.duration_ms / MAX_SAMPLES))
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    frames: list = []
    kinds: set = set()
    memo: dict = {}
    for at in range(clip.start_ms, max(end, clip.start_ms + 1), step):
        local = clip.in_ms + (at - clip.start_ms) * speed
        shapes, (own_w, own_h) = _shapes(graphic, local, 0, memo)
        shapes = _fitted(shapes, own_w, own_h, width, height)
        shapes = _moved(shapes, clip, at - clip.start_ms + int(getattr(clip, "effect_offset_ms", 0) or 0),
                        width, height)
        boxes = []
        for kind, points, margin, light in shapes:
            kinds.add(kind)
            if not light:
                boxes.extend(_boxes(points, margin, width, height))
        found = tuple(boxes)
        if not frames or frames[-1][1] != found:
            frames.append((at, found))
    return Drawing(frames, kinds or (graphic.kind,), not any(boxes for _at, boxes in frames))


# A shape is (kind, [(x, y) corners], margin in pixels, light): a layer's outline in its container's pixels.
def _rect(x: float, y: float, w: float, h: float) -> list:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def _resolved(memo: dict, kind: str, data, make):
    """_remembered, looked up once per object during one drawing (``memo``: id -> result)."""
    if id(data) not in memo:
        memo[id(data)] = _remembered(kind, data, make)
    return memo[id(data)]


def _shapes(graphic, local_ms: float, depth: int, memo: dict) -> tuple[list, tuple[float, float]]:
    """The shapes a composition or a motion overlay draws at its own time ``local_ms``, in its own pixels, and
    its own size."""
    if graphic.kind == "motion_overlay":
        plan = graphic.overlay
        return _overlay_shapes(plan, _resolved(memo, "plan", plan, lambda: _plan_layers(plan)), local_ms)
    data = graphic.composition
    own, clips = _resolved(memo, "card", data, lambda: _card_clips(data))
    shapes = []
    for clip in clips:
        if not clip.start_ms <= local_ms < clip.start_ms + clip.duration_ms:
            continue
        inner_local = clip.in_ms + (local_ms - clip.start_ms) * clip.speed
        inner = clip.graphic
        if inner is None:
            found = [("picture", _rect(0.0, 0.0, *own), 0.0, False)]
        elif inner.kind in FLOW_KINDS:
            found = [(inner.kind, [], 0.0, True)]
        elif inner.kind in ("null", "adjustment"):
            continue
        elif inner.kind in COMPOUND_KINDS and depth < MAX_NESTING:
            nested, (nested_w, nested_h) = _shapes(inner, inner_local, depth + 1, memo)
            found = _fitted(nested, nested_w, nested_h, *own)
        else:
            found = [(inner.kind, _rect(float(inner.x), float(inner.y), float(inner.width), float(inner.height)),
                      0.0, False)]
        shapes += _moved(found, clip, local_ms - clip.start_ms + int(getattr(clip, "effect_offset_ms", 0) or 0),
                         *own)
    return shapes, own


def _card_clips(data) -> tuple[tuple[float, float], list]:
    """A card's own size and the clips it draws, read straight from its project data (no checked copy of the
    whole project: only what the drawn area needs). Each clip: start_ms, in_ms, duration_ms, speed,
    effect_offset_ms, its enabled Transform effects and its graphic (None for a picture)."""
    from types import SimpleNamespace
    from effects import Effect, Graphic, Keyframe
    plain = Graphic()
    tracks = {track["id"]: track for track in data["tracks"]}
    sources = {source["id"]: source for source in data["sources"]}
    clips = []
    for record in data["clips"]:
        track, source = tracks.get(record.get("track_id")), sources.get(record.get("source_id"))
        if (record.get("is_group") or not record.get("enabled", True) or track is None or source is None
                or track.get("kind") != "Video" or track.get("hidden")):
            continue
        drawn = source.get("graphic")
        if drawn is None and source.get("media_type") not in ("Video", "Image"):
            continue
        graphic = None if drawn is None else SimpleNamespace(**{
            name: drawn.get(name, getattr(plain, name))
            for name in ("kind", "x", "y", "width", "height", "composition", "overlay")})
        effects = [Effect(item.get("id", ""), "transform", True, dict(item.get("params") or {}),
                          {name: [Keyframe(**key) for key in keys]
                           for name, keys in (item.get("keyframes") or {}).items()})
                   for item in record.get("effects") or () if item.get("kind") == "transform"
                   and item.get("enabled", True)]
        clips.append(SimpleNamespace(start_ms=int(record["start_ms"]), in_ms=int(record.get("in_ms", 0)),
                                     duration_ms=int(record["duration_ms"]),
                                     speed=float(record.get("speed", 1.0) or 1.0),
                                     effect_offset_ms=int(record.get("effect_offset_ms", 0) or 0),
                                     effects=effects, graphic=graphic))
    return (float(data.get("width") or 1), float(data.get("height") or 1)), clips


def _fitted(shapes, own_w: float, own_h: float, width: float, height: float) -> list:
    """Shapes of a picture ``own_w`` x ``own_h`` fitted into ``width`` x ``height`` (kept whole, centred)."""
    if (own_w, own_h) == (width, height):
        return shapes
    scale = min(width / own_w, height / own_h)
    dx, dy = (width - own_w * scale) / 2, (height - own_h * scale) / 2
    return [(kind, [(dx + x * scale, dy + y * scale) for x, y in points], margin * scale, light)
            for kind, points, margin, light in shapes]


def _moved(shapes, clip, effect_ms: float, width: float, height: float) -> list:
    """The shapes moved by the clip's Transform effects at ``effect_ms`` (the effect clock); none when it is
    see-through then. The same mapping as the export: P = anchor + (x, y) + scale * turn(P - anchor)."""
    from effects import effect_value
    moves, opacity = [], 1.0
    for effect in getattr(clip, "effects", ()) or ():
        if not effect.enabled or effect.kind != "transform":
            continue

        def value(name, effect=effect):
            return float(effect_value(effect, name, effect_ms))
        opacity *= value("opacity")
        moves.append((value("anchor_x") * width, value("anchor_y") * height, value("x"), value("y"), value("scale"),
                      math.radians(value("rotation"))))
    if opacity <= SEEN_OPACITY:
        return []
    for ax, ay, x, y, scale, turn in moves:
        c, s = scale * math.cos(turn), scale * math.sin(turn)
        shapes = [(kind, [(ax + x + c * (px - ax) - s * (py - ay), ay + y + s * (px - ax) + c * (py - ay))
                          for px, py in points], margin * abs(scale), light)
                  for kind, points, margin, light in shapes]
    return shapes


def _boxes(points, margin: float, width: float, height: float) -> tuple:
    """Boxes covering a shape's outline (one box when it is upright; STRIPS strips when it is turned), widened by
    ``margin`` and cut to the frame. Rounded to 0.1 pixel."""
    if not points:
        return ()
    xs, ys = [x for x, _y in points], [y for _x, y in points]
    left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
    if right - left <= 0 or bottom - top <= 0:
        return ()
    area = abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]))) / 2
    if area >= 0.99 * (right - left) * (bottom - top):
        parts = [(left, top, right, bottom)]
    else:
        parts = []
        edges = [top + (bottom - top) * index / STRIPS for index in range(STRIPS + 1)]
        sides = list(zip(points, points[1:] + points[:1]))
        for low, high in zip(edges, edges[1:]):
            inside = _band_xs(points, sides, low, high)
            if inside:
                parts.append((min(inside), low, max(inside), high))
    result = []
    for x0, y0, x1, y1 in parts:
        x0, y0 = max(0.0, x0 - margin), max(0.0, y0 - margin)
        x1, y1 = min(width, x1 + margin), min(height, y1 + margin)
        if x1 > x0 and y1 > y0:
            result.append((round(x0, 1), round(y0, 1), round(x1 - x0, 1), round(y1 - y0, 1)))
    return tuple(result)


def _band_xs(points, sides, low: float, high: float) -> list:
    """The x values bounding a convex shape inside the band low <= y <= high: its corners in the band and where
    its sides cross the band's two edges (a transformed rectangle is always convex)."""
    xs = [x for x, y in points if low <= y <= high]
    for (x0, y0), (x1, y1) in sides:
        for edge in (low, high):
            if (y0 - edge) * (y1 - edge) < 0:
                xs.append(x0 + (x1 - x0) * (edge - y0) / (y1 - y0))
    return xs


# ----- motion overlay plans
def _overlay_shapes(plan, worked_out, local_ms: float) -> tuple[list, tuple[float, float]]:
    """The shapes of an overlay plan (``worked_out``: _plan_layers) at plan time ``local_ms`` (the clip's own
    clock), in the plan's pixels."""
    import overlay_renderer
    size, layers = worked_out
    shapes = []
    for layer in layers:
        skip = layer["skip_ms"]
        local = local_ms - layer["start_ms"] + skip
        window = layer.get("window")
        if not skip <= local < layer["duration_ms"] or (window is not None
                                                        and not window[0] <= local_ms < window[1]):
            continue
        moves = layer["transform"]
        if "opacity" in moves and overlay_renderer.sample(moves["opacity"], local) <= SEEN_OPACITY:
            continue
        if layer["light"]:
            shapes.append((layer["kind"], [], 0.0, True))
            continue
        if layer["box"] is None:
            for box in _rendered_layer(plan, layer):
                shapes.append((layer["kind"], _rect(*box), 0.0, False))
            continue
        bx, by, bw, bh = layer["box"]
        edge = layer["stroke"]
        ax, ay = layer["anchor"]
        x = overlay_renderer.sample(moves["x"], local) if "x" in moves else ax
        y = overlay_renderer.sample(moves["y"], local) if "y" in moves else ay
        scale = overlay_renderer.sample(moves["scale"], local) if "scale" in moves else 1.0
        turn = math.radians(overlay_renderer.sample(moves["rotation"], local)) if "rotation" in moves else 0.0
        c, s = scale * math.cos(turn), scale * math.sin(turn)
        corners = _rect(bx - edge, by - edge, bw + 2 * edge, bh + 2 * edge)
        shapes.append((layer["kind"], [(x + c * (px - ax) - s * (py - ay), y + s * (px - ax) + c * (py - ay))
                                       for px, py in corners], layer["glow"], False))
    return shapes, size


def _plan_layers(plan) -> tuple[tuple[float, float], list[dict]]:
    """An overlay plan's layers with their geometry: box in the layer's own units (None: not known from the plan),
    anchor, stroke and glow margins, and whether the layer only adds light."""
    import overlay_renderer
    checked = overlay_renderer.validate_plan(plan, check_files=False)
    layers = []
    for index, (original, layer) in enumerate(zip(plan.get("layers") or [], checked["layers"])):
        try:
            box = _layer_box(original, layer)
        except Exception:  # noqa: BLE001 - measured from a few drawn frames instead (rendered_boxes)
            box = None
        stroke = layer.get("stroke")
        glow = layer.get("glow")
        anchor = layer.get("anchor") or ([box[0] + box[2] / 2, box[1] + box[3] / 2] if box else [0.0, 0.0])
        layers.append({**layer, "index": index, "box": box, "anchor": anchor, "light": _light(layer),
                       "stroke": float(stroke["width"]) / 2 if stroke and layer["kind"] in ("shape", "text") else 0.0,
                       "glow": float(glow["radius"]) if glow and float(glow["strength"]) > 0 else 0.0})
    return (float(checked["width"]), float(checked["height"])), layers


def _light(layer: dict) -> bool:
    """A layer that only adds light: a screen-blended light picture, or a shape whose fill is more than half
    see-through everywhere (and no stroke)."""
    if layer.get("blend") == "screen":
        return True
    if layer["kind"] != "shape" or layer.get("stroke"):
        return False
    fill = layer.get("fill") or {}
    colours = [fill["color"]] if "color" in fill else [colour for _offset, colour in fill.get("stops", ())]
    return bool(colours) and max(colour[3] for colour in colours) < FAINT_ALPHA


_FILE_SIZES: dict = {}


def _layer_box(original: dict, layer: dict) -> list[float]:
    """A layer's box in its own units from the plan (the file's own size read when the plan gives none)."""
    import overlay_renderer
    kind = layer["kind"]
    if kind == "shape":
        return list(layer["box"])
    if kind == "text":
        return _text_box(layer)
    if original.get("size") is not None:
        return [0.0, 0.0, *layer["size"]]
    path = layer["file"]
    key = (kind, path)
    if key not in _FILE_SIZES:
        if kind == "lottie":
            info = overlay_renderer._lottie_info(Path(path), f"Layer {layer['id']!r}")
            size = [info["w"], info["h"]]
        elif kind == "svg":
            size = overlay_renderer.svg_size(Path(path).read_text(encoding="utf-8", errors="replace"))
        else:
            with open(path, "rb") as handle:
                head = handle.read(32)
            import motion_assets
            w, h = motion_assets.png_size(head)
            if not (w and h):
                from PySide6.QtGui import QImageReader
                found = QImageReader(path).size()
                w, h = found.width(), found.height()
            if not (w > 0 and h > 0):
                raise ValueError(f"The picture's size could not be read ({path}).")
            size = [float(w), float(h)]
        if len(_FILE_SIZES) > 256:
            _FILE_SIZES.clear()
        _FILE_SIZES[key] = size
    return [0.0, 0.0, *_FILE_SIZES[key]]


_TEXT_BOXES: dict = {}


def _text_box(layer: dict) -> list[float]:
    """A text layer's box: its outline shaped by Qt (overlay_renderer.shape_text) when this is Qt's own thread,
    else an estimate from its letters (0.55 of the font size each, lines of max_width, 1.25 line height)."""
    key = (layer["text"], layer["font"], layer["font_size"], layer["max_width"], layer["direction"], layer["align"],
           layer["line_spacing"])
    if key in _TEXT_BOXES:
        return _TEXT_BOXES[key]
    box = None
    if _on_qt_thread():
        import overlay_renderer
        try:
            box = list(overlay_renderer.shape_text(layer)["box"])
        except Exception:  # noqa: BLE001 - a font Qt cannot draw: the estimate
            box = None
    if box is None:
        size, wide = float(layer["font_size"]), float(layer["max_width"] or 0)
        longest = max((len(line) for line in layer["text"].splitlines()), default=1) * 0.55 * size
        lines = max(1, len(layer["text"].splitlines()))
        if wide and longest > wide:
            lines *= math.ceil(longest / wide)
            longest = wide
        box = [0.0, 0.0, longest, lines * 1.25 * size * float(layer["line_spacing"])]
    if len(_TEXT_BOXES) > 256:
        _TEXT_BOXES.clear()
    _TEXT_BOXES[key] = box
    return box


def _on_qt_thread() -> bool:
    try:
        from PySide6.QtCore import QThread
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        return False
    app = QGuiApplication.instance()
    return app is not None and QThread.currentThread() == app.thread()


def _rendered_layer(plan, layer: dict) -> list:
    """The visible box of one layer whose size the plan does not give (rendered_boxes of that layer alone, over a
    few frames of its time; kept with the layer); the whole canvas when it cannot be drawn either."""
    if layer.get("rendered") is None:
        alone = {key: plan[key] for key in ("width", "height", "fps", "duration_ms") if key in plan}
        alone["layers"] = [plan["layers"][layer["index"]]]
        first = layer["start_ms"]
        times = [first + layer["duration_ms"] * (index + 1) / (RENDER_FRAMES + 1) for index in range(RENDER_FRAMES)]
        try:
            boxes = rendered_boxes(alone, times) if _on_qt_thread() else []
        except Exception:  # noqa: BLE001 - not drawable here: the whole canvas, as before
            boxes = []
        found = [box for box in boxes if box[2] > 0 and box[3] > 0]
        layer["rendered"] = ([_envelope(found)] if found
                             else [(0.0, 0.0, float(plan["width"]), float(plan["height"]))])
    return layer["rendered"]


def rendered_boxes(plan, times_ms) -> list[tuple[float, float, float, float]]:
    """The box round the visible pixels (alpha > 0) of an overlay plan's frame at each of ``times_ms`` (plan
    time), drawn by overlay_renderer.render_frame; (0, 0, 0, 0) for an empty frame. Slow (a frame is drawn): the
    fallback for a layer whose size the plan does not give."""
    import numpy as np
    import overlay_renderer
    boxes = []
    for at in times_ms:
        alpha = overlay_renderer.render_frame(plan, at)[..., 3]
        rows, columns = np.flatnonzero(alpha.any(axis=1)), np.flatnonzero(alpha.any(axis=0))
        if not len(rows):
            boxes.append((0.0, 0.0, 0.0, 0.0))
            continue
        boxes.append((float(columns[0]), float(rows[0]), float(columns[-1] + 1 - columns[0]),
                      float(rows[-1] + 1 - rows[0])))
    return boxes


# ----------------------------------------------------------------------------- how big the letters really are
# His basics (point 7, 18 Nov 2026): card text that cannot be read on a phone (IMG_7232: small words on his chest).
# A declared font size says little - a card scales its words, wraps them and pops them in - so the letters are
# measured on the drawn frame: each text layer alone at the time it has settled (its entrance done), the height of
# its lines of ink. Off Qt's own thread a frame cannot be drawn: the font size times the layer's scale then, times
# LETTER_SHARE (a capital letter is about 0.7 of the font size).
LETTER_SHARE = 0.7
INK_ALPHA = 160          # A pixel more opaque than this (of 255) is ink (a soft glow round the letters is not).


def _settled_ms(layer: dict) -> float:
    """The layer's own time when its entrance is done: the first "hold" of its scale or opacity, else its middle."""
    for name in ("scale", "opacity"):
        keys = (layer.get("transform") or {}).get(name)
        if isinstance(keys, list):
            held = [float(key["t"]) for key in keys if isinstance(key, dict) and key.get("ease") == "hold"]
            if held:
                return min(held[0], float(layer["duration_ms"]) - 1)
    return float(layer["duration_ms"]) / 2


def _scale_at(layer: dict, local_ms: float) -> float:
    import overlay_renderer
    value = (layer.get("transform") or {}).get("scale", 1.0)
    if isinstance(value, list):
        try:
            return float(overlay_renderer.sample(value, local_ms))
        except Exception:  # noqa: BLE001 - an unusual key list: its own size
            return 1.0
    return float(value) if isinstance(value, (int, float)) else 1.0


def ink_lines(alpha) -> list[int]:
    """The heights (pixels) of the lines of ink in an alpha picture: runs of rows with ink, 2 px or taller."""
    import numpy as np
    rows = np.asarray(alpha) > INK_ALPHA
    filled = rows.any(axis=1) if rows.ndim == 2 else rows
    heights, run = [], 0
    for value in list(filled) + [False]:
        if value:
            run += 1
        else:
            if run >= 2:
                heights.append(run)
            run = 0
    return heights


def text_heights(plan) -> list[dict]:
    """[{"text", "start_ms", "letters", "drawn"}] for each text layer of an overlay plan: "letters" the height of its
    letters (plan pixels) when it has settled - its lines of ink on the drawn frame ("drawn" True), else the font
    size times its scale times LETTER_SHARE. Measured once per plan (copies of it share the result)."""
    return [dict(item) for item in _remembered(f"letters-{_on_qt_thread()}", plan, lambda: _text_heights(plan))]


def _text_heights(plan) -> list[dict]:
    (_width, _height), layers = _plan_layers(plan)
    found = []
    for layer in layers:
        if layer["kind"] != "text" or not str(layer.get("text") or "").strip():
            continue
        if str(plan["layers"][layer["index"]].get("id", "")).endswith("-shade"):
            continue  # The soft shade under light words (motion_overlay.legible) is not words of its own.
        local = _settled_ms(layer)
        estimate = float(layer["font_size"]) * _scale_at(layer, local) * LETTER_SHARE
        letters, drawn = estimate, False
        if _on_qt_thread():
            import statistics
            import overlay_renderer
            alone = {key: plan[key] for key in ("width", "height", "fps", "duration_ms") if key in plan}
            alone["layers"] = [plan["layers"][layer["index"]]]
            try:
                lines = ink_lines(overlay_renderer.render_frame(alone, layer["start_ms"] + local)[..., 3])
            except Exception:  # noqa: BLE001 - not drawable here: the estimate
                lines = []
            if lines:
                letters, drawn = float(statistics.median(lines)), True
        found.append({"text": str(layer["text"]), "start_ms": int(layer["start_ms"]), "letters": round(letters, 1),
                      "drawn": drawn})
    return found


# ----------------------------------------------------------------------------- the video type and the limits
def video_type(project, ctx=None) -> str:
    """talk / life / short / mg: ctx["video_type"] when set, the goal (ctx["goal"]: clean_talk, daily_short...), a
    goal making a Short (ctx["derived"]), else from the video before the plan (ctx["before"], so a plan cannot
    change its own limits): vertical -> short; words over 30 % of the runtime -> talk; 4+ graphics a minute -> mg;
    else life."""
    ctx = ctx or {}
    chosen = str(ctx.get("video_type") or "")
    if chosen in TYPES:
        return chosen
    # A vertical video of 3 minutes or less is a Short whatever the goal says (natural edit 4 of IMG_7188, 17 Nov
    # 2026: a 51 s vertical talk was judged against a long talk's shots and told to cut less).
    base = ctx.get("before") or project
    if base.height > base.width and 0 < int(getattr(base, "duration_ms", 0) or 0) <= SHORT_MAX_MS:
        return "short"
    goal = GOAL_TYPES.get(str(ctx.get("goal") or ""))
    if goal:
        return goal
    if ctx.get("derived") or project.height > project.width:
        return "short"
    base = ctx.get("before") or project
    if base.height > base.width:
        return "short"
    return facts(base).kind()


def limit(rule, name: str, vtype: str, default=0):
    """A craft rule's number for one video type (``name_type``), or its plain ``name``, or ``default``."""
    action = rule.action
    value = action.get(f"{name}_{vtype}", action.get(name, default))
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _style_shot_ms(ctx) -> int | None:
    """The typical shot a learned style asks for (ctx["style_dna"]: a Style DNA with "pace"), or None."""
    dna = (ctx or {}).get("style_dna")
    if not isinstance(dna, dict) or "pace" not in dna:
        return None
    try:
        from style_dna import target_shot_ms
        return int(target_shot_ms(int(dna["pace"])))
    except (TypeError, ValueError):
        return None


def advisory(rule, check: str, vtype: str) -> bool:
    return check in ADVISORY or vtype in (rule.action.get("advisory") or ())


def _gate(rule, check: str, vtype: str, ctx) -> bool:
    """Whether a check reports now: advisory ones only in the review (ctx["craft_review"])."""
    return not advisory(rule, check, vtype) or bool((ctx or {}).get("craft_review"))


def _clock(ms) -> str:
    seconds = max(0, int(ms)) / 1000
    return f"{int(seconds // 60):02d}:{seconds % 60:05.2f}"


def _s(ms: float) -> str:
    return f"{ms / 1000:.1f} s"


def _finding(rule, key, text, at, *, end=0, measured=None, target="", fix=(), vtype="talk", check=""):
    from rules_engine import Finding
    severity = "advisory" if advisory(rule, check or rule.action.get("check", ""), vtype) else "soft"
    return Finding(rule.id, key, text, int(at), rule.kind, int(end), measured=measured, target=target,
                   fix=tuple(fix), severity=severity)


# ----------------------------------------------------------------------------- the measures
def _pace(project, rule, ctx):
    vtype = video_type(project, ctx)
    known = facts(project)
    tight = int(limit(rule, "tight_ms", vtype, 3000)) if vtype == "talk" else 0
    shots = known.shots(tight)
    lengths = [b - a for a, b in shots]
    return vtype, shots, lengths


def measure(project, ctx=None) -> dict:
    """The craft measures of a project (milliseconds, counts, shares) - the scorecard's and CraftLog's values:
    {"type", "shots", "median_ms", "longest_ms" (unchanged picture), "dead_air_ms" (longest), "items", "area",
    "words", "fonts", "colours", "speech_ms" (first speech or text), "change_ms" (first visual change), "silent"}."""
    ctx = ctx or {}
    with facts_scope():
        known = facts(project)
        vtype = video_type(project, ctx)
        shots = known.shots(3000 if vtype == "talk" else 0)
        lengths = [b - a for a, b in shots]
        overlay = _overlay_segments(known)
        text = _text_segments(known)
        start = _first_words_or_text(known)
        changes = known.changes()
        fonts = _font_groups(known)
        return {"type": vtype, "shots": len(lengths), "median_ms": int(statistics.median(lengths)) if lengths else 0,
                "longest_ms": _longest_static(known)[0], "dead_air_ms": max((b - a for a, b in _gaps(known, 0, 0)),
                                                                            default=0),
                "items": max((count for _a, _b, count, _area, _items in overlay), default=0),
                "area": round(max((area for _a, _b, _c, area, _items in overlay), default=0.0), 3),
                "words": max((words for _a, _b, words, _items in text), default=0),
                "fonts": max((len(counter) for counter in fonts.values()), default=0),
                "colours": len(_colours(known, ctx)),
                "speech_ms": -1 if start is None else int(start), "change_ms": int(changes[0]) if changes else -1,
                "silent": not known.audible}


def _longest_static(known: Facts) -> tuple[int, int, int]:
    """(unchanged ms, start, end) of the longest stretch without a visual change, recitation time taken out."""
    edges = [0] + known.changes() + [known.duration]
    protected = known.protected()
    best = (0, 0, 0)
    for a, b in zip(edges, edges[1:]):
        if b - a <= best[0]:
            continue
        span = (b - a) - _overlap(a, b, protected)
        if span > best[0]:
            best = (span, a, b)
    return best


def _gaps(known: Facts, after_verse_ms: int, least_ms: int) -> list[tuple[int, int]]:
    """Silences inside the edit (between the first and last sound) longer than ``least_ms``; recitation and the
    pause right after a verse (it starts within ``after_verse_ms`` of a protected range's end) are left out."""
    sound = known.sound()
    if not sound:
        return []
    protected = known.protected()
    result = []
    for (_a, start), (end, _b) in zip(sound, sound[1:]):
        if end - start <= least_ms or _overlap(start, end, protected):
            continue
        if any(0 <= start - p_end <= after_verse_ms for _p, p_end in protected):
            continue
        result.append((start, end))
    return result


def _union_area(boxes) -> float:
    """The area the boxes cover together (coordinate compression; a handful of boxes at a time)."""
    boxes = [box for box in boxes if box[2] > 0 and box[3] > 0]
    if not boxes:
        return 0.0
    if len(boxes) == 1:
        return boxes[0][2] * boxes[0][3]
    if len(boxes) > GRID_BOXES:
        return _grid_area(boxes)
    xs = sorted({value for x, _y, w, _h in boxes for value in (x, x + w)})
    total = 0.0
    for left, right in zip(xs, xs[1:]):
        spans = _merge_float((y, y + h) for x, y, w, h in boxes if x <= left and x + w >= right)
        total += (right - left) * sum(b - a for a, b in spans)
    return total


GRID_BOXES = 12   # More boxes than this (a turned layer's strips): their union is counted on a GRID_PX grid.
GRID_PX = 2


def _grid_area(boxes) -> float:
    """The area many boxes cover together, counted in GRID_PX cells (each box rounded out to whole cells)."""
    import numpy as np
    right = max(x + w for x, _y, w, _h in boxes)
    bottom = max(y + h for _x, y, _w, h in boxes)
    left, top = min(x for x, _y, _w, _h in boxes), min(y for _x, y, _w, _h in boxes)
    cells = np.zeros((math.ceil((bottom - top) / GRID_PX) + 1, math.ceil((right - left) / GRID_PX) + 1), bool)
    for x, y, w, h in boxes:
        cells[int((y - top) // GRID_PX):math.ceil((y + h - top) / GRID_PX),
              int((x - left) // GRID_PX):math.ceil((x + w - left) / GRID_PX)] = True
    return float(np.count_nonzero(cells)) * GRID_PX * GRID_PX


def _merge_float(spans):
    merged: list[list[float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _holds(outer, inner) -> bool:
    """A shape behind a text on purpose (a panel holding a title): it holds nearly all of the text's box."""
    x = min(outer[0] + outer[2], inner[0] + inner[2]) - max(outer[0], inner[0])
    y = min(outer[1] + outer[3], inner[1] + inner[3]) - max(outer[1], inner[1])
    return inner[2] * inner[3] > 0 and x > 0 and y > 0 and x * y >= 0.9 * inner[2] * inner[3]


def _overlay_segments(known: Facts) -> list[tuple[int, int, int, float, list]]:
    """(start, end, graphics counted, covered share, items) while graphics (not captions, not Quran cards) show;
    a panel behind a title counts with it. The covered share is what the graphics draw (a motion overlay or a card:
    its layers, not its frame-sized clip), the most at any moment of the stretch."""
    frame = known.width * known.height
    cache: dict = {}
    result = []
    for a, b, items in known.segments(lambda item: item.role not in ("caption", "quran")):
        ids = frozenset(id(item) for item in items)
        covering = [item for item in items if not item.flow]
        moving = [item for item in covering if item.drawing is not None and len(item.drawing.frames) > 1]
        key = (ids, a, b) if moving else ids
        if key not in cache:
            texts = [item for item in items if item.kind == "text"]
            count = sum(1 for item in items if not (item.kind != "text" and not item.flow
                                                   and any(_holds(item.box, text.box) for text in texts)))
            if len(covering) == 1 and moving:
                area = covering[0].drawing.most_area(a, b) / frame
            else:
                times = sorted({a} | {at for item in moving for at in item.drawing.times if a < at < b})
                area = max(_union_area([box for item in covering for box in item.boxes_at(at)])
                           for at in times) / frame
            cache[key] = (count, area)
        count, area = cache[key]
        result.append((a, b, count, area, items))
    return result


def _text_segments(known: Facts) -> list[tuple[int, int, int, list]]:
    return [(a, b, sum(item.words for item in items), items)
            for a, b, items in known.segments(lambda item: item.kind == "text" and item.role != "quran")]


def _first_words_or_text(known: Facts):
    """When the viewer first hears a word or reads a text over the picture (a title over black before the first
    picture is no hook: the first frame shows the subject, playbook H1). A video of graphics only counts its text."""
    speech = known.speech()
    pictures = _merge((clip.start_ms, clip.start_ms + clip.duration_ms) for clip, _source, _track in known.pictures)
    seen = []
    for item in known.items:
        if item.kind != "text" or item.role == "quran":
            continue
        if not pictures:
            seen.append(item.start)
            continue
        for start, end in pictures:
            if start < item.end and end > item.start:
                seen.append(max(item.start, start))
                break
    candidates = ([speech[0][0]] if speech else []) + ([min(seen)] if seen else [])
    return min(candidates) if candidates else None


def _font_groups(known: Facts) -> dict[str, Counter]:
    groups: dict[str, Counter] = {}
    for item in known.items:
        if item.kind == "text" and item.role != "quran" and item.graphic.text.strip():
            groups.setdefault(item.script, Counter())[item.graphic.font_family] += 1
    return groups


def kit_colours(kit) -> set[str]:
    """Every #rrggbb colour named anywhere in a Brand Kit (its palette and styles)."""
    if not kit:
        return set()
    return {match.casefold() for match in _HEX.findall(json.dumps(kit, ensure_ascii=False, default=str))}


def _colours(known: Facts, ctx) -> set[str]:
    kit = kit_colours((ctx or {}).get("brand_kit"))
    return {str(item.graphic.color).casefold() for item in known.items
            if item.kind == "text" and item.role != "quran" and item.graphic.text.strip()} - kit


def _stretches(segments, over) -> list[tuple[int, int, list]]:
    """Consecutive segments where ``over(segment)`` holds, joined: (start, end, the segments)."""
    result: list[list] = []
    for segment in segments:
        if not over(segment):
            continue
        if result and result[-1][1] == segment[0]:
            result[-1][1] = segment[1]
            result[-1][2].append(segment)
        else:
            result.append([segment[0], segment[1], [segment]])
    return [(a, b, parts) for a, b, parts in result if b - a >= MIN_STRETCH_MS]


# ----------------------------------------------------------------------------- the checks
def check_pace(project, rule, ctx):
    vtype, shots, lengths = _pace(project, rule, ctx)
    known = facts(project)
    if (not _gate(rule, "pace_norm", vtype, ctx) or len(lengths) < int(limit(rule, "min_shots", vtype, 4))
            or known.duration < limit(rule, "min_duration_ms", vtype, 20000)):
        return
    style = _style_shot_ms(ctx)
    low, high = ((0.6 * style, 1.6 * style) if style else
                 (limit(rule, "min_ms", vtype, 0), limit(rule, "max_ms", vtype, 0)))
    median = statistics.median(lengths)
    target = f"{_s(low)}-{_s(high)}" + (" (your learned style)" if style else "")
    if low and median < low:
        yield _finding(rule, "pace:fast", f"The shots are too short for {TYPE_WORDS[vtype]}: the typical shot is "
                       f"{_s(median)} (aim for {target}). Fix: fewer cuts - keep shots longer, take away a punch-in "
                       "or join pieces of one shot.", 0, end=known.duration, measured=round(median), target=target,
                       vtype=vtype)
    elif high and median > high:
        longest = max(shots, key=lambda span: span[1] - span[0])
        yield _finding(rule, "pace:slow", f"The shots are too long for {TYPE_WORDS[vtype]}: the typical shot is "
                       f"{_s(median)} (aim for {target}). Fix: add a cut, a punch-in or a B-roll picture, first in "
                       f"the longest shot ({_clock(longest[0])}-{_clock(longest[1])}).", longest[0], end=longest[1],
                       measured=round(median), target=target, vtype=vtype)


def check_long_static(project, rule, ctx):
    vtype = video_type(project, ctx)
    most = limit(rule, "max_ms", vtype, 0)
    if not most or not _gate(rule, "long_static", vtype, ctx):
        return
    known = facts(project)
    if not known.pictures:
        return
    span, start, end = _longest_static(known)
    if span > most:
        yield _finding(rule, "static", f"The picture does not change for {_s(span)} ({_clock(start)}-{_clock(end)}); "
                       f"{TYPE_WORDS[vtype]} changes at least every {_s(most)}. Fix: a punch-in, a B-roll picture or "
                       "a cut in this stretch.", start, end=end, measured=span, target=f"at most {_s(most)}",
                       vtype=vtype)


def check_rhythm(project, rule, ctx):
    vtype, shots, lengths = _pace(project, rule, ctx)
    if not _gate(rule, "rhythm_spread", vtype, ctx):
        return
    window = int(limit(rule, "window_ms", vtype, 60000))
    least = int(limit(rule, "min_shots", vtype, 4))
    low, high = limit(rule, "min_spread", vtype, 0), limit(rule, "max_spread", vtype, 0)
    worst = None
    starts = [a for a, _b in shots]
    step = max(1000, window // 2)
    at = 0
    end_of = facts(project).duration
    while at < max(1, end_of - window // 2):
        first, last = bisect_left(starts, at), bisect_left(starts, at + window)
        chosen = [math.log(max(1, b - a) / 1000.0) for a, b in shots[first:last]]
        if len(chosen) >= least:
            spread = statistics.pstdev(chosen)
            miss = (low - spread) if spread < low else (spread - high) if high and spread > high else 0
            if miss > 0 and (worst is None or miss > worst[0]):
                worst = (miss, spread, at)
        at += step
    if worst is not None:
        _miss, spread, at = worst
        kind = "too even (a metronome)" if spread < low else "very uneven (jumpy)"
        yield _finding(rule, "rhythm", f"The shot lengths are {kind} from {_clock(at)}: spread {spread:.2f} (aim for "
                       f"{low:g}-{high:g}). Fix: vary the shots around the typical length.", at,
                       end=min(end_of, at + window), measured=round(spread, 3), target=f"{low:g}-{high:g}",
                       vtype=vtype)


def check_dead_air(project, rule, ctx):
    vtype = video_type(project, ctx)
    most = limit(rule, "max_ms", vtype, 0)
    known = facts(project)
    if not most or not _gate(rule, "dead_air", vtype, ctx) or not known.has_words():
        return
    keep = int(limit(rule, "keep_ms", vtype, 150))
    for start, end in _gaps(known, int(limit(rule, "after_verse_ms", vtype, 3000)), int(most)):
        fix = ({"cmd": "timeline.extract", "args": {"start_ms": start + keep, "end_ms": end - keep},
                "reason": "Close the silence, keeping a short breath on each side."},)
        yield _finding(rule, f"air:{start}", f"Dead air at {_clock(start)}: {_s(end - start)} with no words and no "
                       f"other sound (at most {_s(most)} in {TYPE_WORDS[vtype]}). Fix: shorten the pause "
                       "(timeline.extract) or let sound run under it.", start, end=end, measured=end - start,
                       target=f"at most {_s(most)}", fix=fix, vtype=vtype)


def check_overlay_load(project, rule, ctx):
    vtype = video_type(project, ctx)
    if not _gate(rule, "overlay_load", vtype, ctx):
        return
    most, area_most = limit(rule, "max_items", vtype, 0), limit(rule, "max_area", vtype, 1.0)
    known = facts(project)
    segments = _overlay_segments(known)
    over = (lambda segment: (most and segment[2] > most) or (area_most < 1.0 and segment[3] > area_most + 1e-6))
    for start, end, parts in _stretches(segments, over):
        count = max(part[2] for part in parts)
        area = max(part[3] for part in parts)
        items = {id(item): item for part in parts for item in part[4]}.values()
        # The fix ends the graphic that came last before the pile-up (a text before a shape) where it starts.
        earlier = [item for item in items if start - item.start >= 500 and not item.flow]
        latest = max(earlier, key=lambda item: (item.start, item.kind == "text"), default=None)
        fix = ()
        if latest is not None:
            clip = latest.clip
            fix = ({"cmd": "clip.trim", "args": {"clip_id": clip.id, "in_ms": clip.in_ms,
                                                 "out_ms": clip.in_ms + (start - clip.start_ms)},
                    "reason": "End the later graphic before the others pile up."},)
        yield _finding(rule, f"overlay:{start}", f"{count} graphics cover {area:.0%} of the picture at once at "
                       f"{_clock(start)}-{_clock(end)} (at most {most:g}" + (f" and {area_most:.0%}" if area_most < 1
                                                                            else "")
                       + f" in {TYPE_WORDS[vtype]}). Fix: shorten or move one of them (clip.trim / clip.move).",
                       start, end=end, measured=count, target=f"at most {most:g} items"
                       + (f", {area_most:.0%} of the picture" if area_most < 1 else ""), fix=fix, vtype=vtype)


def check_text_density(project, rule, ctx):
    vtype = video_type(project, ctx)
    most = limit(rule, "max_words", vtype, 0)
    if not most or not _gate(rule, "text_density", vtype, ctx):
        return
    for start, end, parts in _stretches(_text_segments(facts(project)), lambda segment: segment[2] > most):
        words = max(part[2] for part in parts)
        yield _finding(rule, f"words:{start}", f"{words} words are on screen at once at {_clock(start)}-{_clock(end)} "
                       f"(at most {most:g} in {TYPE_WORDS[vtype]}). Fix: split the caption (captions.split) or "
                       "shorten the title.", start, end=end, measured=words, target=f"at most {most:g} words",
                       vtype=vtype)


def check_fonts(project, rule, ctx):
    vtype = video_type(project, ctx)
    most = int(limit(rule, "max_fonts", vtype, 0))
    if not most or not _gate(rule, "fonts", vtype, ctx):
        return
    known = facts(project)
    for script, counter in sorted(_font_groups(known).items()):
        if len(counter) <= most:
            continue
        kept = [name for name, _count in counter.most_common(most)]
        fix = []
        for item in known.items:
            if (item.kind == "text" and item.role != "quran" and item.script == script
                    and item.graphic.text.strip() and item.graphic.font_family not in kept):
                data = asdict(item.graphic)
                data["font_family"] = kept[0]
                fix.append({"cmd": "graphic.update", "args": {"clip_id": item.clip.id, "graphic": data},
                            "reason": f"The same font as the rest ({kept[0]})."})
        words = "Urdu / Arabic" if script == "arabic" else "Latin"
        yield _finding(rule, f"fonts:{script}", f"The {words} text uses {len(counter)} fonts "
                       f"({', '.join(sorted(counter))}); at most {most} in {TYPE_WORDS[vtype]}. Fix: give the odd "
                       f"text the main font ({kept[0]}).", _first_at(known, fix) if fix else 0, measured=len(counter),
                       target=f"at most {most} fonts", fix=fix, vtype=vtype)


def _first_at(known: Facts, fix) -> int:
    ids = {step["args"]["clip_id"] for step in fix}
    return min((item.start for item in known.items if item.clip.id in ids), default=0)


def check_text_styles(project, rule, ctx):
    vtype = video_type(project, ctx)
    if not _gate(rule, "text_styles", vtype, ctx):
        return
    known = facts(project)
    most = int(limit(rule, "max_colours", vtype, 0))
    colours = _colours(known, ctx)
    if most and len(colours) > most:
        yield _finding(rule, "colours", f"The text uses {len(colours)} colours besides the Brand Kit's "
                       f"({', '.join(sorted(colours))}); at most {most} in {TYPE_WORDS[vtype]}. Fix: one text colour "
                       "and one accent.", 0, measured=len(colours), target=f"at most {most} colours", vtype=vtype)
    styles_most = int(limit(rule, "max_caption_styles", vtype, 1))
    groups: dict[str, set] = {}
    for item in known.items:
        if item.role == "caption" and item.kind == "text" and item.graphic.text.strip():
            graphic = item.graphic
            groups.setdefault(item.script, set()).add((graphic.font_family, round(float(graphic.font_size)),
                                                       str(graphic.color).casefold(),
                                                       str(graphic.background).casefold(),
                                                       round(float(graphic.stroke_width), 1)))
    for script, styles in sorted(groups.items()):
        if styles_most and len(styles) > styles_most:
            words = "Urdu / Arabic" if script == "arabic" else "Latin"
            yield _finding(rule, f"caption_styles:{script}", f"The {words} captions have {len(styles)} different "
                           f"looks (font, size, colour, box); one style reads best. Fix: give them one style "
                           "(captions.restyle).", 0, measured=len(styles),
                           target=f"at most {styles_most} caption style", vtype=vtype)


def _entrance(item) -> str:
    """How a graphic comes in: fade / slide / scale / spin / draw / typewriter / none."""
    graphic, clip = item.graphic, item.clip
    if graphic.kind == "text" and float(getattr(graphic, "reveal_cps", 0) or 0) > 0:
        return "typewriter"
    for effect in clip.effects:
        if not effect.enabled:
            continue
        if effect.kind == "draw_on":
            return "draw"
        if effect.kind == "fade" and float(effect.params.get("in_ms", 0) or 0) > 0:
            return "fade"
        if effect.kind == "transform":
            begin = int(clip.effect_offset_ms) + 100
            for parameter, name in (("x", "slide"), ("y", "slide"), ("scale", "scale"), ("rotation", "spin"),
                                    ("opacity", "fade")):
                keys = effect.keyframes.get(parameter) or []
                if len(keys) >= 2 and min(int(key.time_ms) for key in keys) <= begin:
                    return name
    return "none"


def _transition_kind(clip) -> str | None:
    for effect in clip.effects:
        if not effect.enabled:
            continue
        if effect.kind == "xfade":
            return str(effect.params.get("transition", "fade"))
        if effect.kind == "mask" and len(effect.keyframes.get("w") or []) >= 2:
            return "wipe"
        if effect.kind == "transform":
            begin = int(clip.effect_offset_ms) + 100
            for parameter, name in (("opacity", "dissolve"), ("x", "slide")):
                keys = effect.keyframes.get(parameter) or []
                if len(keys) >= 2 and min(int(key.time_ms) for key in keys) <= begin:
                    return name
    return None


def check_motion(project, rule, ctx):
    vtype = video_type(project, ctx)
    if not _gate(rule, "motion_consistency", vtype, ctx):
        return
    known = facts(project)
    transitions = Counter(kind for clip, _source, _track in known.pictures if clip.start_ms > 0
                          for kind in [_transition_kind(clip)] if kind)
    moves = Counter(move for item in known.items if item.role not in ("caption", "quran")
                    for move in [_entrance(item)] if move != "none")
    easings = Counter(key.interpolation for item in known.items if item.role not in ("caption", "quran")
                      for effect in item.clip.effects if effect.enabled for keys in effect.keyframes.values()
                      for key in keys if key.interpolation not in ("linear", "hold"))
    for key, counter, name, word in (("transitions", transitions, "max_transitions", "transition kinds"),
                                     ("moves", moves, "max_moves", "title entrances"),
                                     ("easings", easings, "max_easings", "easing families")):
        most = int(limit(rule, name, vtype, 0))
        if most and len(counter) > most:
            yield _finding(rule, f"motion:{key}", f"The edit mixes {len(counter)} {word} "
                           f"({', '.join(sorted(counter))}); at most {most} in {TYPE_WORDS[vtype]}. Fix: one motion "
                           "style (keyframe.motion_personality).", 0, measured=len(counter),
                           target=f"at most {most}", vtype=vtype)
    heights = [(item.box[1] + item.box[3]) / known.height for item in known.items if item.role == "lower_third"]
    spread_most = limit(rule, "max_y_spread", vtype, 0.02)
    if len(heights) >= 2 and max(heights) - min(heights) > spread_most + 1e-9:
        spread = max(heights) - min(heights)
        yield _finding(rule, "motion:lower_thirds", f"The lower thirds sit at different heights ({spread:.0%} apart; "
                       f"at most {spread_most:.0%}). Fix: put them all at one height.", 0, measured=round(spread, 3),
                       target=f"at most {spread_most:.0%}", vtype=vtype)


def check_hook(project, rule, ctx):
    vtype = video_type(project, ctx)
    known = facts(project)
    if not _gate(rule, "hook", vtype, ctx) or known.duration < limit(rule, "min_duration_ms", vtype, 5000):
        return
    speech_most = limit(rule, "max_speech_ms", vtype, 0)
    if speech_most:
        start = _first_words_or_text(known)
        if start is None or start > speech_most:
            said = "Nothing is said or written" if start is None else f"The first word or text comes at {_s(start)}"
            yield _finding(rule, "hook:speech", f"{said}; {TYPE_WORDS[vtype]} starts speaking or shows its hook text "
                           f"by {_s(speech_most)}. Fix: start on the strongest line, or put the hook text at 0 s "
                           "(graphic.add).", 0, end=int(start or 0), measured=-1 if start is None else int(start),
                           target=f"by {_s(speech_most)}", vtype=vtype)
    change_most = limit(rule, "max_change_ms", vtype, 0)
    if change_most:
        changes = known.changes()
        first = changes[0] if changes else None
        if first is None or first > change_most:
            when = "never changes" if first is None else f"first changes at {_s(first)}"
            yield _finding(rule, "hook:change", f"The picture {when}; in {TYPE_WORDS[vtype]} something changes by "
                           f"{_s(change_most)}. Fix: open on a cut, a slow push-in or the title.", 0,
                           end=int(first or known.duration), measured=-1 if first is None else int(first),
                           target=f"by {_s(change_most)}", vtype=vtype)


def _opening_fades(known: Facts) -> list[tuple]:
    """(clip, effect, fixable) of the pictures at 0 s that fade in from black."""
    found = []
    for clip, _source, _track in known.pictures:
        if clip.start_ms != 0:
            continue
        for effect in clip.effects:
            if not effect.enabled:
                continue
            if effect.kind == "fade" and float(effect.params.get("in_ms", 0) or 0) > 0:
                found.append((clip, effect, True))
            elif effect.kind == "transform":
                keys = sorted(effect.keyframes.get("opacity") or [], key=lambda key: key.time_ms)
                if len(keys) >= 2 and keys[0].time_ms <= int(clip.effect_offset_ms) + 40 and float(keys[0].value) < 0.5:
                    found.append((clip, effect, False))
    return found


def check_opening_fade(project, rule, ctx):
    vtype = video_type(project, ctx)
    if not _gate(rule, "opening_fade", vtype, ctx):
        return
    for clip, effect, fixable in _opening_fades(facts(project)):
        fix = ({"cmd": "effect.update", "args": {"clip_id": clip.id, "effect_id": effect.id, "params": {"in_ms": 0}},
                "reason": "Open on the picture, not on black."},) if fixable else ()
        yield _finding(rule, f"fade:{clip.id}", "The video opens with a fade from black; the first frame should show "
                       "the subject. Fix: take the fade-in away.", 0, measured=1, target="no fade from black",
                       fix=fix, vtype=vtype)


def check_silent(project, rule, ctx):
    vtype = video_type(project, ctx)
    known = facts(project)
    if (not _gate(rule, "silent_final", vtype, ctx) or known.audible or not known.pictures
            or known.duration < limit(rule, "min_duration_ms", vtype, 3000)):
        return
    yield _finding(rule, "silent", "The finished video has no sound at all. Fix: keep the natural sound, or add a "
                   "nasheed for an Islamic video (audio.background_nasheed).", 0, end=known.duration, measured=0,
                   target="some sound", vtype=vtype)


def cached_measures(store):
    """A frame-measure finder for ctx["frame_measures"] that reads only what the vision cache already holds
    (vision.VisionStore's thumbnail measures): finder(source, start_ms, end_ms) -> [{"sharpness", "luma",
    "clipped", "motion"}] of the cached frames in that source range. Nothing is decoded (tier T1)."""
    known: dict = {}

    def find(source, start_ms, end_ms):
        path = str(getattr(source, "path", "") or "")
        if path not in known:
            try:
                from vision import content_key
                record = store._read("thumbs", content_key(path)).get("measures", {})
                known[path] = sorted((int(at), value) for at, value in record.items() if isinstance(value, dict))
            except Exception:  # noqa: BLE001 - a file the cache does not know has no measures
                known[path] = []
        rows = known[path]
        times = [at for at, _value in rows]
        return [value for _at, value in rows[bisect_left(times, int(start_ms)):bisect_left(times, int(end_ms))]]
    return find


def check_weak_shot(project, rule, ctx):
    vtype = video_type(project, ctx)
    if not _gate(rule, "weak_shot", vtype, ctx):
        return
    finder = (ctx or {}).get("frame_measures")
    if finder is None:
        notes = (ctx or {}).get("notes")
        text = f"'{rule.name}' was not checked: no frame measures were given (the vision cache is not open here)."
        if isinstance(notes, list) and text not in notes:
            notes.append(text)
        return
    known = facts(project)
    protected = known.protected()
    shortest = limit(rule, "min_ms", vtype, 1000)
    for clip, source, _track in known.pictures:
        if source.media_type != "Video" or clip.duration_ms < shortest:
            continue
        end = clip.start_ms + clip.duration_ms
        if _overlap(clip.start_ms, end, protected):
            continue
        rows = finder(source, clip.in_ms, clip.out_ms)
        if not rows:
            continue
        sharp = statistics.median(float(row.get("sharpness", 0.0)) for row in rows)
        motion = statistics.median(float(row.get("motion", 0.0)) for row in rows)
        luma = statistics.median(float(row.get("luma", 0.0)) for row in rows)
        why = ("blurred" if sharp < limit(rule, "min_sharpness", vtype, BLURRED_SHARPNESS) else
               "shaking (motion blur)" if motion > limit(rule, "max_motion", vtype, 16.0) else
               "black" if luma < limit(rule, "min_luma", vtype, 16.0) else "")
        if why:
            fix = ({"cmd": "timeline.extract", "args": {"start_ms": clip.start_ms, "end_ms": end},
                    "reason": f"Take out the {why} shot."},)
            yield _finding(rule, f"weak:{clip.id}", f"The shot at {_clock(clip.start_ms)}-{_clock(end)} is {why} "
                           f"(sharpness {sharp:.0f}, motion {motion:.1f}, brightness {luma:.0f}). Fix: take it out "
                           "or use a better take.", clip.start_ms, end=end, measured=round(sharp, 1),
                           target=f"sharpness at least {limit(rule, 'min_sharpness', vtype, BLURRED_SHARPNESS):g}",
                           fix=fix, vtype=vtype)


def _layout(item, known: Facts) -> tuple:
    template = (item.graphic.template or {}).get("id", "") if isinstance(item.graphic.template, dict) else ""
    x, y, w, h = item.box
    return (item.kind, template, round(10 * x / known.width), round(10 * y / known.height),
            round(10 * w / known.width), round(10 * h / known.height))


def layout_signature(item, known: Facts) -> tuple:
    """What a graphic's layout is: (kind, template id, the kinds of its layers, x, y, w, h of what it draws in
    the middle of its time as shares of the frame). A card or an overlay is judged by its real layers."""
    template = (item.graphic.template or {}).get("id", "") if isinstance(item.graphic.template, dict) else ""
    x, y, w, h = item.box
    return (item.kind, template, tuple(sorted(item.kinds)), x / known.width, y / known.height, w / known.width,
            h / known.height)


def _same_layout(first, second, known: Facts) -> bool:
    """Plain graphics: the same kind, template, place and size in tenths of the frame (as before). A card or an
    overlay: the same kind, template and kinds of layers, and drawn boxes that overlap at least
    SAME_LAYOUT_OVERLAP (the same layout with other words is still the same layout)."""
    if first.drawing is None and second.drawing is None:
        return _layout(first, known) == _layout(second, known)
    a, b = layout_signature(first, known), layout_signature(second, known)
    if a[:3] != b[:3]:
        return False
    (ax, ay, aw, ah), (bx, by, bw, bh) = a[3:], b[3:]
    common = max(0.0, min(ax + aw, bx + bw) - max(ax, bx)) * max(0.0, min(ay + ah, by + bh) - max(ay, by))
    joined = aw * ah + bw * bh - common
    return joined > 0 and common / joined >= SAME_LAYOUT_OVERLAP


def check_repeated_layout(project, rule, ctx):
    vtype = video_type(project, ctx)
    most = int(limit(rule, "max_repeat", vtype, 0))
    if not most or not _gate(rule, "repeated_layout", vtype, ctx):
        return
    known = facts(project)
    items = sorted((item for item in known.items if item.role in ("title", "graphic") and not item.flow),
                   key=lambda item: item.start)
    best, run, first = (0, 0), 0, 0
    for index, item in enumerate(items):
        if index and _same_layout(item, items[index - 1], known):
            run += 1
        else:
            run, first = 1, index
        if run > best[0]:
            best = (run, first)
    if best[0] > most:
        start = items[best[1]].start
        yield _finding(rule, f"layout:{start}", f"The same graphic layout comes {best[0]} times in a row from "
                       f"{_clock(start)} (at most {most} in {TYPE_WORDS[vtype]}). Fix: vary the layout or the place.",
                       start, measured=best[0], target=f"at most {most} in a row", vtype=vtype)


CHECKS = {"pace_norm": check_pace, "long_static": check_long_static, "rhythm_spread": check_rhythm,
          "dead_air": check_dead_air, "overlay_load": check_overlay_load, "text_density": check_text_density,
          "fonts": check_fonts, "text_styles": check_text_styles, "motion_consistency": check_motion,
          "hook": check_hook, "opening_fade": check_opening_fade, "silent_final": check_silent,
          "weak_shot": check_weak_shot, "repeated_layout": check_repeated_layout}
# Measured values a finding carries, per check (CraftLog keeps them under these names; propose() reads them).
PRIMARY = {"pace_norm": "median_ms", "long_static": "longest_ms", "dead_air": "dead_air_ms", "overlay_load": "items",
           "text_density": "words", "fonts": "fonts", "text_styles": "colours"}
# Cutroom's own safe fixes (no model): the odd text in the main font; the opening fade taken away.
OWN_FIXES = ("fonts", "opening_fade")


def own_fixes(project, found, rules_by_id: dict, taken=()) -> list[dict]:
    """The steps Cutroom adds by itself for craft findings ({cmd, args, reason, rule_id}): the fixes of the checks
    in OWN_FIXES, never one for a clip another graphic.update step already changes (``taken``: clip ids)."""
    steps, seen = [], set(taken)
    for finding in found:
        rule = rules_by_id.get(finding.rule_id)
        if rule is None or rule.action.get("check") not in OWN_FIXES:
            continue
        for step in getattr(finding, "fix", ()) or ():
            clip_id = step["args"].get("clip_id")
            if step["cmd"] == "graphic.update" and clip_id in seen:
                continue
            seen.add(clip_id)
            steps.append({"cmd": step["cmd"], "args": step["args"],
                          "reason": f"Rule '{rule.name}': {step.get('reason', '')}".strip(), "rule_id": rule.id})
    return steps


# ----------------------------------------------------------------------------- the review: scorecard and no regression
def craft_rules(rules) -> list:
    return [rule for rule in rules if rule.active and rule.action.get("check") in CHECKS]


def scorecard(project, rules, ctx=None) -> list[dict]:
    """One row per active craft rule for the trace (the Why tab): {"rule_id", "name", "check", "severity", "status":
    "pass" / "found", "findings", "measured", "target", "texts"} - advisory checks included, in milliseconds."""
    from rules_engine import findings
    ctx = {**(ctx or {}), "craft_review": True}
    rows = []
    with facts_scope():
        values = measure(project, ctx)
        vtype = values["type"]
        for rule in craft_rules(rules):
            check = rule.action["check"]
            found = findings(project, [rule], ctx)
            first = found[0] if found else None
            rows.append({"rule_id": rule.id, "name": rule.name, "check": check, "type": vtype,
                         "severity": "advisory" if advisory(rule, check, vtype) else "soft",
                         "status": "found" if found else "pass", "findings": len(found),
                         "measured": getattr(first, "measured", None) if first else values.get(PRIMARY.get(check, "")),
                         "target": getattr(first, "target", "") if first else "",
                         "texts": [finding.text for finding in found[:3]]})
    return rows


def soft_score(found) -> float:
    """A weighted count of craft findings: soft 1, advisory 0.25 (the no-regression rule compares it)."""
    return sum(0.25 if getattr(item, "severity", "") == "advisory" else 1.0 for item in found
               if getattr(item, "severity", ""))


def no_regression(before, after, rules, ctx=None) -> tuple[bool, str]:
    """Research r11 section 6.3: a fix step that makes a hard (non-craft) check worse, or raises the craft soft
    score, is to be undone. Returns (ok, why not). Cheap checks only (milliseconds)."""
    from rules_engine import findings
    ctx = {**(ctx or {}), "craft_review": True}
    hard = [rule for rule in rules if rule.active and rule.kind in ("limit", "threshold")
            and rule.action.get("check") not in CHECKS]
    craft = craft_rules(rules)
    first = Counter(item.rule_id for item in findings(before, hard, ctx, cheap_only=True))
    second = Counter(item.rule_id for item in findings(after, hard, ctx, cheap_only=True))
    worse = [rule_id for rule_id, count in second.items() if count > first.get(rule_id, 0)]
    if worse:
        return False, f"it breaks the rule '{worse[0]}'"
    old, new = soft_score(findings(before, craft, ctx)), soft_score(findings(after, craft, ctx))
    if new > old:
        return False, f"the craft score got worse ({old:g} -> {new:g})"
    return True, ""


def prompt_line(project, rules, ctx=None) -> str:
    """One line of craft targets for a planner's prompt (the craft rules are not in the prompt one by one)."""
    vtype = video_type(project, ctx)
    by_check = {rule.action["check"]: rule for rule in craft_rules(rules)}
    parts = []
    if "pace_norm" in by_check:
        rule = by_check["pace_norm"]
        style = _style_shot_ms(ctx)
        low, high = ((0.6 * style, 1.6 * style) if style else
                     (limit(rule, "min_ms", vtype), limit(rule, "max_ms", vtype)))
        parts.append(f"typical shot {_s(low)}-{_s(high)}")
    for check, name, words in (("long_static", "max_ms", "the picture changes at least every {}"),
                               ("dead_air", "max_ms", "no silence over {}")):
        if check in by_check and limit(by_check[check], name, vtype):
            parts.append(words.format(_s(limit(by_check[check], name, vtype))))
    if "overlay_load" in by_check:
        parts.append(f"at most {limit(by_check['overlay_load'], 'max_items', vtype):g} graphics at once")
    if "text_density" in by_check:
        parts.append(f"at most {limit(by_check['text_density'], 'max_words', vtype):g} words on screen")
    if "fonts" in by_check:
        parts.append(f"at most {limit(by_check['fonts'], 'max_fonts', vtype):g} fonts per script")
    if not parts:
        return ""
    return f"Craft targets for {TYPE_WORDS[vtype]}: " + "; ".join(parts) + "."


# ----------------------------------------------------------------------------- the owner's tuning (research r11 s. 7)
MIN_DECISIONS = 10          # Values from at least this many of his decisions before a threshold is proposed.
PRECISION_FINDINGS = 20     # Findings he judged before a check's precision counts.
PRECISION_FLOOR = 0.5       # Under this share of agreement the check is proposed advisory for that video type.
STEP_SHARE = 0.20           # A proposal moves a threshold at most this much at a time.
MIN_CHANGE = 0.05           # Smaller moves are not worth a card.
# (check, measure name, action key, max or min side). Floors that never move (WCAG, Quran, faces, safe zones, true
# peak) are not craft checks and are never here.
TUNABLE = (("pace_norm", "median_ms", "max_ms", "max"), ("pace_norm", "median_ms", "min_ms", "min"),
           ("long_static", "longest_ms", "max_ms", "max"), ("dead_air", "dead_air_ms", "max_ms", "max"),
           ("overlay_load", "items", "max_items", "max"), ("overlay_load", "area", "max_area", "max"),
           ("text_density", "words", "max_words", "max"), ("fonts", "fonts", "max_fonts", "max"),
           ("text_styles", "colours", "max_colours", "max"), ("hook", "speech_ms", "max_speech_ms", "max"),
           ("hook", "change_ms", "max_change_ms", "max"))
COUNTS = ("items", "words", "fonts", "colours")


class CraftLog:
    """<data>/vidu/craft_log.jsonl: what the owner did with craft findings and the measures of the videos he
    exported. Lines: {"type": "finding", "check", "video_type", "measure", "measured", "accepted", "project_id"} (he
    agreed with the finding, or dismissed it: "this is fine") and {"type": "export", "video_type", "values": measure(),
    "project_id"} (a video he exported: a good example)."""

    KEEP = 5000

    def __init__(self, folder):
        self.path = Path(folder) / "craft_log.jsonl"
        self._lock = threading.Lock()

    def _append(self, entry: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as stream:
                stream.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}, ensure_ascii=False)
                             + "\n")

    def record_finding(self, finding, rules, project, accepted: bool, *, ctx=None, project_id: str = "") -> None:
        """The owner agreed (``accepted``) or said "this is fine" to a craft finding."""
        rule = next((item for item in rules if item.id == finding.rule_id), None)
        check = rule.action.get("check", "") if rule is not None else ""
        if check not in CHECKS:
            return
        name = ("change_ms" if finding.key == "hook:change" else "speech_ms" if check == "hook"
                else PRIMARY.get(check, ""))
        self._append({"type": "finding", "check": check, "video_type": video_type(project, ctx), "measure": name,
                      "measured": getattr(finding, "measured", None), "accepted": bool(accepted),
                      "project_id": str(project_id or getattr(project, "id", ""))})

    def record_export(self, project, *, ctx=None, project_id: str = "") -> dict:
        """A video the owner exported: its measures are a good example of his taste."""
        values = measure(project, ctx)
        self._append({"type": "export", "video_type": values["type"], "values": values,
                      "project_id": str(project_id or getattr(project, "id", ""))})
        return values

    def entries(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()[-self.KEEP:]
        except OSError:
            return []
        result = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                result.append(entry)
        return result


def _percentile(values, share: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = share * (len(ordered) - 1)
    low = int(math.floor(position))
    high = min(len(ordered) - 1, low + 1)
    return float(ordered[low] + (ordered[high] - ordered[low]) * (position - low))


def _rounded(name: str, value: float):
    if name in COUNTS:
        return int(round(value))
    if name == "area":
        return round(value, 2)
    return int(round(value / 100.0) * 100)


def _unit(name: str, value) -> str:
    if name in COUNTS:
        return f"{value:g}"
    if name == "area":
        return f"{value:.0%}"
    return _s(value)


def propose(log: CraftLog, rules) -> list[dict]:
    """Threshold changes worked out from the owner's decisions, never applied: [{"id", "check", "type", "key",
    "old", "new", "count", "sentence", "rule": the rule to create (rules_engine.Rule fields)}]. A threshold moves
    toward the 90th (a maximum) or 10th (a minimum) percentile of the values he accepted - his exported videos
    and the findings he dismissed - by at most 20 % a step, after at least 10 decisions. A check he disagreed with
    more often than not (20+ findings) is proposed advisory for that video type."""
    entries = log.entries()
    by_check = {rule.action["check"]: rule for rule in craft_rules(rules)}
    accepted: dict = {}
    decided: dict = {}
    judged: dict = {}
    for entry in entries:
        vtype = entry.get("video_type")
        if vtype not in TYPES:
            continue
        if entry.get("type") == "export":
            for check, name in dict.fromkeys((check, name) for check, name, _key, _side in TUNABLE):
                value = (entry.get("values") or {}).get(name)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                    accepted.setdefault((check, name, vtype), []).append(float(value))
                    decided[(check, name, vtype)] = decided.get((check, name, vtype), 0) + 1
        elif entry.get("type") == "finding":
            check, name = entry.get("check"), entry.get("measure")
            judged.setdefault((check, vtype), []).append(bool(entry.get("accepted")))
            value = entry.get("measured")
            decided[(check, name, vtype)] = decided.get((check, name, vtype), 0) + 1
            if not entry.get("accepted") and isinstance(value, (int, float)) and value >= 0:
                accepted.setdefault((check, name, vtype), []).append(float(value))
    result = []
    for check, name, key, side in TUNABLE:
        rule = by_check.get(check)
        if rule is None:
            continue
        for vtype in TYPES:
            values = accepted.get((check, name, vtype), [])
            count = decided.get((check, name, vtype), 0)
            action_key = f"{key}_{vtype}"
            old = rule.action.get(action_key)
            if count < MIN_DECISIONS or not values or not isinstance(old, (int, float)) or not old:
                continue
            wanted = _percentile(values, 0.9 if side == "max" else 0.1)
            new = _rounded(name, min(old * (1 + STEP_SHARE), max(old * (1 - STEP_SHARE), wanted)))
            if new == old or abs(new - old) < MIN_CHANGE * abs(old) or (name in COUNTS and new < 1):
                continue
            sentence = (f"{TYPE_PLURAL[vtype].capitalize()}: '{rule.name}' {_unit(name, old)} -> {_unit(name, new)}, "
                        f"from {count} of your decisions.")
            result.append(_proposal(rule, check, vtype, action_key, old, new, count, sentence))
    for (check, vtype), votes in judged.items():
        rule = by_check.get(check)
        if rule is None or len(votes) < PRECISION_FINDINGS or advisory(rule, check, vtype):
            continue
        share = sum(votes) / len(votes)
        if share < PRECISION_FLOOR:
            sentence = (f"{TYPE_PLURAL[vtype].capitalize()}: you agreed with '{rule.name}' only {share:.0%} of "
                        f"{len(votes)} times; show it in the review only.")
            result.append(_proposal(rule, check, vtype, "advisory", list(rule.action.get("advisory") or []),
                                    sorted(set(rule.action.get("advisory") or []) | {vtype}), len(votes), sentence))
    return result


def _proposal(rule, check, vtype, key, old, new, count, sentence) -> dict:
    action = {**rule.action, key: new}
    ident = f"craft:{check}:{vtype}:{key}:{json.dumps(new)}"
    return {"id": ident, "check": check, "type": vtype, "key": key, "old": old, "new": new, "count": count,
            "sentence": sentence,
            "rule": {"name": f"{rule.name} (your {TYPE_PLURAL[vtype]})"[:120], "kind": rule.kind, "area": "Craft",
                     "description": rule.description, "action": action, "scope": dict(rule.scope),
                     "condition": dict(rule.condition), "priority": rule.priority, "source": "suggestion"}}


def offer(suggestions, proposals: list[dict]) -> list:
    """Put the proposals in the Rules inbox (vidu_suggestions.Suggestions) as cards waiting for the owner: approving
    one creates the rule (it then wins over the starter rule by precedence; switching it off brings the old value
    back). A card he rejected, or one already waiting, is not offered again. Returns the new cards."""
    from vidu_suggestions import Suggestion
    added = []
    with suggestions._lock:
        data = suggestions._read()
        waiting = {item.get("id") for item in data["pending"]}
        for item in proposals:
            decision = data["decisions"].get(item["id"], {})
            if item["id"] in waiting or decision.get("status") in ("approved", "rejected", "retired"):
                continue
            card = Suggestion(item["id"], "craft", item["sentence"], item["rule"], "rule",
                              [{"project": "", "time": time.strftime("%Y-%m-%d %H:%M:%S"), "at_ms": 0,
                                "what": f"{item['key']}: {item['old']} -> {item['new']}", "pictures": []}],
                              int(item["count"]), 0)
            data["pending"].append(card.to_dict())
            added.append(card)
        if added:
            suggestions._write(data)
    return added


def tune(folder, rules, suggestions) -> list:
    """CraftLog(folder) -> propose -> offer: what the window calls after a review or an export."""
    return offer(suggestions, propose(CraftLog(folder), rules))


__all__ = ["ADVISORY", "CHECKS", "CraftLog", "Facts", "OWN_FIXES", "PRIMARY", "TYPES", "TUNABLE", "advisory",
           "cached_measures", "craft_rules", "facts", "facts_scope", "kit_colours", "limit", "measure",
           "no_regression", "offer", "own_fixes", "prompt_line", "propose", "scorecard", "soft_score",
           "starter_rules", "tune", "video_type"]
